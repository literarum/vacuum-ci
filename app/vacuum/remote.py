"""The Pult and the map (v0.42): a robot the person drives somewhere is not a robot carried there.

Two different situations, two different behaviours:
- **carried by hand** (v0.41, anywhere.py): the robot does not know where it is. «Начать уборку
  здесь» relocalises, and if that fails cleans anyway on a temporary map.
- **driven with the Pult** (this module): the robot drove there itself, its lidar was on and its
  position was known all the way (ECOVACS getPos, the same channel the Pult panel shows). Vacuum
  keeps that path and joins it to the map in the robot's own coordinates — the same frame as the
  map, so nothing is stretched, rotated or guessed. Positions the robot marks invalid are dropped.

Map extension, carefully:
1. while the person drives, Vacuum only keeps positions it already reads for the panel (at most one
   a second). No extra command, no map request, no setting change: driving stays exactly as it was;
2. a «journey» is all presses until the Pult has been left alone for QUIET seconds. Then the path is
   stored as a track (it appears on the map as «Проехано с пульта») and compared with the map's
   rooms: the metres driven outside them are new ground;
3. new ground ≥ MIN_NEW_M: the robot must add it to its saved map. ECOVACS has no open «add this to
   the map» command (deebot-client, ecovacs-deebot.js); its firmware adds explored, connected ground
   while it knows its position. So Vacuum has the robot explore exactly that ground: a zone survey
   (ECOVACS customArea) over the driven path plus a margin, in the survey profile (lowest suction,
   mops not used), then compares the map before and after and keeps a grown map as a plan version.
   It is done by «Уборка с места» (anywhere.Here, kind «extend») with the same guards;
4. when: «auto» — by itself, QUIET + COUNTDOWN seconds after the Pult was let go, with a visible
   countdown and «Не нужно»; «ask» — a card with «Дополнить карту»; «off» — only the track is kept.
   Pressing «Начать уборку здесь» first does the survey of the driven ground and then cleans.
   Never on the dock, never in quiet hours, never below 30 % battery, never while anything else
   owns the robot: then it waits as a question instead.
Whether the firmware already adds ground during manual driving is not published: НЕТ ДАННЫХ ДЛЯ
НАДЁЖНОГО ВЫВОДА. The survey makes the result independent of that, and the comparison says what
really happened.
"""
import json
import math
import time
import uuid

from . import survey
from .providers import stamp

QUIET = 20            # s without the Pult before the journey is closed
COUNTDOWN = 15        # s of visible countdown before an automatic survey
MIN_NEW_M = 0.5       # metres of new ground worth a survey
MARGIN_MM = 600       # survey margin around the driven path
OFFER_TTL = 2 * 3600  # an offer older than this is dropped (the robot was surely moved since)
MIN_BATTERY = 30


def unit_per_m(frame):
    return 1000.0 if frame in ("sim_mm", "robot_raw") else None


def length_m(points, frame):
    u = unit_per_m(frame) or 1000.0
    return sum(math.dist(a, b) for a, b in zip(points, points[1:])) / u


def outside_parts(points, frame, m):
    """Points of the path outside the map's rooms (same frame); None when the map cannot be compared."""
    sc = survey.scale_for(frame, m or {}); rooms = survey.rooms_of(m or {})
    if not sc or not rooms: return None
    mm = sc[0]
    return [survey.room_at(rooms, x / mm, y / mm, 150 / mm) is None for x, y in points]


class Remote:
    def __init__(self, engine, clock=time.time):
        self.e = engine; self.clock = clock
        self.segments = []; self.frame = None; self.last_release = None

    # ---- storage ----
    def offer(self):
        rows = self.e.db.rows("SELECT value FROM metadata WHERE key='remote_offer'")
        try: o = json.loads(rows[0]["value"]) if rows else None
        except (ValueError, TypeError): o = None
        if o and self.clock() - o.get("at", 0) > OFFER_TTL: self.drop(); return None
        return o

    def put(self, o):
        if o is None: self.e.db.write("DELETE FROM metadata WHERE key='remote_offer'")
        else: self.e.db.write("INSERT OR REPLACE INTO metadata VALUES('remote_offer',?)", (json.dumps(o, ensure_ascii=False),))

    def drop(self, why=None):
        o = None
        rows = self.e.db.rows("SELECT value FROM metadata WHERE key='remote_offer'")
        if rows:
            try: o = json.loads(rows[0]["value"])
            except ValueError: o = None
        self.put(None)
        if o and why: self.e.db.event("remote", {"text": why})

    # ---- from drive.py (synchronous, never raises into the Pult) ----
    def armed(self):
        o = self.offer()
        if o and o.get("due"):          # the person drives again: no automatic survey now
            o["due"] = None; o["paused"] = True; self.put(o)

    def finished(self, trail, frame):
        if not trail: return
        if self.segments and frame != self.frame: self.segments = []
        self.frame = frame; self.segments.append(list(trail)); self.last_release = self.clock()

    # ---- engine cycle ----
    async def tick_locked(self):
        now = self.clock()
        if self.segments and not self.e.drive.active() and self.last_release and now - self.last_release >= QUIET:
            await self.close()
        o = self.offer()
        if not o or not o.get("due") or now < o["due"]: return
        reason = self.blocked()
        if reason:
            o["due"] = None; o["waiting"] = reason; self.put(o)
            self.e.db.event("remote", {"text": "Карту по пути пульта дополню, когда скажете: " + reason + "."})
            return
        await self.extend_locked(auto=True)

    def blocked(self):
        e = self.e; st = e.state or {}
        from . import quiet
        if e.drive.active(): return "роботом управляют с пульта"
        if e.here.active(): return "идёт уборка с места"
        if e.trials.owns(): return "идёт полная проверка робота"
        if e.explore.active(): return "идёт разведка территории"
        if st.get("status") == "docked": return "робот уже на станции"
        if st.get("status") not in ("idle",): return "робот занят"
        if (st.get("battery") or 0) < MIN_BATTERY: return "мало заряда (нужно от " + str(MIN_BATTERY) + "%)"
        if e.workflows.active() or e.station.pending(): return "робот занят другой задачей"
        try:
            if quiet.inside(quiet.settings(e.db), __import__("datetime").datetime.now().astimezone()): return "сейчас тихие часы"
        except Exception: pass
        return None

    async def close(self):
        """The journey is over: keep the path as a track and decide about new ground."""
        e = self.e; segs = self.segments; frame = self.frame
        self.segments = []; self.frame = None
        pts = [p for s in segs for p in s]
        if len(pts) < 2: return None
        run = "remote-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        e.db.write("INSERT INTO pose_runs(id,started_at,ended_at,source,frame,points,purpose) VALUES(?,?,?,?,?,?,?)",
                   (run, stamp(), stamp(), e.p.name, frame or "robot_raw", len(pts), "remote"))
        t = time.time(); rows = []
        for i, s in enumerate(segs):
            for x, y in s:
                t += 1e-3; rows.append((run, t, float(x), float(y), None, i))
        e.db.db.executemany("INSERT OR IGNORE INTO pose_track VALUES(?,?,?,?,?,?)", rows); e.db.db.commit()
        total = sum(length_m(s, frame) for s in segs)
        m = await e.refresh_map()
        flags = [outside_parts(s, frame, m if not m.get("stale") else {}) for s in segs]
        if any(f is None for f in flags):
            e.db.event("remote", {"text": "Проехано с пульта " + str(round(total, 1)) + " м. Сравнить путь с картой нельзя: "
                                  "карта или система координат недоступны (НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА).", "run": run})
            return None
        new_m = 0.0; out_pts = []
        for s, f in zip(segs, flags):
            for (a, fa), (b, fb) in zip(zip(s, f), zip(s[1:], f[1:])):
                if fa or fb: new_m += math.dist(a, b) / (unit_per_m(frame) or 1000.0)
            out_pts += [p for p, o in zip(s, f) if o]
        text = "Проехано с пульта " + str(round(total, 1)) + " м"
        if new_m < MIN_NEW_M or not out_pts:
            e.db.event("remote", {"text": text + " по известной карте.", "run": run})
            return None
        xs = [p[0] for p in out_pts]; ys = [p[1] for p in out_pts]
        rect = [round(min(xs) - MARGIN_MM), round(min(ys) - MARGIN_MM), round(max(xs) + MARGIN_MM), round(max(ys) + MARGIN_MM)]
        mode = self.e.here.settings().remote_extend
        o = {"id": uuid.uuid4().hex[:10], "at": self.clock(), "run": run, "frame": frame, "length_m": round(total, 1),
             "new_m": round(new_m, 1), "rect": rect, "mode": mode,
             "due": self.clock() + COUNTDOWN if mode == "auto" else None}
        if mode == "off":
            e.db.event("remote", {"text": text + ", из них " + str(round(new_m, 1)) + " м по новой местности. Дополнение карты выключено в настройках.", "run": run})
            return None
        self.put(o)
        e.db.event("remote", {"text": text + ", из них " + str(round(new_m, 1)) + " м по новой местности. " +
                              ("Через " + str(COUNTDOWN) + " с робот обследует её, чтобы дополнить карту." if mode == "auto" else "Можно дополнить ею карту."), "run": run})
        return o

    async def extend_locked(self, auto=False):
        o = self.offer()
        if not o: return None
        from fastapi import HTTPException
        try:
            s = await self.e.here.start_locked(self.e.here.settings(), kind="extend", rect=o["rect"])
        except HTTPException as exc:
            o["due"] = None; o["waiting"] = str(exc.detail if isinstance(exc.detail, str) else exc.detail.get("message", "занято")); self.put(o)
            if not auto: raise
            return None
        self.put(None)
        return s

    def public(self):
        o = self.offer()
        if not o: return None
        return {k: o.get(k) for k in ("id", "length_m", "new_m", "mode", "waiting", "paused")} | {
            "in_s": max(0, round(o["due"] - self.clock())) if o.get("due") else None}
