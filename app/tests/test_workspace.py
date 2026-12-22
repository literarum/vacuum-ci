from datetime import datetime,timezone
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator
from vacuum.automation import tick
from vacuum.backup import snapshot_daily,backup_folder
from test_mapstudio import post, plan, feature, H

def test_rule_preview_and_creation(c):
    c.get("/api/state")
    data={"name":"Утро","at":"09:00","action":"start"}
    assert c.post("/api/automation/preview",json=data,headers=H).json()["dispatch"] is False
    assert c.post("/api/automation/rules",json={**data,"enabled":True},headers=H).status_code==422
    assert c.post("/api/automation/rules",json=data,headers=H).status_code==200
    assert c.get("/api/automation/rules").json()["rules"][0]["enabled"] is False
    assert not c.get("/api/history").json()["commands"]

def test_rule_invalid(c):
    for extra in ({"weekdays":[0,0]},{"timezone":"invalid/zone"},{"min_battery":True},{"action":"delete"}):
        assert c.post("/api/automation/rules",json={"name":"A","at":"09:00",**extra},headers=H).status_code==422

def test_rule_exec_once(c):
    c.get("/api/state")
    id=c.post("/api/automation/rules",json={"name":"A","at":"09:00","action":"start"},headers=H).json()["id"]
    assert c.patch("/api/automation/rules/"+id,json={"enabled":True},headers=H).status_code==200
    e=c.app.state.engine
    now=datetime(2030,1,1,9,0,tzinfo=timezone.utc)
    async def check():
        await tick(e,now)
        await tick(e,now)
    c.portal.call(check)
    assert len(c.get("/api/history").json()["commands"])==1
    assert len(c.get("/api/automation/rules").json()["runs"])==1

def test_rule_low_battery_skipped(c):
    c.get("/api/state")
    id=c.post("/api/automation/rules",json={"name":"A","at":"09:00","action":"start","min_battery":100},headers=H).json()["id"]
    c.patch("/api/automation/rules/"+id,json={"enabled":True},headers=H)
    c.portal.call(tick,c.app.state.engine,datetime(2030,1,1,9,0,tzinfo=timezone.utc))
    assert not c.get("/api/history").json()["commands"]
    assert "Пропущено" in c.get("/api/automation/rules").json()["runs"][0]["result"]
    assert any(x["kind"]=="automation" for x in c.get("/api/automation/notifications").json())

def test_rule_requires_auth(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="a"*20,background=False)) as client:
        assert client.get("/api/automation/rules").status_code==401
        assert client.get("/api/automation/notifications").status_code==401
        assert client.post("/api/system/auto-backup",json={"enabled":True},headers=H).status_code==401

def test_route_clear_and_blocked(c):
    p=plan(feature(),feature("ob",180,100,40,100,kind="obstacle"))
    r=post(c,"/spatial/route-preview",{"plan":p,"points":[[50,50],[350,50],[350,150],[50,150]]})
    assert r.status_code==200,r.text
    assert [s["clear"] for s in r.json()["segments"]]==[True,True,False]
    assert r.json()["dispatch"] is False and not r.json()["all_clear"]

def test_route_uncalibrated(c):
    assert post(c,"/spatial/route-preview",{"plan":plan(feature(),scale=None),"points":[[50,50],[100,100]]}).status_code==422

def test_advice_read_only(c):
    c.get("/api/state")
    assert c.get("/api/automation/advice").json()["items"]
    assert not c.get("/api/history").json()["commands"]

def test_daily_backup_rotation(tmp_path):
    import sqlite3
    source=tmp_path/"db.sqlite3"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE a(v)")
        db.execute("INSERT INTO a VALUES(123)")
    for d in range(1,10):
        assert snapshot_daily(source,f"2030-01-{d:02}")
    assert not snapshot_daily(source,"2030-01-09")
    files=sorted(backup_folder(source).glob("*.sqlite3"))
    assert len(files)==7 and files[0].name=="2030-01-03.sqlite3"
    with sqlite3.connect(files[-1]) as db: assert db.execute("SELECT v FROM a").fetchone()[0]==123

def test_auto_backup_opt_in(c):
    assert c.get("/api/system/auto-backup").json()["enabled"] is False
    assert c.post("/api/system/auto-backup",json={"enabled":True},headers=H).json()["enabled"]
    assert c.get("/api/system/auto-backup").json()["enabled"]


def test_recover_new_file_disables_rules(c,tmp_path):
    import sqlite3
    from recovery import restore_copy
    c.post("/api/schedules",json={"name":"A","at":"09:00"},headers=H)
    id=c.post("/api/automation/rules",json={"name":"B","at":"09:00","action":"start"},headers=H).json()["id"]
    c.patch("/api/automation/rules/"+id,json={"enabled":True},headers=H)
    original=tmp_path/"maps.db"
    with sqlite3.connect(original) as source:
        source.execute("INSERT INTO metadata VALUES('quiet_deferred','{}')")
    result=restore_copy(original,tmp_path/"recovered","simulator")
    assert result!=original and result.exists()
    with sqlite3.connect(result) as db:
        assert db.execute("SELECT enabled FROM schedules").fetchone()[0]==0
        assert db.execute("SELECT value FROM metadata WHERE key='quiet_deferred'").fetchone() is None
        import json
        assert not json.loads(db.execute("SELECT spec FROM local_rules").fetchone()[0])["enabled"]
    with sqlite3.connect(original) as source:
        assert source.execute("SELECT value FROM metadata WHERE key='quiet_deferred'").fetchone()==("{}",)
    assert c.get("/api/schedules").json()[0]["enabled"]
    assert c.get("/api/automation/rules").json()["rules"][0]["enabled"]

def test_recover_rejects_wrong_provider(c,tmp_path):
    import pytest
    from recovery import restore_copy
    with pytest.raises(ValueError):
        restore_copy(tmp_path/"maps.db",tmp_path/"recovered","official")
    assert not list((tmp_path/"recovered").glob("*.sqlite3"))


def test_rule_rechecks_state_after_refresh(tmp_path):
    class Changed(Simulator):
        async def read(self):
            value=await super().read()
            if getattr(self,"change",False): value["status"]="idle"
            return value
    sim=Changed()
    with TestClient(create_app(sim,str(tmp_path/"db"),token="",background=False)) as client:
        client.get("/api/state")
        id=client.post("/api/automation/rules",json={"name":"A","at":"09:00","action":"start","condition":"docked"},headers=H).json()["id"]
        client.patch("/api/automation/rules/"+id,json={"enabled":True},headers=H)
        sim.change=True
        client.portal.call(tick,client.app.state.engine,datetime(2030,1,1,9,0,tzinfo=timezone.utc))
        assert not client.get("/api/history").json()["commands"]
        assert "Required robot state changed" in client.get("/api/automation/rules").json()["runs"][0]["result"]
