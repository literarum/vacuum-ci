"""Тонкая настройка уборки (v0.42): edges, carpets, reach — what the firmware has, set in one place,
plus what Vacuum adds on top: a carpet pass and the after-clean visit of missed places.

Honest limits (sources: Home Assistant ecovacs switch.py / select.py / number.py, deebot-client
18.7 commands, controls.DIRECT confirmed on a T30C):
- how close the robot goes to a wall is decided by its own sensors; there is no «distance to the
  wall» or «aggressiveness» parameter in any open protocol. What exists and is used: border_switch
  («Обработка границ»), border_spin («Обработка краёв»), mop_expand (TruEdge, моп выдвигается к
  плинтусам), efficiency (standard vs energy-efficient), carpet_boost (setCarpertPressure),
  carpet_first (setSwitchState carpetCleaningFirst), clean_count (passes);
- «squeeze into every place» beyond that is Vacuum's own: after a clean it reads the robot's own
  track (coverage.py), finds the places the robot reached around but never passed over and sends it
  to each of them with ECOVACS customArea. Plan «Запретные зоны» and door sills are never visited;
- safety is never part of a profile: obstacle recognition (TrueDetect), lift warning, map-border
  warning, protective mode and child lock are not touched by anything here (SAFETY), and the cliff
  and bump sensors are hardware: no command turns them off.
"""
import json
import math
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import autotune
from .commands import Command
from .mopcare import controls

router = APIRouter(prefix="/api/tuning")
SAFETY = ("true_detect", "move_up_warning", "cross_map_border_warning", "safe_protect", "child_lock")
SAFETY_LABELS = ("Распознавание препятствий (TrueDetect)", "Предупреждение, когда робота поднимают", "Предупреждение о выезде за границу карты",
                 "Датчики перепада высоты и бампер (аппаратные, не отключаются)")
EDGE_LEVELS = {0: ("Бережно", "Робот держится от стен на своём обычном расстоянии, без дополнительной обработки краёв."),
               1: ("Обычно", "Обработка границ комнат включена."),
               2: ("Плотно", "Обработка границ и краёв, моп выдвигается к плинтусам (TruEdge)."),
               3: ("Вплотную", "Всё из «Плотно» и после уборки — доуборка пропущенных полос и углов по треку робота.")}
CARPET_LEVELS = {0: ("Как решит робот", "Без изменений: робот сам распознаёт ковры."),
                 1: ("Усиление", "На коврах робот включает максимальную тягу (Carpet boost)."),
                 2: ("Глубоко", "Усиление + после уборки отдельный проход пылесосом по ковровым комнатам на сильной тяге."),
                 3: ("Максимум", "Усиление + отдельный двойной проход по ковровым комнатам на максимальной тяге.")}
REACH_LEVELS = {0: ("Обычный", "Робот убирает по своему маршруту."),
                1: ("Тщательный", "После уборки Vacuum отправляет робота в каждое пропущенное место (до 8), по его же треку."),
                2: ("Максимальный", "Полная мощность прохода (без энергосбережения) и два круга доуборки пропусков.")}


PERIMETER_LEVELS = {0: ("Выкл.", "Без отдельного прохода вдоль стен."),
                    1: ("Один круг", "После уборки робот отдельно проходит полосу шириной 45 см вдоль каждой стены — плинтусы, углы, пыль у мебели."),
                    2: ("Два круга", "Две отдельные уборки полос вдоль всех стен.")}
SCRUB_LEVELS = {0: ("Выкл.", "Без дополнительного мытья."),
                1: ("Один проход", "После уборки — ещё один проход только мытьём в отмеченных комнатах: максимум воды, глубокое оттирание, глубокая мойка мопов."),
                2: ("Два прохода", "Два таких прохода подряд — для кухни, прихожей, следов лап.")}


class Tuning(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edges: int = Field(default=1, ge=0, le=3, strict=True)
    carpet: int = Field(default=1, ge=0, le=3, strict=True)
    carpet_first: bool = False
    carpet_rooms: list[str] = Field(default_factory=list, max_length=50)
    reach: int = Field(default=0, ge=0, le=2, strict=True)
    # «Переговоры» (guard.py): how quickly a robot rubbing in one place is stopped to ask the person.
    guard: int = Field(default=2, ge=0, le=3, strict=True)
    guard_timeout_min: int = Field(default=5, ge=1, le=30, strict=True)
    guard_default: Literal["soften", "dock", "wait"] = "soften"
    # v0.43 — settings of the T30C app (controls.DIRECT) and Vacuum's own after-clean «приёмы».
    carpet_detect: Literal["app", "standard", "sensitive"] = "app"
    floor_direction: Literal["app", "on", "off"] = "app"
    perimeter: int = Field(default=0, ge=0, le=2, strict=True)          # «Плинтусный проход»: rounds along every wall
    perimeter_rooms: list[str] = Field(default_factory=list, max_length=50)   # empty: every room
    scrub: int = Field(default=0, ge=0, le=2, strict=True)              # «Дожим»: extra wet passes in the chosen rooms
    scrub_rooms: list[str] = Field(default_factory=list, max_length=50)


def load(db):
    rows = db.rows("SELECT value FROM metadata WHERE key='tuning'")
    try: return Tuning.model_validate(json.loads(rows[0]["value"]) if rows else {})
    except ValueError: return Tuning()


def save(db, t):
    db.write("INSERT OR REPLACE INTO metadata VALUES('tuning',?)", (json.dumps(t.model_dump(), ensure_ascii=False),))


def wanted(t):
    """[(control, value, label)] — firmware settings only, never a safety switch."""
    out = []
    if t.edges is not None:
        out += [("border_switch", t.edges >= 1, "обработка границ"), ("border_spin", t.edges >= 2, "обработка краёв"),
                ("mop_expand", t.edges >= 2, "моп у плинтусов (TruEdge)")]
    if t.carpet >= 1: out.append(("carpet_boost", True, "усиление на коврах"))
    if t.carpet >= 1: out.append(("carpet_fine", t.carpet >= 2, "тщательная уборка ковров"))
    if t.carpet_detect != "app": out.append(("carpet_detect", (t.carpet_detect,), "распознавание ковров"))
    out.append(("carpet_first", t.carpet_first, "сначала ковры"))
    if t.floor_direction != "app": out.append(("floor_direction", t.floor_direction == "on", "мытьё вдоль досок пола"))
    if t.reach >= 2: out.append(("efficiency", ("standard",), "полная мощность прохода"))
    assert not any(k in SAFETY for k, _, _ in out)
    return out


def value_for(d, v):
    if d.get("kind") == "switch": return v if isinstance(v, bool) else None
    if d.get("kind") == "select" and isinstance(v, tuple):
        return next((o for o in d.get("options") or [] if o.lower() in v), None)
    return None


async def plan(e, t):
    ctl = await controls(e); caps = e.caps or {}; out = []
    for key, v, label in wanted(t):
        d = ctl.get(key)
        val = value_for(d, v) if d and "extra" in caps else None
        from .controls import OPTION_LABELS
        out.append({"control": key, "label": label, "value": val, "available": val is not None,
                    "shown": ("включено" if val else "выключено") if isinstance(val, bool) else OPTION_LABELS.get(val, val).lower() if isinstance(val, str) else val})
    return out


async def apply_locked(e, t, key):
    async with e.firmware.session():          # the robot's answers read for the whole batch at once
        return await _apply(e, t, key)


async def _apply(e, t, key):
    results = []
    for i, item in enumerate(await plan(e, t)):
        if not item["available"]:
            results.append({**item, "status": "unavailable"}); continue
        try:
            row = await e.run_locked(Command(action="extra", args={"control": item["control"], "value": item["value"]}, key=f"{key}-{i}"))
            results.append({**item, "status": "applied" if row["status"] in ("acknowledged", "verified") else row["status"]})
        except HTTPException as exc:
            results.append({**item, "status": "rejected", "detail": str(exc.detail)})
    return results


# ------------------------------------------------------------------ after a clean: carpets, gaps
STEP_NAMES = {"carpet": "ковровые комнаты, проход ", "scrub": "дожим мытьём, проход ", "perimeter": "плинтусный проход, круг ", "gaps": "пропуски, круг "}


class Follow:
    """Runs the extra visits a level asks for, after an ordinary clean, one at a time; anything the
    person or the automation starts in the meantime cancels the rest (never fights anybody)."""
    WAIT = 600; GRACE = 180; RUN_LIMIT = 3 * 3600

    def __init__(self, e):
        self.e = e; self.state = None; self.last = None; self.watching = False; self.n = 0; self.pending = {}; self.tries = 0

    def public(self): return dict(self.state) if self.state else (dict(self.last) if self.last else None)

    def busy(self):
        e = self.e
        return e.here.active() or e.explore.active() or e.trials.active() or e.workflows.active() or e.drive.active() or e.station.pending() or \
            bool(e.db.rows("SELECT id FROM missions WHERE status IN ('ready','running') LIMIT 1"))

    def observe(self, old, new):
        """Robot status change: a clean that ends ordinarily queues the follow-ups."""
        e = self.e
        if new in ("cleaning", "servicing") and old not in ("cleaning", "servicing"):
            if self.state and not self.state.get("run_key_mine"):
                self.stop("Робот начал другую уборку — доуборка отменена.")
            self.watching = not self.busy() and not (self.state and self.state.get("run_key_mine"))
            return
        if old in ("cleaning", "returning", "servicing") and new in ("docked", "idle") and self.watching and not self.state:
            self.watching = False
            if (e.state or {}).get("completion") not in (None, "workComplete"): return
            t = load(e.db); steps = []
            if t.carpet >= 2 and t.carpet_rooms and self.can("rooms"):
                steps += [{"do": "carpet", "round": i + 1} for i in range(2 if t.carpet == 3 else 1)]
            if t.scrub and t.scrub_rooms and self.can("rooms"):
                steps += [{"do": "scrub", "round": i + 1} for i in range(t.scrub)]
            if t.perimeter and self.can("zone"):
                steps += [{"do": "perimeter", "round": i + 1} for i in range(t.perimeter)]
            rounds = {1: 1, 2: 2}.get(t.reach, 0) if self.can("zone") else 0
            if t.edges == 3 and self.can("zone"): rounds = max(rounds, 1)
            steps += [{"do": "gaps", "round": i + 1} for i in range(rounds)]
            if steps:
                self.n += 1
                self.state = {"id": str(int(time.time())) + "-" + str(self.n), "steps": steps, "i": 0, "status": "waiting", "at": time.time(), "log": [], "memory": {}}
                self.say("После уборки: " + ", ".join(STEP_NAMES[s["do"]] + str(s["round"]) for s in steps) + ".")

    def can(self, a): return (self.e.caps or {}).get(a) in ("declared", "verified", "simulated", "experimental")

    def say(self, text):
        if self.state is not None:
            self.state["log"] = (self.state.get("log") or [])[-20:] + [text]; self.state["note"] = text
        self.e.db.event("tuning", {"text": text})

    def stop(self, why):
        if not self.state: return
        self.say(why); self.state["status"] = "cancelled"; self.last = self.state; self.state = None

    async def tick_locked(self):
        s = self.state; e = self.e
        if not s:
            if self.pending and (e.state or {}).get("status") in ("idle", "docked"): await self.retry_restore()
            return
        st = e.state or {}; status = st.get("status"); now = time.time()
        if e.here.active() or e.explore.active() or e.trials.active() or e.workflows.active() or e.drive.active():
            await self.restore(); return self.stop("Роботом занялись другой задачей — доуборка отменена.")
        run = s.get("run")
        if run:
            if status in ("cleaning", "servicing"): run["seen"] = run.get("seen") or now; return
            if self.e.ran_at > run["at"]: run["seen"] = run.get("seen") or now
            if not run.get("seen"):
                if now - run["at"] > self.GRACE:
                    await self.restore(); return self.stop("Робот не начал доуборку за 3 минуты — отменено.")
                if status not in ("idle", "docked") or st.get("completion") != "workComplete": return
            if status in ("returning", "paused"): return
            s["run"] = None
            if s.get("queue"): return            # next gap of the same round
            await self.restore()
            s["i"] += 1
        if s.get("queue"):
            if status not in ("idle", "docked") or e.station.pending(): return
            return await self.dispatch_gap()
        if s["i"] >= len(s["steps"]):
            self.say("Доуборка закончена."); s["status"] = "done"; self.last = s; self.state = None; return
        if status != "docked" or e.station.occupied():
            if now - s.get("at", now) > self.WAIT and status != "docked":
                return self.stop("Робот не вернулся на станцию — доуборка отменена.")
            return
        step = s["steps"][s["i"]]; s["status"] = "running"
        if step["do"] == "scrub":
            t = load(e.db); m = e.map_data or {}
            rooms = [r for r in t.scrub_rooms if any(str(x.get("id")) == r for x in m.get("rooms") or [])]
            if not rooms:
                self.say("Комнат для дожима нет на текущей карте — дожим пропущен."); s["i"] += 1; return
            # «Прижать сильнее» по-честному: силу прижима мопа прошивка не меняет, поэтому больше
            # трения на каждый метр — максимум воды, глубокое оттирание, только мытьё, мопы
            # промываются после каждой комнаты глубокой мойкой.
            done, skipped = await autotune.apply(e, {"water": 4, "scrub": True, "mode": 2, "wash_deep": True}, f"follow-{s['id']}-scrub", s["memory"])
            args = {"rooms": rooms, "mode": 2} if e.p.name == "simulator" else {"rooms": rooms, "revision": m.get("revision")}
            names = [str(x.get("name") or x["id"]) for x in m.get("rooms") or [] if str(x.get("id")) in rooms]
            return await self.send("rooms", args, "scrub-" + str(step["round"]), "Дожим мытьём (" + str(step["round"]) + "): " + ", ".join(names) + ". " + autotune.text(done, skipped))
        if step["do"] == "perimeter":
            t = load(e.db); rects = perimeter_rects(e, t.perimeter_rooms, self.nogo)
            if rects is None:
                self.say("Плинтусный проход недоступен: у карты этого подключения нет координат комнат в системе робота."); s["i"] += 1; return
            if not rects:
                self.say("Стен для плинтусного прохода не найдено."); s["i"] += 1; return
            s["queue"] = rects; s["qkind"] = "perimeter"
            self.say("Плинтусный проход, круг " + str(step["round"]) + ": полос вдоль стен — " + str(len(rects)) + ".")
            return await self.dispatch_gap()
        if step["do"] == "carpet":
            t = load(e.db)
            m = e.map_data or {}
            rooms = [r for r in t.carpet_rooms if any(str(x.get("id")) == r for x in m.get("rooms") or [])]
            if not rooms:
                self.say("Ковровых комнат нет на текущей карте — проход по коврам пропущен."); s["i"] += 1; return
            done, skipped = await autotune.apply(e, {"power": "max" if t.carpet == 3 else "strong", "mode": 1}, f"follow-{s['id']}-carpet", s["memory"])
            args = {"rooms": rooms, "mode": 1} if e.p.name == "simulator" else {"rooms": rooms, "revision": m.get("revision")}
            names = [str(x.get("name") or x["id"]) for x in m.get("rooms") or [] if str(x.get("id")) in rooms]
            return await self.send("rooms", args, "carpet-" + str(step["round"]), "Проход по коврам (" + str(step["round"]) + "): " + ", ".join(names) + ". " + autotune.text(done, skipped))
        gaps = self.gaps()
        if not gaps:
            self.say("Пропусков по треку не найдено" + (" — круг " + str(step["round"]) + " не нужен." if step.get("round") else ".")); s["i"] += 1; return
        s["queue"] = [g["rect"] for g in gaps]; s["qkind"] = "gaps"
        self.say("Круг " + str(step["round"]) + ": пропусков " + str(len(gaps)) + ", всего " + str(round(sum(g["gap_m2"] for g in gaps), 2)) + " м².")
        return await self.dispatch_gap()

    async def dispatch_gap(self):
        s = self.state; rect = s["queue"].pop(0)
        if s.get("qkind") == "perimeter":
            return await self.send("zone", {"rect": rect, "count": 1}, "wall-" + str(len(s["queue"])), "Еду вдоль стены (осталось полос: " + str(len(s["queue"])) + ").")
        return await self.send("zone", {"rect": rect, "count": 1}, "gap-" + str(len(s["queue"])), "Еду в пропущенное место.")

    async def send(self, action, args, tag, text):
        s = self.state
        key = f"follow-{s['id']}-{s['i']}-{tag}"
        s["run_key_mine"] = True           # set before sending: the start is observed during the call
        try: row = await self.e.run_locked(Command(action=action, args=args, key=key))
        except HTTPException as exc:
            await self.restore(); return self.stop("Доуборка не запущена: " + str(exc.detail))
        if row["status"] not in ("acknowledged", "verified"):
            await self.restore(); return self.stop("Робот не принял команду доуборки.")
        s["run"] = {"at": time.time(), "seen": None}; s["run_key_mine"] = True
        self.say(text)

    async def restore(self):
        """Put back what the carpet pass changed. Refused now (the Pult owns the robot): kept and
        retried as soon as the robot is free — a setting is never silently left changed."""
        s = self.state
        if s and s.get("memory"):
            self.pending = {**self.pending, **s["memory"]}; s["memory"] = {}
        await self.retry_restore()

    async def retry_restore(self):
        if not self.pending or self.e.drive.active(): return
        self.tries += 1
        done, skipped = await autotune.restore(self.e, self.pending, f"follow-restore-{self.n}-{self.tries}")
        if not [x for x in skipped if " — " not in x]:
            self.pending = {}
            if done: self.e.db.event("tuning", {"text": autotune.text(done, skipped, "Настройки после доуборки возвращены")})

    def gaps(self):
        """Gaps of the newest finished ordinary track, minus «Запретные зоны» and door sills."""
        from . import coverage
        rows = self.e.db.rows("SELECT id,frame FROM pose_runs WHERE ended_at IS NOT NULL AND (purpose IS NULL OR purpose='') AND mission IS NULL ORDER BY started_at DESC LIMIT 1")
        if not rows: return []
        pts = coverage.track(self.e.db, rows[0]["id"])
        if sum(p is not None for p in pts) < 3: return []
        res = coverage.analyze(pts)
        zones = self.nogo(rows[0]["frame"])
        from shapely.geometry import box
        return [g for g in res["gaps"] if not any(box(*g["rect"]).intersects(z) for z in zones)]

    def nogo(self, frame):
        """«Запретные зоны» and door sills of the newest plan, in the robot's millimetres."""
        from .missions import no_go_mm
        floor = "1"
        try:
            from . import mapstudio
            row = self.e.db.db.execute("SELECT data FROM map_plans ORDER BY updated_at DESC LIMIT 1").fetchone()
            if row: floor = mapstudio.Plan.model_validate_json(row[0]).floor
        except Exception: pass
        return no_go_mm(self.e, floor, frame)


WALL_BAND = 450          # mm: one robot width along the wall, plus the side brush
MIN_WALL = 600           # mm: shorter pieces of wall are corners, the band of the next wall covers them


def perimeter_rects(e, only, nogo):
    """«Плинтусный проход»: one rectangle along every straight wall of every room, in the robot's
    own millimetres; customArea makes the robot clean each band, so it works the whole length of
    each wall instead of passing it once. None when this map has no room geometry in the robot's
    frame (then the step is said to be unavailable, never guessed)."""
    from shapely import affinity
    from shapely.geometry import LineString, box
    from . import survey
    m = e.map_data or {}
    frame = "sim_mm" if m.get("simulated") else "robot_raw"
    sc = survey.scale_for(frame, m)
    rooms = survey.rooms_of(m)
    if not sc or not rooms: return None
    zones = nogo(frame); out = []
    for rid, _, g in rooms:
        if only and str(rid) not in only: continue
        G = affinity.scale(g, sc[0], sc[0], origin=(0, 0))
        pts = list(G.exterior.coords)
        for a, b in zip(pts, pts[1:]):
            seg = LineString([a, b])
            if seg.length < MIN_WALL: continue
            ang = abs(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))) % 90
            if min(ang, 90 - ang) > 15: continue            # zones are axis-aligned rectangles
            band = seg.buffer(WALL_BAND, cap_style=2).intersection(G)
            if band.is_empty or band.area < 0.15e6: continue
            rect = [round(v) for v in band.bounds]
            if any(box(*rect).intersects(z) for z in zones): continue
            out.append(rect)
    return out[:24]


# ------------------------------------------------------------------ API
def describe_levels():
    return {"edges": EDGE_LEVELS, "carpet": CARPET_LEVELS, "reach": REACH_LEVELS, "perimeter": PERIMETER_LEVELS, "scrub": SCRUB_LEVELS}


@router.get("")
async def read(req: Request):
    e = req.app.state.engine; t = load(e.db)
    rooms = [{"id": str(r["id"]), "name": str(r.get("name") or r["id"])} for r in (e.map_data or {}).get("rooms") or [] if isinstance(r, dict) and "id" in r]
    return {"settings": t.model_dump(), "plan": await plan(e, t), "levels": describe_levels(), "rooms": rooms,
            "safety": list(SAFETY_LABELS), "follow": e.follow.public(),
            "can": {"zone": e.follow.can("zone"), "rooms": e.follow.can("rooms")}}


class Put(BaseModel):
    model_config = ConfigDict(extra="forbid")
    settings: Tuning
    apply: bool = True
    key: str = Field(min_length=8, max_length=60, pattern=r"^[A-Za-z0-9_-]+$")


@router.put("")
async def put(body: Put, req: Request):
    """Save; send the firmware part now when the robot is free (otherwise next time it is)."""
    e = req.app.state.engine
    async with e.lock:
        save(e.db, body.settings)
        results = []
        await e.refresh(force=True)
        if body.apply and (e.state or {}).get("status") in ("idle", "docked") and not e.here.active() and not e.explore.active() and not e.trials.active():
            results = await apply_locked(e, body.settings, body.key)
        e.db.event("settings", {"name": "Тонкая настройка", "result": "Края: " + EDGE_LEVELS[body.settings.edges][0].lower() + ", ковры: " +
                                CARPET_LEVELS[body.settings.carpet][0].lower() + ", охват: " + REACH_LEVELS[body.settings.reach][0].lower()})
    out = await read(req)
    return {**out, "results": results}
