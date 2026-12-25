"""Coverage intelligence (v0.38): Vacuum's own sensing channel on top of the robot.

ECOVACS does not hand the cleaning path to Home Assistant, but the robot answers getPos
(ecovacs.raw_get_positions). While the robot works, Vacuum samples its position every few seconds
and keeps its own track, in the robot's own coordinates (millimetres). From the track:

- coverage: the track widened by the cleaning width is what the robot actually passed over;
- gaps: places inside the area the robot reached but never passed over (a morphological
  «closing» of the covered area minus the covered area) — skipped corners, pockets behind
  furniture, strips between lanes;
- gap fill: each gap becomes a rectangle in the same coordinates, which the robot cleans with
  its own zone command (clean_V2 customArea). Same frame in, same frame out: no alignment guess;
- watchdog: no movement while «cleaning» for 3 minutes → «probably stuck»; repeated
  «position invalid» → «relocalisation needed». Both go to the journal and to notifications.

What it cannot do, honestly: a corner the robot never got near is not «inside the reached area»,
so it is not found here. The thorough scan (missions.py) therefore starts with a preparation
checklist and keeps the robot's own edge-first whole-home pass.
"""
from __future__ import annotations

import json
import logging
import math
import time
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

from .providers import ProviderError, stamp

log = logging.getLogger("vacuum.coverage")

router = APIRouter(prefix="/api/coverage")
WORKING = ("cleaning", "returning", "paused", "servicing")
CLEAN_WIDTH_M = 0.30        # T30-class: main brush plus side brush sweep, conservative
UNITS_PER_M = 1000          # robot frame is millimetres
STUCK_SECONDS = 180
STUCK_RADIUS = 150          # mm
NORMAL_EVERY, FAST_EVERY = 5.0, 2.0
MAX_POINTS = 20000
KEEP_RUNS = 60


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS pose_runs(id TEXT PRIMARY KEY, started_at TEXT NOT NULL, ended_at TEXT,
        source TEXT NOT NULL, frame TEXT NOT NULL, points INTEGER NOT NULL DEFAULT 0, mission TEXT, purpose TEXT, data TEXT);
    CREATE TABLE IF NOT EXISTS pose_track(run TEXT NOT NULL, t REAL NOT NULL, x REAL NOT NULL, y REAL NOT NULL, a REAL,
        seg INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(run,t));
    """)
    db.commit()


# ----------------------------------------------------------------------------------- analysis
def _clean_points(points, units_per_m):
    """Drop jumps the robot cannot make (relocalisation, bad samples): > 2 m between samples."""
    out = []
    for p in points:
        if p is None:
            out.append(None); continue
        if out and out[-1] is not None and math.dist(out[-1], p) > 2 * units_per_m:
            out.append(None)          # break the line here
        out.append((float(p[0]), float(p[1])))
    return out


def covered_shape(points, width_m=CLEAN_WIDTH_M, units_per_m=UNITS_PER_M):
    half = width_m * units_per_m / 2
    parts, line = [], []
    for p in _clean_points(points, units_per_m) + [None]:
        if p is None:
            if len(line) == 1: parts.append(Point(line[0]).buffer(half))
            elif len(line) > 1: parts.append(LineString(line).buffer(half, cap_style="round", join_style="round"))
            line = []
        else:
            line.append(p)
    return unary_union(parts) if parts else Polygon()


def analyze(points, width_m=CLEAN_WIDTH_M, units_per_m=UNITS_PER_M, close_m=0.6, min_gap_m2=0.04, max_gaps=8, margin_m=0.15):
    """Coverage of one track and the gaps worth a second visit (rectangles in the track's frame)."""
    pts = [p for p in points if p is not None]
    if len(pts) < 3:
        return {"points": len(pts), "covered_m2": 0.0, "reached_m2": 0.0, "coverage_pct": None, "path_m": 0.0, "gaps": [],
                "note": "Слишком мало точек трека для анализа"}
    u2 = units_per_m ** 2
    covered = covered_shape(points, width_m, units_per_m)
    r = close_m * units_per_m
    reached = covered.buffer(r, join_style="round").buffer(-r, join_style="round")   # closing: fills pockets
    reached = unary_union([reached, covered])
    holes = reached.difference(covered)
    polys = [g for g in (holes.geoms if isinstance(holes, MultiPolygon) else [holes]) if not g.is_empty and g.area / u2 >= min_gap_m2]
    m = margin_m * units_per_m
    rects = [box(*g.bounds).buffer(m, join_style="mitre") for g in polys]
    # Merge overlapping rectangles so the robot makes fewer trips.
    merged = True
    while merged and len(rects) > 1:
        merged = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                if rects[i].intersects(rects[j]):
                    rects[i] = box(*rects[i].union(rects[j]).bounds); del rects[j]; merged = True; break
            if merged: break
    gaps = []
    for rc in rects:
        x1, y1, x2, y2 = rc.bounds
        inside = holes.intersection(rc).area / u2
        gaps.append({"rect": [round(x1), round(y1), round(x2), round(y2)], "gap_m2": round(inside, 2),
                     "w_m": round((x2 - x1) / units_per_m, 2), "h_m": round((y2 - y1) / units_per_m, 2)})
    gaps.sort(key=lambda g: -g["gap_m2"])
    path = sum(math.dist(a, b) for a, b in zip(points, points[1:]) if a is not None and b is not None and math.dist(a, b) <= 2 * units_per_m) / units_per_m
    return {"points": len(pts), "covered_m2": round(covered.area / u2, 2), "reached_m2": round(reached.area / u2, 2),
            "coverage_pct": round(100 * covered.area / reached.area, 1) if reached.area else None,
            "gap_m2": round(sum(p.area for p in polys) / u2, 2), "path_m": round(path, 1),
            "gaps": gaps[:max_gaps], "more_gaps": max(0, len(gaps) - max_gaps),
            "bounds": [round(v) for v in reached.bounds] if not reached.is_empty else None,
            "method": "трек getPos, ширина уборки %.2f м, замыкание %.1f м" % (width_m, close_m)}


def combined(tracks, **kw):
    """Coverage after several runs (main pass plus gap fills): one track per run, never joined."""
    pts = []
    for t in tracks:
        if pts: pts.append(None)           # a break between runs, never a line
        pts.extend(t)
    return analyze(pts, **kw)


# ----------------------------------------------------------------------------------- recorder
class Recorder:
    """Samples robot position while it works; one row per sample, one run per cleaning session."""

    def __init__(self, engine):
        self.e = engine
        self.run = None; self.last = -1e9; self.fast_until = 0.0
        self.ended_at = None; self.off_until = 0.0
        self.stuck_reported = False; self.stuck_at = (0.0, 0.0); self.invalid = 0
        self.purpose = None; self.mission = None; self.last_pose = None
        self.seg = 0; self.gap = False; self.last_t = 0.0; self.flushed = True; self.pending = False

    def fast(self, seconds=6 * 3600, mission=None, purpose=None):
        """A thorough scan asks for denser sampling (every 2 s) and labels the run."""
        self.fast_until = time.monotonic() + seconds; self.mission = mission; self.purpose = purpose
        self.pending = True        # a run was just dispatched: its track must not be lost if it is short

    def available(self):
        return hasattr(self.e.p, "pose") and time.monotonic() >= self.off_until

    async def tick(self):
        e = self.e; now = time.monotonic(); status = (e.state or {}).get("status")
        if self.pending and not self.run and status in ("idle", "docked") and getattr(e.p, "buffers_path", False):
            # A run so short it ended between two reads (a small zone): a buffering provider still
            # hands over the path it cleaned.
            self.pending = False
            try: pose = await e.p.pose()
            except (ProviderError, ValueError, TypeError, KeyError, AttributeError): pose = None
            if pose and pose.get("trail"):
                self.open(pose, now); self.store(pose); self.ended_at = now
            return
        if status != "cleaning": await self.flush()
        if status in WORKING and status != "cleaning":
            if self.run: self.gap = True; self.ended_at = None   # paused or driving home: not coverage
            return
        if status == "cleaning" and e.online:
            if not self.available(): return
            every = FAST_EVERY if now < self.fast_until else NORMAL_EVERY
            if now - self.last < every: return
            self.last = now; before = self.run
            try:
                pose = await e.p.pose()
            except (ProviderError, ValueError, TypeError, KeyError, AttributeError):
                self.off_until = now + 600      # no position channel: ask again in 10 minutes
                return
            d = getattr(e, "drive", None)
            if pose and d and d.real_pose():           # the Pult shows the freshest position too
                d.cloud_pose = pose; d.pose_seen = time.time(); d.pose_error = None
            # A mission may have closed the run while the answer was on its way: start clean next time.
            if not pose or self.run != before or (e.state or {}).get("status") != "cleaning": return
            if pose.get("invalid"):
                self.invalid += 1
                if self.invalid == 5:
                    e.db.event("watchdog", {"kind": "relocalize", "text": "Робот несколько раз подряд не уверен в своём положении. Если он «заблудился», поставьте его на станцию или запустите перелокализацию в приложении ECOVACS."})
                    if hasattr(e, "alerts"): e.alerts.watchdog("relocalize", "Если он «заблудился», поставьте его на станцию или запустите перелокализацию в приложении ECOVACS.")
                return
            self.invalid = 0
            if not self.run: self.open(pose, now)
            self.ended_at = None; self.flushed = False
            if self.gap: self.seg += 1; self.gap = False
            self.store(pose)
            self.watch_stuck()
        elif self.run and status in ("idle", "docked", "error"):
            # Docked or idle: close the run after a short grace (a station stop mid-run continues it).
            if self.ended_at is None: self.ended_at = now
            elif now - self.ended_at > 30: self.close()

    def open(self, pose, now):
        e = self.e; self.pending = False
        self.run = "run-" + time.strftime("%Y%m%d-%H%M%S") + "-" + str(uuid.uuid4().int)
        e.db.write("INSERT INTO pose_runs(id,started_at,source,frame,mission,purpose) VALUES(?,?,?,?,?,?)",
                   (self.run, stamp(), e.p.name, pose.get("frame") or "robot_raw", self.mission, self.purpose))
        self.stuck_reported = False; self.seg = 0; self.gap = False

    async def flush(self):
        """A provider that buffers its path (the simulator) hands over the last points it cleaned."""
        if not self.run or self.flushed or not getattr(self.e.p, "buffers_path", False): return
        self.flushed = True; run = self.run
        try: pose = await self.e.p.pose()
        except (ProviderError, ValueError, TypeError, KeyError, AttributeError): return
        if pose and pose.get("trail") and self.run == run: self.store(pose)

    async def finish(self):
        await self.flush(); self.close()

    def store(self, pose):
        e = self.e
        count = e.db.rows("SELECT points FROM pose_runs WHERE id=?", (self.run,))[0]["points"]
        trail = pose.get("trail") or [(pose["x"], pose["y"])]
        self.last_pose = {"x": trail[-1][0], "y": trail[-1][1]}
        if count >= MAX_POINTS: return
        rows = []
        for x, y in trail[:MAX_POINTS - count]:
            self.last_t = max(time.time(), self.last_t + 1e-3)    # strictly increasing order
            rows.append((self.run, self.last_t, float(x), float(y), pose.get("heading"), self.seg))
        e.db.db.executemany("INSERT OR IGNORE INTO pose_track VALUES(?,?,?,?,?,?)", rows)
        e.db.write("UPDATE pose_runs SET points=points+? WHERE id=?", (len(rows), self.run))

    def close(self):
        if not self.run: return
        ch = getattr(self.e, "chassis", None)
        if ch:                                   # v0.46: how far the wheels drove in this run
            try: ch.run_closed(self.run)
            except Exception as exc: log.warning("odometry: %s", type(exc).__name__)
        rows = track(self.e.db, self.run)
        result = analyze(rows) if sum(p is not None for p in rows) >= 3 else None
        self.e.db.write("UPDATE pose_runs SET ended_at=?,data=? WHERE id=?", (stamp(), json.dumps(result, ensure_ascii=False) if result else None, self.run))
        if result and result["coverage_pct"] is not None:
            self.e.db.event("coverage", {"run": self.run, "coverage_pct": result["coverage_pct"], "covered_m2": result["covered_m2"], "gaps": len(result["gaps"])})
        self.run = None; self.ended_at = None; self.mission = None; self.purpose = None
        old = [r["id"] for r in self.e.db.rows("SELECT id FROM pose_runs ORDER BY started_at DESC LIMIT -1 OFFSET ?", (KEEP_RUNS,))]
        for rid in old:                       # keep the last KEEP_RUNS tracks, at most ~1.2 M points
            self.e.db.db.execute("DELETE FROM pose_track WHERE run=?", (rid,))
            self.e.db.write("DELETE FROM pose_runs WHERE id=?", (rid,))

    def watch_stuck(self):
        if self.stuck_reported:
            last = self.e.db.rows("SELECT x,y FROM pose_track WHERE run=? ORDER BY t DESC LIMIT 1", (self.run,))
            if last and math.dist((last[0]["x"], last[0]["y"]), self.stuck_at) > 2 * STUCK_RADIUS:
                self.stuck_reported = False      # it drives again
            return
        since = time.time() - STUCK_SECONDS
        rows = self.e.db.rows("SELECT t,x,y FROM pose_track WHERE run=? AND t>=? ORDER BY t", (self.run, since))
        first = self.e.db.rows("SELECT MIN(t) AS t FROM pose_track WHERE run=?", (self.run,))[0]["t"]
        if not rows or first is None or first > since or len(rows) < 5: return
        cx = sum(r["x"] for r in rows) / len(rows); cy = sum(r["y"] for r in rows) / len(rows)
        if max(math.dist((r["x"], r["y"]), (cx, cy)) for r in rows) <= STUCK_RADIUS:
            self.stuck_reported = True; self.stuck_at = (cx, cy)
            self.e.db.event("watchdog", {"kind": "stuck", "text": "Робот убирает, но 3 минуты не двигается с места: похоже, застрял. Проверьте его.", "x": round(cx), "y": round(cy)})
            if getattr(self.e, "chassis", None): self.e.chassis.stuck(cx, cy)
            if hasattr(self.e, "alerts"): self.e.alerts.watchdog("stuck", "Робот убирает, но 3 минуты не двигается с места: проверьте, не застрял ли он под мебелью или на ковре.")


def track(store, run):
    """Points of one run; None marks a break (pause, trip to the station) — never drawn as a line."""
    out, seg = [], None
    for r in store.rows("SELECT x,y,seg FROM pose_track WHERE run=? ORDER BY t", (run,)):
        if seg is not None and r["seg"] != seg: out.append(None)
        seg = r["seg"]; out.append((r["x"], r["y"]))
    return out


def thin(points, limit=1500):
    """Downsample for drawing; breaks are kept as null so the map does not join them."""
    step = max(1, math.ceil(len(points) / limit)); out = []
    for i, p in enumerate(points):
        if p is None:
            if out and out[-1] is not None: out.append(None)
        elif i % step == 0 or i == len(points) - 1 or (i + 1 < len(points) and points[i + 1] is None):
            out.append([round(p[0]), round(p[1])])
    return out


# ----------------------------------------------------------------------------------- API
@router.get("/runs")
async def runs(req: Request):
    e = req.app.state.engine
    rows = e.db.rows("SELECT id,started_at,ended_at,source,frame,points,mission,purpose,data FROM pose_runs ORDER BY started_at DESC LIMIT 30")
    for r in rows:
        d = json.loads(r.pop("data") or "null")
        r["summary"] = {k: d[k] for k in ("coverage_pct", "covered_m2", "path_m")} | {"gaps": len(d["gaps"])} if d else None
        r["active"] = r["id"] == e.coverage.run
    return {"runs": rows, "channel": e.coverage.available() and hasattr(e.p, "pose"), "recording": e.coverage.run}


@router.get("/runs/{id}")
async def run(id: str, req: Request):
    e = req.app.state.engine
    rows = e.db.rows("SELECT * FROM pose_runs WHERE id=?", (id,))
    if not rows: raise HTTPException(404, "Track not found")
    r = rows[0]; pts = track(e.db, id)
    result = json.loads(r["data"]) if r["data"] and r["ended_at"] else (analyze(pts) if sum(p is not None for p in pts) >= 3 else None)
    return {**{k: r[k] for k in ("id", "started_at", "ended_at", "source", "frame", "points", "mission", "purpose")},
            "track": thin(pts), "analysis": result, "width_m": CLEAN_WIDTH_M}


class Zone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rect: list[int] = Field(min_length=4, max_length=4)
    count: Literal[1, 2] = 1


@router.post("/zone")
async def zone(body: Zone, req: Request):
    """Clean one rectangle in the robot's own coordinates (from a recorded track)."""
    from .commands import Command
    e = req.app.state.engine
    async with e.lock:
        return await e.run_locked(Command(action="zone", args={"rect": body.rect, "count": body.count}))
