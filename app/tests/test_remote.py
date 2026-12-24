import asyncio
import json
import pytest
import httpx
from fastapi.testclient import TestClient
from vacuum.controls import DIRECT
from vacuum.app import create_app, Engine, Store
from vacuum.providers import Simulator, HomeAssistant, ProviderError
from vacuum.drive import SimMotion, DriveManager
from vacuum.controls import parse_mapping, descriptor, ControlRejected

H={"X-Vacuum-Client":"1"}
@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        c.get("/api/state"); yield c

def post(c,path,data=None):
    return c.post(path,headers=H,json=data or {})

def command(c,action,args=None,key="remote-command-1"):
    return post(c,"/api/commands",{"action":action,"args":args or {},"key":key})

def arm(c):
    r=post(c,"/api/drive/arm"); assert r.status_code==200,r.text
    return r.json()["lease"]

def pulse(c,lease,seq=1,**kwargs):
    return post(c,"/api/drive/pulse",{"lease":lease,"seq":seq,"direction":"forward","speed":50,"duration_ms":350,**kwargs})

def test_remote_arm_exclusive_and_release(client):
    token=arm(client)
    assert post(client,"/api/drive/arm").status_code==409
    assert "lease" not in client.get("/api/drive").json()
    assert pulse(client,token).status_code==200
    assert command(client,"start").status_code==409
    assert not post(client,"/api/drive/release",{"lease":"x"*32}).json()["released"]
    assert post(client,"/api/drive/release",{"lease":token}).json()["released"]
    assert pulse(client,token,2).status_code==409
    assert command(client,"start").status_code==200

def test_remote_replay_and_rate(client):
    # Exercise the actual limiter independently of HTTP and scheduler latency.
    now=[0.0]
    client.app.state.engine.drive.clock=lambda:now[0]
    token=arm(client); assert pulse(client,token).status_code==200
    assert pulse(client,token).status_code==409
    now[0]=0.099
    assert pulse(client,token,2).status_code==429
    now[0]=0.100
    assert pulse(client,token,2).status_code==200

@pytest.mark.parametrize("arg",[{"duration_ms":401},{"duration_ms":True},{"speed":101},{"direction":"arbitrary"},{"seq":0},{"extra":"bad"}])
def test_remote_bad_payload(client,arg):
    assert pulse(client,arm(client),**arg).status_code==422

def test_remote_stop_invalidates_lease(client):
    token=arm(client); assert pulse(client,token).status_code==200
    assert command(client,"stop").json()["status"]=="acknowledged"
    assert pulse(client,token,2).status_code==409

def test_drive_auth_and_csrf(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="some-long-secret-token",background=False)) as c:
        assert post(c,"/api/drive/arm").status_code==401
        assert c.post("/api/drive/arm",json={}).status_code==403

def test_motion_bounded_and_rotation():
    now=[0.]; m=SimMotion(lambda:now[0])
    m.pulse("forward",100,400); now[0]=5.
    assert m.pose()["x"]==pytest.approx(191.8) and not m.pose()["moving"]
    m.pulse("right",100,400); now[0]=5.4
    assert m.pose()["heading"]==pytest.approx(54) and m.pose()["x"]==pytest.approx(191.8)

def test_motion_stop_clips():
    now=[0.];m=SimMotion(lambda:now[0]);m.pulse("forward",100,400);now[0]=.1;m.stop();now[0]=5.
    assert m.pose()["x"]==pytest.approx(179.2)

def test_lease_expiry_and_low_battery(tmp_path):
    async def go():
        e=Engine(Simulator(),Store(str(tmp_path/"db"))); now=[0.]
        e.drive=DriveManager(e,lambda:now[0])
        token=(await e.drive.arm())["lease"]
        now[0]=3.;assert not e.drive.active()
        from fastapi import HTTPException
        from vacuum.drive import Pulse
        # The expired lease must not move the robot.
        with pytest.raises(HTTPException) as expired:
            await e.drive.pulse(Pulse(lease=token,seq=1,direction="forward",speed=50,duration_ms=200))
        assert expired.value.status_code==409
        e.p.state["battery"]=10
        with pytest.raises(HTTPException):await e.drive.arm()
        e.db.db.close()
    asyncio.run(go())

def test_manual_disabled_real_adapter(tmp_path):
    class FakeReal(Simulator):
        name="home_assistant"
    with TestClient(create_app(FakeReal(),str(tmp_path/"db"),token="long-secure-token",background=False)) as c:
        post(c,"/api/login",{"token":"long-secure-token"})
        assert not c.get("/api/drive").json()["supported"]
        assert post(c,"/api/drive/arm").status_code==409

def test_station_busy_prevents_manual(client):
    assert command(client,"wash").status_code==200
    assert post(client,"/api/drive/arm").status_code==409
    assert command(client,"start",key="other-start").status_code==409

def test_extended_simulator_controls(client):
    rows=client.get("/api/controls").json()
    assert len(rows)>=20 and all(r["status"]=="simulated" or (r["status"]=="command" and r["key"] in DIRECT) for r in rows)   # v0.43: the hidden T30C settings go through the simulated firmware
    assert command(client,"extra",{"control":"volume","value":25}).json()["status"]=="acknowledged"
    assert next(x for x in client.get("/api/controls").json() if x["key"]=="volume")["value"]==25
    assert command(client,"extra",{"control":"volume","value":101},key="another-command").status_code==422
    assert command(client,"extra",{"control":"arbitrary","value":1},key="another-command").status_code==422

def test_cancel_dock(client):
    # Leave the dock first: a docked robot has nothing to return from.
    assert command(client,"start",key="start-before-dock").json()["status"]=="acknowledged"
    assert command(client,"dock").status_code==200
    assert client.get("/api/state").json()["state"]["status"]=="returning"
    assert command(client,"cancel_dock",key="cancel-dock-1").json()["status"]=="acknowledged"
    assert client.get("/api/state").json()["state"]["status"]=="idle"

@pytest.mark.parametrize("raw",['[]','{"volume":"switch.wrong"}','{"unknown":"button.test"}','{"volume":"number.test","clean_count":"number.test"}'])
def test_ha_mapping_rejects(raw):
    with pytest.raises(RuntimeError):parse_mapping(raw)

def test_ha_controls_contract(monkeypatch):
    monkeypatch.setenv("HA_TOKEN","mock");monkeypatch.setenv("HA_CONTROLS",'{"volume":"number.robot_volume","wash":"button.wash_mop","child_lock":"switch.lock","work_mode":"select.mode"}')
    async def go():
        p=HomeAssistant();await p.http.aclose();sent=[]
        def handler(req):
            path=req.url.path
            if req.method=="POST":
                sent.append((path,json.loads(req.content)));return httpx.Response(200,json=[])
            ent=path.rsplit("/",1)[-1]
            state,attr={"number.robot_volume":("20",{"min":0,"max":100,"step":5}),"button.wash_mop":("2026-11-28T00:00:00",{}),"switch.lock":("off",{}),"select.mode":("mop",{"options":["mop","vacuum"]})}[ent]
            return httpx.Response(200,json={"entity_id":ent,"state":state,"attributes":attr})
        p.http=httpx.AsyncClient(base_url="http://ha.local",transport=httpx.MockTransport(handler))
        assert len(await p.controls.list())==4
        await p.execute("extra",{"control":"volume","value":25})
        await p.execute("extra",{"control":"wash"})
        await p.execute("extra",{"control":"child_lock","value":True})
        await p.execute("extra",{"control":"work_mode","value":"vacuum"})
        assert sent==[
            ("/api/services/number/set_value",{"entity_id":"number.robot_volume","value":25}),
            ("/api/services/button/press",{"entity_id":"button.wash_mop"}),
            ("/api/services/switch/turn_on",{"entity_id":"switch.lock"}),
            ("/api/services/select/select_option",{"entity_id":"select.mode","option":"vacuum"})]
        for k,v in [("volume",26),("volume",True),("work_mode","fake"),("wash",1),("child_lock","true")]:
            with pytest.raises(ControlRejected):await p.execute("extra",{"control":k,"value":v})
        assert len(sent)==4
        await p.close()
    asyncio.run(go())

def test_ha_metadata_bad_identity_and_unavailable():
    for raw in [{"entity_id":"number.wrong","state":"2"},{"entity_id":"number.good","state":"unknown"}]:
        with pytest.raises(ProviderError):descriptor("volume","number.good",raw)

def test_ha_read_cache_saves_duplicate_get(monkeypatch):
    monkeypatch.setenv("HA_TOKEN","mock")
    async def go():
        p=HomeAssistant();await p.http.aclose();seen=[]
        def handler(req):
            (req.url.path!="/api/config" and seen.append(req.url.path));return httpx.Response(200,json={"state":"idle","attributes":{"supported_features":8192,"battery_level":80}})
        p.http=httpx.AsyncClient(base_url="http://ha.local",transport=httpx.MockTransport(handler))
        await p.read();assert "start" in await p.capabilities();assert len(seen)==1
        await p.read();assert len(seen)==2
        await p.close()
    asyncio.run(go())

def test_ha_unpressed_button_available():
    d=descriptor("wash","button.wash",{"entity_id":"button.wash","state":"unknown","attributes":{}})
    assert d["kind"]=="button"
    with pytest.raises(ProviderError):descriptor("wash","button.wash",{"entity_id":"button.wash","state":"unavailable"})

def test_manual_conflicts_schedule_workflow(client):
    lease=arm(client)
    result=post(client,"/api/workflows",{"name":"manual conflict","steps":[{"rooms":[],"mode":1,"passes":1}]})
    assert result.status_code==200,result.text
    assert post(client,"/api/workflows/"+result.json()["id"]+"/start",{"key":"manual-conflict"}).status_code==409
    assert post(client,"/api/drive/release",{"lease":lease}).status_code==200

def test_manual_schedule_skip(tmp_path):
    from datetime import datetime,timezone
    async def go():
        e=Engine(Simulator(),Store(str(tmp_path/"db")))
        await e.drive.arm()
        e.db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("s","manual","09:30",50,1))
        await e.tick_schedules(datetime(2026,11,28,9,30,tzinfo=timezone.utc))
        assert not e.db.rows("SELECT * FROM commands")
        assert "ручное управление" in e.db.rows("SELECT * FROM events ORDER BY id DESC")[0]["data"]
        e.db.db.close()
    asyncio.run(go())

def test_ha_area_mapping_and_changed_frame(monkeypatch):
    import hashlib
    monkeypatch.setenv("HA_TOKEN","mock")
    monkeypatch.setenv("HA_ENTITY","vacuum.test")
    monkeypatch.setenv("HA_GEOMETRY_ENTITY","sensor.geometry")
    monkeypatch.setenv("HA_ROOM_AREAS",'{"1":"kitchen"}')
    frame="ha:"+hashlib.sha256(b"vacuum.test\x00sensor.geometry\x00mapA").hexdigest()
    monkeypatch.setenv("HA_ROOM_FRAME",frame)
    expected=[{"id":"1","name":"Kitchen","polygon":[[0,0],[10,0],[10,10],[0,10]]},{"id":"2","name":"Bedroom","polygon":[[20,0],[30,0],[30,10],[20,10]]}]
    monkeypatch.setenv("HA_ROOM_REVISION",hashlib.sha256(json.dumps(expected,sort_keys=True).encode()).hexdigest()[:20])
    async def go():
        p=HomeAssistant();await p.http.aclose();sent=[];map_id=["mapA"]; change=[10]
        def handler(req):
            if req.method=="POST":sent.append((req.url.path,json.loads(req.content)));return httpx.Response(200,json=[])
            if req.url.path.endswith("vacuum.test"):
                return httpx.Response(200,json={"state":"idle","attributes":{"supported_features":16384|1024}})
            return httpx.Response(200,json={"state":"ok","attributes":{"schema_version":1,"active_map_id":map_id[0],"rooms":[{"id":1,"name":"Kitchen","coordinates":[[0,0],[change[0],0],[10,10],[0,10]]},{"id":2,"name":"Bedroom","coordinates":[[20,0],[30,0],[30,10],[20,10]]}]}})
        p.http=httpx.AsyncClient(base_url="http://ha.local",transport=httpx.MockTransport(handler))
        caps=await p.capabilities();assert "rooms" in caps and "spot" in caps
        m=await p.map();assert m["source_frame"]==frame and m["rooms"][0]["cleanable"] and not m["rooms"][1]["cleanable"]
        await p.execute("rooms",{"rooms":["1"],"revision":m["revision"]})
        assert sent==[("/api/services/vacuum/clean_area",{"entity_id":"vacuum.test","cleaning_area_id":["kitchen"]})]
        with pytest.raises(ControlRejected):await p.execute("rooms",{"rooms":["2"],"revision":m["revision"]})
        change[0]=11
        changed=await p.map();assert not changed["rooms"][0]["cleanable"]
        with pytest.raises(ControlRejected):await p.execute("rooms",{"rooms":["1"],"revision":changed["revision"]})
        change[0]=10
        map_id[0]="mapB"
        with pytest.raises(ControlRejected):await p.execute("rooms",{"rooms":["1"],"revision":m["revision"]})
        assert len(sent)==1
        await p.execute("spot",{})
        assert sent[-1]==("/api/services/vacuum/clean_spot",{"entity_id":"vacuum.test"})
        await p.close()
    asyncio.run(go())

def test_sim_spot(client):
    assert command(client,"spot").json()["status"]=="acknowledged"
    assert client.get("/api/state").json()["state"]["status"]=="cleaning"

def test_sim_mode_and_water_coherent(client):
    assert command(client,"extra",{"control":"work_mode","value":"mop"}).json()["status"]=="acknowledged"
    assert client.get("/api/state").json()["state"]["mode"]==2
    assert command(client,"extra",{"control":"water_flow","value":"ultra"},key="water-change").json()["status"]=="acknowledged"
    assert client.get("/api/state").json()["state"]["water"]==4
    assert command(client,"water",{"value":1},key="water-base").json()["status"]=="acknowledged"
    assert next(x for x in client.get("/api/controls").json() if x["key"]=="water_flow")["value"]=="low"

def test_drive_requires_idle_station_and_no_workflow(client):
    assert command(client,"start").status_code==200
    assert post(client,"/api/drive/arm").status_code==409
