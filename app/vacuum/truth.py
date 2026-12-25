"""What the robot is doing by its own word (v0.57).

Home Assistant shows the last state deebot-client understood. On a DEEBOT T30C (25.12.2026, the owner's
record) that was «returning» for eight minutes and more after the robot had been stopped: its report
«robot idle, station idle» is dropped by the library (messages/json/work_state.py), so Vacuum believed
the robot was still driving home, called «Стоп» unfulfilled and refused every new start.

Now a state that Vacuum relies on is checked with the robot itself: getWorkState and, when both the
robot and the station say «idle», getChargeState (on the station or not). Asked only when it matters:
while Home Assistant shows a robot on the move, right after a command, and once in a while at rest.
Without Vacuum's bridge (a person's own Home Assistant) the robot cannot be asked; there a robot that
has been «returning» without moving for a minute is taken for standing, and that is said."""
import asyncio
import logging
import math
import time

from .providers import ProviderError
from .station import normalize

log = logging.getLogger("vacuum.truth")
ASK_LIMIT = 6.0        # seconds one question may take; the command lock is held meanwhile
MOVING = ("cleaning", "returning", "paused", "servicing")
EVERY_MOVING = 12.0
EVERY_RESTING = 180.0
STILL_SECONDS = 60.0
STILL_MM = 60


def judge(ha, work, charging):
    """The status to show, given Home Assistant's status, the raw work state and «on the charger»
    (True / False / None: unknown). None when the robot said nothing that decides."""
    if not work: return None
    robot, station = work.get("robot"), normalize(work.get("station"))
    if work.get("paused"): return "paused"
    if station in ("washing", "emptying", "drying", "selfCleaning", "spinDrying", "dewatering"): return "docked"
    if "goCharging" in (robot, work.get("station")) or str(work.get("station") or "").startswith("go"): return "returning"
    if robot == "cleaning": return "cleaning"
    if robot == "idle" and station == "idle":
        if charging is True: return "docked"
        if charging is False: return "idle"
        return ha if ha in ("idle", "docked") else "idle"
    return None


class Truth:
    def __init__(self, p):
        self.p = p; self.charging = None; self.charge_at = -1e9; self.asked_at = -1e9; self.failed_at = -1e9
        self.ha = None; self.ha_at = -1e9; self.command_at = -1e9; self.still = None; self.clock = time.monotonic
        self.source = None; self.differs_since = None

    def command(self):
        """A command was just sent: what was known before it no longer counts."""
        self.command_at = self.clock(); self.still = None

    def _due(self, ha):
        now = self.clock(); known = self.p._work_at
        if now - self.failed_at < 20: return False
        if known < self.ha_at or known < self.command_at: return now - self.asked_at > 1.0
        every = EVERY_MOVING if ha in MOVING or judge(ha, self.p.work, self.charging) != ha else EVERY_RESTING
        return now - max(known, self.asked_at) > every

    async def _ask(self, command):
        try: a = await asyncio.wait_for(self.p.ask(command), ASK_LIMIT)
        except (ProviderError, asyncio.TimeoutError): a = None
        if not a or a.get("code") != 0 or not isinstance(a.get("data"), dict): return None
        return a["data"]

    async def check(self, ha):
        """(status, source): source is None when Home Assistant's word stands. A question that goes
        wrong must never cost the state itself."""
        try: return await self._check(ha)
        except asyncio.CancelledError: raise
        except Exception as exc: log.warning("state not checked with the robot: %s", type(exc).__name__); return ha, None

    async def _check(self, ha):
        now = self.clock()
        if ha != self.ha: self.ha, self.ha_at = ha, now
        if ha in ("unavailable", "unknown", None): return ha, None
        if not await self.p.bridge(): return await self._by_position(ha)
        if self._due(ha):
            self.asked_at = now; data = await self._ask("getWorkState")
            if data is None: self.failed_at = now
            else: self.p._set_work(data)
        work = self.p.work
        if not work or self.p._work_at < max(self.ha_at, self.command_at): return ha, None
        if work.get("robot") == "idle" and normalize(work.get("station")) == "idle" and not work.get("paused") and self.charge_at < self.p._work_at:
            data = await self._ask("getChargeState")
            if data is not None and data.get("isCharging") in (0, 1): self.charging = data["isCharging"] == 1; self.charge_at = self.clock()
        real = judge(ha, work, self.charging if self.charge_at >= self.p._work_at else None)
        if real is None or real == ha: return ha, None
        # «error» is Home Assistant's to clear only while the error sensor still names one (providers.read).
        return real, "robot"

    async def _by_position(self, ha):
        if ha != "returning": self.still = None; return ha, None
        now = self.clock()
        if now - self.ha_at < 30 or now - self.asked_at < 15:
            return ("idle", "position") if self.still and self.still[2] else (ha, None)
        self.asked_at = now
        try: await self.p._call("POST", "/api/services/homeassistant/update_entity", json={"entity_id": self.p.entity})
        except ProviderError: pass
        try: pose = await asyncio.wait_for(self.p.pose(), ASK_LIMIT)
        except (ProviderError, asyncio.TimeoutError): return ha, None
        if not pose or pose.get("invalid"): self.still = None; return ha, None
        at = (pose["x"], pose["y"])
        if not self.still or math.dist(self.still[0], at) > STILL_MM: self.still = (at, now, False)
        elif now - self.still[1] >= STILL_SECONDS: self.still = (self.still[0], self.still[1], True)
        return ("idle", "position") if self.still[2] else (ha, None)
