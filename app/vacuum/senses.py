"""«Чувства дома» (v0.54): who is at home, which room is busy, and other Home Assistant states.

Used by plans (plans.py) and recipes (recipes.py). Entities come from the person's own Home
Assistant; Vacuum's built-in one only knows the robot, so there the presence switch in Vacuum
(«Все ушли» / «Дома кто-то есть») is the source. An unavailable sensor is «unknown», and unknown
never counts as «nobody is home» or «the room is free of people»: it is reported as such."""
import json
import re
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .providers import ProviderError

router = APIRouter(prefix="/api/senses")
ENTITY = re.compile(r"(person|device_tracker|group|zone|binary_sensor|sensor|input_boolean|switch|calendar|media_player|weather|alarm_control_panel|input_number|input_select|light|climate|sun)\.[a-z0-9_]{1,120}")
AWAY = ("not_home", "away", "off"); BLANK = (None, "", "unknown", "unavailable")
EVERY = 20


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    people: list[str] = Field(default_factory=list, max_length=12)
    rooms: dict[str, str] = Field(default_factory=dict, max_length=60)      # room id → «busy» sensor

    @field_validator("people")
    @classmethod
    def known(cls, v):
        if any(not ENTITY.fullmatch(x) for x in v) or len(set(v)) != len(v): raise ValueError("Invalid entity")
        return v

    @field_validator("rooms")
    @classmethod
    def sensors(cls, v):
        if any(not 1 <= len(k) <= 80 or not ENTITY.fullmatch(x) for k, x in v.items()): raise ValueError("Invalid entity")
        return v


class Presence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    away: bool | None


def home(entity, state):
    """A person in another zone of Home Assistant has that zone's name as the state («Работа»): not home."""
    kind = entity.split(".")[0]
    if kind in ("person", "device_tracker"): return state == "home"
    if kind in ("zone", "sensor", "input_number"):                        # how many people are there
        try: return float(state) > 0
        except ValueError: return state not in AWAY
    return state not in AWAY


class Senses:
    def __init__(self, e):
        self.e = e; self.values = {}; self.read_at = -1e9; self.watch = set()

    def settings(self):
        rows = self.e.db.rows("SELECT value FROM metadata WHERE key='senses'")
        try: return Settings.model_validate(json.loads(rows[0]["value"])) if rows else Settings()
        except (ValueError, TypeError): return Settings()

    def manual(self):
        rows = self.e.db.rows("SELECT value FROM metadata WHERE key='presence'")
        try: d = json.loads(rows[0]["value"]) if rows else None
        except ValueError: d = None
        return d if isinstance(d, dict) and isinstance(d.get("away"), bool) else None

    def mark(self, away):
        old = self.manual()
        if old and old["away"] == away: return
        self.e.db.write("INSERT OR REPLACE INTO metadata VALUES('presence',?)", (json.dumps({"away": away, "at": time.time()}),))
        self.e.db.event("presence", {"result": "Все ушли" if away else "Дома кто-то есть"})

    def entities(self):
        s = self.settings(); return set(s.people) | set(s.rooms.values()) | self.watch

    async def refresh(self, force=False):
        now = time.monotonic(); wanted = self.entities()
        if not force and now - self.read_at < EVERY: return
        self.read_at = now
        if not wanted or not hasattr(self.e.p, "entity_state"): self.values = {}; return
        out = {}
        for ent in sorted(wanted)[:80]:
            try: out[ent] = {"state": await self.e.p.entity_state(ent), "since": self.values.get(ent, {}).get("since")}
            except ProviderError: out[ent] = {"state": None}
            if out[ent]["state"] != self.values.get(ent, {}).get("state") or not out[ent].get("since"): out[ent]["since"] = time.time()
        self.values = out

    def state(self, ent):
        v = (self.values.get(ent) or {}).get("state")
        return None if v in BLANK else v

    def away(self):
        """True — nobody is home, False — someone is, None — not known."""
        people = self.settings().people
        if people:
            states = [self.state(p) for p in people]
            if any(s is not None and home(p, s) for p, s in zip(people, states)): return False
            return None if any(s is None for s in states) else True
        m = self.manual()
        return m["away"] if m else None

    def away_since(self):
        people = self.settings().people
        if people: return max((self.values.get(p) or {}).get("since") or time.time() for p in people) if self.away() else None
        m = self.manual()
        return m["at"] if m and m["away"] else None

    def busy(self, rooms):
        """Rooms with someone in them (only by a sensor that says so)."""
        links = self.settings().rooms
        return [r for r in rooms if r in links and self.state(links[r]) in ("on", "occupied", "home", "playing", "open", "detected")]

    def compare(self, ent, op, value):
        s = self.state(ent)
        if s is None: return None
        if op == "is": return s.lower() == str(value).strip().lower()
        if op == "not": return s.lower() != str(value).strip().lower()
        try: a, b = float(s), float(str(value).replace(",", "."))
        except ValueError: return None
        return a > b if op == "above" else a < b


def senses(req): return req.app.state.engine.senses


def public(s):
    a = s.away(); cfg = s.settings()
    return {**cfg.model_dump(), "away": a, "text": "Дома никого" if a else "Дома кто-то есть" if a is False else "Неизвестно, есть ли кто-то дома",
            "source": "people" if cfg.people else "switch" if s.manual() else None, "supported": hasattr(s.e.p, "entity_state"),
            "busy": s.busy(list(cfg.rooms)), "values": {k: v.get("state") for k, v in s.values.items()}}


@router.get("")
async def read(req: Request):
    s = senses(req); await s.refresh(); return public(s)


@router.put("")
async def write(body: Settings, req: Request):
    s = senses(req)
    s.e.db.write("INSERT OR REPLACE INTO metadata VALUES('senses',?)", (body.model_dump_json(),))
    await s.refresh(force=True); return public(s)


@router.put("/presence")
async def presence(body: Presence, req: Request):
    s = senses(req)
    if body.away is None: s.e.db.write("DELETE FROM metadata WHERE key='presence'")
    else: s.mark(body.away)
    return public(s)


@router.get("/entities")
async def entities(req: Request):
    p = req.app.state.engine.p
    if not hasattr(p, "entity_list"): return {"entities": []}
    try: rows = await p.entity_list()
    except ProviderError: raise HTTPException(502, "Нет ответа от Home Assistant") from None
    return {"entities": [r for r in rows if ENTITY.fullmatch(r["id"])][:1500]}
