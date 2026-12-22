import asyncio
import json
import pytest
import httpx
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator, HomeAssistant, ProviderError
from vacuum.station import normalize, parse_sensors
from desktop_setup import station_config

H={"X-Vacuum-Client":"1"}
def post(c,path,body):return c.post(path,headers=H,json=body)
def cmd(c,action,key="station-test-1",args=None):return post(c,"/api/commands",{"action":action,"args":args or {},"key":key})
@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as client:
        client.get("/api/state")
        yield client
def fresh(c):
    c.portal.call(c.app.state.engine.refresh,True)
def active(c):return c.get("/api/station").json()["active"]
def test_station_normalization():
    assert [normalize(x) for x in ("emptying_dustbin","washing_mop","drying_mop")]==["emptying","washing","drying"]
    assert normalize("dewatering")=="dewatering"
    assert normalize(None)==normalize("unavailable")==normalize("unexpected")=="unknown"
def test_station_history_and_duplicates(c):
    assert cmd(c,"wash").json()["status"]=="acknowledged"
    assert active(c)["status"]=="active"
    assert cmd(c,"wash").status_code==200
    assert cmd(c,"wash","station-test-2").status_code==409
    assert cmd(c,"start","station-test-3").status_code==409
    assert cmd(c,"dock","station-test-4").status_code==409
    c.app.state.engine.p.started-=10
    fresh(c)
    assert active(c) is None
    assert c.get("/api/station").json()["history"][0]["status"]=="ended"
    assert cmd(c,"dry","station-test-5").status_code==200
def test_pending_no_activity_never_claims_success(tmp_path):
    class Delayed(Simulator):
        async def execute(self,a,args):
            if a=="wash":return {"accepted":True}
            return await super().execute(a,args)
    with TestClient(create_app(Delayed(),str(tmp_path/"db"),token="",background=False)) as c:
        assert cmd(c,"wash").json()["status"]=="acknowledged"
        assert active(c)["status"]=="pending"
        assert cmd(c,"start","another-start").status_code==409
        e=c.app.state.engine;e.station.started-=121;fresh(c)
        assert active(c)["status"]=="uncertain"
        assert post(c,"/api/station/reconcile",{"key":"station-test-1","inspected":False}).status_code==422
        assert post(c,"/api/station/reconcile",{"key":"station-test-1","inspected":True}).status_code==200
        assert active(c) is None
        assert c.get("/api/station").json()["history"][0]["status"]=="reviewed"
def test_station_connection_loss_requires_review(tmp_path):
    class Lost(Simulator):
        offline=False
        async def read(self):
            if self.offline:raise ProviderError("offline")
            return await super().read()
    p=Lost()
    with TestClient(create_app(p,str(tmp_path/"db"),token="",background=False)) as c:
        cmd(c,"wash")
        p.offline=True;fresh(c)
        assert active(c)["status"]=="uncertain"
        assert post(c,"/api/station/reconcile",{"key":"station-test-1","inspected":True}).status_code==409
        p.offline=False;fresh(c)
        assert post(c,"/api/station/reconcile",{"key":"station-test-1","inspected":True}).status_code==409
        p.started-=10;fresh(c)
        assert post(c,"/api/station/reconcile",{"key":"station-test-1","inspected":True}).status_code==200
def test_station_transport_unknown(tmp_path):
    class Lost(Simulator):
        async def execute(self,a,args):raise ProviderError("timeout")
    with TestClient(create_app(Lost(),str(tmp_path/"db"),token="",background=False)) as c:
        assert cmd(c,"empty").json()["status"]=="uncertain"
        assert active(c)["status"]=="uncertain"
        assert cmd(c,"empty","second-key").status_code==409
def test_station_restart(tmp_path):
    db=str(tmp_path/"db")
    with TestClient(create_app(Simulator(),db,token="",background=False)) as c:
        assert cmd(c,"empty").status_code==200
    with TestClient(create_app(Simulator(),db,token="",background=False)) as c:
        assert active(c)["status"]=="uncertain"
        assert cmd(c,"start","other-start").status_code==409
def test_station_stop_does_not_claim_success(c):
    cmd(c,"wash")
    assert cmd(c,"stop","stop-test-1").status_code==200
    assert active(c)["status"]=="uncertain"
def test_station_no_dock_or_unknown(c):
    e=c.app.state.engine;e.p.state["station"]=None
    assert cmd(c,"wash").status_code==409
    e.p.state.update(station="idle",status="idle")
    assert cmd(c,"empty","not-docked").status_code==409
def test_station_extra_same_lock(c):
    assert cmd(c,"extra",args={"control":"clean_base"}).status_code==200
    assert active(c)["action"]=="clean_base"
    assert cmd(c,"wash","station-test-2").status_code==409
def test_station_maintenance_and_log(c):
    a=c.get("/api/station").json()
    assert all(x["last_done"] is None and x["overdue"] is None for x in a["maintenance"])
    assert post(c,"/api/station/maintenance/tray",{"interval_days":2,"done":True,"note":"cleaned"}).status_code==200
    d=c.get("/api/station").json()
    t=next(t for t in d["maintenance"] if t["task"]=="tray")
    assert t["last_done"] and t["interval_days"]==2 and not t["overdue"]
    assert d["maintenance_log"][0]["note"]=="cleaned"
    assert post(c,"/api/station/maintenance/tray",{"interval_days":3}).status_code==200
    assert next(t for t in c.get("/api/station").json()["maintenance"] if t["task"]=="tray")["last_done"]==t["last_done"]
    assert post(c,"/api/station/maintenance/tray",{"interval_days":0}).status_code==422
    assert post(c,"/api/station/maintenance/fake",{"interval_days":3}).status_code==404
    assert c.post("/api/station/maintenance/tray",json={"interval_days":3}).status_code==403
def test_workflow_clean_then_station(c):
    base="/api/automation/programs"
    spec={"name":"Wash and dry","blocks":[{"kind":"clean","rooms":["kitchen"],"mode":0,"passes":1},{"kind":"station","action":"wash"},{"kind":"station","action":"dry"}]}
    id=post(c,base,spec).json()["id"]
    assert post(c,base+"/"+id+"/start",{"key":"station-workflow"}).status_code==200
    e=c.app.state.engine
    async def tick():
        await e.refresh(force=True);await e.workflows.tick_locked()
    c.portal.call(tick);e.p.last-=60
    c.portal.call(tick);c.portal.call(tick)
    assert active(c)["action"]=="wash"
    assert cmd(c,"empty","interference").status_code==409
    e.p.started-=10;c.portal.call(tick);c.portal.call(tick)
    assert active(c)["action"]=="dry"
    e.p.started-=10;c.portal.call(tick)
    assert c.portal.call(e.workflows.runs)[0]["status"]=="completed"
    assert [r["action"] for r in c.get("/api/station").json()["history"]]==["dry","wash"]
def test_workflow_station_only(c):
    base="/api/automation/programs"
    r=post(c,base+"/preview",{"name":"station","blocks":[{"kind":"station","action":"empty"}]})
    assert r.status_code==200 and r.json()["steps"][0]["action"]=="empty"
    assert post(c,base+"/preview",{"name":"station","blocks":[{"kind":"station","action":"heater"}]}).status_code==422
def test_ha_station_contract(monkeypatch,tmp_path):
    monkeypatch.setenv("HA_TOKEN","fake-token");monkeypatch.setenv("HA_ENTITY","vacuum.deebot")
    monkeypatch.setenv("HA_STATION_ENTITY","sensor.station")
    monkeypatch.setenv("HA_CONTROLS",'{"wash":"button.wash"}')
    monkeypatch.setenv("HA_STATION_SENSORS",'{"clean_water":"binary_sensor.water","dirty_water":"sensor.dirty"}')
    p=HomeAssistant();asyncio.run(p.http.aclose())
    sent=[];state=["idle"]
    def handler(req):
        if req.method=="POST":
            sent.append((req.url.path,json.loads(req.content)));state[0]="washing_mop";return httpx.Response(200,json=[])
        ent=req.url.path.rsplit("/",1)[-1]
        values={"vacuum.deebot":("docked",{"supported_features":8192,"battery_level":70}),"sensor.station":(state[0],{}),"button.wash":("unknown",{}),"binary_sensor.water":("on",{}),"sensor.dirty":("unavailable",{})}
        val,attrs=values[ent]
        return httpx.Response(200,json={"entity_id":ent,"state":val,"attributes":attrs})
    p.http=httpx.AsyncClient(base_url="http://ha.local",transport=httpx.MockTransport(handler))
    with TestClient(create_app(p,str(tmp_path/"db"),token="long-secure-token",background=False)) as c:
        assert c.get("/api/station").status_code==401
        post(c,"/api/login",{"token":"long-secure-token"})
        assert "wash" in c.get("/api/state").json()["capabilities"]
        assert cmd(c,"wash").status_code==200
        assert sent==[("/api/services/button/press",{"entity_id":"button.wash"})]
        assert active(c)["status"]=="active"
        assert c.get("/api/station").json()["raw_state"]=="washing_mop"
        d=c.get("/api/station/diagnostics").json()
        assert d[0]["value"]=="on" and d[0]["unit"] is None and d[0]["available"]
        assert not d[1]["available"] and d[1]["value"] is None
        assert len(sent)==1
        state[0]="idle";fresh(c);assert active(c) is None
def test_station_sensor_mapping():
    assert parse_sensors('{"clean_water":"sensor.water"}')=={"clean_water":"sensor.water"}
    for v in ('[]','{"evil":"sensor.secret"}','{"clean_water":"button.wash"}','{"clean_water":"sensor.water","dirty_water":"sensor.water"}'):
        with pytest.raises(RuntimeError):parse_sensors(v)
def test_station_setup_roundtrip():
    old={"HA_CONTROLS":'{"volume":"number.volume","wash":"button.old"}',"HA_TOKEN":"unchanged"}
    out=station_config(old,"sensor.station",{"wash":"button.new","dry":"button.dry"},{"bag_life":"sensor.bag"})
    assert out["HA_TOKEN"]=="unchanged" and json.loads(out["HA_CONTROLS"])=={"volume":"number.volume","wash":"button.new","dry":"button.dry"}
    assert parse_sensors(out["HA_STATION_SENSORS"])=={"bag_life":"sensor.bag"}
    with pytest.raises(ValueError):station_config(old,"sensor.station",{"wash":"switch.bad"},{})
    with pytest.raises(ValueError):station_config(old,"sensor.station",{"wash":"button.same","dry":"button.same"},{})
def test_station_reminder_deduplicated(c):
    e=c.app.state.engine
    c.portal.call(lambda:e.db.write("INSERT INTO station_maintenance VALUES(?,?,?)",("tray",1,"2020-01-01T00:00:00+00:00")))
    c.portal.call(e.station.reminders)
    e.station.next_reminder_check=0;c.portal.call(e.station.reminders)
    rows=c.get("/api/automation/notifications").json()
    assert len([r for r in rows if r["kind"]=="station_maintenance"])==1
    assert any(r["page"]=="dock" for r in c.get("/api/automation/advice").json()["items"])
    assert not c.get("/api/history").json()["commands"]

def test_station_wizard_new_robot_drops_old_mapping(tmp_path):
    from desktop_setup import build_config
    from launch import save_config,load_config,validate_ha_url
    old={"VACUUM_PROVIDER":"home_assistant","VACUUM_TOKEN":"x"*16,"HA_URL":"http://ha.local","HA_TOKEN":"test","HA_ENTITY":"vacuum.old","HA_STATION_ENTITY":"sensor.old","HA_CONTROLS":'{"wash":"button.old"}'}
    out=build_config(old,"home_assistant",{"VACUUM_TOKEN":"","HA_URL":"http://ha.local","HA_TOKEN":"","HA_ENTITY":"vacuum.new"},validate_ha_url)
    assert "HA_CONTROLS" not in out and "HA_STATION_ENTITY" not in out
    out=station_config(out,"sensor.new",{"wash":"button.new"},{"dust_bag":"sensor.bag"})
    path=tmp_path/".env";save_config(path,out);loaded={};load_config(path,loaded)
    assert loaded==out
