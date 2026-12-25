"""«Задание» (v0.54): is the cleaning really over?

Home Assistant shows «docked» whenever the robot stands on its station, also when it only came to
wash the mops or to recharge and will go on by itself (DeebotUniverse/client.py#2027; on some models
«docked» even stays during a whole room). Everything that waited for «docked» therefore took one
cleaning for several. The tracker sits between the provider and the rest of Vacuum: while the job is
open it shows the station visits as status «servicing», so programs, missions, history and the mop
rinser all see one cleaning and its one end.

What ends a job, best evidence first:
1. the robot's own report (Home Assistant's event «last job»: finished / manually_stopped);
2. the raw work state (getWorkState through Vacuum's bridge): robot «idle» on the station;
3. the station started drying: that follows the last wash;
4. the person's own stop or «на станцию»;
5. time: nothing happened on the station for a while (the limits below), the weakest one and said so.

A connection with neither a station sensor nor a report has nothing to tell the two apart: its states
pass unchanged, as before.
"""
import json
import time

from .station import normalize

VISIT = {"washing": "Промывает мопы, потом продолжит", "emptying": "Опустошает контейнер, потом продолжит",
         "recharging": "Заряжается, потом продолжит", "waiting": "На станции, уборка ещё не закончена",
         "preparing": "Готовится к уборке на станции"}
REASONS = {"finished": "робот сообщил об окончании", "finished_with_warnings": "робот закончил с предупреждениями",
           "manually_stopped": "остановлена", "work_state": "робот свободен по своему состоянию", "drying": "станция начала сушку мопов",
           "stopped": "остановлена человеком", "timeout": "на станции давно ничего не происходит", "idle": "робот остановился вне станции",
           "error": "ошибка робота"}
BUSY = ("washing", "emptying", "goWashing", "goEmptying", "selfCleaning", "goSelfCleaning", "spinDrying", "dewatering")


class Jobs:
    SETTLE = 600            # docked, station idle, nobody said «finished»
    SETTLE_STRAIGHT = 1800  # the same, but «docked» came straight after «cleaning» (seen on T50)
    AFTER_VISIT = 180       # a wash or emptying ended and the robot did not leave
    VISIT_LIMIT = 1800      # one station visit
    CHARGE_LIMIT = 4 * 3600
    PREPARE = 600           # mops are wetted on the station before the first room
    LOW = 25                # came home with this charge or less: it recharges and goes on

    def __init__(self, e):
        self.e = e; self.clock = time.time; self.stopping = False
        rows = e.db.rows("SELECT value FROM metadata WHERE key='cleaning_job'")
        try: d = json.loads(rows[0]["value"]) if rows else None
        except ValueError: d = None
        self.job = d if isinstance(d, dict) and d.get("opened") else None
        self.marker = None; self.last = None; self.closed_at = 0.0; self.closed_raw = None; self.previous = None

    @property
    def open(self): return self.job is not None

    def _save(self):
        if self.job: self.e.db.write("INSERT OR REPLACE INTO metadata VALUES('cleaning_job',?)", (json.dumps(self.job),))
        else: self.e.db.write("DELETE FROM metadata WHERE key='cleaning_job'")

    # ---- told by the engine ----
    def begin(self):
        """A cleaning command was accepted."""
        now = self.clock(); self.stopping = False; self.closed_at = 0.0
        self.job = {"opened": now, "marker": self.marker, "seen": False, "visits": 0, "phase": None, "docked_at": None,
                    "active_at": None, "low": False, "straight": False}
        self._save()

    def ending(self):
        """The person asked to stop or to go home: the next «docked» is the end."""
        self.stopping = True

    def cancel(self):
        """The start was refused: there is no job."""
        if self.job and not self.job["seen"]: self.job = None; self._save()

    # ---- told by the robot ----
    def close(self, reason, raw):
        j = self.job; now = self.clock()
        self.last = {"opened": j["opened"], "ended": now, "reason": reason, "text": REASONS.get(reason, reason), "visits": j["visits"],
                     "sure": reason not in ("timeout",)}
        self.job = None; self.stopping = False; self.closed_at = now; self.closed_raw = raw; self._save()
        if getattr(self.e, "passport", None): self.e.passport.observe(self.last)
        self.e.db.event("cleaning_job", {"result": self.last["text"], "visits": j["visits"], "minutes": round((now - j["opened"]) / 60)})

    def apply(self, state):
        """The state the rest of Vacuum sees. `signals` is set by a provider that can tell."""
        signals = state.get("job_signals")
        if not signals: return state
        raw = state.get("status"); now = self.clock(); station = normalize(state.get("station"))
        event = signals.get("event"); marker = (event or {}).get("at"); work = signals.get("work") or {}
        before, self.previous = self.previous, raw; self.marker = marker
        if self.closed_raw and raw != self.closed_raw: self.closed_raw = None
        j = self.job
        if raw == "cleaning":
            if not j:
                # The report can overtake the state: the same «cleaning» after an end is not a new job.
                if self.closed_raw == "cleaning" and now - self.closed_at < 60: return self._out(state, None)
                self.begin(); j = self.job
            if not j["seen"] or j["docked_at"] is not None:
                j.update(seen=True, docked_at=None, active_at=None, phase=None); self._save()
        if j and j["seen"] and marker and marker != j["marker"]:
            self.close(event.get("type") if event.get("type") in REASONS else "finished", raw); return self._out(state, None)
        if not j: return self._out(state, None)
        if raw == "error": return self._out(state, None)
        if raw == "idle":
            if j["seen"] or self.stopping: self.close("stopped" if self.stopping else "idle", raw)
            return self._out(state, None)
        if raw != "docked": return self._out(state, None)
        # ---- on the station while a job is open ----
        if not j["seen"]:
            if self.stopping or now - j["opened"] > self.PREPARE: self.job = None; self._save(); return self._out(state, None)
            if station in BUSY or work.get("robot") == "cleaning": return self._out(state, "preparing")
            return self._out(state, None)
        if self.stopping: self.close("stopped", raw); return self._out(state, None)
        if j["docked_at"] is None:
            battery = state.get("battery")
            j.update(docked_at=now, active_at=None, visits=j["visits"] + 1, straight=before == "cleaning",
                     low=isinstance(battery, (int, float)) and battery <= self.LOW)
            self._save()
        if work.get("robot") == "cleaning":
            return self._out(state, {"washing": "washing", "emptying": "emptying"}.get(station, "waiting"))
        if station == "drying": self.close("drying", raw); return self._out(state, None)
        since = now - j["docked_at"]
        if j["low"]:
            if since < self.CHARGE_LIMIT and (state.get("battery") or 0) < 95: return self._out(state, "washing" if station == "washing" else "recharging")
        elif work.get("robot") == "idle": self.close("work_state", raw); return self._out(state, None)
        elif station in BUSY:
            if since < self.VISIT_LIMIT:
                if j["active_at"] != now: j["active_at"] = now
                return self._out(state, "emptying" if "mptying" in station else "washing")
        elif j["active_at"] is not None:
            if now - j["active_at"] < self.AFTER_VISIT: return self._out(state, "waiting")
        elif since < (self.SETTLE_STRAIGHT if j["straight"] and "event" in signals else self.SETTLE): return self._out(state, "waiting")
        self.close("timeout", raw); return self._out(state, None)

    def _out(self, state, phase):
        state = {k: v for k, v in state.items() if k != "job_signals"}
        j = self.job
        if phase:
            state.update(raw_status=state.get("status"), status="servicing")
            if j and j.get("phase") != phase: j["phase"] = phase
        if j: state["cleaning_job"] = {"open": True, "since": j["opened"], "visits": j["visits"], "phase": phase, "text": VISIT.get(phase)}
        elif self.last and self.clock() - self.last["ended"] < 86400: state["cleaning_job"] = {"open": False, **self.last}
        return state
