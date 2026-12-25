"""«Чёрный ящик» (v0.57): what was said to the robot, what it answered, what then happened.

Always on, bounded, local. Until now a report held only Vacuum's own verdicts («no_effect»), so a
question «what did the robot answer?» could not be settled afterwards. Written here:
- every exchange with Home Assistant that changes something or fails, and every question to the
  robot, with its answer and time; ordinary polling reads only when what they say has changed;
- every message the robot sends by itself;
- every change of the state, both as Home Assistant shows it and as the robot says;
- the life of every command: sent, answered, confirmed or not, with seconds.
Values are cut, never rounded or guessed. Masking of names and addresses happens on export
(trialreport.py): the record itself never leaves this computer."""
import json
import time

LIMIT = 12000
CUT = 1500
QUIET = ("/api/config", "/api/states", "/api/services")
WATCHED = ("status", "ha_status", "station", "station_raw", "battery", "error", "power", "water", "mode", "job", "completion")


def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS trace(id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL)")
    db.execute("CREATE INDEX IF NOT EXISTS trace_at ON trace(at)")


def short(value, cut=CUT):
    """The value itself when it is small, otherwise its beginning as text and the real size."""
    try: text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError): text = str(value)
    if len(text) <= cut: return value
    return {"cut": text[:cut], "size": len(text)}


class Trace:
    def __init__(self, store):
        self.db = store; self.buffer = []; self.last = {}; self.stats = {}; self.sent = {}; self.told = None; self.since = time.time()

    def add(self, kind, data):
        self.buffer.append((time.time(), kind, json.dumps(data, ensure_ascii=False, default=str)))
        if len(self.buffer) >= 60: self.flush()

    def flush(self):
        if not self.buffer: return
        rows, self.buffer = self.buffer, []
        try:
            with self.db.db:
                self.db.db.executemany("INSERT INTO trace(at,kind,data) VALUES(?,?,?)", rows)
                self.db.db.execute("DELETE FROM trace WHERE id <= (SELECT MAX(id) FROM trace) - ?", (LIMIT,))
        except Exception: pass          # the recorder must never stop the robot's control

    # ---- what is recorded ----
    def http(self, method, path, body, status, answer, problem, seconds):
        base = path.split("?")[0]
        key = method + " " + ("/api/states/*" if base.startswith("/api/states/") else base)
        s = self.stats.setdefault(key, {"count": 0, "failed": 0, "ms": 0.0, "max_ms": 0.0})
        ms = seconds * 1000; s["count"] += 1; s["failed"] += int(bool(problem)); s["ms"] += ms; s["max_ms"] = max(s["max_ms"], ms)
        if method == "GET" and not problem:
            if base in QUIET: return
            seen = json.dumps(answer.get("state"), default=str) if isinstance(answer, dict) and base.startswith("/api/states/") else None
            if seen is not None and self.last.get(base) == seen: return
            self.last[base] = seen
            answer = {"state": answer.get("state")} if seen is not None else answer
        if base == "/api/template" and not problem: return
        self.add("exchange", {"method": method, "path": base, "body": short(body), "status": status, "answer": short(answer), "problem": problem, "ms": round(ms)})

    def push(self, command, data):
        if command in ("onPos", "onMapTrace", "onMinorMap") and time.time() - self.last.get(command, 0) < 5: return
        self.last[command] = time.time()
        self.add("robot", {"command": command, "data": short(data)})

    def differs(self, shown, real, source):
        if self.told == (shown, real): return
        self.told = (shown, real)
        self.add("mismatch", {"home_assistant": shown, "robot": real, "source": source})

    def state(self, old, new):
        old = old or {}
        change = {k: [old.get(k), new.get(k)] for k in WATCHED if old.get(k) != new.get(k)}
        if change: self.add("state", change)
        if not new.get("status_source"): self.told = None

    def command(self, c, status, detail="", answer=None):
        now = time.time()
        if status == "sent": self.sent[c.key] = now; return self.add("command", {"key": c.key, "action": c.action, "args": short(c.args), "status": "sent"})
        self.add("command", {"key": c.key, "action": c.action, "status": status, "detail": detail, "answer": short(answer), "ms": round((now - self.sent.get(c.key, now)) * 1000)})

    def outcome(self, key, action, status, detail):
        at = self.sent.pop(key, None)
        if len(self.sent) > 200: self.sent.clear()
        self.add("outcome", {"key": key, "action": action, "status": status, "detail": detail, "seconds": round(time.time() - at, 1) if at else None})

    # ---- reading back ----
    def rows(self, since=None, until=None, limit=LIMIT):
        self.flush()
        rows = self.db.rows("SELECT at,kind,data FROM trace WHERE at>=? AND at<=? ORDER BY id DESC LIMIT ?", (since or 0, until or 9e12, limit))
        return [{"at": r["at"], "kind": r["kind"], **json.loads(r["data"])} for r in reversed(rows)]

    def exchanges(self):
        return [{"call": k, "count": s["count"], "failed": s["failed"], "average_ms": round(s["ms"] / s["count"]), "max_ms": round(s["max_ms"])}
                for k, s in sorted(self.stats.items(), key=lambda kv: -kv[1]["count"])]
