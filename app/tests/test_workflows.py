import asyncio
import time
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from vacuum.app import create_app, Store, Engine, Command
from vacuum.providers import Simulator
from vacuum.workflows import WorkflowSpec

H = {"X-Vacuum-Client": "1"}

async def setup(tmp_path, provider=None, steps=None, min_battery=30):
    p = provider or Simulator()
    db = Store(str(tmp_path/"db"),p.name)
    e = Engine(p,db)
    spec = WorkflowSpec(name="Test",steps=steps or [{"rooms":["kitchen"],"mode":1,"passes":2}],min_battery=min_battery)
    id = e.workflows.create(spec)["id"]
    return p,db,e,id

async def tick(e):
    async with e.lock:
        await e.refresh(force=True)
        await e.workflows.tick_locked()

@pytest.mark.parametrize("same_timestamp",[False,True])
def test_sequence_two_passes(tmp_path,monkeypatch,same_timestamp):
    if same_timestamp:
        # Two commands can share a clock tick even though they are distinct jobs.
        monkeypatch.setattr(time,"time_ns",lambda:1700000000000000000)
    async def go():
        p,db,e,id=await setup(tmp_path)
        r=await e.workflows.launch_locked(id,"launch-123")
        assert r["total_steps"]==2 and r["status"]=="queued"
        await tick(e)
        assert e.workflows.active()["status"]=="waiting"
        first=p.job
        await tick(e)
        assert len(db.rows("SELECT * FROM commands"))==1
        p.last-=30
        await tick(e)
        assert e.workflows.active()["step"]==1
        await tick(e)
        assert p.job!=first and e.workflows.active()["status"]=="waiting"
        p.last-=30
        await tick(e)
        assert e.workflows.active() is None
        r=e.workflows.runs()[0]
        assert r["step"]==r["total_steps"]==2 and r["status"]=="completed"
        assert len(db.rows("SELECT * FROM commands"))==2
        db.db.close()
    asyncio.run(go())

def test_cancel_does_not_stop_current(tmp_path):
    async def go():
        p,db,e,id=await setup(tmp_path)
        await e.workflows.launch_locked(id,"launch-123");await tick(e)
        r=e.workflows.cancel("launch-123")
        assert r["status"]=="cancelled" and p.state["status"]=="cleaning"
        p.last-=30;await tick(e);await tick(e)
        assert len(db.rows("SELECT * FROM commands"))==1
        db.db.close()
    asyncio.run(go())

def test_manual_stop_and_conflict(tmp_path):
    async def go():
        p,db,e,id=await setup(tmp_path)
        await e.workflows.launch_locked(id,"launch-123");await tick(e)
        with pytest.raises(HTTPException) as exc: await e.run(Command(action="power",args={"value":"max"}))
        assert exc.value.status_code==409
        assert (await e.run(Command(action="stop")))["status"]=="acknowledged"
        assert e.workflows.runs()[0]["status"]=="cancelled"
        assert p.state["status"]=="idle"
        db.db.close()
    asyncio.run(go())

def test_job_replaced(tmp_path):
    async def go():
        p,db,e,id=await setup(tmp_path)
        await e.workflows.launch_locked(id,"launch-123");await tick(e)
        p.job="external"
        await tick(e)
        assert e.workflows.runs()[0]["status"]=="failed"
        assert len(db.rows("SELECT * FROM commands"))==1
        db.db.close()
    asyncio.run(go())

def test_low_battery_next_step_waits_for_charge(tmp_path):
    """v0.48: between steps the program waits for the charge instead of giving up."""
    async def go():
        p,db,e,id=await setup(tmp_path,min_battery=80)
        await e.workflows.launch_locked(id,"launch-123");await tick(e)
        p.state["battery"]=55;p.last-=30;await tick(e);await tick(e)
        run=e.workflows.runs()[0]
        assert run["status"]=="queued" and "заряжается до 80%" in run["detail"], run
        assert len(db.rows("SELECT * FROM commands"))==1
        p.state["battery"]=95;await tick(e)
        assert len(db.rows("SELECT * FROM commands"))==2 and e.workflows.active()["status"]=="waiting"
        db.db.close()
    asyncio.run(go())

def test_restart_never_resumes(tmp_path):
    async def go():
        p,db,e,id=await setup(tmp_path)
        await e.workflows.launch_locked(id,"launch-123");await tick(e);db.db.close()
        db2=Store(str(tmp_path/"db"),"simulator");e2=Engine(Simulator(),db2)
        await tick(e2)
        assert e2.workflows.runs()[0]["status"]=="interrupted"
        assert len(db2.rows("SELECT * FROM commands"))==1
        db2.db.close()
    asyncio.run(go())

class Real(Simulator):
    """A robot like the T30C through Home Assistant: no job identity, no work-mode argument."""
    name="home_assistant"
    async def capabilities(self):
        caps=await super().capabilities(); caps.pop("mode",None); return caps
    async def state(self):
        return {**(await super().state()),"job":None}

@pytest.mark.parametrize("no_error", [None, "0", "100", "no_error"])
def test_real_robot_runs_steps_tracked_by_its_state(tmp_path, no_error):
    """v0.48: programs run on a real robot: started → seen cleaning → free again → next step."""
    async def go():
        p,db,e,id=await setup(tmp_path,Real(),steps=[{"rooms":["kitchen"],"mode":2,"passes":2}])
        r=await e.workflows.launch_locked(id,"launch-123")
        assert r["status"]=="queued"
        await tick(e)
        run=e.workflows.active(); assert run["status"]=="waiting" and run["job"] in ("run:0","run:1"), run
        p.state["error"] = no_error
        cmds=db.rows("SELECT action,args FROM commands ORDER BY at")
        rooms=[c for c in cmds if c["action"]=="rooms"]
        assert len(rooms)==1 and '"revision"' in rooms[0]["args"] and '"mode"' not in rooms[0]["args"], cmds
        assert any(c["action"]=="extra" and "work_mode" in c["args"] for c in cmds), cmds   # mode set as a setting first
        await tick(e); assert e.workflows.active()["job"]=="run:1"
        p.last-=30; await tick(e)                       # the robot finished and docked
        assert e.workflows.active()["step"]==1
        await tick(e); assert e.workflows.active()["status"]=="waiting"
        p.last-=30; await tick(e)
        assert e.workflows.active() is None and e.workflows.runs()[0]["status"]=="completed"
        assert len([c for c in db.rows("SELECT action FROM commands") if c["action"]=="rooms"])==2
        db.db.close()
    asyncio.run(go())

def test_real_robot_that_never_starts_stops_the_program(tmp_path):
    async def go():
        p,db,e,id=await setup(tmp_path,Real())
        await e.workflows.launch_locked(id,"launch-123")
        await tick(e)
        p.state.update(status="docked",station="idle",completion=None); p.started=None
        db.write("UPDATE workflow_runs SET job='run:0',deadline=? WHERE id=?",(time.monotonic()-1,"launch-123"))
        await tick(e)
        run=e.workflows.runs()[0]
        assert run["status"]=="failed" and "не начал уборку" in run["detail"], run
        db.db.close()
    asyncio.run(go())

def test_workflow_api(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        route="/api/workflows"
        spec={"name":"test","steps":[{"rooms":["kitchen"],"passes":2}],"min_battery":30}
        assert c.post(route,json=spec).status_code==403
        assert c.post(route,headers=H,json={**spec,"steps":[]}).status_code==422
        assert c.post(route,headers=H,json={**spec,"steps":[{"passes":11}]}).status_code==422
        assert c.post(route,headers=H,json={**spec,"steps":[{"rooms":["kitchen","kitchen"]}]}).status_code==422
        id=c.post(route,headers=H,json=spec).json()["id"]
        assert c.get(route).json()[0]["id"]==id
        url=route+"/"+id+"/start"
        r=c.post(url,headers=H,json={"key":"test-key-1"});assert r.status_code==200
        assert c.post(url,headers=H,json={"key":"test-key-1"}).json()==r.json()
        assert c.post(url,headers=H,json={"key":"test-key-2"}).status_code==409
        assert c.delete(route+"/"+id,headers=H).status_code==409
        assert c.post("/api/workflow-runs/test-key-1/cancel",headers=H).json()["status"]=="cancelled"
        assert c.delete(route+"/"+id,headers=H).status_code==200

def test_unknown_room(tmp_path):
    async def go():
        p,db,e,id=await setup(tmp_path,steps=[{"rooms":["unknown"]}])
        with pytest.raises(HTTPException) as exc: await e.workflows.launch_locked(id,"launch-123")
        assert exc.value.status_code==422
        assert e.workflows.active() is None
        db.db.close()
    asyncio.run(go())

def test_paused_does_not_advance(tmp_path):
    async def go():
        p,db,e,id=await setup(tmp_path)
        await e.workflows.launch_locked(id,"launch-123");await tick(e)
        await e.run(Command(action="pause"));p.last-=100;await tick(e)
        assert e.workflows.active()["step"]==0 and p.state["status"]=="paused"
        await e.run(Command(action="resume"));await tick(e)
        assert e.workflows.active()["status"]=="waiting"
        db.db.close()
    asyncio.run(go())

def test_timeout_no_retry(tmp_path):
    async def go():
        p,db,e,id=await setup(tmp_path)
        await e.workflows.launch_locked(id,"launch-123");await tick(e)
        db.write("UPDATE workflow_runs SET deadline=? WHERE id=?",(time.monotonic()-1,"launch-123"))
        await tick(e);await tick(e)
        assert e.workflows.runs()[0]["status"]=="failed"
        assert len(db.rows("SELECT * FROM commands"))==1
        db.db.close()
    asyncio.run(go())

def test_schedule_does_not_race_queued_workflow(tmp_path):
    from datetime import datetime,timezone
    async def go():
        p,db,e,id=await setup(tmp_path)
        await e.workflows.launch_locked(id,"launch-123")
        db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("test","Test","09:30",20,1))
        await e.tick_schedules(datetime(2026,11,28,9,30,tzinfo=timezone.utc))
        assert not db.rows("SELECT * FROM commands")
        assert db.rows("SELECT last_day FROM schedules")[0]["last_day"]=="2026-11-28"
        assert e.workflows.active()["status"]=="queued"
        db.db.close()
    asyncio.run(go())


@pytest.mark.parametrize("status", ["returning", "moving", "paused"])
def test_motion_alone_never_confirms_cleaning(tmp_path, status):
    class NoClean(Real):
        async def execute(self, action, args):
            if action == "rooms":
                self.state["status"] = status
                return {"accepted": True}
            return await super().execute(action, args)

    async def go():
        p, db, e, id = await setup(tmp_path, NoClean())
        await e.workflows.launch_locked(id, "motion-123")
        await tick(e)
        await tick(e)
        p.state.update(status="docked", completion=None)
        await tick(e)
        run = e.workflows.active()
        assert run["step"] == 0 and run["job"] == "run:0"
        assert len(db.rows("SELECT * FROM commands WHERE action='rooms'")) == 1
        db.db.close()
    asyncio.run(go())


def test_docked_error_stops_next_pass(tmp_path):
    async def go():
        p, db, e, id = await setup(tmp_path, Real())
        await e.workflows.launch_locked(id, "fault-123")
        await tick(e)
        await tick(e)
        p.started = None
        p.state.update(status="docked", error="brush", completion=None)
        await tick(e)
        assert e.workflows.runs()[0]["status"] == "failed"
        db.db.close()
    asyncio.run(go())


def test_workflow_screen_and_unsupported_mode(tmp_path):
    p = Simulator()
    p.state["mode_options"] = [1, 2]
    with TestClient(create_app(p, str(tmp_path/"db"), token="", background=False)) as client:
        def launch(mode):
            body = {"name": "Кухня", "steps": [{"mode": mode, "passes": 2}]}
            id = client.post("/api/workflows", headers=H, json=body).json()["id"]
            return client.post(f"/api/workflows/{id}/start", headers=H, json={"key": "program-123"})
        assert launch(0).status_code == 409
        assert launch(2).status_code == 200
        state = client.get("/api/state").json()
        assert state["workflow_active"]
        progress = state["workflow_progress"]
        assert progress["step"] == 0 and progress["total_steps"] == 2
        assert progress["name"] == "Кухня" and progress["id"] == "program-123"
        assert not {"job", "plan", "deadline"}.intersection(progress)
        client.post("/api/workflow-runs/program-123/cancel", headers=H).raise_for_status()
        assert client.get("/api/state").json()["workflow_progress"] is None


@pytest.mark.parametrize("field", ["source_frame", "revision"])
def test_room_program_does_not_follow_a_replaced_map(tmp_path, field):
    class ChangedMap(Real):
        changed = False

        async def map(self):
            data = await super().map()
            if self.changed:
                data[field] = "different"
            return data

    async def go():
        p, db, e, id = await setup(tmp_path, ChangedMap())
        await e.workflows.launch_locked(id, "old-map-123")
        await tick(e)
        p.last -= 30
        await tick(e)
        assert e.workflows.active()["step"] == 1
        p.changed = True
        await tick(e)
        assert len(db.rows("SELECT * FROM commands WHERE action='rooms'")) == 1
        assert e.workflows.runs()[0]["status"] == "failed"
        db.db.close()
    asyncio.run(go())


def test_advanced_program_checks_modes_and_room_binding(tmp_path):
    p = Simulator()
    p.state["mode_options"] = [1, 2]
    with TestClient(create_app(p, str(tmp_path/"db"), token="", background=False)) as client:
        path = "/api/automation/programs"
        def launch(mode):
            spec = {"name": "Кухня", "blocks": [{"kind": "clean", "mode": mode, "rooms": ["kitchen"]}]}
            id = client.post(path, headers=H, json=spec).json()["id"]
            return client.post(f"{path}/{id}/start", headers=H, json={"key": "advanced-map-123"})
        assert launch(0).status_code == 409
        assert launch(1).status_code == 200
        p.temp_map = True
        e = client.app.state.engine
        client.portal.call(tick, e)
        run = client.get("/api/workflow-runs").json()[0]
        assert run["status"] == "failed" and "Карта изменилась" in run["detail"]
        assert not client.portal.call(e.db.rows, "SELECT * FROM commands")
        failure = client.get("/api/state").json()["workflow_failure"]
        assert failure == {"id": run["id"], "detail": run["detail"]}
