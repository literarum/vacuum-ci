import asyncio
import json
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app, Store, Engine
from vacuum.providers import Simulator, HomeAssistant, ProviderError
import httpx
H={"X-Vacuum-Client":"1"}
@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as client:
        client.get("/api/state")
        yield client

def cmd(c,a,args=None,key="command-123"):
    return c.post("/api/commands",headers=H,json={"action":a,"args":args or {},"key":key})

def test_state(c):
    s=c.get("/api/state").json()
    assert s["provider"]=="simulator" and s["online"] and s["state"]["battery"]==87
def test_start_pause_resume_stop(c):
    for i,a in enumerate(["start","pause","resume","stop"]):
        assert cmd(c,a,key=f"command-{i}").json()["status"]=="acknowledged"
    assert c.get("/api/state").json()["state"]["status"]=="idle"
def test_duplicate(c):
    a=cmd(c,"start").json(); b=cmd(c,"start").json()
    assert {k:a[k] for k in ("key","action","args")}=={k:b[k] for k in ("key","action","args")}
    # The replay shows the newest result: the robot state already confirmed the start (v0.36).
    assert a["status"]=="acknowledged" and b["status"]=="verified"
    assert len(c.get("/api/history").json()["commands"])==1
    assert cmd(c,"stop").status_code==409
def test_conflict(c):
    assert cmd(c,"pause").status_code==409
    cmd(c,"start")
    assert cmd(c,"start",key="another-123").status_code==409
def test_bad_room(c):
    assert cmd(c,"rooms",{"rooms":["bogus"]}).status_code==422
    assert cmd(c,"rooms",{"rooms":[]}).status_code==422
def test_room(c):
    assert cmd(c,"rooms",{"rooms":["kitchen"],"mode":2}).json()["status"]=="acknowledged"
    assert c.get("/api/state").json()["state"]["mode"]==2
def test_bad_setting(c):
    for a,v in [("water",9),("water",True),("power","bogus"),("mode",-1)]:
        assert cmd(c,a,{"value":v}).status_code==422
def test_unexpected_arg(c):
    assert cmd(c,"dock",{"value":1}).status_code==422
def test_dock(c):
    assert cmd(c,"wash").json()["status"]=="acknowledged"
    assert c.get("/api/state").json()["state"]["station"]=="washing"
def test_map(c):
    m=c.get("/api/map").json();assert m["simulated"] and len(m["rooms"])==5
def test_csrf(c):
    assert c.post("/api/commands",json={"action":"start"}).status_code==403
def test_bad_host(c):
    assert c.get("/api/state",headers={"Host":"evil.example"}).status_code==400
def test_schedules(c):
    p=c.post("/api/schedules",headers=H,json={"name":"test","at":"10:30"});assert p.status_code==200
    assert len(c.get("/api/schedules").json())==1
    assert c.post("/api/schedules",headers=H,json={"name":"test","at":"25:30"}).status_code==422
    assert c.delete("/api/schedules/"+p.json()["id"],headers=H).status_code==200
    assert not c.get("/api/schedules").json()
def test_notes_presets(c):
    assert c.post("/api/maintenance",headers=H,json={"text":"filter replaced"}).status_code==200
    assert c.get("/api/maintenance").json()[0]["text"]=="filter replaced"
    r=c.post("/api/presets",headers=H,json={"name":"kitchen","rooms":["kitchen"]});assert r.status_code==200
    assert c.get("/api/presets").json()[0]["name"]=="kitchen"
    assert c.delete("/api/presets/"+r.json()["id"],headers=H).status_code==200
def test_export(c):
    r=c.get("/api/history.csv"); assert r.status_code==200 and "timestamp,status,battery" in r.text
def test_auth(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="this-is-a-secret-key",background=False)) as c:
        assert c.get("/api/state").status_code==401
        assert c.post("/api/login",headers=H,json={"token":"this-is-a-secret-key"}).status_code==200
        assert c.get("/api/state").status_code==200
        assert c.post("/api/logout",headers=H).status_code==200
        assert c.get("/api/state").status_code==401
def test_restart_uncertain(tmp_path):
    db=Store(str(tmp_path/"db"));db.write("INSERT INTO commands VALUES(?,?,?,?,?,?)",("key","now","start","{}","dispatching",""));db.db.close()
    db=Store(str(tmp_path/"db"));assert db.rows("SELECT status FROM commands")[0]["status"]=="uncertain";db.db.close()
def test_db_isolation(tmp_path):
    db=Store(str(tmp_path/"db"),"simulator");db.db.close()
    with pytest.raises(RuntimeError):Store(str(tmp_path/"db"),"home_assistant")
def test_ha_contract(monkeypatch):
    monkeypatch.setenv("HA_TOKEN","fake");monkeypatch.setenv("HA_ENTITY","vacuum.test")
    async def go():
        p=HomeAssistant();await p.http.aclose()
        def handler(req):
            assert req.headers["Authorization"]=="Bearer fake"
            if req.method=="GET":return httpx.Response(200,json={"state":"docked","attributes":{"supported_features":8192|4|16,"battery_level":90}})
            assert req.url.path=="/api/services/vacuum/return_to_base"
            assert json.loads(req.content)=={"entity_id":"vacuum.test"}
            return httpx.Response(200,json=[])
        p.http=httpx.AsyncClient(base_url="http://ha.local",headers={"Authorization":"Bearer fake"},transport=httpx.MockTransport(handler))
        assert (await p.read())["battery"]==90
        assert "dock" in await p.capabilities()
        await p.execute("dock",{})
        await p.close()
    asyncio.run(go())
def test_offline(tmp_path):
    class Broken(Simulator):
        async def read(self):raise ProviderError("offline")
    with TestClient(create_app(Broken(),str(tmp_path/"db"),token="",background=False)) as c:
        assert not c.get("/api/state").json()["online"]
        assert cmd(c,"start").status_code==503
def test_schema_html(c):
    r=c.get("/");assert r.status_code==200 and "Content-Security-Policy" in r.headers

def test_schedule_once_and_skip(tmp_path):
    from datetime import datetime,timezone
    async def go():
        db=Store(str(tmp_path/"db"),"simulator");e=Engine(Simulator(),db)
        await e.refresh(force=True)
        db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("s1","once","09:30",50,1))
        db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("s2","skip","09:30",100,1))
        now=datetime(2026,11,28,9,30,tzinfo=timezone.utc)
        await e.tick_schedules(now);await e.tick_schedules(now)
        assert len(db.rows("SELECT * FROM commands"))==1
        assert len(db.rows("SELECT * FROM schedules WHERE last_day='2026-11-28'"))==2
        db.db.close()
    asyncio.run(go())
