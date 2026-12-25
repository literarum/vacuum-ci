"""«Уборка» (v0.54): one object instead of missions, programs, presets and scenarios for a clean.

A recipe says WHAT (rooms in order, zones or the whole home), HOW (passes, suction, water and mode of
every room) and THEN (wash, dry, empty). The same recipe is started by hand, by a plan (plans.py) or
as a widget link. It compiles into steps of the existing exclusive workflow runner (workflows.py), so
starting, waiting, charging and errors behave exactly as in programs.

Per-room settings travel in one trip only on a robot where the person has checked it (passport.py,
«room_matrix»); everywhere else neighbouring rooms with equal settings form one trip and the settings
change between trips."""
import json
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .providers import ProviderError, stamp

router = APIRouter(prefix="/api/recipes")
WHOLE = "whole"


class How(BaseModel):
    model_config = ConfigDict(extra="forbid")
    passes: int | None = Field(default=None, ge=1, le=4, strict=True)
    power: Literal["quiet", "standard", "strong", "max"] | None = None
    water: int | None = Field(default=None, ge=1, le=4, strict=True)
    mode: int | None = Field(default=None, ge=0, le=3, strict=True)


class RoomPart(How):
    id: str = Field(min_length=1, max_length=80)
    name: str | None = Field(default=None, max_length=120)      # as it was on the map when saved: a rebuilt map renumbers rooms


class ZonePart(How):
    name: str = Field(default="Зона", min_length=1, max_length=60)
    rect: list[int] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def order(self):
        r = self.rect
        if any(abs(v) > 1_000_000 for v in r) or r[0] >= r[2] or r[1] >= r[3]: raise ValueError("Invalid zone rectangle")
        return self


class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    whole: bool = False
    rooms: list[RoomPart] = Field(default_factory=list, max_length=30)
    zones: list[ZonePart] = Field(default_factory=list, max_length=10)
    how: How = Field(default_factory=How)                       # for the whole home and as the default
    then: list[Literal["empty", "wash", "dry"]] = Field(default_factory=list, max_length=3)
    min_battery: int = Field(default=30, ge=20, le=100, strict=True)
    skip_busy: bool = True
    revision: str | None = Field(default=None, max_length=160)

    @model_validator(mode="after")
    def what(self):
        if self.whole == bool(self.rooms or self.zones): raise ValueError("Choose the whole home, or rooms and zones")
        if len({r.id for r in self.rooms}) != len(self.rooms): raise ValueError("Duplicate rooms")
        if len(set(self.then)) != len(self.then): raise ValueError("Duplicate station actions")
        self.then.sort(key=("empty", "wash", "dry").index)       # never dry before the wash
        return self


def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS recipes(id TEXT PRIMARY KEY, name TEXT NOT NULL, data TEXT NOT NULL, position INTEGER NOT NULL DEFAULT 0)")


def merged(part, base):
    return {k: v for k in ("passes", "power", "water", "mode") if (v := getattr(part, k) if getattr(part, k) is not None else getattr(base, k)) is not None}


def settings_of(how):
    """What a step sets on the robot before it starts (the pass count is always said: the previous
    step may have left another one)."""
    return {**{k: how[k] for k in ("power", "water") if k in how}, "passes": how.get("passes", 1)}


def compile_recipe(r, matrix=False):
    steps = []
    if r.whole:
        how = merged(r.how, r.how); steps.append({"kind": "clean", "rooms": [], "mode": how.get("mode"), "settings": settings_of(how), "whole": True})
    rows = [(p.id, merged(p, r.how)) for p in r.rooms]
    if matrix and len(rows) > 1 and len({json.dumps(h, sort_keys=True) for _, h in rows}) > 1 and all(i.isdigit() for i, _ in rows):
        steps.append({"kind": "clean", "rooms": [i for i, _ in rows], "mode": None, "settings": {},
                      "plan": [{"id": i, "passes": h.get("passes", 1), "power": h.get("power", "standard"), "water": h.get("water", 2), "mode": h.get("mode", 0)} for i, h in rows]})
    else:
        for i, h in rows:
            last = steps[-1] if steps and not steps[-1].get("whole") else None
            if last and last["_how"] == h: last["rooms"].append(i)
            else: steps.append({"kind": "clean", "rooms": [i], "mode": h.get("mode"), "settings": settings_of(h), "_how": h})
    for z in r.zones:
        h = merged(z, r.how); steps.append({"kind": "clean", "rooms": [], "zone": z.rect, "label": z.name, "mode": h.get("mode"), "settings": settings_of(h)})
    for s in steps: s.pop("_how", None)
    steps += [{"kind": "station", "action": a} for a in r.then]
    return steps


def estimate(e, r):
    if r.whole: items = [(str(x["id"]), r.how.passes or 1) for x in (e.map_data or {}).get("rooms") or []]
    else:
        if r.zones: return None                                  # zones were never timed
        items = [(p.id, p.passes or r.how.passes or 1) for p in r.rooms]
    return e.visits.estimate(items) if items else None


def on_map(e, rooms=None): return {str(x["id"]): x.get("name") or "" for x in (rooms if rooms is not None else (e.map_data or {}).get("rooms") or [])}


def named(e, r):
    """Remember what every room is called now."""
    names = on_map(e); return r.model_copy(update={"rooms": [p.model_copy(update={"name": names.get(p.id) or p.name}) for p in r.rooms]})


def follow_names(e, r, rooms=None):
    """After a new scan of the home the robot numbers its rooms anew: «Кухня» was 1 and is 4 now. A room whose
    remembered name stands on exactly one other room is followed there; anything less clear stays for problems()."""
    names = on_map(e, rooms); parts = []
    if not names or not any(p.name for p in r.rooms): return r
    for p in r.rooms:
        same = [i for i, n in names.items() if n == p.name] if p.name and names.get(p.id) != p.name else []
        parts.append(p.model_copy(update={"id": same[0]}) if len(same) == 1 else p)
    return r.model_copy(update={"rooms": parts}) if len({p.id for p in parts}) == len(parts) else r


def get(e, id):
    if id == WHOLE: return Recipe(name="Весь дом", whole=True)
    rows = e.db.rows("SELECT data FROM recipes WHERE id=?", (id,))
    if not rows: raise HTTPException(404, "Recipe not found")
    try: return follow_names(e, Recipe.model_validate_json(rows[0]["data"]))
    except ValueError: raise HTTPException(409, "Эта уборка повреждена — создайте её заново") from None


def problems(e, r, rooms=None):
    """Why this recipe cannot run on this robot and map now (plain words, [] when it can)."""
    out = []; caps = e.caps or {}
    ids = {str(x["id"]) for x in (rooms if rooms is not None else (e.map_data or {}).get("rooms") or []) if x.get("cleanable", True)}
    missing = [p.name or p.id for p in r.rooms if p.id not in ids]
    if missing: out.append("На карте робота нет комнат: " + ", ".join(missing) + ". Карта изменилась — откройте уборку и выберите комнаты заново.")
    names = on_map(e, rooms); moved = [f"«{p.name}» теперь «{names[p.id]}»" for p in r.rooms if p.name and names.get(p.id) and names[p.id] != p.name]
    if moved: out.append("Комнаты на карте изменились: " + ", ".join(moved) + ". Откройте уборку, проверьте комнаты и сохраните её.")
    if r.rooms and "rooms" not in caps: out.append("Это подключение не умеет убирать отдельные комнаты.")
    if r.zones and "zone" not in caps: out.append("Это подключение не умеет убирать зоны.")
    if r.whole and "start" not in caps: out.append("Это подключение не умеет запускать уборку.")
    names = {"empty": "опустошение", "wash": "промывка мопов", "dry": "сушка"}
    lost = [names[a] for a in r.then if a not in caps]
    if lost: out.append("Станция этого подключения не выполняет: " + ", ".join(lost) + ".")
    return out


async def launch_locked(e, id, key, source="recipe", recipe=None):
    """Start a recipe through the workflow runner. Called under the engine lock."""
    wid = "recipe-" + id
    previous = e.db.rows("SELECT * FROM workflow_runs WHERE id=?", (key,))
    if previous:
        if previous[0]["workflow_id"] != wid: raise HTTPException(409, "Launch key reused")
        return e.workflows.public(previous[0])
    r = recipe or get(e, id)
    if e.drive.active() or e.workflows.active() or e.here.active() or e.explore.active() or (e.follow.state and e.follow.state.get("run")): raise HTTPException(409, "Another task owns the robot")
    await e.refresh(force=True); st = e.state or {}
    if not e.online: raise HTTPException(503, "Robot state unavailable; command not sent")
    if st.get("status") not in ("idle", "docked") or st.get("station") not in (None, "idle") or e.station.active(): raise HTTPException(409, "Robot or station is not idle")
    if (st.get("battery") or 0) < r.min_battery: raise HTTPException(409, "Battery below required minimum")
    binding = None; rooms = (e.map_data or {}).get("rooms") or []
    if r.rooms:
        try: m = await e.p.map()
        except ProviderError: raise HTTPException(409, "Проверьте карту и доступность выбранных комнат.") from None
        rooms = m.get("rooms") or []
        if m.get("stale"): raise HTTPException(409, "Проверьте карту и доступность выбранных комнат.")
        binding = e.workflows.map_binding(m); r = follow_names(e, r, rooms)
    why = problems(e, r, rooms)
    if why: raise HTTPException(409, " ".join(why))
    options = st.get("mode_options"); modes = {s.get("mode") for s in compile_recipe(r)} - {None}
    if options is not None and not modes <= set(options): raise HTTPException(409, "Робот не поддерживает выбранный режим. Выберите другой режим уборки.")
    plan = {"room_map": binding, "min_battery": r.min_battery, "steps": compile_recipe(r, e.passport.verified("room_matrix")),
            "recipe": id, "skip_busy": r.skip_busy, "names": {str(x["id"]): x.get("name") or str(x["id"]) for x in rooms}, "memory": {}, "source": source}
    run = e.workflows.start_plan(wid, r.name, plan, key)
    if recipe is None and any(not p.name for p in r.rooms):        # saved before names were remembered (v0.54)
        e.map_data = m; e.db.write("UPDATE recipes SET data=? WHERE id=?", (named(e, r).model_dump_json(), id))
    return run


def listing(e):
    rows = e.db.rows("SELECT * FROM recipes ORDER BY position,name,id"); out = []
    last = {r["workflow_id"]: r for r in e.db.rows("SELECT workflow_id,status,detail,MAX(created_at) AS created_at FROM workflow_runs WHERE workflow_id LIKE 'recipe-%' GROUP BY workflow_id")}
    for row in rows:
        try: r = follow_names(e, Recipe.model_validate_json(row["data"]))
        except ValueError: continue
        run = last.get("recipe-" + row["id"])
        out.append({"id": row["id"], **r.model_dump(), "estimate": estimate(e, r), "problems": problems(e, r) if e.caps and e.last_map > 0 else [],
                    "trips": sum(s["kind"] == "clean" for s in compile_recipe(r, e.passport.verified("room_matrix"))),
                    "last_run": {k: run[k] for k in ("status", "detail", "created_at")} if run else None})
    return out


def current_room(e, step):
    """Where the robot is, if it can be told: the only room of the trip, or by its position."""
    if len(step.get("rooms") or []) == 1: return step["rooms"][0]
    from .sensing import rooms_mm, room_at
    pos = getattr(e.coverage, "last_pose", None)
    if not pos or not e.coverage.run: return None
    rooms, _ = rooms_mm(e)
    return room_at(rooms, (pos["x"], pos["y"]))[0] if rooms else None


def plain(e):
    """A clean started outside the recipes (one tap on rooms): which rooms, and where the robot is now."""
    v = e.visits.now
    if not v or v["whole"] or not v["rooms"]: return None
    names = {str(r["id"]): r.get("name") or str(r["id"]) for r in (e.map_data or {}).get("rooms") or []}
    rid = current_room(e, {"rooms": v["rooms"]})
    return {"rooms": [names.get(r, r) for r in v["rooms"]], "room": names.get(rid) if rid else None}


def view(e):
    """The running clean for the «Сейчас» screen: what is being done, what is next, how long, and
    after a failure — why it stopped and what can be done about it with one button."""
    row = e.workflows.active(); live = bool(row)
    if not row:
        rows = e.db.rows("SELECT * FROM workflow_runs WHERE workflow_id LIKE 'recipe-%' ORDER BY rowid DESC LIMIT 1")
        if not rows or rows[0]["status"] not in ("failed", "interrupted", "completed"): return None
        row = rows[0]
        from datetime import datetime, timezone
        try: age = (datetime.now(timezone.utc) - datetime.fromisoformat(row["updated_at"])).total_seconds()
        except ValueError: return None
        plan = json.loads(row["plan"])
        if age > 6 * 3600 or (row["status"] == "completed" and not plan.get("missed") and not plan.get("notes")): return None
    plan = json.loads(row["plan"])
    if "recipe" not in plan: return None
    names = plan["names"]; at = row["step"]; steps = []
    station = {"empty": "Опустошить контейнер", "wash": "Промыть мопы", "dry": "Высушить мопы"}
    for i, s in enumerate(plan["steps"]):
        title = station[s["action"]] if s["kind"] == "station" else s.get("label") or ("Весь дом" if s.get("whole") else ", ".join(names.get(r, r) for r in s["rooms"]))
        steps.append({"i": i, "kind": s["kind"], "title": title, "rooms": s.get("rooms") or [], "settings": s.get("settings") or {}, "mode": s.get("mode"),
                      "state": "done" if i < at or row["status"] == "completed" else "now" if i == at and live else "failed" if i == at else "next", "again": bool(s.get("again"))})
    left = [(r, (s.get("settings") or {}).get("passes") or 1) for s in plan["steps"][at:] for r in s.get("rooms") or []]
    est = e.visits.estimate(left) if left and not any(s.get("zone") or s.get("whole") for s in plan["steps"][at:]) else None
    out = {"id": row["id"], "name": row["name"], "status": row["status"], "detail": row["detail"], "live": live, "step": at, "steps": steps, "started": row["created_at"],
           "missed": [names.get(r, r) for r in plan.get("missed") or []], "notes": plan.get("notes") or [], "estimate": est, "room": None}
    if live and at < len(steps) and row["status"] == "waiting" and steps[at]["kind"] == "clean": 
        rid = current_room(e, plan["steps"][at]); out["room"] = names.get(rid) if rid else None
        began = (e.visits.now or {}).get("at") if (e.visits.now or {}).get("seen") else None
        if est and began: est["seconds"] = max(60, round(est["seconds"] - (e.visits.clock() - began)))
    if not live and row["status"] != "completed" or out["missed"] and not live: out["fix"] = {"action": "retry", "label": "Доубрать остаток"}
    return out


class Launch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=8, max_length=48, pattern=r"^[a-zA-Z0-9_-]+$")


class Now(Launch):
    recipe: Recipe


class Queue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: list[int] = Field(max_length=60)


def engine(req): return req.app.state.engine


@router.get("")
async def index(req: Request):
    from .visits import freshness
    e = engine(req)
    return {"recipes": listing(e), "rooms": freshness(e), "matrix": e.passport.verified("room_matrix"),
            "whole": {"estimate": estimate(e, get(e, WHOLE))}}


@router.post("")
async def create(r: Recipe, req: Request):
    e = engine(req)
    if e.db.rows("SELECT COUNT(*) AS n FROM recipes")[0]["n"] >= 100: raise HTTPException(409, "Recipe limit reached")
    id = uuid.uuid4().hex; r = named(e, r)
    e.db.write("INSERT INTO recipes VALUES(?,?,?,(SELECT COALESCE(MAX(position),0)+1 FROM recipes))", (id, r.name, r.model_dump_json()))
    return {"id": id}


@router.post("/preview")
async def preview(r: Recipe, req: Request):
    e = engine(req)
    return {"steps": compile_recipe(r, e.passport.verified("room_matrix")), "problems": problems(e, r), "estimate": estimate(e, r), "dispatch": False}


@router.post("/now")
async def run_now(b: Now, req: Request):
    """The matrix on the map page: a clean that is not saved."""
    e = engine(req)
    async with e.lock: return await launch_locked(e, "now", b.key, recipe=b.recipe)


@router.put("/{id}")
async def update(id: str, r: Recipe, req: Request):
    e = engine(req)
    if not e.db.rows("SELECT 1 FROM recipes WHERE id=?", (id,)): raise HTTPException(404, "Recipe not found")
    r = named(e, r)
    e.db.write("UPDATE recipes SET name=?,data=? WHERE id=?", (r.name, r.model_dump_json(), id))
    return {"ok": True}


@router.delete("/{id}")
async def delete(id: str, req: Request):
    e = engine(req)
    async with e.lock:
        if not e.db.rows("SELECT 1 FROM recipes WHERE id=?", (id,)): raise HTTPException(404, "Recipe not found")
        active = e.workflows.active()
        if active and active["workflow_id"] == "recipe-" + id: raise HTTPException(409, "Workflow is running")
        from .plans import using
        names = using(e.db, id)
        if names: raise HTTPException(409, "Эту уборку запускает план: " + ", ".join(names) + ". Сначала измените или удалите его.")
        from .hooks import using as called
        names = called(e.db, id)
        if names: raise HTTPException(409, "Эту уборку запускает внешний адрес: " + ", ".join(names) + ". Сначала удалите его в «Настройки» → «Подключение».")
        e.db.write("DELETE FROM recipes WHERE id=?", (id,))
    return {"ok": True}


@router.post("/{id}/start")
async def start(id: str, b: Launch, req: Request):
    e = engine(req)
    async with e.lock: return await launch_locked(e, id, b.key)


@router.put("/runs/{id}/queue")
async def queue(id: str, b: Queue, req: Request):
    """Reorder or drop what has not started yet; the station steps stay at the end."""
    e = engine(req)
    async with e.lock:
        row = e.workflows.active()
        if not row or row["id"] != id: raise HTTPException(404, "Run not found")
        plan = json.loads(row["plan"]); steps = plan["steps"]
        if "recipe" not in plan: raise HTTPException(409, "Эта программа не меняется на ходу")
        first = row["step"] + 1
        waiting = [i for i in range(first, len(steps)) if steps[i]["kind"] == "clean"]
        if len(set(b.steps)) != len(b.steps) or not set(b.steps) <= set(waiting): raise HTTPException(409, "Очередь уже изменилась — обновите страницу")
        plan["steps"] = steps[:first] + [steps[i] for i in b.steps] + [s for s in steps[first:] if s["kind"] != "clean"]
        e.db.write("UPDATE workflow_runs SET plan=?,updated_at=? WHERE id=?", (json.dumps(plan), stamp(), id))
        return e.workflows.public(e.workflows.active())


@router.post("/runs/{id}/retry")
async def retry(id: str, b: Launch, req: Request):
    """Clean what a run left: the steps it did not finish and the rooms it skipped."""
    e = engine(req)
    async with e.lock:
        rows = e.db.rows("SELECT * FROM workflow_runs WHERE id=?", (id,))
        if not rows: raise HTTPException(404, "Run not found")
        plan = json.loads(rows[0]["plan"])
        if "recipe" not in plan or rows[0]["status"] in ("queued", "waiting"): raise HTTPException(409, "Повторить можно только законченную уборку")
        left = [] if rows[0]["status"] == "completed" else [s for s in plan["steps"][rows[0]["step"]:] if s["kind"] == "clean"]
        parts = []; zones = []; whole = False
        for s in left:
            whole = whole or bool(s.get("whole")); st = s.get("settings") or {}
            how = {"passes": st.get("passes"), "power": st.get("power"), "water": st.get("water"), "mode": s.get("mode")}
            parts += [dict(x) for x in s["plan"]] if s.get("plan") else [{"id": r, **how} for r in s["rooms"]]
            if s.get("zone"): zones.append({"name": s.get("label") or "Зона", "rect": s["zone"], **how})
        kept = plan.get("missed_how") or {}
        parts += [{"id": r, **kept.get(r, {})} for r in plan.get("missed") or [] if r not in {p["id"] for p in parts}]
        if not (parts or zones or whole): raise HTTPException(409, "Несделанного не осталось")
        r = Recipe(name=rows[0]["name"][:60] + " — остаток", whole=whole and not (parts or zones), rooms=parts, zones=zones, min_battery=plan["min_battery"])
        return await launch_locked(e, "retry", b.key, recipe=r)
