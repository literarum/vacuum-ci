"""«Колёса, щётка, мопы и проходимость» (v0.46).

What a DEEBOT T30C tells about its moving parts, and what Vacuum did not use yet:

* **Wheels.** No wheel sensor reaches Home Assistant (deebot-client has no wheel event); what
  exists is the robot's position (getPos, recorded by coverage.py) and its error codes 102 (off the
  floor), 103/105 (stuck), 203/204 (wheel). From the recorded track Vacuum now counts the distance
  the wheels actually drove (odometry), per run and in total, and asks for wheel cleaning after the
  number of kilometres the person chooses.
* **Main brush (турбощётка).** The lifespan percent is already shown and forecast (consumables.py).
  New: the kilometres driven since the brush was last cleaned of hair, how many of them over carpet
  (the lidar carpet layer, sensing.py) — hair winds onto the brush on carpets — and the brush
  errors (106, 108, 109, 113, 601, 602), each with the place it happened.
* **Mops.** Rinsing and washing profiles exist (mopcare.py). New: the kilometres driven with mops
  attached (the mop sensor, sensing.py), so mop care follows how much they were really used, and
  mop errors with their place.
* **Trouble spots.** Every «stuck» the coverage watchdog saw and every wheel / brush / mop error is
  stored with the robot's position at that moment; repeats within 60 cm are one spot. The page
  lists them with the room; a spot where the robot got stuck twice is offered as a no-go zone.
* **Passability modes (режимы проходимости).** One choice sets, together, what already exists in
  «Тонкая настройка» and the guard (guard.py): how long Vacuum lets the robot fight an obstacle,
  what it does then, how carpets are detected (mops lift over them), carpet power and how many
  after-clean visits go back to missed places. Nothing new is sent to the robot that the person
  could not set by hand; safety (TrueDetect, cliff sensors, lift warning) is never touched.

Pressure of the mops, wheel torque, climbing height and brush speed are not exposed by ECOVACS or
Home Assistant: «more aggressive» can only mean more power, more passes, more patience.
"""
import json
import math
import statistics
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .alerts import describe
from .robot_errors import SYSTEMS

router = APIRouter(prefix="/api/chassis")
CODES = {kind: set(codes) for kind, _, codes in SYSTEMS if kind in ("move", "brushes", "mops")}
PART = {"move": "wheels", "brushes": "brush", "mops": "mops"}
JUMP_MM = 1500                 # a jump between two points is relocalisation, not driving
SPOT_MM = 600
POSE_FRESH = 60
CARE = {"wheels": "Колёса", "brush": "Турбощётка", "mops": "Мопы"}
CARE_TEXT = {"wheels": "Снимите волосы и нитки с осей колёс и переднего колёсика, протрите протектор.",
             "brush": "Снимите основную щётку, срежьте намотавшиеся волосы, очистите торцы и подшипники.",
             "mops": "Снимите мопы, промойте вручную и осмотрите ворс; изношенные замените."}

# Passability: values of the existing settings (tuning.Tuning) per mode.
MODES = {
    "careful": {"label": "Бережный", "text": "После 3 ударов в одном месте — домой. Пропуски не доубирает.",
                "tuning": {"guard": 3, "guard_timeout_min": 3, "guard_default": "dock", "carpet_detect": "sensitive", "reach": 0}},
    "standard": {"label": "Обычный", "text": "Как в ECOVACS HOME. Vacuum вмешивается после 5 ударов.",
                 "tuning": {"guard": 2, "guard_timeout_min": 5, "guard_default": "soften", "carpet_detect": "app", "reach": 0}},
    "persistent": {"label": "Настойчивый", "text": "Дольше пробует проехать, на коврах — максимум, доубирает пропуски.",
                   "tuning": {"guard": 1, "guard_timeout_min": 10, "guard_default": "wait", "carpet_detect": "app", "carpet": 1, "reach": 1}},
    "offroad": {"label": "Вездеход", "text": "Полная мощность, отдельно ковры, два круга доуборки. Дольше и громче.",
                "tuning": {"guard": 1, "guard_timeout_min": 15, "guard_default": "soften", "carpet_detect": "standard", "carpet": 2, "reach": 2}},
}


def distance(points, carpet=None):
    """(metres driven, metres over carpet) along a track with None breaks; jumps are skipped."""
    total = rug = 0.0; prev = None
    for p in points:
        if p is None: prev = None; continue
        if prev is not None:
            d = math.dist(prev, p)
            if d <= JUMP_MM:
                total += d
                if carpet and carpet(((prev[0] + p[0]) / 2, (prev[1] + p[1]) / 2)): rug += d
        prev = p
    return total / 1000, rug / 1000


def carpet_test(snap):
    """A function (x, y) mm → on carpet, from the last lidar snapshot (raster, rotation 0)."""
    if not snap or snap.get("kind") != "raster" or snap.get("rotation") or not snap.get("detail"): return None
    from .sensing import unpack
    g = unpack(snap)

    def on(pt):
        i = math.floor(pt[0] / 50 - g.ox); j = math.floor(-pt[1] / 50 - g.oy)
        return 0 <= i < g.w and 0 <= j < g.h and g.detail[j * g.w + i] == 1
    return on


class Care(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wheels_km: float = Field(default=0, ge=0, le=500)
    brush_km: float = Field(default=0, ge=0, le=500)
    mops_km: float = Field(default=0, ge=0, le=500)


class Mode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str = Field(pattern=r"^(careful|standard|persistent|offroad)$")
    key: str = Field(min_length=8, max_length=60, pattern=r"^[A-Za-z0-9_-]+$")


class Chassis:
    def __init__(self, engine):
        self.e = engine; self.last_error = None; self.clock = time.time
        engine.db.db.executescript("""
        CREATE TABLE IF NOT EXISTS chassis_runs(run TEXT PRIMARY KEY, at REAL NOT NULL, km REAL NOT NULL, carpet_km REAL, mops INTEGER, minutes REAL);
        CREATE TABLE IF NOT EXISTS chassis_trouble(id INTEGER PRIMARY KEY, t REAL NOT NULL, kind TEXT NOT NULL, part TEXT NOT NULL, code TEXT, x REAL, y REAL, frame TEXT, run TEXT);""")

    def _get(self, key, default=None):
        rows = self.e.db.rows("SELECT value FROM metadata WHERE key=?", (key,))
        try: return json.loads(rows[0]["value"]) if rows else default
        except (ValueError, TypeError): return default

    def _put(self, key, value):
        self.e.db.write("INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))

    # ---- odometry ----
    def run_closed(self, run):
        """Called by the coverage recorder before a run is closed: how far the wheels drove."""
        from .coverage import track
        rows = self.e.db.rows("SELECT MIN(t) a, MAX(t) b FROM pose_track WHERE run=?", (run,))
        if not rows or rows[0]["a"] is None: return None
        m, rug = distance(track(self.e.db, run), carpet_test(self.e.sensing._get("sensing_snapshot")) if hasattr(self.e, "sensing") else None)
        mops = (getattr(getattr(self.e, "sensing", None), "values", {}).get("mop_attached") or {}).get("state")
        self.e.db.write("INSERT OR REPLACE INTO chassis_runs VALUES(?,?,?,?,?,?)",
                        (run, time.time(), round(m / 1000, 4), round(rug / 1000, 4), {"on": 1, "off": 0}.get(mops), round((rows[0]["b"] - rows[0]["a"]) / 60, 1)))
        self.reminders()
        return m

    # ---- trouble ----
    def pose_now(self):
        run = getattr(self.e.coverage, "run", None)
        if not run: return None
        r = self.e.db.rows("SELECT t.t,t.x,t.y,r.frame FROM pose_track t JOIN pose_runs r ON r.id=t.run WHERE t.run=? ORDER BY t.t DESC LIMIT 1", (run,))
        if not r or time.time() - r[0]["t"] > POSE_FRESH: return None
        return r[0]["x"], r[0]["y"], r[0]["frame"], run

    def trouble(self, kind, part, code=None, at=None):
        p = at or self.pose_now()
        x, y, frame, run = p if p else (None, None, None, getattr(self.e.coverage, "run", None))
        self.e.db.write("INSERT INTO chassis_trouble(t,kind,part,code,x,y,frame,run) VALUES(?,?,?,?,?,?,?,?)",
                        (time.time(), kind, part, code, x, y, frame, run))

    def stuck(self, x, y):
        """The coverage watchdog saw the robot standing still while cleaning."""
        run = self.e.coverage.run
        frame = (self.e.db.rows("SELECT frame FROM pose_runs WHERE id=?", (run,)) or [{"frame": None}])[0]["frame"]
        self.trouble("stuck", "wheels", None, (x, y, frame, run))

    def tick(self):
        """Every cycle: a new wheel / brush / mop error is stored with the place it happened."""
        st = self.e.state or {}
        d = describe(st.get("error"), st.get("error_text"))
        code = d[0] if d else None
        if code and code != self.last_error:
            for kind, codes in CODES.items():
                if code in codes: self.trouble("error", PART[kind], code)
        self.last_error = code

    def spots(self, days=90):
        since = time.time() - days * 86400
        rows = self.e.db.rows("SELECT * FROM chassis_trouble WHERE t>=? AND x IS NOT NULL ORDER BY t", (since,))
        from .sensing import room_at, rooms_mm
        rooms, checked = rooms_mm(self.e)
        groups = []
        for r in rows:
            g = next((g for g in groups if g["frame"] == r["frame"] and math.dist(g["c"], (r["x"], r["y"])) <= SPOT_MM), None)
            if not g: g = {"frame": r["frame"], "c": (r["x"], r["y"]), "pts": [], "rows": []}; groups.append(g)
            g["rows"].append(r); g["pts"].append((r["x"], r["y"]))
            g["c"] = (statistics.fmean(p[0] for p in g["pts"]), statistics.fmean(p[1] for p in g["pts"]))
        out = []
        for g in groups:
            stuck = sum(1 for r in g["rows"] if r["kind"] == "stuck")
            parts = {}
            for r in g["rows"]: parts[r["part"]] = parts.get(r["part"], 0) + 1
            rid, name = room_at(rooms, g["c"]) if g["frame"] in ("sim_mm", "robot_raw") else (None, None)
            out.append({"center": [round(g["c"][0]), round(g["c"][1])], "frame": g["frame"], "count": len(g["rows"]), "stuck": stuck,
                        "parts": parts, "codes": sorted({r["code"] for r in g["rows"] if r["code"]}), "room": name, "room_id": rid,
                        "last": max(r["t"] for r in g["rows"]), "no_go": stuck >= 2})
        out.sort(key=lambda s: (-s["count"], -s["last"]))
        return out[:30], checked

    # ---- care by mileage ----
    def care_settings(self):
        return Care.model_validate(self._get("chassis_care", {}) or {})

    def totals(self):
        db = self.e.db; now = time.time()
        all_ = db.rows("SELECT COALESCE(SUM(km),0) km, COALESCE(SUM(carpet_km),0) rug, COALESCE(SUM(CASE WHEN mops=1 THEN km END),0) mop, COUNT(*) n FROM chassis_runs")[0]
        month = db.rows("SELECT COALESCE(SUM(km),0) km, COUNT(*) n FROM chassis_runs WHERE at>=?", (now - 30 * 86400,))[0]
        marks = self._get("chassis_marks", {}) or {}
        c = self.care_settings(); out = {}
        for part in CARE:
            since = marks.get(part, 0)
            r = db.rows("SELECT COALESCE(SUM(km),0) km, COALESCE(SUM(carpet_km),0) rug, COALESCE(SUM(CASE WHEN mops=1 THEN km END),0) mop FROM chassis_runs WHERE at>?", (since,))[0]
            km = r["mop"] if part == "mops" else r["km"]
            limit = getattr(c, part + "_km")
            errors = db.rows("SELECT COUNT(*) n FROM chassis_trouble WHERE part=? AND kind='error' AND t>?", (part, since))[0]["n"]
            stuck = db.rows("SELECT COUNT(*) n FROM chassis_trouble WHERE part=? AND kind='stuck' AND t>?", (part, since))[0]["n"] if part == "wheels" else 0
            out[part] = {"label": CARE[part], "km": round(km, 2), "carpet_km": round(r["rug"], 2) if part == "brush" else None,
                         "limit_km": limit, "due": bool(limit and km >= limit), "errors": errors, "stuck": stuck,
                         "since": stamp_of(since) if since else None, "how": CARE_TEXT[part]}
        return {"km": round(all_["km"], 2), "carpet_km": round(all_["rug"], 2), "mops_km": round(all_["mop"], 2), "runs": all_["n"],
                "month_km": round(month["km"], 2), "month_runs": month["n"], "parts": out}

    def mark(self, part):
        marks = self._get("chassis_marks", {}) or {}; marks[part] = time.time(); self._put("chassis_marks", marks)
        self.e.db.event("chassis", {"kind": "care", "text": CARE[part] + ": отмечено обслуживание. Счётчик пробега начат заново."})

    def reminders(self):
        """Once per part and limit: say that the mileage for care is reached."""
        said = self._get("chassis_said", {}) or {}
        for part, p in self.totals()["parts"].items():
            mark = p["since"] or "never"          # one reminder per care period, the first one included
            if p["due"] and said.get(part) != mark:
                said[part] = mark
                self.e.db.event("chassis", {"kind": "due", "text": p["label"] + ": пройдено " + _n(round(p["km"], 1)) + " км с прошлого обслуживания. " + p["how"]})
                if hasattr(self.e, "alerts"): self.e.alerts.raise_("care-" + part, p["label"] + ": пора обслужить", p["how"], level="warning")
        self._put("chassis_said", said)

    # ---- passability ----
    def mode(self):
        from . import tuning
        t = tuning.load(self.e.db).model_dump()
        for k, m in MODES.items():
            if all(t.get(f) == v for f, v in m["tuning"].items()): return k
        return None

    def public(self):
        spots, checked = self.spots()
        return {"totals": self.totals(), "care": self.care_settings().model_dump(), "spots": spots, "rooms_checked": checked,
                "mode": self.mode(), "modes": [{"id": k, "label": m["label"], "text": m["text"]} for k, m in MODES.items()]}


def stamp_of(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _n(v):
    return str(v).replace(".", ",")


# ---------------------------------------------------------------------------------------- routes
@router.get("")
async def read(req: Request):
    return req.app.state.engine.chassis.public()


@router.put("/care")
async def put_care(body: Care, req: Request):
    e = req.app.state.engine
    e.chassis._put("chassis_care", body.model_dump())
    e.chassis.reminders()
    return e.chassis.public()


@router.post("/care/{part}")
async def care_done(part: str, req: Request):
    e = req.app.state.engine
    if part not in CARE: raise HTTPException(404, "Нет такой части")
    e.chassis.mark(part)
    if hasattr(e, "alerts"): e.alerts.clear("care-" + part)
    return e.chassis.public()


@router.put("/mode")
async def put_mode(body: Mode, req: Request):
    """Set a passability mode: the existing «Тонкая настройка» values together."""
    from . import tuning
    e = req.app.state.engine; m = MODES[body.mode]
    async with e.lock:
        t = tuning.load(e.db)
        t = tuning.Tuning.model_validate({**t.model_dump(), **m["tuning"]})
        tuning.save(e.db, t)
        results = []
        await e.refresh(force=True)
        if (e.state or {}).get("status") in ("idle", "docked") and not e.here.active() and not e.explore.active() and not e.trials.active():
            results = await tuning.apply_locked(e, t, body.key)
        e.db.event("settings", {"name": "Проходимость", "result": "Режим «" + m["label"] + "»"})
    return {**e.chassis.public(), "results": results}
