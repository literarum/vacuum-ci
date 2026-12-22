"""In-app connection setup: discovery, test, live apply, generated password, loopback-only."""
import httpx, pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.config import load_config

H={"X-Vacuum-Client":"1"}

def ha():
    def handler(req):
        if req.headers.get("authorization")!="Bearer ha-token": return httpx.Response(401)
        if req.url.path=="/api/": return httpx.Response(200,json={"message":"API running."})
        if req.url.path=="/api/states":
            return httpx.Response(200,json=[{"entity_id":"vacuum.t30c","state":"docked","attributes":{"friendly_name":"Пылесос","battery_level":90}},
                                            {"entity_id":"image.t30c_map","state":"x","attributes":{"friendly_name":"Карта"}},
                                            {"entity_id":"camera.door","state":"x","attributes":{}},
                                            {"entity_id":"sensor.temp","state":"1","attributes":{}}])
        if req.url.path=="/api/states/vacuum.t30c":
            return httpx.Response(200,json={"state":"docked","attributes":{"battery_level":90,"supported_features":0}})
        return httpx.Response(404)
    return httpx.MockTransport(handler)

@pytest.fixture
def setup_client(tmp_path,monkeypatch):
    # setenv+delenv records the original value, so variables written by /apply are restored.
    for k in ("VACUUM_PROVIDER","VACUUM_TOKEN","ECOVACS_AK","ECOVACS_NICK","ECOVACS_REGION","HA_TOKEN","HA_ENTITY","HA_URL","HA_MAP_ENTITY","VACUUM_DB","HA_EVENTS","VACUUM_SETUP"):
        monkeypatch.setenv(k,"x"); monkeypatch.delenv(k)
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    monkeypatch.setenv("HA_EVENTS","0")
    app=create_app(None,str(tmp_path/"vacuum-none.sqlite3"),background=False)
    with TestClient(app) as c:
        c.tmp=tmp_path
        yield c

def test_status_reports_not_connected_and_allowed(setup_client):
    s=setup_client.get("/api/setup").json()
    assert s["allowed"] and s["provider"]=="none" and not s["password_set"] and s["retired"] is None
    assert "ECOVACS_AK" not in s["values"] and s["secrets"]=={"HA_TOKEN":False}

HA_VALUES={"HA_URL":"http://ha.local:8123","HA_TOKEN":"ha-token","HA_ENTITY":"vacuum.t30c"}

def test_apply_live_generates_password_and_keeps_browser_signed_in(setup_client):
    c=setup_client; c.app.state.setup_transport=ha()
    # Leftovers of the retired Open API connection are cleaned up on the next save.
    (c.tmp/".env").write_text('ECOVACS_AK="old-key"\nECOVACS_NICK="T30C"\n')
    t=c.post("/api/setup/test",json={"provider":"home_assistant","values":HA_VALUES},headers=H).json()
    assert t["state"]["battery"]==90
    r=c.post("/api/setup/apply",json={"provider":"home_assistant","values":HA_VALUES},headers=H)
    body=r.json(); assert r.status_code==200 and len(body["password"])>=16
    # No restart: the running server now uses the robot, and this browser is still signed in.
    state=c.get("/api/state").json()
    assert state["provider"]=="home_assistant" and state["state"]["battery"]==90
    saved={}; load_config(c.tmp/".env",saved)
    assert saved["VACUUM_PROVIDER"]=="home_assistant" and saved["HA_ENTITY"]=="vacuum.t30c" and saved["VACUUM_TOKEN"]==body["password"]
    assert "ECOVACS_AK" not in saved and "ECOVACS_NICK" not in saved
    assert (c.tmp/"vacuum-home_assistant.sqlite3").exists()   # separate database per adapter
    # A fresh browser needs the password.
    fresh=TestClient(c.app); assert fresh.get("/api/state").status_code==401
    # Secrets are never sent back.
    assert "ha-token" not in c.get("/api/setup").text

def test_failed_test_saves_nothing(setup_client):
    c=setup_client; c.app.state.setup_transport=ha()
    r=c.post("/api/setup/apply",json={"provider":"home_assistant","values":{**HA_VALUES,"HA_TOKEN":"wrong"}},headers=H)
    assert r.status_code==502 and not (c.tmp/".env").exists()
    assert c.get("/api/state").json()["provider"]=="none"

def test_home_assistant_discovery_suggests_robot_and_map(setup_client):
    c=setup_client; c.app.state.setup_transport=ha()
    v={"HA_URL":"http://ha.local:8123/","HA_TOKEN":"ha-token"}
    r=c.post("/api/setup/discover",json={"provider":"home_assistant","values":v},headers=H).json()
    assert r["devices"]==[{"id":"vacuum.t30c","name":"Пылесос","state":"docked","battery":90}]
    assert r["maps"][0]["id"]=="image.t30c_map"
    a=c.post("/api/setup/apply",json={"provider":"home_assistant","values":{**v,"HA_ENTITY":"vacuum.t30c"}},headers=H)
    assert a.status_code==200 and c.get("/api/state").json()["provider"]=="home_assistant"

@pytest.mark.parametrize("provider",["simulator","official","none"])
def test_demo_and_the_open_api_key_are_gone(setup_client,provider):
    """v0.27: people connect through Home Assistant only (the built-in one for the ECOVACS account)."""
    c=setup_client
    for path in ("/api/setup/test","/api/setup/apply","/api/setup/discover"):
        r=c.post(path,json={"provider":provider,"values":{}},headers=H)
        assert r.status_code==422, (path,r.status_code,r.text)
    assert not (c.tmp/".env").exists(), (c.tmp/".env").read_text()

@pytest.mark.parametrize("old",["simulator","official"])
def test_a_retired_way_in_the_settings_is_explained_not_used(tmp_path,monkeypatch,old):
    from vacuum.providers import make_provider
    for k in ("VACUUM_SETUP","HA_URL","HA_TOKEN","HA_ENTITY","VACUUM_HA_MANAGED","VACUUM_DEV_SIMULATOR"): monkeypatch.delenv(k,raising=False)
    monkeypatch.setenv("VACUUM_PROVIDER",old)
    p=make_provider()
    assert p.name=="none" and p.retired==old
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    with TestClient(create_app(p,str(tmp_path/"db"),token="",background=False)) as c:
        assert c.get("/api/setup").json()["retired"]==old
        c.app.state.setup_transport=httpx.MockTransport(lambda r:httpx.Response(404)); c.app.state.ha_candidates=[]
        scan=c.post("/api/setup/scan",json={},headers=H).json()
        assert "retired" in scan, scan
        assert scan["scenario"]=="fresh" and scan["retired"]==old and scan["recommended"]["provider"]=="account"
        assert any("больше не поддерживается" in f["title"] for f in scan["findings"])

def test_the_simulator_is_for_developers_only(monkeypatch):
    from vacuum.providers import make_provider
    monkeypatch.setenv("VACUUM_PROVIDER","simulator"); monkeypatch.setenv("VACUUM_DEV_SIMULATOR","1")
    assert make_provider().name=="simulator"

def test_validation_messages(setup_client):
    c=setup_client
    for values,msg in (({"HA_URL":"http://ha.local:8123","HA_TOKEN":"t"},"Choose the robot"),({"BAD":"x"},"Unknown setting"),({"ECOVACS_AK":"k"},"Unknown setting")):
        r=c.post("/api/setup/apply",json={"provider":"home_assistant","values":values},headers=H)
        assert r.status_code==422 and msg in r.json()["detail"]
    r=c.post("/api/setup/test",json={"provider":"home_assistant","values":{"HA_URL":"http://u:p@ha","HA_TOKEN":"t","HA_ENTITY":"vacuum.x"}},headers=H)
    assert r.status_code==422

def test_setup_only_from_this_computer(setup_client,monkeypatch):
    c=TestClient(setup_client.app,client=("192.168.1.20",5000))
    assert c.post("/api/setup/apply",json={"provider":"home_assistant","values":HA_VALUES},headers=H).status_code==403
    assert c.get("/api/setup").json()["allowed"] is False
    monkeypatch.setenv("VACUUM_SETUP","0")
    assert setup_client.post("/api/setup/apply",json={"provider":"home_assistant","values":HA_VALUES},headers=H).status_code==403
