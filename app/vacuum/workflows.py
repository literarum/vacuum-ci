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
from .station import normalize, busy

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
        if "recipe" in plan:
            result.update(recipe=plan["recipe"], missed=[plan["names"].get(r, r) for r in plan.get("missed") or []], notes=plan.get("notes") or [])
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

    def start_plan(self, workflow_id, name, plan, key):
        """v0.54: a ready plan (recipes.py). Called under the engine lock after every check."""
        if self.active(): raise HTTPException(409, "Another workflow is active")
        kept = self.pending_restore()
        if kept: plan["memory"] = kept; self.db.write("DELETE FROM metadata WHERE key='recipe_restore'")
        now = stamp()
        self.db.write("""INSERT INTO workflow_runs(id,workflow_id,name,plan,status,created_at,updated_at)
            VALUES(?,?,?,?,'queued',?,?)""", (key, workflow_id, name, json.dumps(plan), now, now))
        self.last_failure = None
        self.db.event("workflow", {"id": key, "status": "queued", "name": name})
        return self.public(self.active())

    # The settings a recipe changed are put back after it, also after a restart in the middle.
    def pending_restore(self):
        rows = self.db.rows("SELECT value FROM metadata WHERE key='recipe_restore'")
        try: d = json.loads(rows[0]["value"]) if rows else None
        except ValueError: d = None
        return d if isinstance(d, dict) and d else None

    async def restore_locked(self):
        memory = self.pending_restore()
        if not memory or self.active() or not self.e.online or self.e.state.get("status") not in ("idle", "docked", "returning") or self.e.station.pending() or self.e.drive.active(): return
        self.db.write("DELETE FROM metadata WHERE key='recipe_restore'")
        done, skipped = await autotune.restore(self.e, memory, "wf-restore-" + uuid.uuid4().hex[:12])
        if done or skipped: self.db.event("recipe", {"text": autotune.text(done, skipped, "Прежние настройки возвращены")})

    def save_plan(self, id, plan): self.db.write("UPDATE workflow_runs SET plan=?,updated_at=? WHERE id=?", (json.dumps(plan), stamp(), id))

    async def prepare(self, id, r, plan, step):
        """A recipe's own work before one trip: rooms with people wait, settings are sent.
        True when the trip may start now."""
        at = r["step"]; e = self.e; names = lambda ids: ", ".join("«" + plan["names"].get(x, x) + "»" for x in ids)
        busy = e.senses.busy(step["rooms"]) if plan.get("skip_busy") and step["rooms"] else []
        if busy:
            now = time.time()
            if not step.get("again"):
                free = [x for x in step["rooms"] if x not in busy]
                later = {**step, "rooms": busy, "again": now}
                if step.get("plan"): later["plan"] = [p for p in step["plan"] if p["id"] in busy]; step["plan"] = [p for p in step["plan"] if p["id"] in free]
                last = max(i for i, s in enumerate(plan["steps"]) if s["kind"] == "clean")
                plan["steps"].insert(last + 1, later); step["rooms"] = free
                plan.setdefault("notes", []).append("Занято людьми, вернусь в конце: " + names(busy))
                if not free: plan["steps"].pop(at)
                self.save_plan(id, plan); return False
            if "waiting" not in step: step["waiting"] = now; self.save_plan(id, plan)
            if now - step["waiting"] < self.BUSY_WAIT:
                self.note(id, "Жду, пока освободится " + names(busy)); return False
            plan["missed"] = (plan.get("missed") or []) + busy
            own = {p["id"]: {k: v for k, v in p.items() if k != "id"} for p in step.get("plan") or []}
            plan.setdefault("missed_how", {}).update({x: own.get(x) or {**{k: v for k, v in (step.get("settings") or {}).items()}, "mode": step.get("mode")} for x in busy})
            if step.get("plan"): step["plan"] = [p for p in step["plan"] if p["id"] not in busy]
            free = [x for x in step["rooms"] if x not in busy]
            plan.setdefault("notes", []).append("Не убрано, комната так и не освободилась: " + names(busy))
            if free: step["rooms"] = free; self.save_plan(id, plan); return False
            self.save_plan(id, plan); self.advance(id, r, plan); return False
        want = dict(step.get("settings") or {})
        if step.get("mode") is not None and "mode" not in e.caps: want["mode"] = step["mode"]
        want = {k: v for k, v in want.items() if (plan.get("applied") or {}).get(k) != v}
        if want:
            memory = plan["memory"]; done, skipped = await autotune.apply(e, want, f"wf-{id}-{at}-set", memory, owner=id)
            plan["applied"] = {**(plan.get("applied") or {}), **want}
            if skipped: plan.setdefault("notes", []).append("Робот не принял: " + ", ".join(skipped))
            self.save_plan(id, plan)
            if not self.active(): return False
        return True

    def finish(self, id, status, detail):
        rows = self.db.rows("SELECT plan FROM workflow_runs WHERE id=?", (id,))
        plan = json.loads(rows[0]["plan"]) if rows else {}
        if plan.get("memory"): self.db.write("INSERT OR REPLACE INTO metadata VALUES('recipe_restore',?)", (json.dumps(plan["memory"]),))
        if status == "completed" and plan.get("missed"):
            detail = "Закончено, но не убрано: " + ", ".join(plan["names"].get(x, x) for x in plan["missed"])
        elif status == "completed" and "recipe" in plan: detail = "Уборка закончена"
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
        if not self.e.online or self.e.station.occupied() or self.e.state.get("status") not in ("idle", "docked"):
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
    BUSY_WAIT = 1200           # a room with people is waited for 20 minutes at the end


    def tracked(self):
        """True when steps are followed by the robot's state instead of a job identity."""
        return self.e.p.name != "simulator"

    def note(self, id, text):
        """A progress line for the person, without changing the run."""
        self.db.write("UPDATE workflow_runs SET detail=?,updated_at=? WHERE id=? AND COALESCE(detail,'')<>?", (text, stamp(), id, text))

    def station_note(self, id, r, plan):
        """After a finished cleaning a refused wash or drying is said, not turned into a failed cleaning."""
        name = {"empty": "опустошение контейнера", "wash": "промывка мопов", "dry": "сушка мопов"}[plan["steps"][r["step"]]["action"]]
        plan.setdefault("notes", []).append("Станция не подтвердила: " + name); self.save_plan(id, plan); self.advance(id, r, plan)

    def advance(self, id, r, plan):
        next_step = r["step"] + 1
        self.db.write("UPDATE workflow_runs SET step=?,updated_at=? WHERE id=?", (next_step, stamp(), id))
        if next_step == len(plan["steps"]):
            self.finish(id, "completed", "Program ended; dispatched jobs confirmed, skipped instructions not executed" if r["workflow_id"].startswith("advanced-") else "All steps confirmed complete")
        else:
            self.db.write("UPDATE workflow_runs SET status='queued',job=NULL,deadline=NULL,detail='',updated_at=? WHERE id=?", (stamp(), id))

    async def tick_locked(self):
        """Called under the engine lock, after a fresh state read."""
        await self.restore_locked()
        r = self.active()
        if not r:
            self.offline_since = None
            return
        id = r["id"]
        plan = json.loads(r["plan"])
        recipe = "recipe" in plan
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
                if recipe and (not rows or rows[0]["status"]!="ended") and (not rows or rows[0]["status"] in ("uncertain","rejected","reviewed")):
                    self.station_note(id,r,plan)
                elif not rows or rows[0]["status"] in ("uncertain","rejected","reviewed"):
                    self.finish(id,"failed","Station operation not confirmed; inspect before retry")
                elif rows[0]["status"]=="ended":
                    if (state.get("status")!="docked" or busy(state)) and not recipe:
                        self.finish(id,"failed","Station or robot state changed");return
                    next_step=r["step"]+1
                    self.db.write("UPDATE workflow_runs SET step=?,status='queued',job=NULL,deadline=NULL,updated_at=? WHERE id=?",(next_step,stamp(),id))
                    if next_step==len(plan["steps"]):self.finish(id,"completed","Station and cleaning stages ended")
                return
            if (r["job"] or "").startswith("run:"):
                # Followed by the robot's state: started (seen running) → free again.
                status = state.get("status")
                if r["job"] == "run:0":
                    if status in ("cleaning", "servicing") or self.e.ran_mono > r["deadline"] - self.START_GRACE:
                        self.db.write("UPDATE workflow_runs SET job='run:1',deadline=?,detail=?,updated_at=? WHERE id=?",
                                      (time.monotonic() + self.RUN_LIMIT, "Шаг " + str(r["step"] + 1) + " из " + str(len(plan["steps"])) + ": робот убирает", stamp(), id))
                    return
                job = state.get("cleaning_job") or {}
                if job.get("phase") == "recharging":       # a recharge in the middle is not the step's own time
                    self.db.write("UPDATE workflow_runs SET deadline=? WHERE id=?", (time.monotonic() + self.RUN_LIMIT, id))
                if status in ("idle", "docked"):
                    if not job.get("open") and job.get("reason") in ("manually_stopped", "stopped"):
                        self.finish(id, "cancelled", "Уборку остановили на роботе или в ECOVACS HOME; следующие шаги отменены")
                        return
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
        if recipe and plan["steps"][r["step"]]["kind"] == "station" and state.get("status") == "docked":
            # The station of an OMNI washes and dries by itself after a cleaning: that is the wish, done.
            now = normalize(state.get("station")); action = plan["steps"][r["step"]]["action"]
            if (action, now) in (("wash", "washing"), ("wash", "drying"), ("wash", "spinDrying"), ("dry", "drying"), ("dry", "spinDrying"), ("empty", "emptying")):
                self.advance(id, r, plan); return
        step = plan["steps"][r["step"]]
        if recipe and step["kind"] == "clean" and r["step"] and normalize(state.get("station")) in ("drying", "spinDrying") and not step.get("dry_stop"):
            # Between two trips the station starts drying the mops for hours; the next trip needs them now.
            step["dry_stop"] = True; self.save_plan(id, plan)
            try: await self.e.robotside.stop_station()
            except HTTPException: pass
            state = self.e.state
        if state.get("status") not in ("idle", "docked") or (busy(state) if step.get("kind", "clean") == "clean" else state.get("station") not in (None, "idle")):
            if self.tracked() or recipe:
                self.note(id, "Жду, пока робот и станция освободятся")
            else:
                self.finish(id, "failed", "Robot busy or battery below minimum")
            return
        if (state.get("battery") or 0) < plan["min_battery"] and not (recipe and plan["steps"][r["step"]]["kind"] == "station"):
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
                if recipe: self.station_note(id,r,plan);return
                self.finish(id,"failed",str(exc.detail));return
            if result["status"]!="acknowledged":
                if recipe: self.station_note(id,r,plan);return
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
        if recipe and not await self.prepare(id, r, plan, step): return
        action = "zone" if step.get("zone") else "rooms" if step["rooms"] else "start"
        args = {"mode": step["mode"]} if step.get("mode") is not None and action != "zone" else {}
        count = (step.get("settings") or {}).get("passes")
        if action == "zone": args = {"rect": step["zone"], "count": count or 1}
        elif action == "rooms" and count: args["count"] = count
        if step.get("plan"): args["plan"] = step["plan"]
        options = state.get("mode_options")
        if options is not None and step.get("mode") is not None and step["mode"] not in options:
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
        if recipe and "mode" not in self.e.caps: args.pop("mode", None)
        elif "mode" not in self.e.caps:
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
            seen = self.e.online and self.e.state.get("status") in ("cleaning", "servicing")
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
