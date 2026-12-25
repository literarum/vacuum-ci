"""«Когда» (v0.54): one kind of plan instead of a schedule and an automation.

A plan starts any recipe (or the whole home), pauses the robot, sends it home or only tells the
person, when: a time comes; a cleaning must be FINISHED by a time; everybody left; someone came back;
rooms were not cleaned for N days; a Home Assistant state holds for some minutes. Conditions narrow it.
Every decision, also «not now», is written down with its reason. A plan fires at most once a day
unless it says otherwise; it is claimed in the ledger before anything is sent, so a restart never
repeats it. Quiet hours and other tasks of the robot are respected exactly as before."""
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import quiet, recipes
from .commands import Command
from .providers import ProviderError
from .senses import ENTITY

router = APIRouter(prefix="/api/plans")
log = logging.getLogger("vacuum")
HHMM = r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"
MARGIN = 1.15            # «закончить к»: the estimate plus 15 % and five minutes
TRIES = 3; TRY_EVERY = 900
LATE = 1800              # a start this late still happens (the computer slept, a slow answer), later it is only reported
LATE_STRICT = 120        # the same for a plan that must not be tried again
QUIET_LIMIT = 12 * 3600  # quiet hours are waited out this long, as for the old schedules
QUIET = "Жду: закончатся тихие часы"
OFF = "Vacuum в это время не работал: компьютер спал или был выключен"


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity: str = Field(max_length=140)
    op: Literal["is", "not", "above", "below"]
    value: str = Field(min_length=1, max_length=60)

    @field_validator("entity")
    @classmethod
    def ent(cls, v):
        if not ENTITY.fullmatch(v): raise ValueError("Invalid entity")
        return v


class When(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["time", "finish_by", "away", "arrive", "overdue", "sensor"]
    at: str | None = Field(default=None, pattern=HHMM)
    since: str = Field(default="00:00", pattern=HHMM)            # window for everything but «time»
    until: str = Field(default="23:59", pattern=HHMM)
    minutes: int | None = Field(default=None, ge=0, le=600, strict=True)   # away/sensor: how long; finish_by: own estimate
    days: int | None = Field(default=None, ge=1, le=60, strict=True)
    sensor: Condition | None = None

    @model_validator(mode="after")
    def complete(self):
        if self.kind in ("time", "finish_by") and not self.at: raise ValueError("Time required")
        if self.kind == "overdue" and not self.days: raise ValueError("Days required")
        if self.kind == "sensor" and not self.sensor: raise ValueError("Sensor required")
        return self


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    when: When
    action: Literal["clean", "pause", "dock", "notify"] = "clean"
    recipe: str = Field(default=recipes.WHOLE, pattern=r"^(whole|[a-f0-9]{32})$")
    only_if: list[Condition] = Field(default_factory=list, max_length=6)
    nobody_home: bool = False
    catch_up: bool = True              # the robot was busy or offline: try again up to three times
    per_day: int = Field(default=1, ge=1, le=6, strict=True)
    weekdays: list[int] = Field(default_factory=lambda: list(range(7)), min_length=1, max_length=7)
    timezone: str = Field(default="UTC", max_length=100)
    enabled: bool = True

    @field_validator("timezone")
    @classmethod
    def zone(cls, v):
        try: ZoneInfo(v)
        except (ValueError, ZoneInfoNotFoundError): raise ValueError("Unknown timezone") from None
        return v

    @field_validator("weekdays", mode="before")
    @classmethod
    def weekday(cls, v):
        if not isinstance(v, list) or any(type(x) is not int or x not in range(7) for x in v) or len(set(v)) != len(v): raise ValueError("Invalid weekdays")
        return sorted(v)


def init(db):
    db.executescript("""CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY, data TEXT NOT NULL, armed INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS plan_runs(id INTEGER PRIMARY KEY, plan TEXT NOT NULL, day TEXT NOT NULL, slot INTEGER NOT NULL, at REAL NOT NULL,
            tries INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL, result TEXT NOT NULL, UNIQUE(plan,day,slot));""")


def load(db):
    out = []
    for r in db.rows("SELECT * FROM plans"):
        try: out.append((r["id"], Plan.model_validate_json(r["data"]), bool(r["armed"])))
        except ValueError: continue
    return sorted(out, key=lambda x: (x[1].when.at or x[1].when.since, x[1].name.casefold(), x[0]))


def using(db, recipe): return [p.name for _, p, _ in load(db) if p.recipe == recipe and p.action == "clean"]


def in_window(w, local):
    t = local.strftime("%H:%M")
    return w.since <= t <= w.until if w.since <= w.until else t >= w.since or t <= w.until


def duration(e, p):
    """(seconds, where from) of the planned cleaning, or (None, why not)."""
    if p.when.minutes: return p.when.minutes * 60, "указано вами"
    try: est = recipes.estimate(e, recipes.get(e, p.recipe))
    except HTTPException: return None, "уборка удалена"
    return (est["seconds"], f"по {est['runs']} прошлым уборкам") if est else (None, "ещё нет данных о длительности — укажите её в минутах")


def moment(e, p, day):
    """The start of a timed plan on this local date, as an aware local datetime (None: no estimate)."""
    h, m = map(int, p.when.at.split(":")); at = datetime(day.year, day.month, day.day, h, m, tzinfo=ZoneInfo(p.timezone))
    if p.when.kind == "time": return at
    sec, _ = duration(e, p)
    return (at.astimezone(timezone.utc) - timedelta(seconds=sec * MARGIN + 300)).astimezone(ZoneInfo(p.timezone)) if sec else None


def overdue_rooms(e, p):
    from .visits import freshness
    wanted = None if p.recipe == recipes.WHOLE else {r.id for r in recipes.get(e, p.recipe).rooms}
    # A room Vacuum never saw cleaned is not «overdue»: the count starts with the first cleaning.
    return [r for r in freshness(e) if (wanted is None or r["id"] in wanted) and r["days"] is not None and r["days"] >= p.when.days]


def late(p): return LATE if p.catch_up and p.action == "clean" else LATE_STRICT


def slot(p):
    """The ledger number of a clock start: the same day at another time is another start."""
    h, m = map(int, p.when.at.split(":")); return 1000 + h * 60 + m


def timed(e, p, now, before=0.0):
    """The clock start that holds now as (day, start), or None. `before` looks back further than the plan's own limit."""
    local = now.astimezone(ZoneInfo(p.timezone))
    for shift in (1, 0, -1):                           # «закончить к 00:30» starts the evening before; 23:50 may start at 00:05
        day = local.date() + timedelta(days=shift)
        if day.weekday() not in p.weekdays: continue
        h, m = map(int, p.when.at.split(":"))
        # Without an estimate «закончить к» cannot start; at its own time that is said (see one()).
        start = moment(e, p, day) or datetime(day.year, day.month, day.day, h, m, tzinfo=ZoneInfo(p.timezone))
        ago = (now - start.astimezone(timezone.utc)).total_seconds()
        if 0 <= ago < max(late(p), before): return day, start
    return None


def due(e, p, now):
    """(does the trigger hold now, what happens to the arming: True, False or None — nothing)."""
    local = now.astimezone(ZoneInfo(p.timezone)); w = p.when
    if w.kind in ("time", "finish_by"): return timed(e, p, now) is not None, None
    s = e.senses; allowed = local.weekday() in p.weekdays and in_window(w, local)
    # Arming follows the home at any hour: people come back outside the window too.
    if w.kind == "away":
        a = s.away()
        if not a: return False, True if a is False else None
        return allowed and time.time() - (s.away_since() or time.time()) >= (w.minutes if w.minutes is not None else 10) * 60, None
    if w.kind == "arrive":
        a = s.away()
        if a is not False: return False, True if a else None
        return allowed, None if allowed else False              # came back outside the window: that return is over
    if w.kind == "overdue": return allowed and bool(overdue_rooms(e, p)), None
    ok = s.compare(w.sensor.entity, w.sensor.op, w.sensor.value)
    return (True, None) if ok and allowed else (False, True if ok is False else None)


def blockers(e, p, now, manual=False):
    """(reason, does waiting help). None when the plan may act."""
    s = e.senses
    if p.when.kind == "away" and not manual:
        a = s.away()
        if not a: return ("кто-то уже вернулся", False) if a is False else ("неизвестно, есть ли кто-то дома", True)
    if p.nobody_home and s.away() is not True: return ("дома кто-то есть" if s.away() is False else "неизвестно, есть ли кто-то дома"), True
    for c in p.only_if:
        ok = s.compare(c.entity, c.op, c.value)
        if ok is None: return f"датчик {c.entity} недоступен", True
        if not ok: return f"условие не выполнено: {c.entity} сейчас «{s.state(c.entity)}»", True
    if p.action == "notify": return ("тихие часы (уведомление приглушено)", False) if quiet.active(e.db, now) else None
    if not e.online or time.monotonic() - e.last_good >= 120: return "нет связи с роботом", True
    status = (e.state or {}).get("status")
    if p.action in ("pause", "dock"):
        if status not in (("cleaning",) if p.action == "pause" else ("cleaning", "paused", "servicing")): return "робот сейчас не убирает", False
        return None
    if quiet.active(e.db, now): return "тихие часы", quiet.settings(e.db).defer
    if e.workflows.active() or e.drive.active() or e.here.active() or e.explore.active(): return "робот занят другим заданием", True
    if e.db.rows("SELECT 1 FROM missions WHERE status='blocked' OR (status='ready' AND step>0) LIMIT 1"): return "есть незавершённая миссия", True
    if status not in ("idle", "docked"): return "робот занят", True
    if (e.state or {}).get("station") not in (None, "idle") or e.station.active(): return "станция занята", True
    try: r = recipes.get(e, p.recipe)
    except HTTPException: return "уборка удалена", False
    if (e.state.get("battery") or 0) < r.min_battery: return f"заряд ниже {r.min_battery} %", True
    if r.rooms and r.skip_busy and len(s.busy([x.id for x in r.rooms])) == len(r.rooms) and not r.zones: return "во всех комнатах люди", True
    return None


class Plans:
    def __init__(self, e): self.e = e; self.held = {}

    async def act(self, pid, p, key):
        e = self.e
        if p.action == "notify": return "done", "Напоминание"
        try:
            if p.action == "clean":
                r = recipes.get(e, p.recipe)
                if p.when.kind == "overdue" and not r.whole and r.rooms:     # only what is really overdue
                    left = {x["id"] for x in overdue_rooms(e, p)}; r = r.model_copy(update={"rooms": [x for x in r.rooms if x.id in left]})
                    if not r.rooms and not r.zones: return "skipped", "Пропущено: эти комнаты уже убраны"
                await recipes.launch_locked(e, p.recipe, key, source="plan", recipe=r)
                return "done", "Запущено: " + r.name
            row = await e.run_locked(Command(action=p.action, key=key))
            return ("done" if row["status"] in ("acknowledged", "verified") else "failed"), {"pause": "Уборка поставлена на паузу", "dock": "Робот отправлен на станцию"}[p.action] if row["status"] in ("acknowledged", "verified") else "Не выполнено: робот не принял команду"
        except HTTPException as exc: return "failed", "Отклонено: " + str(exc.detail)

    async def tick(self, now):
        e = self.e
        items = load(e.db)
        e.senses.watch = {c.entity for _, p, _ in items if p.enabled for c in p.only_if + ([p.when.sensor] if p.when.sensor else [])}
        await e.senses.refresh()
        async with e.lock:
            self.missed(items, now)
            for pid, p, armed in items:
                if not p.enabled: continue
                # One plan's trouble must not cost the others their minute.
                try: await self.one(pid, p, armed, now)
                except HTTPException as exc: e.db.event("plan", {"name": p.name, "result": "Не выполнено: " + str(exc.detail)})
                except (ProviderError, OSError, ValueError, TypeError, KeyError) as exc:
                    log.warning("plan: %s", type(exc).__name__); e.db.event("plan", {"name": p.name, "result": "Не выполнено: внутренняя ошибка, подробности в журнале Vacuum"})

    def missed(self, items, now):
        """What the clock wanted while Vacuum was off: said, not run hours later."""
        e = self.e; t = now.timestamp(); rows = e.db.rows("SELECT value FROM metadata WHERE key='plans_seen'")
        try: seen = float(rows[0]["value"]) if rows else t
        except (TypeError, ValueError): seen = t
        e.db.write("INSERT OR REPLACE INTO metadata VALUES('plans_seen',?)", (str(t),))
        if not LATE_STRICT < t - seen: return
        for pid, p, _ in items:
            if not p.enabled or p.when.kind not in ("time", "finish_by"): continue
            hit = timed(e, p, now, min(t - seen, 86400))
            if not hit or (now - hit[1].astimezone(timezone.utc)).total_seconds() < late(p) or hit[1].timestamp() <= seen or self.claimed(pid, p, hit): continue
            e.db.write("INSERT OR IGNORE INTO plan_runs(plan,day,slot,at,status,result) VALUES(?,?,?,?,?,?)", (pid, hit[0].isoformat(), slot(p), t, "skipped", "Пропущено: " + OFF))
            e.db.event("plan", {"name": p.name, "result": "Пропущено: " + OFF})

    def claimed(self, pid, p, hit):
        return bool(self.e.db.rows("SELECT 1 FROM plan_runs WHERE plan=? AND ((day=? AND slot=?) OR at BETWEEN ? AND ?) LIMIT 1", (pid, hit[0].isoformat(), slot(p), hit[1].timestamp(), hit[1].timestamp() + 86400)))

    async def one(self, pid, p, armed, now):
        e = self.e; day = now.astimezone(ZoneInfo(p.timezone)).date().isoformat(); t = now.timestamp()
        wait = e.db.rows("SELECT * FROM plan_runs WHERE plan=? AND status='waiting' ORDER BY id DESC LIMIT 1", (pid,))
        if wait:
            w = wait[0]; silent = w["result"] == QUIET; age = t - w["at"]
            if silent and quiet.active(e.db, now) and quiet.settings(e.db).defer:
                if age > QUIET_LIMIT: await self.finish(w["id"], pid, p, ("тихие часы длились дольше 12 часов", False), f"plan-{w['id']}")
                return
            if age > (QUIET_LIMIT if silent else TRY_EVERY * TRIES + LATE): await self.finish(w["id"], pid, p, (OFF, False), f"plan-{w['id']}"); return
            if not silent and age < TRY_EVERY * w["tries"]: return
            why = blockers(e, p, now)
            if silent and why and why[1]:            # quiet hours are over, something else is in the way: the usual tries begin
                e.db.write("UPDATE plan_runs SET at=?,tries=1,result=? WHERE id=?", (t, "Жду: " + why[0], w["id"])); return
            if why and why[0] == "тихие часы" and why[1]: e.db.write("UPDATE plan_runs SET result=? WHERE id=?", (QUIET, w["id"])); return
            if why and why[1] and w["tries"] < TRIES:
                e.db.write("UPDATE plan_runs SET tries=tries+1,result=? WHERE id=?", ("Жду: " + why[0], w["id"])); return
            await self.finish(w["id"], pid, p, why, f"plan-{w['id']}"); return
        hold, rearm = due(e, p, now)
        if p.when.kind == "sensor" and hold and p.when.minutes:
            since = self.held.setdefault(pid, t); hold = t - since >= p.when.minutes * 60
            if not hold: return
        elif not hold: self.held.pop(pid, None)
        if not hold:
            if rearm is not None and rearm != armed: e.db.write("UPDATE plans SET armed=? WHERE id=?", (int(rearm), pid))
            return
        if not armed and p.when.kind not in ("time", "finish_by", "overdue"): return
        why = None
        if p.when.kind in ("time", "finish_by"):
            hit = timed(e, p, now)
            if self.claimed(pid, p, hit): return
            day, number = hit[0].isoformat(), slot(p)
            if p.when.kind == "finish_by" and duration(e, p)[0] is None: why = (duration(e, p)[1], False)
        else:
            rows = e.db.rows("SELECT slot FROM plan_runs WHERE plan=? AND day=? AND slot<1000 ORDER BY slot DESC", (pid, day))
            if len(rows) >= (1 if p.when.kind == "overdue" else p.per_day): return
            number = rows[0]["slot"] + 1 if rows else 0
        # Claimed before anything is sent.
        e.db.write("INSERT INTO plan_runs(plan,day,slot,at,status,result) VALUES(?,?,?,?,?,?)", (pid, day, number, t, "uncertain", "Прервано до результата"))
        run = e.db.rows("SELECT id FROM plan_runs WHERE plan=? AND day=? AND slot=?", (pid, day, number))[0]["id"]
        e.db.write("UPDATE plans SET armed=0 WHERE id=?", (pid,))
        why = why or blockers(e, p, now)
        silent = bool(why and why[0] == "тихие часы" and why[1])          # «запуск после окончания» is the person's own setting
        if why and why[1] and (p.catch_up or silent) and p.action == "clean":
            e.db.write("UPDATE plan_runs SET status='waiting',result=? WHERE id=?", (QUIET if silent else "Жду: " + why[0], run))
            e.db.event("plan", {"name": p.name, "result": "Отложено: " + why[0] + (". Запущу, когда они закончатся" if silent else ". Попробую ещё через 15 минут")}); return
        await self.finish(run, pid, p, why, f"plan-{run}")

    async def finish(self, run, pid, p, why, key):
        status, result = ("skipped", "Пропущено: " + why[0]) if why else await self.act(pid, p, f"{key}-{pid[:12]}")
        self.e.db.write("UPDATE plan_runs SET status=?,result=? WHERE id=?", (status, result, run))
        self.e.db.write("DELETE FROM plan_runs WHERE id NOT IN (SELECT id FROM plan_runs ORDER BY id DESC LIMIT 2000)")
        self.e.db.event("plan", {"name": p.name, "result": result})


def week(e, now, days=7):
    """What will start by the clock in the next days, with what is already known to stop it. The old
    schedules and start rules are shown too: they still work."""
    out = []; q = quiet.settings(e.db)
    def add(start, name, what, source, note=None):
        utc = start.astimezone(timezone.utc)
        if now < utc <= now + timedelta(days=days):
            out.append({"at": start.isoformat(), "utc": utc.isoformat(), "name": name, "what": what, "source": source,
                        "note": note or ("Тихие часы — " + ("запуск после их окончания" if q.defer else "запуска не будет") if quiet.inside(q, utc) else None),
                        "blocked": quiet.inside(q, utc) and not q.defer})
    names = {i["id"]: i["name"] for i in e.db.rows("SELECT id,name FROM recipes")} | {recipes.WHOLE: "Весь дом"}
    for _, p, _ in load(e.db):
        if not p.enabled or p.when.kind not in ("time", "finish_by"): continue
        for i in range(days + 2):
            day = (now.astimezone(ZoneInfo(p.timezone)) + timedelta(days=i)).date()
            if day.weekday() not in p.weekdays: continue
            start = moment(e, p, day); what = names.get(p.recipe, "Уборка удалена") if p.action == "clean" else {"pause": "Пауза", "dock": "На станцию", "notify": "Напоминание"}[p.action]
            if start: add(start, p.name, what, "plan")
            else:
                h, m = map(int, p.when.at.split(":")); add(datetime(day.year, day.month, day.day, h, m, tzinfo=ZoneInfo(p.timezone)), p.name, what, "plan", "Не запустится: " + duration(e, p)[1])
    from .automation import rules
    old = [(s["name"], s["at"], s["timezone"], s["weekdays"], "schedule") for s in e.db.schedules() if s["enabled"]]
    old += [(r["name"], r["at"], r["timezone"], r["weekdays"], "rule") for r in rules(e.db) if r.get("enabled") and r.get("action") == "start"]
    for name, at, tz, weekdays, source in old:
        for i in range(days + 1):
            day = (now.astimezone(ZoneInfo(tz)) + timedelta(days=i)).date(); h, m = map(int, at.split(":"))
            if day.weekday() in weekdays: add(datetime(day.year, day.month, day.day, h, m, tzinfo=ZoneInfo(tz)), name, "Весь дом", source)
    return sorted(out, key=lambda x: x["utc"])[:200]


def engine(req): return req.app.state.engine


def public(e):
    last = {}
    for r in e.db.rows("SELECT * FROM plan_runs ORDER BY id DESC LIMIT 400"): last.setdefault(r["plan"], {"at": r["at"], "status": r["status"], "result": r["result"]})
    return [{"id": i, **p.model_dump(), "last": last.get(i), "duration": dict(zip(("seconds", "basis"), duration(e, p))) if p.when.kind == "finish_by" else None} for i, p, _ in load(e.db)]


@router.get("")
async def index(req: Request):
    e = engine(req)
    return {"plans": public(e), "week": week(e, datetime.now(timezone.utc)), "runs": e.db.rows("SELECT * FROM plan_runs ORDER BY id DESC LIMIT 60")}


def check(e, p):
    if p.action == "clean": recipes.get(e, p.recipe)
    if p.when.kind == "finish_by" and duration(e, p)[0] is None: raise HTTPException(422, "Для «закончить к» нужна длительность: Vacuum ещё не измерял эту уборку. Укажите её в минутах.")
    if (p.when.kind in ("away", "arrive") or p.nobody_home) and not e.senses.settings().people and not e.senses.manual():
        raise HTTPException(422, "Неизвестно, кто дома: выберите людей в Home Assistant или пользуйтесь переключателем «Все ушли».")


@router.post("")
async def create(p: Plan, req: Request):
    e = engine(req); check(e, p)
    async with e.lock:
        if len(e.db.rows("SELECT id FROM plans")) >= 100: raise HTTPException(409, "Plan limit reached")
        pid = uuid.uuid4().hex; e.db.write("INSERT INTO plans VALUES(?,?,?)", (pid, p.model_dump_json(), arm(e, p, pid)))
    return {"id": pid}


def arm(e, p, pid):
    """A plan saved while its trigger already holds waits for the next time: nobody expects the robot
    to leave at the press of «Сохранить»."""
    now = datetime.now(timezone.utc); hold, _ = due(e, p, now)
    if hold or p.when.kind == "sensor" and e.senses.compare(p.when.sensor.entity, p.when.sensor.op, p.when.sensor.value):
        if p.when.kind in ("time", "finish_by"):
            hit = timed(e, p, now)
            if p.enabled: e.db.write("INSERT OR IGNORE INTO plan_runs(plan,day,slot,at,status,result) VALUES(?,?,?,?,?,?)", (pid, hit[0].isoformat(), slot(p), now.timestamp(), "skipped", "Сохранено, когда время уже наступило, — первый запуск в следующий раз"))
        return 0
    if p.when.kind == "away" and e.senses.away(): return 0
    return 1


def trigger(e, p, now):
    """What the plan waits for, in words, and whether it holds now."""
    w = p.when; hold, _ = due(e, p, now); local = now.astimezone(ZoneInfo(p.timezone))
    if w.kind in ("time", "finish_by"):
        starts = [moment(e, p, local.date() + timedelta(days=i)) for i in range(9) if (local.date() + timedelta(days=i)).weekday() in p.weekdays]
        nxt = next((x for x in starts if x and x > now), None)
        return hold, "Время ещё не наступило" + ("; следующий запуск " + nxt.strftime("%d.%m в %H:%M") if nxt else "")
    if local.weekday() not in p.weekdays: return False, "Сегодня этот план не работает: день недели не выбран"
    if not in_window(w, local): return False, f"Сейчас не его время: план работает с {w.since} до {w.until}"
    if w.kind in ("away", "arrive"):
        a = e.senses.away()
        if a is None: return False, "Неизвестно, есть ли кто-то дома"
        if w.kind == "arrive": return False, "Ждёт, пока кто-то вернётся" if a else "Сработает, когда все уйдут и кто-то вернётся"
        return hold, "Дома никого, но нужное время ещё не прошло" if a else "Дома кто-то есть"
    if w.kind == "overdue": return hold, f"Ни одна комната не ждёт уборки {w.days} дн. или дольше. Комнаты, которых Vacuum ещё не убирал, не считаются"
    s = e.senses.state(w.sensor.entity)
    return hold, f"Датчик {w.sensor.entity} недоступен" if s is None else f"Датчик {w.sensor.entity} сейчас «{s}»"


@router.get("/{pid}/why")
async def why_not(pid: str, req: Request):
    """«Почему не сейчас?»: the same checks the plan itself makes, without starting anything."""
    e = engine(req); now = datetime.now(timezone.utc); out = []
    item = next(((p, armed) for i, p, armed in load(e.db) if i == pid), None)
    if not item: raise HTTPException(404, "Plan not found")
    p, armed = item; hold, text = trigger(e, p, now); rows = e.db.rows("SELECT status,result FROM plan_runs WHERE plan=? AND day=? AND slot<1000", (pid, now.astimezone(ZoneInfo(p.timezone)).date().isoformat()))
    if not p.enabled: out.append("План выключен")
    if not hold: out.append(text)
    elif not armed and p.when.kind in ("away", "arrive", "sensor"): out.append("Уже сработал на это событие и ждёт следующего")
    elif p.when.kind not in ("time", "finish_by") and len(rows) >= (1 if p.when.kind == "overdue" else p.per_day): out.append("Сегодня уже сработал столько раз, сколько разрешено")
    stop = blockers(e, p, now, manual=True)          # who is at home is already said by the trigger
    if stop: out.append(stop[0][0].upper() + stop[0][1:])
    if p.action == "clean":
        try: out += recipes.problems(e, recipes.get(e, p.recipe))
        except HTTPException: pass
    return {"holds": hold, "reasons": list(dict.fromkeys(out)), "text": "Ничего не мешает: план сработает при ближайшей проверке" if not out else ". ".join(x.rstrip(".") for x in dict.fromkeys(out)) + "."}


@router.put("/{pid}")
async def update(pid: str, p: Plan, req: Request):
    e = engine(req); check(e, p)
    async with e.lock:
        if not e.db.rows("SELECT 1 FROM plans WHERE id=?", (pid,)): raise HTTPException(404, "Plan not found")
        e.db.write("UPDATE plan_runs SET status='skipped',result='Отменено: план изменён' WHERE plan=? AND status='waiting'", (pid,))
        e.db.write("UPDATE plans SET data=?,armed=? WHERE id=?", (p.model_dump_json(), arm(e, p, pid), pid))
    return {"ok": True}


@router.delete("/{pid}")
async def delete(pid: str, req: Request):
    e = engine(req)
    async with e.lock:
        if not e.db.rows("SELECT 1 FROM plans WHERE id=?", (pid,)): raise HTTPException(404, "Plan not found")
        e.db.write("DELETE FROM plan_runs WHERE plan=? AND status='waiting'", (pid,)); e.db.write("DELETE FROM plans WHERE id=?", (pid,))
    return {"ok": True}


def calendar_rows(e):
    """Clock plans in the shape of the old schedules, for the calendar file."""
    out = []
    for pid, p, _ in load(e.db):
        if p.enabled and p.when.kind == "time" and p.action == "clean":
            try: need = recipes.get(e, p.recipe).min_battery
            except HTTPException: continue
            out.append({"id": pid, "name": p.name, "at": p.when.at, "timezone": p.timezone, "weekdays": p.weekdays, "enabled": True, "min_battery": need, "last_day": None})
    return out


@router.post("/import")
async def take_over(req: Request):
    """The old schedules and time rules become plans; the originals stay, switched off."""
    from .automation import rules
    e = engine(req); n = 0
    async with e.lock:
        for s in e.db.schedules():
            if not s["enabled"]: continue
            rid = recipes.WHOLE
            if s["min_battery"] != 30:
                rid = uuid.uuid4().hex; r = recipes.Recipe(name="Весь дом, заряд от " + str(max(20, s["min_battery"])) + " %", whole=True, min_battery=max(20, s["min_battery"]))
                same = [x["id"] for x in e.db.rows("SELECT id,data FROM recipes") if x["data"] == r.model_dump_json()]
                if same: rid = same[0]
                else: e.db.write("INSERT INTO recipes VALUES(?,?,?,(SELECT COALESCE(MAX(position),0)+1 FROM recipes))", (rid, r.name, r.model_dump_json()))
            p = Plan(name=s["name"], when=When(kind="time", at=s["at"]), recipe=rid, weekdays=s["weekdays"], timezone=s["timezone"]); pid = uuid.uuid4().hex
            with e.db.db:
                e.db.db.execute("INSERT INTO plans VALUES(?,?,?)", (pid, p.model_dump_json(), arm(e, p, pid)))
                quiet.cancel_deferred(e.db, s["id"]); e.db.db.execute("UPDATE schedules SET enabled=0 WHERE id=?", (s["id"],))
            n += 1
    return {"imported": n, "rules_left": sum(1 for r in rules(e.db) if r.get("enabled"))}
