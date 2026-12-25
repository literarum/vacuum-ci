import asyncio
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app, Store, Engine
from vacuum.providers import Simulator
from vacuum.missions import MissionSpec, plan

H={"X-Vacuum-Client":"1"}
URL="/api/missions"

def create(c,**kw):
    r=c.post(URL,headers=H,json={"name":"Test",**kw})
    assert r.status_code==200, r.text
    return r.json()

def step(c,m,**kw):
    return c.post(f"{URL}/{m['id']}/advance",headers=H,json={"step":m["step"],"confirm":True,**kw})

def test_template_and_text_draft_never_act(tmp_path):
    p=Simulator()
    with TestClient(create_app(p,str(tmp_path/"db"),token="",background=False)) as c:
        assert len(c.get(URL+"/templates").json())==11
        r=c.post(URL+"/draft",headers=H,json={"text":"Просканируй текущее пространство и начни уборку в три прохода вдоль стен, три пол усердно"}).json()
        assert r["spec"]["scan"] and r["spec"]["edge"] and r["spec"]["scrub"] and r["spec"]["passes"]==3
        assert r["spec"]["scope"]=="selected" and "не исп" in r["warning"]
        assert not c.get("/api/history").json()["commands"]
        assert not c.get(URL).json()

def test_real_plan_does_not_claim_mapping_or_scrub():
    spec=MissionSpec(name="full",scan=True,objects=True,merge=True,edge=True,scrub=True,passes=3)
    stages=plan(spec,"home_assistant",{"start":"declared","rooms":"declared","mode":"declared"})
    assert [s["kind"] for s in stages[:4]]==["check","baseline","command","verify"]
    assert stages[2]["action"]=="start" and stages[2]["purpose"]=="scan"     # survey pass, not a faked mapping command
    commands=[s for s in stages if s["kind"]=="command" and s["action"]=="rooms"]
    assert [s["args"]["mode"] for s in commands]==[1,2,2]
    assert not any(s["kind"] in ("sequence","manual") for s in stages)
    assert not any(s.get("action") in ("map","edge","scrub") for s in stages)

def test_ha_requires_manual_mode():
    stages=plan(MissionSpec(name="h",scope="all"),"home_assistant",{"start":"declared"})
    assert all("mode" not in s["args"] for s in stages if s["kind"]=="command")
    assert sum(s["kind"]=="verify" for s in stages)==3

def test_no_whole_house_fallback():
    stages=plan(MissionSpec(name="h",scope="selected"),"home_assistant",{"start":"declared"})
    assert not any(s.get("action")=="start" for s in stages)

def test_scope_requires_current_revision(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        m=create(c,strategy="dry",passes=2,dock=False)
        assert [x["kind"] for x in m["stages"][:2]]==["check","scope"]
        m=step(c,m).json()
        assert step(c,m,rooms=["kitchen"],revision="bad").status_code==409
        assert step(c,m,rooms=["unknown"],revision="demo-1").status_code==409
        assert step(c,m,rooms=["kitchen","kitchen"],revision="demo-1").status_code==409
        m=step(c,m,rooms=["kitchen"],revision="demo-1").json()
        assert m["step"]==2 and m["context"]["rooms"]==["kitchen"]
        assert not c.get("/api/history").json()["commands"]
        assert c.post(f"{URL}/{m['id']}/advance",headers=H,json={"step":1,"confirm":True}).status_code==409

def test_mission_passes_run_by_the_autopilot_and_settings_come_back(tmp_path):
    from vacuum import missions as ms
    async def go():
        p=Simulator(); db=Store(str(tmp_path/"db"),p.name); e=Engine(p,db)
        req=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=e)))
        m=await ms.create(MissionSpec(name="deep",strategy="dry_then_wet",passes=5,power="max",water=3,dock=False,rooms=["kitchen","ghost"]),req)
        m=await ms.autopilot(m["id"],ms.Autopilot(on=True),req)
        seen=set()
        for _ in range(80):
            p.last-=30
            async with e.lock:
                await e.refresh(force=True); await ms.autopilot_locked(e)
            seen.add((p.state["power"],p.state["water"]))
            m=ms.public(ms.get(e,m["id"]))
            if m["status"]!="ready": break
        assert m["status"]=="completed", m["context"].get("auto_note")
        rooms=db.rows("SELECT args FROM commands WHERE action='rooms'")
        assert [__import__("json").loads(r["args"])["mode"] for r in rooms]==[1,2,2,2,2]
        assert all(__import__("json").loads(r["args"])["rooms"]==["kitchen"] for r in rooms)   # «ghost» is not in the map
        assert ("max",3) in seen and (p.state["power"],p.state["water"])==("standard",2)       # restored at the end
        assert "ghost" in m["history"][1]["detail"] and "5" in m["context"]["report"]
        db.db.close()
    asyncio.run(go())

def test_map_capture_and_registration_preserve_base(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        base=c.post("/api/map-studio/capture",headers=H,json={"name":"Base","floor":"1"}).json()
        calibrated={**base["plan"],"meters_per_unit":.01}
        base=c.put("/api/map-studio/plans/"+base["id"],headers=H,json={"revision":base["revision"],"plan":calibrated}).json()
        m=create(c,strategy="none",merge=True,dock=False)
        assert [x["kind"] for x in m["stages"]]==["check","baseline","capture","align","report"]
        m=step(c,m).json()
        assert step(c,m,plan_id=base["id"],plan_revision=1).status_code==409
        m=step(c,m,plan_id=base["id"],plan_revision=base["revision"]).json()
        m=step(c,m).json() # actual capture
        assert m["context"]["scan_id"]!=base["id"]
        r=step(c,m);assert r.status_code==200,r.text
        m=r.json()
        assert m["context"]["registration"]["rms_m"]<1e-6
        assert m["context"]["merged_id"]!=base["id"]
        assert c.get("/api/map-studio/plans/"+base["id"]).json()==base
        m=step(c,m).json()
        assert m["status"]=="completed"

def test_uncalibrated_registration_refuses(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        base=c.post("/api/map-studio/capture",headers=H,json={"name":"Base"}).json()
        base=c.put("/api/map-studio/plans/"+base["id"],headers=H,json={"revision":1,"plan":{**base["plan"],"meters_per_unit":None}}).json()
        m=create(c,strategy="none",merge=True,dock=False)
        m=step(c,m).json()
        m=step(c,m,plan_id=base["id"],plan_revision=base["revision"]).json()
        m=step(c,m).json()
        r=step(c,m); assert r.status_code in (409,422) and "Calibrate" in r.text
        assert c.get(URL+"/"+m["id"]).json()["step"]==m["step"]

def test_command_error_blocks_and_cancel(tmp_path):
    class Failed(Simulator):
        async def execute(self,action,args):
            from vacuum.providers import ProviderError
            raise ProviderError("uncertain")
    with TestClient(create_app(Failed(),str(tmp_path/"db"),token="",background=False)) as c:
        m=create(c,strategy="dry",scope="all",power="max",dock=False)
        assert [x["kind"] for x in m["stages"][:4]]==["check","tune","command","verify"] and m["stages"][-1]["kind"]=="report"
        m=step(c,m).json()
        m=step(c,m).json()
        assert "не принято" in m["history"][-1]["detail"]          # a refused setting is reported, not pretended
        m=step(c,m).json()
        assert m["status"]=="blocked"
        assert step(c,m).status_code==409
        assert c.post(f"{URL}/{m['id']}/cancel",headers=H,json={}).json()["status"]=="cancelled"
        assert len([x for x in c.get("/api/history").json()["commands"] if x["action"]=="start"])==1

def test_auth_and_explicit_confirmation(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="secret",background=False)) as c:
        assert c.get(URL).status_code==401
        assert c.post("/api/login",headers=H,json={"token":"secret"}).status_code==200
        m=create(c,strategy="none",coverage=True,dock=False)
        assert c.post(f"{URL}/{m['id']}/advance",json={"step":0,"confirm":True}).status_code==403
        assert c.post(f"{URL}/{m['id']}/advance",headers=H,json={"step":0,"confirm":False}).status_code==422
        for _ in m["stages"]: m=step(c,m).json()
        assert m["status"]=="completed"

def test_resume_after_restart_keeps_mission(tmp_path):
    db=str(tmp_path/"db")
    with TestClient(create_app(Simulator(),db,token="",background=False)) as c:
        m=create(c,strategy="dry",scope="selected",dock=False)
        m=step(c,m).json()
        m=step(c,m,rooms=["kitchen"],revision="demo-1").json()
    with TestClient(create_app(Simulator(),db,token="",background=False)) as c:
        assert c.get(URL+"/"+m["id"]).json()["step"]==2
        assert not c.get("/api/history").json()["commands"]

def test_battery_gate_for_sequence(tmp_path):
    p=Simulator()
    with TestClient(create_app(p,str(tmp_path/"db"),token="",background=False)) as c:
        m=create(c,strategy="dry",scope="all",min_battery=100,dock=False)
        m=step(c,m).json(); m=step(c,m).json()          # check, settings
        p.state["battery"]=22
        assert m["stages"][m["step"]]["kind"]=="command" and step(c,m).status_code==409
        assert not [x for x in c.get("/api/history").json()["commands"] if x["action"]=="start"]

def test_join_candidate_and_new_room(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        base=c.post("/api/map-studio/capture",headers=H,json={"name":"Base"}).json()
        data={**base["plan"],"meters_per_unit":.01}
        base=c.put("/api/map-studio/plans/"+base["id"],headers=H,json={"revision":1,"plan":data}).json()
        scan=c.post("/api/map-studio/plans",headers=H,json={**data,"name":"New scan","features":[*data["features"],{"id":"new-room","name":"Новая","kind":"room","points":[[350,20],[400,20],[400,145],[350,145]]}]}).json()
        m=create(c,strategy="none",merge=True,dock=False)
        m=step(c,m).json()
        m=step(c,m,plan_id=base["id"],plan_revision=2).json()
        m=step(c,m,plan_id=scan["id"],plan_revision=1).json()
        r=step(c,m);assert r.status_code==200,r.text
        m=r.json();reg=m["context"]["registration"]
        assert reg["new_rooms"]==1 and reg["join_candidates"][0]["distance_m"]<1e-8
        assert reg["join_candidates"][0]["status"]=="geometric_hint_not_verified_connection"
        merged=c.get("/api/map-studio/plans/"+m["context"]["merged_id"]).json()
        assert merged["metrics"]["room_count"]==6 and base["metrics"]["room_count"]==5

def test_scope_stale_before_sequence(tmp_path):
    class Changed(Simulator):
        rev="demo-1"
        async def map(self):
            return {**await super().map(),"revision":self.rev}
    p=Changed()
    with TestClient(create_app(p,str(tmp_path/"db"),token="",background=False)) as c:
        m=create(c,strategy="dry",dock=False)
        m=step(c,m).json()
        m=step(c,m,rooms=["kitchen"],revision="demo-1").json()
        m=step(c,m).json()                              # settings
        p.rev="demo-2"
        assert step(c,m).status_code==409
        assert not [x for x in c.get("/api/history").json()["commands"] if x["action"]=="rooms"]

def test_passes_up_to_ten():
    assert MissionSpec(name="x",passes=10).passes==10
    with pytest.raises(ValueError): MissionSpec(name="x",passes=11)
    stages=plan(MissionSpec(name="x",scope="all",strategy="wet",passes=10),"home_assistant",{"start":"declared"})
    assert sum(s["kind"]=="command" for s in stages)==10
