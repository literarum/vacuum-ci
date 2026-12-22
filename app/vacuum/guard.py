"""«Переговоры» (v0.42): a robot that keeps rubbing in one place is stopped and asks the person.

The firmware handles obstacles, bumps and thresholds by itself — Vacuum never interferes with that.
What it adds: when the robot cleans but stays within a small circle for much longer than any normal
manoeuvre (it is grinding along a wall, a chair, a curtain, a cable), or the robot keeps reporting
«Obstacle detected» (2036) many times in a short while, Vacuum pauses it and asks:

  «Продолжить» · «Мягче у стен» (edge treatment off for the rest of this clean, then resume) ·
  «На станцию».

No answer within the chosen time → the chosen default (soften / dock / wait). The same spot is not
asked about again for 10 minutes. A person who resumes the robot themselves answers the question.
Errors the robot stops on by itself (stuck 105, bumper 111, wheel 102/204...) are already alerts with
what to do; Vacuum does not press on with those.

Signals are the robot's own position (getPos, sampled by coverage.Recorder every 2-5 s) and its own
codes; nothing is guessed. A robot standing at its station (mid-clean mop wash) is never «stuck».
"""
import math
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from . import autotune
from .commands import Command
from .tuning import load

router = APIRouter(prefix="/api/guard")
WINDOW = {1: 150, 2: 90, 3: 45}     # seconds within RADIUS before asking (sensitivity 1..3; 0 = off)
RADIUS = 400                        # mm
OBSTACLES = {1: 8, 2: 5, 3: 3}      # «Obstacle detected» reports within OBSTACLE_WINDOW
OBSTACLE_WINDOW = 120
COOLDOWN = 600
STATION_RADIUS = 700                # mm around the charger: mop washing, not trouble
SENS = {0: "выключено", 1: "спокойно", 2: "обычно", 3: "чутко"}


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Literal["continue", "soften", "dock"]


class Guard:
    def __init__(self, e, clock=time.time):
        self.e = e; self.clock = clock
        self.question = None; self.last = None; self.quiet = []    # [(t, x, y)] spots asked about
        self.obstacles = []; self.last_code = None; self.memory = {}; self.softened = False

    def public(self):
        q = self.question
        if not q: return {"question": None, "last": self.last}
        return {"question": {k: q[k] for k in ("id", "text", "reason", "at", "deadline", "default")} | {
            "in_s": max(0, round(q["deadline"] - self.clock()))}, "last": self.last}

    # ---- observation ----
    def struggling(self, t):
        """(reason text, x, y) or None."""
        e = self.e; run = e.coverage.run; now = self.clock()
        win = WINDOW.get(t.guard)
        if not win or not run: return None
        rows = e.db.rows("SELECT t,x,y FROM pose_track WHERE run=? AND t>=? ORDER BY t", (run, now - win))
        first = e.db.rows("SELECT MIN(t) AS t FROM pose_track WHERE run=?", (run,))[0]["t"]
        if len(rows) < 6 or first is None or first > now - win: return None
        cx = sum(r["x"] for r in rows) / len(rows); cy = sum(r["y"] for r in rows) / len(rows)
        if max(math.dist((r["x"], r["y"]), (cx, cy)) for r in rows) > RADIUS: return None
        if self.near_station(cx, cy) or self.recent(cx, cy, now): return None
        return ("Робот " + str(round(win)) + " с не может выбраться с одного места (в круге " + str(RADIUS // 10) + " см)" +
                self.room(cx, cy) + ": похоже, трётся о стену, мебель или штору.", cx, cy)

    def near_station(self, x, y):
        m = self.e.map_data or {}
        ch = (m.get("raw_positions") or {}).get("charger")
        if ch: return math.dist(ch, (x, y)) < STATION_RADIUS
        if m.get("simulated") and m.get("dock"): return math.dist((m["dock"][0] * 20, m["dock"][1] * 20), (x, y)) < STATION_RADIUS
        return False

    def recent(self, x, y, now):
        self.quiet = [q for q in self.quiet if now - q[0] < COOLDOWN]
        return any(math.dist((qx, qy), (x, y)) < 2 * RADIUS for _, qx, qy in self.quiet)

    def room(self, x, y):
        try:
            from . import survey
            m = self.e.map_data or {}; sc = survey.scale_for("robot_raw" if not m.get("simulated") else "sim_mm", m)
            if not sc: return ""
            r = survey.room_at(survey.rooms_of(m), x / sc[0], y / sc[0], 0)
            return " — " + r["name"] if r and r.get("name") else ""
        except Exception:
            return ""

    def obstacle_storm(self, t, code):
        now = self.clock()
        if code == "2036" and self.last_code != "2036": self.obstacles.append(now)
        self.last_code = code
        self.obstacles = [x for x in self.obstacles if now - x < OBSTACLE_WINDOW]
        n = OBSTACLES.get(t.guard)
        return bool(n and len(self.obstacles) >= n)

    # ---- the cycle ----
    async def tick_locked(self):
        e = self.e; st = e.state or {}; status = st.get("status"); now = self.clock(); t = load(e.db)
        code = "".join(ch for ch in str(st.get("error") or "").split()[0] if ch.isdigit()) if st.get("error") else ""
        if self.question:
            q = self.question
            if status == "paused": q["seen_paused"] = True
            if status == "cleaning" and q.get("paused_by_me") and q.get("seen_paused"):
                return self.resolve("Робот продолжил работу — вопрос снят.", by="person")
            if status in ("docked", "returning") or status not in ("paused", "cleaning", "idle"):
                return self.resolve("Уборка закончилась — вопрос снят.", by="robot")
            if now >= q["deadline"] and q["default"] != "wait":
                return await self.answer_locked(q["default"], by="timeout")
            return
        if status != "cleaning":
            if status in ("docked", "idle") and self.softened: await self.restore()
            self.obstacles = [] if status in ("docked", "idle") else self.obstacles
            return
        if not t.guard or e.drive.active() or (st.get("station") not in (None, "idle")): return
        storm = self.obstacle_storm(t, code)
        hit = self.struggling(t)
        if not hit and not storm: return
        if storm and not hit:
            hit = ("Робот " + str(len(self.obstacles)) + " раз за 2 минуты сообщил о препятствии" + ": похоже, не может объехать что-то.", None, None)
        await self.ask(hit, t)

    async def ask(self, hit, t):
        e = self.e; text, x, y = hit; now = self.clock()
        if x is not None: self.quiet.append((now, x, y))
        self.obstacles = []
        try:
            row = await e.run_locked(Command(action="pause", key="guard-pause-" + str(int(now * 1000))))
            paused = row["status"] in ("acknowledged", "verified")
        except HTTPException:
            paused = False
        default = t.guard_default
        self.question = {"id": str(int(now)), "at": now, "deadline": now + t.guard_timeout_min * 60, "default": default,
                         "reason": text, "paused_by_me": paused, "text": text + (" Робот на паузе." if paused else " Поставить на паузу не удалось.") +
                         " Что делать? Без ответа через " + str(t.guard_timeout_min) + " мин: " +
                         {"soften": "мягче у стен и продолжить", "dock": "на станцию", "wait": "ждать вас"}[default] + "."}
        e.db.event("guard", {"text": text, "paused": paused})
        e.alerts.raise_("guard:ask", "Робот просит помощи", self.question["text"], level="warning", actions=["continue", "soften", "dock"])

    async def answer_locked(self, choice, by="person"):
        e = self.e; q = self.question
        if not q: raise HTTPException(409, "Вопроса нет")
        stamp = str(int(self.clock() * 1000))
        if choice == "dock":
            await self._send("dock", {}, "guard-dock-" + stamp)
            text = "Робот отправлен на станцию."
        else:
            if choice == "soften":
                done, skipped = await self.soften()
                text = "Мягче у стен до конца этой уборки (" + (", ".join(done) if done else "края и так не обрабатывались") + "), продолжаем."
            else:
                text = "Продолжаем: это место не будет беспокоить 10 минут."
            if (e.state or {}).get("status") == "paused": await self._send("resume", {}, "guard-resume-" + stamp)
        return self.resolve(("Без ответа: " if by == "timeout" else "") + text, by=by)

    async def soften(self):
        """Edge treatment off for the rest of this clean; put back when the robot is home."""
        e = self.e; done = []; skipped = []
        from .mopcare import controls
        ctl = await controls(e)
        for i, (k, label) in enumerate((("border_spin", "обработка краёв"), ("mop_expand", "моп у плинтусов"))):
            d = ctl.get(k)
            if not d or d.get("kind") != "switch" or d.get("value") is False: continue
            if d.get("value") is not None: self.memory.setdefault("extra:" + k, d["value"])
            ok = await self._send("extra", {"control": k, "value": False}, "guard-soft-" + str(int(self.clock() * 1000)) + "-" + str(i))
            (done if ok else skipped).append(label)
        self.softened = self.softened or bool(done)
        return done, skipped

    async def restore(self):
        if self.memory:
            if self.e.drive.active(): return            # retried on the next cycle
            done, skipped = await autotune.restore(self.e, self.memory, "guard-restore-" + str(int(self.clock() * 1000)))
            if [x for x in skipped if " — " not in x]: return
            self.e.db.event("guard", {"text": "Обработка краёв возвращена к вашим настройкам."})
        self.memory = {}; self.softened = False

    async def _send(self, action, args, key):
        try:
            row = await self.e.run_locked(Command(action=action, args=args, key=key))
            return row["status"] in ("acknowledged", "verified")
        except HTTPException:
            return False

    def resolve(self, text, by):
        q = self.question; self.question = None
        self.e.alerts.clear("guard:ask")
        self.last = {"at": self.clock(), "reason": q["reason"] if q else None, "result": text, "by": by}
        self.e.db.event("guard", {"text": text, "by": by})
        return self.last


@router.get("")
async def read(req: Request):
    return req.app.state.engine.guard.public()


@router.post("/answer")
async def answer(body: Answer, req: Request):
    e = req.app.state.engine
    async with e.lock:
        return await e.guard.answer_locked(body.choice)
