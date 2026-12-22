"""Regression tests for the v0.15.0 full-project audit."""
import asyncio, io, json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from vacuum import __version__
from vacuum.app import create_app, Engine, Store
from vacuum.providers import Simulator

ROOT=Path(__file__).resolve().parents[1]
H={"X-Vacuum-Client":"1"}

@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as client:
        yield client

def plan_body(name="План",scale=0.01,rooms=1):
    feats=[{"id":f"r{i}","name":f"Комната {i}","kind":"room","points":[[i*110,0],[i*110+100,0],[i*110+100,80],[i*110,80]]} for i in range(rooms)]
    return {"name":name,"floor":"1","meters_per_unit":scale,"features":feats}

def test_background_loop_survives_a_failing_cycle(tmp_path,monkeypatch):
    async def go():
        e=Engine(Simulator(),Store(str(tmp_path/"db")))
        calls=[]
        async def flaky():
            calls.append(1)
            if len(calls)==1: raise RuntimeError("database is locked")
            if len(calls)>=3: raise asyncio.CancelledError
        monkeypatch.setattr(e,"cycle",flaky)
        real_sleep=asyncio.sleep
        monkeypatch.setattr(asyncio,"sleep",lambda *_:real_sleep(0))
        with pytest.raises(asyncio.CancelledError): await e.loop()
        assert len(calls)==3, "loop must continue after an unexpected exception"
        e.db.db.close()
    asyncio.run(go())

def test_single_version_source(c):
    assert c.get("/api/system/overview").json()["version"]==__version__
    assert '"v"+__version__' in (ROOT/"desktop_center.py").read_text()

def test_rules_sorted_and_missing_rule_delete_is_404(c):
    for name,at in (("Б","10:00"),("А","08:00"),("В","08:00")):
        assert c.post("/api/automation/rules",json={"name":name,"at":at,"timezone":"UTC"},headers=H).status_code==200
    names=[r["name"] for r in c.get("/api/automation/rules").json()["rules"]]
    assert names==["А","В","Б"]
    assert c.delete("/api/automation/rules/missing",headers=H).status_code==404

def test_programs_sorted_and_missing_program_delete_is_404(c):
    for name in ("Я","А"):
        body={"name":name,"blocks":[{"kind":"clean","rooms":[],"mode":1,"passes":1}]}
        assert c.post("/api/automation/programs",json=body,headers=H).status_code==200
    assert [p["name"] for p in c.get("/api/automation/programs").json()]==["А","Я"]
    assert c.delete("/api/automation/programs/missing",headers=H).status_code==404

def test_plan_delete_and_pinned_plan_protection(c):
    pid=c.post("/api/map-studio/plans",json=plan_body(),headers=H).json()["id"]
    other=c.post("/api/map-studio/plans",json=plan_body("Второй"),headers=H).json()["id"]
    assert c.delete(f"/api/map-studio/plans/{pid}",headers=H).status_code==200
    assert c.get(f"/api/map-studio/plans/{pid}").status_code==404
    assert c.delete(f"/api/map-studio/plans/{pid}",headers=H).status_code==404
    db=c.app.state.engine.db
    # SQLite connection belongs to the app's event-loop thread.
    c.portal.call(lambda:db.write("INSERT INTO missions VALUES('m1','{}','[]',1,'ready',?,'[]','t','t')",(json.dumps({"base_id":other}),)))
    r=c.delete(f"/api/map-studio/plans/{other}",headers=H)
    assert r.status_code==409 and r.json()["detail"]=="Plan is used by an unfinished mission"

def test_collection_limits(c,monkeypatch):
    import vacuum.app as app_module
    monkeypatch.setitem(app_module.LIMITS,"schedules",1)
    monkeypatch.setitem(app_module.LIMITS,"presets",1)
    monkeypatch.setitem(app_module.LIMITS,"notes",1)
    assert c.post("/api/schedules",json={"name":"a","at":"09:00"},headers=H).status_code==200
    assert c.post("/api/schedules",json={"name":"b","at":"09:00"},headers=H).status_code==409
    assert c.post("/api/presets",json={"name":"a"},headers=H).status_code==200
    assert c.post("/api/presets",json={"name":"b"},headers=H).status_code==409
    assert c.post("/api/maintenance",json={"text":"a"},headers=H).status_code==200
    assert c.post("/api/maintenance",json={"text":"b"},headers=H).status_code==409

def test_mission_journal_and_titles_are_russian(c):
    spec={"name":"М","scope":"all","strategy":"dry","passes":1,"power":"max","water":None,"dock":True}
    stages=c.post("/api/missions/preview",json=spec,headers=H).json()["stages"]
    assert any(s["title"]=="Настроить робота: сухая уборка" and "мощность максимальная" in s["detail"] for s in stages)
    assert not any("Composer" in s["detail"] or "Workflow Engine" in s["detail"] for s in stages)
    from vacuum.missions import outcome
    assert outcome({"status":"acknowledged","detail":"Provider accepted; physical result not proven"})=="Принята: адаптер принял команду, физическое выполнение не подтверждено"

def test_geometry_warnings_are_russian(c):
    p=plan_body()
    cov=c.post("/api/map-studio/planning/coverage",json={"plan":p},headers=H).json()
    assert cov["warnings"][-1].startswith("Геометрическая оценка")
    grid={"plan":p,"origin":[0,0],"cell_m":.2,"cells":[[0,0,0,0,0],[0,1,1,0,0],[0,1,1,0,0],[0,0,0,0,0]],"start":[0,0]}
    obs=c.post("/api/map-studio/planning/obstacles",json=grid,headers=H).json()
    assert obs["warning"].startswith("Кандидаты из импортированной сетки")

def test_explore_validates_scale_first(c):
    grid={"plan":plan_body(scale=None),"origin":[0,0],"cell_m":.2,"cells":[[0,0],[0,0]],"start":[0,0]}
    r=c.post("/api/map-studio/planning/explore",json=grid,headers=H)
    assert r.status_code==422 and r.json()["detail"]=="Calibrate plan first"

def test_oversized_raster_reports_real_reason(tmp_path,monkeypatch):
    from PIL import Image
    import vacuum.mapstudio as ms
    buf=io.BytesIO(); Image.new("RGB",(10,10)).save(buf,format="PNG")
    class Big:
        size=(5000,5000)
        def __enter__(self): return self
        def __exit__(self,*a): return False
    monkeypatch.setattr(Image,"open",lambda *_:Big())
    import sqlite3
    db=sqlite3.connect(":memory:"); ms.init(db)
    with pytest.raises(ValueError,match="Image too large"): ms.store_reference(db,buf.getvalue(),"image/png")

def test_deployment_files():
    compose=(ROOT/"compose.yaml").read_text()
    assert "path: .env" in compose and "required: false" in compose
    assert "HEALTHCHECK" in (ROOT/"Dockerfile").read_text()
    ignore=(ROOT/".dockerignore").read_text().split()
    assert "**/*.sqlite*" in ignore and ".vacuum-runtime" in ignore and "recovered" in ignore

def test_desktop_messages_have_real_newlines_and_labels():
    src=(ROOT/"desktop_center.py").read_text()
    assert "\\\\n" not in src
    import desktop_setup
    from vacuum.controls import CATALOG
    assert desktop_setup.STATION_FIELDS["clean_base"][0]==CATALOG["clean_base"][0]

def test_launcher_console_is_russian_and_encoding_safe():
    import launch
    src=(ROOT/"launch.py").read_text()
    assert "Окружение готово." in src and "Environment ready" not in src
    assert hasattr(launch,"safe_console")

@pytest.mark.parametrize("env,message",[
    ({"VACUUM_PROVIDER":"robot"},"VACUUM_PROVIDER must be"),
    ({"VACUUM_PROVIDER":"home_assistant","HA_TOKEN":"t","HA_URL":"http://user:pw@ha.local:8123"},"Invalid HA_URL"),
    ({"VACUUM_PROVIDER":"home_assistant","HA_TOKEN":"t","HA_URL":"http://ha.local:99999"},"Invalid HA_URL"),
])
def test_provider_configuration_errors_are_explicit(monkeypatch,env,message):
    from vacuum.providers import make_provider
    for k in ("HA_URL","ECOVACS_REGION"): monkeypatch.delenv(k,raising=False)
    for k,v in env.items(): monkeypatch.setenv(k,v)
    with pytest.raises(RuntimeError,match=message): make_provider()
