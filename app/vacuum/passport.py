"""Паспорт робота (v0.54): what THIS robot really does, function by function.

The same command works on one DEEBOT and is refused by another (protocol.py), and Home Assistant
reports success either way. So nothing is called «works» on the strength of a sent command. Every
function has one of these verdicts:

- verified      — a person watched the robot do it, or a read-back proved it;
- accepted      — the robot answered «ok» or was seen moving; nobody confirmed the result;
- failed        — it was tried here and the result was wrong;
- unsupported   — the firmware refused the command (20003 / 20011) or the connection has no such function;
- unknown       — never tried on this robot.

A check is always started by a person who is next to the robot; it uses the ordinary commands with the
ordinary guards, one at a time."""
import json
import time
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .commands import Command
from .providers import ProviderError

router = APIRouter(prefix="/api/passport")
TEXT = {"verified": "проверено на вашем роботе", "accepted": "робот принял, результат не подтверждён", "failed": "на вашем роботе не сработало",
        "unsupported": "не поддерживается", "unknown": "не проверено"}
# id, name, what will happen, what to look at (None: Vacuum judges by itself), needs a capability
CHECKS = (
    ("answers", "Ответы робота", "Vacuum спросит робота о его состоянии. Робот не поедет.", None, None),
    ("locate", "Поиск робота", "Робот подаст голос.", "Робот отозвался?", "locate"),
    ("room", "Уборка одной комнаты", "Робот поедет убирать самую маленькую комнату.", "Робот убирает именно эту комнату?", "rooms"),
    ("room_order", "Порядок комнат", "Робот получит две комнаты в заданном порядке.", "Он начал с первой названной комнаты?", "rooms"),
    ("zone", "Уборка зоны", "Робот уберёт квадрат 1,5 × 1,5 м вокруг места, где он стоит.", "Робот убирает только этот квадрат?", "spot"),
    ("passes", "Два прохода", "Робот уберёт маленькую комнату в два прохода.", "Робот прошёл комнату дважды?", "rooms"),
    ("room_matrix", "Свои настройки у каждой комнаты за один выезд", "Две комнаты за один выезд: первая тихо, вторая на максимальной тяге.", "Во второй комнате робот стал заметно громче?", "rooms"),
    ("empty", "Опустошение контейнера", "Станция заберёт пыль из робота (громко, несколько секунд).", "Станция опустошила контейнер?", "empty"),
    ("wash", "Промывка мопов", "Станция промоет мопы.", "Станция промыла мопы?", "wash"),
    ("dry", "Сушка мопов", "Станция включит сушку.", "Сушка включилась?", "dry"),
    ("station_stop", "Остановка сушки или промывки", "Vacuum попросит станцию прекратить то, что она делает. Сначала запустите сушку.", "Станция остановилась?", "station_stop"),
    ("robot_zones", "Запретные зоны на самом роботе", "Vacuum создаст на карте робота маленькую запретную зону у станции, прочитает её обратно и удалит. Робот не поедет.", None, None),
)
BY = {c[0]: c for c in CHECKS}
MOVES = ("room", "room_order", "zone", "passes", "room_matrix")


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    result: Literal["yes", "no", "unsure"]


class Begin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rooms: list[str] = Field(default_factory=list, max_length=2)
    beside: Literal[True]                 # «я рядом с роботом»


class Passport:
    def __init__(self, e):
        self.e = e; rows = e.db.rows("SELECT value FROM metadata WHERE key='passport'")
        try: d = json.loads(rows[0]["value"]) if rows else {}
        except ValueError: d = {}
        self.state = d if isinstance(d, dict) else {}
        self.state.setdefault("robots", {}); self.state.setdefault("active", None)

    def save(self): self.e.db.write("INSERT OR REPLACE INTO metadata VALUES('passport',?)", (json.dumps(self.state, ensure_ascii=False),))

    def robot(self): return str(getattr(self.e.p, "entity", self.e.p.name))

    def results(self): return self.state["robots"].setdefault(self.robot(), {})

    def verified(self, id): return (self.results().get(id) or {}).get("status") == "verified"

    def set(self, id, status, detail=""):
        self.results()[id] = {"status": status, "at": time.time(), "detail": detail}; self.save()

    def learn(self, id, detail):
        """Evidence that came by itself (a read-back, the robot's own report). A person's verdict stays."""
        if (self.results().get(id) or {}).get("status") not in ("verified", "failed"): self.set(id, "accepted", detail)

    def verdict(self, id, need):
        r = self.results().get(id)
        if r: return r
        if need == "station_stop": supported = "extra" in (self.e.caps or {}) or self.e.p.name == "simulator"
        else: supported = need is None or need in (self.e.caps or {})
        if self.e.caps and not supported: return {"status": "unsupported", "detail": "Это подключение не даёт такой команды", "at": None}
        kind = {"room": "rooms", "zone": "zone", "room_matrix": "matrix"}.get(id)
        d = self.e.firmware.state["dialects"].get(kind) or {}
        if d.get("ok"): return {"status": "accepted", "detail": "Робот принял команду вида " + d["form"], "at": d.get("at")}
        from .protocol import FORMS
        if kind and len(d.get("refused") or []) == len(FORMS[kind]): return {"status": "unsupported", "detail": "Прошивка отклонила все известные виды этой команды", "at": d.get("at")}
        return {"status": "unknown", "detail": "", "at": None}

    def public(self):
        rows = []
        for id, name, what, ask, need in CHECKS:
            v = self.verdict(id, need); rows.append({"id": id, "name": name, "what": what, "ask": ask, "moves": id in MOVES, **v, "text": TEXT[v["status"]]})
        job = self.results().get("job_end")
        rows.append({"id": "job_end", "name": "Конец уборки по отчёту робота", "what": "Проверяется сама при первой уборке до конца.", "ask": None, "moves": False, "passive": True,
                     **(job or {"status": "unknown", "detail": "", "at": None}), "text": TEXT[(job or {"status": "unknown"})["status"]]})
        n = sum(r["status"] == "verified" for r in rows)
        return {"checks": rows, "active": self.state["active"], "verified": n, "total": len(rows), "simulated": self.e.p.name == "simulator",
                "can_read": self.e.firmware.can_read()}

    async def begin_locked(self, id, rooms):
        e = self.e
        if id not in BY: raise HTTPException(404, "Такой проверки нет")
        if self.state["active"]: raise HTTPException(409, "Сначала ответьте на вопрос прошлой проверки")
        if id == "answers": return await self.answers()
        if id == "robot_zones": return await e.robotside.prove_zones()
        if e.workflows.active() or e.follow.busy(): raise HTTPException(409, "Another task owns the robot")
        key = "pass-" + uuid.uuid4().hex[:16]; have = [r for r in (e.map_data or {}).get("rooms") or [] if r.get("cleanable", True)]
        names = {str(r["id"]): r.get("name") or str(r["id"]) for r in have}
        need = 2 if id in ("room_order", "room_matrix") else 1 if id in ("room", "passes") else 0
        if need:
            if len(have) < need: raise HTTPException(409, "На карте робота слишком мало комнат для этой проверки")
            if not rooms: rooms = [str(r["id"]) for r in sorted(have, key=lambda r: r.get("area") or 0)[:need]]
            if len(rooms) != need or len(set(rooms)) != need or not set(rooms) <= set(names): raise HTTPException(422, "Unknown room ID")
        rev = {"revision": e.map_data["revision"]} if (e.map_data or {}).get("revision") else {}
        if id == "locate": c = Command(action="locate", key=key)
        elif id in ("room", "room_order"): c = Command(action="rooms", args={"rooms": rooms, **rev}, key=key)
        elif id == "passes": c = Command(action="rooms", args={"rooms": rooms, "count": 2, **rev}, key=key)
        elif id == "room_matrix":
            if not all(r.isdigit() for r in rooms): raise HTTPException(409, "У комнат этого подключения нет номеров робота")
            c = Command(action="rooms", args={"rooms": rooms, "plan": [{"id": rooms[0], "power": "quiet"}, {"id": rooms[1], "power": "max"}], **rev}, key=key)
        elif id == "zone": c = Command(action="spot", key=key)
        elif id == "station_stop": await e.robotside.stop_station(); c = None
        else: c = Command(action=id, key=key)
        if c:
            row = await e.run_locked(c)
            if row["status"] == "rejected":
                self.set(id, "unsupported" if "2000" in row["detail"] or "2001" in row["detail"] else "failed", row["detail"]); return self.public()
            if row["status"] == "uncertain": raise HTTPException(502, "Неизвестно, дошла ли команда: посмотрите на робота и проверьте связь")
        self.state["active"] = {"id": id, "at": time.time(), "key": key, "rooms": [names.get(r, r) for r in rooms]}; self.save()
        return self.public()

    async def answers(self):
        if not self.e.firmware.can_read():
            raise HTTPException(409, "Ответы робота читаются только через встроенный Home Assistant Vacuum")
        try: a = await self.e.firmware.ask("getWorkState", {})
        except ProviderError: a = None
        if a and a.get("code") is not None: self.set("answers", "verified", "Робот ответил" + ("" if a["code"] == 0 else f" (код ECOVACS {a['code']})"))
        else: self.set("answers", "failed", "Робот не ответил за отведённое время")
        return self.public()

    async def answer_locked(self, result):
        a = self.state["active"]
        if not a: raise HTTPException(409, "Нет проверки, которая ждёт ответа")
        id = a["id"]; self.state["active"] = None
        if result == "unsure": self.set(id, "accepted", "Результат остался неясным")
        else: self.set(id, "verified" if result == "yes" else "failed", "Подтверждено вами" if result == "yes" else "Вы ответили, что робот сделал не то")
        self.e.db.event("passport", {"result": BY[id][1] + ": " + TEXT[self.results()[id]["status"]]})
        if id in MOVES and (self.e.state or {}).get("status") in ("cleaning", "paused", "servicing"):
            try: await self.e.run_locked(Command(action="dock", key="pass-home-" + uuid.uuid4().hex[:12]))
            except HTTPException: pass
        return self.public()

    def observe(self, last):
        if last and last.get("sure") and last.get("reason") in ("finished", "finished_with_warnings"):
            visits = last["visits"]
            self.set("job_end", "verified", "Робот сам сообщил об окончании" + (f"; заездов на станцию по ходу: {visits}" if visits else ""))


def engine(req): return req.app.state.engine


@router.get("")
async def read(req: Request): return engine(req).passport.public()


@router.post("/check/{id}")
async def begin(id: str, b: Begin, req: Request):
    e = engine(req)
    async with e.lock: return await e.passport.begin_locked(id, b.rooms)


@router.post("/answer")
async def answer(b: Answer, req: Request):
    e = engine(req)
    async with e.lock: return await e.passport.answer_locked(b.result)


@router.delete("/check/{id}")
async def forget(id: str, req: Request):
    p = engine(req).passport
    if (p.state["active"] or {}).get("id") == id: p.state["active"] = None
    p.results().pop(id, None); p.save(); return p.public()
