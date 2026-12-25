"""When each room was last cleaned and how long it takes (v0.54).

Written only for cleanings that ended ordinarily and that Vacuum itself sent to known rooms; a stopped
one teaches nothing. The forecast is an average of what really happened and says of how many runs.

A visit remembers the room's name (v0.55): the robot numbers rooms anew after a new scan and on every
floor, so «room 1» of last month may be another room today."""
import json
import time

STARTS = ("cleaning", "servicing"); ENDS = ("docked", "idle")


def init(db):
    db.executescript("""CREATE TABLE IF NOT EXISTS room_visits(id INTEGER PRIMARY KEY, at REAL NOT NULL, room TEXT NOT NULL,
        seconds REAL, shared INTEGER NOT NULL, passes INTEGER NOT NULL DEFAULT 1);
        CREATE INDEX IF NOT EXISTS room_visits_room ON room_visits(room,at);""")
    if "name" not in {r[1] for r in db.execute("PRAGMA table_info(room_visits)")}: db.execute("ALTER TABLE room_visits ADD COLUMN name TEXT")


class Visits:
    def __init__(self, e): self.e = e; self.now = None; self.clock = time.time

    def names(self): return {str(r["id"]): r.get("name") or None for r in (self.e.map_data or {}).get("rooms") or []}

    def begin(self, rooms, whole=False, passes=1):
        """`passes` is one number, or {room: number} when every room has its own."""
        if whole: rooms = [str(r["id"]) for r in (self.e.map_data or {}).get("rooms") or []]
        self.now = {"rooms": list(rooms), "whole": whole, "at": self.clock(), "seen": False, "passes": passes, "names": self.names(), "stopped": False}

    def stop(self):
        if self.now: self.now["stopped"] = True

    def observe(self, old, new):
        v = self.now
        if not v: return
        if new in STARTS and not v["seen"]: v.update(seen=True, at=self.clock())
        elif new == "error": self.now = None
        elif new in ENDS and v["seen"]:
            self.now = None
            if v["stopped"] or (self.e.state or {}).get("completion") not in (None, "", "workComplete"): return
            job = (self.e.state or {}).get("cleaning_job") or {}
            if job.get("reason") in ("stopped", "manually_stopped", "error"): return
            seconds = self.clock() - v["at"]; n = len(v["rooms"])
            times = {r: v["passes"].get(r, 1) if isinstance(v["passes"], dict) else v["passes"] for r in v["rooms"]}
            for r in v["rooms"]:          # a room cleaned twice took its two parts of the time
                self.e.db.write("INSERT INTO room_visits(at,room,seconds,shared,passes,name) VALUES(?,?,?,?,?,?)", (self.clock(), r, seconds * times[r] / sum(times.values()), n, times[r], v["names"].get(r)))
            self.e.db.write("DELETE FROM room_visits WHERE id NOT IN (SELECT id FROM room_visits ORDER BY id DESC LIMIT 5000)")

    def last(self):
        names = self.names(); ids = {}
        for i, n in names.items(): ids.setdefault(n, i if list(names.values()).count(n) == 1 else None)
        out = {}
        for r in self.e.db.rows("SELECT room,name,MAX(at) AS at FROM room_visits GROUP BY room,name"):
            rid = r["room"] if r["name"] is None or names.get(r["room"]) == r["name"] or not names else ids.get(r["name"])
            if rid is not None: out[rid] = max(r["at"], out.get(rid, 0))
        return out

    def seconds(self, room, passes=1):
        name = self.names().get(room)
        rows = self.e.db.rows("SELECT seconds,shared,passes FROM room_visits WHERE ((name IS NULL AND room=?) OR name=? OR (? IS NULL AND room=?)) AND seconds>30 ORDER BY id DESC LIMIT 12",
                              (room, name, name, room))
        if not rows: return None, 0
        # A cleaning of this room alone is a measurement; a share of a longer one is only an estimate.
        weights = [1 / r["shared"] for r in rows]
        return sum(r["seconds"] / r["passes"] * w for r, w in zip(rows, weights)) / sum(weights) * passes, len(rows)

    def estimate(self, items):
        """[(room, passes)] → {seconds, runs} or None if any room was never timed."""
        total = 0; least = None
        for room, passes in items:
            s, n = self.seconds(room, passes)
            if s is None: return None
            total += s; least = n if least is None else min(least, n)
        return {"seconds": round(total), "runs": least} if least else None


def freshness(e):
    last = e.visits.last(); now = time.time(); out = []
    for r in (e.map_data or {}).get("rooms") or []:
        rid = str(r["id"]); at = last.get(rid); s, n = e.visits.seconds(rid)
        out.append({"id": rid, "name": r.get("name") or rid, "last": at, "days": round((now - at) / 86400, 1) if at else None,
                    "seconds": round(s) if s else None, "runs": n})
    return out


def dumps(x): return json.dumps(x, ensure_ascii=False)
