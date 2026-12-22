"""Durable, bounded cleaning sequences.

v0.48: they run on the real robot too. The simulator reports a job identity for every cleaning, so a
step is done when that job completes. A robot connected through Home Assistant has none; there a step
is tracked the way the mission autopilot tracks a run: Vacuum sent the start, saw the robot clean
(cleaning) and then saw it free again. Between steps the program waits for the
robot to charge up to the program's minimum instead of giving up, and a short loss of connection
(up to 10 minutes) is waited out."""
import json
import time
from . import alerts, autotune
import uuid
from fastapi import HTTPException
from pydantic import BaseModel, Field, ConfigDict, model_validator
from .providers import ProviderError, stamp

class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rooms: list[str] = Field(default_factory=list, max_length=30)
    mode: int = Field(default=1, ge=0, le=3, strict=True)
    passes: int = Field(default=1, ge=1, le=10, strict=True)   # v0.48: as everywhere else, up to 10

    @model_validator(mode="after")
    def validate_rooms(self):
        if any(not 1 <= len(r) <= 80 for r in self.rooms) or len(set(self.rooms)) != len(self.rooms):
            raise ValueError("Invalid room selection")
        return self

class WorkflowSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    steps: list[Step] = Field(min_length=1, max_length=8)
    min_battery: int = Field(default=30, ge=20, le=100, strict=True)

class Launch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=8, max_length=48, pattern=r"^[a-zA-Z0-9_-]+$")

class WorkflowManager:
    def __init__(self, engine, command):
        self.e = engine
        self.db = engine.db
        self.command = command
        self.last_failure = None

    def active(self):
        rows = self.db.rows("SELECT * FROM workflow_runs WHERE status IN ('queued','waiting')")
        return rows[0] if rows else None

    @staticmethod
    def public(row):
        result = dict(row)
        plan = json.loads(result.pop("plan"))
        result["total_steps"] = len(plan["steps"])
        if row["status"] in ("queued", "waiting") and row["step"] < result["total_steps"]:
            step = plan["steps"][row["step"]]
            result["kind"] = step.get("kind", "clean")
            result["awaiting_start"] = row["job"] == "run:0"
        result.pop("deadline", None)
        result.pop("job", None)
        return result

    def list(self):
        return [dict(id=r["id"], **json.loads(r["data"])) for r in self.db.rows("SELECT * FROM workflows ORDER BY name,id")]

    def runs(self):
        return [self.public(r) for r in self.db.rows("SELECT * FROM workflow_runs ORDER BY created_at DESC LIMIT 100")]

    def create(self, spec):
        id = uuid.uuid4().hex
        self.db.write("INSERT INTO workflows VALUES(?,?,?)", (id, spec.name, spec.model_dump_json()))
        return {"id": id}

    def delete(self, id):
        active = self.active()
        if active and active["workflow_id"] == id:
            raise HTTPException(409, "Workflow is running")
        if not self.db.rows("SELECT id FROM workflows WHERE id=?", (id,)):
            raise HTTPException(404, "Workflow not found")
        self.db.write("DELETE FROM workflows WHERE id=?", (id,))
        return {"ok": True}

    def finish(self, id, status, detail):
        self.db.write("UPDATE workflow_runs SET status=?,detail=?,updated_at=? WHERE id=?", (status, detail, stamp(), id))
        self.last_failure = {"id": id, "detail": detail} if status == "failed" else None
        self.db.event("workflow", {"id": id, "status": status, "detail": detail})

    def cancel(self, id):
        rows = self.db.rows("SELECT * FROM workflow_runs WHERE id=?", (id,))
        if not rows:
            raise HTTPException(404, "Run not found")
        if rows[0]["status"] in ("queued", "waiting"):
            self.finish(id, "cancelled", "Future steps cancelled; use Stop to stop current cleaning")
        return self.public(self.db.rows("SELECT * FROM workflow_runs WHERE id=?", (id,))[0])

    async def validate_cleaning(self, steps):
        options = self.e.state.get("mode_options")
        if options is not None and any(step.mode not in options for step in steps):
            raise HTTPException(409, "Программа содержит недоступный режим уборки. Измените режим в настройках программы.")
        selected = {room for step in steps for room in step.rooms}
        if not selected:
            return None
        if "rooms" not in self.e.caps:
            raise HTTPException(409, "Room cleaning unavailable for this robot")
        rooms = await self.e.p.map()
        if not selected <= {room["id"] for room in rooms["rooms"]}:
            raise HTTPException(422, "Workflow contains unknown rooms")
        if not self.valid_rooms(rooms, selected):
            raise HTTPException(409, "Проверьте карту и доступность выбранных комнат.")
        return self.map_binding(rooms)

    @staticmethod
    def map_binding(rooms):
        return {key: rooms.get(key) for key in ("revision", "source_frame")}

    @staticmethod
    def valid_rooms(rooms, selected):
        return not rooms.get("stale") and set(selected) <= {
            room["id"] for room in rooms["rooms"] if room.get("cleanable", True)
        }

    async def launch_locked(self, id, key):
        rows = self.db.rows("SELECT * FROM workflow_runs WHERE id=?", (key,))
        if rows:
            if rows[0]["workflow_id"] != id:
                raise HTTPException(409, "Launch key reused")
            return self.public(rows[0])
        if self.active():
            raise HTTPException(409, "Another workflow is active")
        rows = self.db.rows("SELECT * FROM workflows WHERE id=?", (id,))
        if not rows:
            raise HTTPException(404, "Workflow not found")
        spec = WorkflowSpec.model_validate_json(rows[0]["data"])
        await self.e.refresh(force=True)
        if not self.e.online or self.e.station.active() or self.e.state.get("station") not in (None,"idle") or self.e.state.get("status") not in ("idle", "docked"):
            raise HTTPException(409, "Robot not available or idle")
        if (self.e.state.get("battery") or 0) < spec.min_battery:
            raise HTTPException(409, "Battery below workflow minimum")
        binding = await self.validate_cleaning(spec.steps)
        plan = {"room_map": binding, "min_battery": spec.min_battery, "steps": [
            {"rooms": s.rooms, "mode": s.mode}
            for s in spec.steps for _ in range(s.passes)]}
        now = stamp()
        self.db.write("""INSERT INTO workflow_runs(id,workflow_id,name,plan,status,created_at,updated_at)
            VALUES(?,?,?,?,'queued',?,?)""", (key, id, spec.name, json.dumps(plan), now, now))
        self.last_failure = None
        self.db.event("workflow", {"id": key, "status": "queued"})
        return self.public(self.active())

    # v0.48: limits for a robot whose cleaning is tracked by its state (no job identity).
    START_GRACE = 180          # the robot must be seen cleaning within 3 minutes of the command
    RUN_LIMIT = 4 * 3600       # one step longer than 4 hours: something is wrong
    CHARGE_LIMIT = 6 * 3600    # waiting for the charge between steps
    OFFLINE_LIMIT = 600        # a lost connection is waited out for 10 minutes


    def tracked(self):
        """True when steps are followed by the robot's state instead of a job identity."""
        return self.e.p.name != "simulator"

    def note(self, id, text):
        """A progress line for the person, without changing the run."""
        self.db.write("UPDATE workflow_runs SET detail=?,updated_at=? WHERE id=? AND COALESCE(detail,'')<>?", (text, stamp(), id, text))

    def advance(self, id, r, plan):
        next_step = r["step"] + 1
        self.db.write("UPDATE workflow_runs SET step=?,updated_at=? WHERE id=?", (next_step, stamp(), id))
        if next_step == len(plan["steps"]):
            self.finish(id, "completed", "Program ended; dispatched jobs confirmed, skipped instructions not executed" if r["workflow_id"].startswith("advanced-") else "All steps confirmed complete")
        else:
            self.db.write("UPDATE workflow_runs SET status='queued',job=NULL,deadline=NULL,detail='',updated_at=? WHERE id=?", (stamp(), id))

    async def tick_locked(self):
        """Called under the engine lock, after a fresh state read."""
        r = self.active()
        if not r:
            self.offline_since = None
            return
        id = r["id"]
        plan = json.loads(r["plan"])
        state = self.e.state
        if not self.e.online:
            since = getattr(self, "offline_since", None) or time.monotonic()
            self.offline_since = since
            if time.monotonic() - since > self.OFFLINE_LIMIT:
                self.finish(id, "failed", "Нет связи с роботом больше 10 минут; следующие шаги не выполняются")
            else:
                self.note(id, "Нет связи с роботом — жду восстановления")
            return
        self.offline_since = None
        if state.get("status") == "error" or alerts.describe(state.get("error")):
            self.finish(id, "failed", "Робот сообщил об ошибке. Следующие шаги отменены.")
            return
        if r["status"] == "waiting":
            if time.monotonic() >= r["deadline"]:
                seen = (r["job"] or "").startswith("run:1")
                self.finish(id, "failed", ("Шаг идёт дольше 4 часов; проверьте робота" if seen else "Робот не начал уборку за 3 минуты после команды") if (r["job"] or "").startswith("run:") else "Step timed out; inspect robot")
                return
            if plan["steps"][r["step"]].get("kind")=="station":
                rows=self.db.rows("SELECT status FROM station_operations WHERE key=?",(r["job"],))
                if not rows or rows[0]["status"] in ("uncertain","rejected","reviewed"):
                    self.finish(id,"failed","Station operation not confirmed; inspect before retry")
                elif rows[0]["status"]=="ended":
                    if state.get("status")!="docked" or state.get("station")!="idle":
                        self.finish(id,"failed","Station or robot state changed");return
                    next_step=r["step"]+1
                    self.db.write("UPDATE workflow_runs SET step=?,status='queued',job=NULL,deadline=NULL,updated_at=? WHERE id=?",(next_step,stamp(),id))
                    if next_step==len(plan["steps"]):self.finish(id,"completed","Station and cleaning stages ended")
                return
            if (r["job"] or "").startswith("run:"):
                # Followed by the robot's state: started (seen running) → free again.
                status = state.get("status")
                if r["job"] == "run:0":
                    if status == "cleaning":
                        self.db.write("UPDATE workflow_runs SET job='run:1',deadline=?,detail=?,updated_at=? WHERE id=?",
                                      (time.monotonic() + self.RUN_LIMIT, "Шаг " + str(r["step"] + 1) + " из " + str(len(plan["steps"])) + ": робот убирает", stamp(), id))
                    return
                if status in ("idle", "docked"):
                    if state.get("completion") not in (None, "", "workComplete"):
                        # Came back early (usually to recharge); ECOVACS continues by itself.
                        self.note(id, "Робот вернулся раньше времени (" + str(state.get("completion")) + ") — жду, обычно он продолжает сам")
                        return
                    self.advance(id, r, plan)
                return
            if state.get("job") != r["job"]:
                self.finish(id, "failed", "Job identity changed; no more steps")
                return
            if state.get("completion") == "workComplete" and state.get("status") == "docked":
                self.advance(id, r, plan)
                return
            if state.get("status") not in ("cleaning", "paused") or state.get("completion"):
                self.finish(id, "failed", "Step stopped or incomplete; no more steps")
            return
        if state.get("status") not in ("idle", "docked") or state.get("station") not in (None, "idle"):
            if self.tracked():
                self.note(id, "Жду, пока робот и станция освободятся")
            else:
                self.finish(id, "failed", "Robot busy or battery below minimum")
            return
        if (state.get("battery") or 0) < plan["min_battery"]:
            # v0.48: the robot charges on the station; the program goes on once it is charged enough.
            since = getattr(self, "charge_since", {}).get(id)
            if since is None:
                self.charge_since = {id: time.monotonic()}; since = self.charge_since[id]
            if time.monotonic() - since > self.CHARGE_LIMIT:
                self.finish(id, "failed", "Заряд не дошёл до " + str(plan["min_battery"]) + "% за 6 часов")
            else:
                self.note(id, "Робот заряжается до " + str(plan["min_battery"]) + "% — продолжу сам")
            return
        if getattr(self, "charge_since", None): self.charge_since.pop(id, None)
        step = plan["steps"][r["step"]]
        kind=step.get("kind","clean")
        if kind=="station":
            # v0.48: the station reports the operation's end by itself (station.observe), real or simulated.
            action=step["action"]; key=f"wf-{id}-{r['step']}"
            try:
                result=await self.e.run_locked(self.command(action="extra" if action=="clean_base" else action,args={"control":"clean_base"} if action=="clean_base" else {},key=key),owner=id)
            except HTTPException as exc:
                self.finish(id,"failed",str(exc.detail));return
            if result["status"]!="acknowledged":
                self.finish(id,"failed","Station command not accepted");return
            self.db.write("UPDATE workflow_runs SET status='waiting',job=?,deadline=?,updated_at=? WHERE id=?",(key,time.monotonic()+600,stamp(),id))
            return
        if kind!="clean":
            # Forward-only control flow. Wait remains queued to retain exclusive ownership.
            if kind=="wait" and r["deadline"] is None:
                self.db.write("UPDATE workflow_runs SET deadline=?,updated_at=? WHERE id=?",(time.monotonic()+step["seconds"],stamp(),id))
                return
            if kind=="wait" and time.monotonic()<r["deadline"]: return
            if kind=="if_battery":
                battery=state.get("battery")
                if battery is None:
                    self.finish(id,"failed","Battery unknown; branch not evaluated");return
                target=r["step"]+1 if battery>=step["at_least"] else step["target"]
            elif kind=="skip": target=step["target"]
            elif kind=="wait": target=r["step"]+1
            else:
                self.finish(id,"failed","Unknown instruction");return
            if not r["step"]<target<=len(plan["steps"]):
                self.finish(id,"failed","Invalid forward branch");return
            self.db.write("UPDATE workflow_runs SET step=?,deadline=NULL,updated_at=? WHERE id=?",(target,stamp(),id))
            self.db.event("workflow",{"id":id,"status":"advanced","kind":kind,"step":target})
            if target==len(plan["steps"]): self.finish(id,"completed","Program instructions complete; skipped steps were not executed")
            return
        action = "rooms" if step["rooms"] else "start"
        args = {"mode": step["mode"]}
        options = state.get("mode_options")
        if options is not None and step["mode"] not in options:
            self.finish(id, "failed", "Режим уборки больше недоступен. Проверьте программу.")
            return
        if step["rooms"]:
            try:
                rooms = await self.e.p.map()
            except ProviderError:
                self.finish(id, "failed", "Не удалось проверить карту. Следующие шаги отменены.")
                return
            if plan.get("room_map") != self.map_binding(rooms) or not self.valid_rooms(rooms, step["rooms"]):
                self.finish(id, "failed", "Карта изменилась. Проверьте комнаты перед повторным запуском.")
                return
            args["rooms"] = step["rooms"]
            if self.tracked():
                args["revision"] = rooms.get("revision")
        if "mode" not in self.e.caps:
            # v0.48: a robot without a work-mode argument gets the mode as a setting first (the same
            # path missions use); a robot that has no such setting cleans in its current mode.
            args.pop("mode")
            if r["step"] == 0 or plan["steps"][r["step"] - 1].get("mode") != step["mode"]:
                await autotune.apply(self.e, {"mode": step["mode"]}, f"wf-{id}-{r['step']}-mode", {}, owner=id)
        # Persist the command key before dispatch. Restart always interrupts the run.
        try:
            result = await self.e.run_locked(self.command(action=action, args=args, key=f"wf-{id}-{r['step']}"), owner=id,min_battery=plan["min_battery"])
        except HTTPException as exc:
            self.finish(id, "failed", str(exc.detail))
            return
        if self.tracked():
            if result["status"] not in ("acknowledged", "verified"):
                self.finish(id, "failed", "Робот не принял команду; проверьте его перед повтором")
                return
            seen = self.e.online and self.e.state.get("status") == "cleaning"
            self.db.write("""UPDATE workflow_runs SET status='waiting',job=?,deadline=?,detail=?,updated_at=? WHERE id=?""",
                ("run:1" if seen else "run:0", time.monotonic() + (self.RUN_LIMIT if seen else self.START_GRACE),
                 "Шаг " + str(r["step"] + 1) + " из " + str(len(plan["steps"])) + (": робот убирает" if seen else ": жду начала уборки"), stamp(), id))
            return
        current = self.e.state
        if result["status"] != "acknowledged" or not self.e.online or current.get("status") != "cleaning" or not current.get("job") or current.get("job") == state.get("job"):
            self.finish(id, "failed", "Start not confirmed; inspect robot before retry")
            return
        self.db.write("""UPDATE workflow_runs SET status='waiting',job=?,deadline=?,updated_at=? WHERE id=?""",
            (current["job"], time.monotonic()+600, stamp(), id))
