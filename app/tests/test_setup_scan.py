"""Connection wizard, step 1: the server recognises the situation (setup_auto.py) so the person
is not asked what is already known. Every scenario from docs/SETUP_SCENARIOS.md is covered here."""
import httpx, pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import HomeAssistant, Simulator
from vacuum.setup_auto import normalize_ha_url, url_variants

H={"X-Vacuum-Client":"1"}
KEYS=("VACUUM_PROVIDER","VACUUM_TOKEN","ECOVACS_AK","ECOVACS_NICK","ECOVACS_REGION","HA_TOKEN","HA_ENTITY","HA_URL",
      "HA_MAP_ENTITY","VACUUM_DB","HA_EVENTS","VACUUM_SETUP","VACUUM_HA_CANDIDATES","VACUUM_TRUSTED_PROXIES")

@pytest.fixture
def env(tmp_path,monkeypatch):
    for k in KEYS: monkeypatch.setenv(k,"x"); monkeypatch.delenv(k)
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env")); monkeypatch.setenv("HA_EVENTS","0")
    return tmp_path

def fake_ha(hosts=("ha.test:8123",),token="ha-token",robot="docked",entities=("vacuum.t30c",),api=True):
    """A Home Assistant at `hosts`; other hosts refuse the connection. robot=None → entity absent."""
    def handler(req):
        host=req.url.host+(f":{req.url.port}" if req.url.port else "")
        if host not in hosts: raise httpx.ConnectError("connection refused",request=req)
        if not api: return httpx.Response(200,text="<html>router</html>")
        if req.headers.get("authorization")!="Bearer "+token: return httpx.Response(401)
        if req.url.path=="/api/": return httpx.Response(200,json={"message":"API running."})
        states=[{"entity_id":e,"state":robot,"attributes":{"battery_level":70}} for e in entities if robot is not None]
        if req.url.path=="/api/states": return httpx.Response(200,json=states+[{"entity_id":"image.t30c_map","state":"x","attributes":{}}])
        if req.url.path.startswith("/api/states/vacuum."):
            eid=req.url.path.rsplit("/",1)[1]
            found=next((s for s in states if s["entity_id"]==eid),None)
            return httpx.Response(200,json=found) if found else httpx.Response(404,json={"message":"Entity not found."})
        return httpx.Response(404)
    return httpx.MockTransport(handler)

def ha_app(env,monkeypatch,transport,url="http://ha.test:8123",token="ha-token",entity="vacuum.t30c"):
    monkeypatch.setenv("HA_URL",url); monkeypatch.setenv("HA_TOKEN",token); monkeypatch.setenv("HA_ENTITY",entity)
    p=HomeAssistant(); p.http=httpx.AsyncClient(base_url=url,headers={"Authorization":"Bearer "+token},transport=transport)
    app=create_app(p,str(env/"ha.db"),token=PASS,background=False)
    app.state.setup_transport=transport; app.state.ha_candidates=["http://ha.test:8123"]
    return app

PASS="scan-test-password-123"
def real(c):
    """Real adapters need a password; sign in like the browser does."""
    assert c.post("/api/login",headers=H,json={"token":PASS}).status_code==200
    return c

def scan(c): r=c.post("/api/setup/scan",headers=H,json={}); assert r.status_code==200,r.text; return r.json()

# ---- address helpers ------------------------------------------------------------------------
def test_pasted_addresses_become_the_base_url():
    assert normalize_ha_url("192.168.1.5:8123/lovelace/0?edit=1")=="http://192.168.1.5:8123"
    assert normalize_ha_url(" https://ha.example.org/ ")=="https://ha.example.org"
    assert normalize_ha_url("homeassistant.local")=="http://homeassistant.local" and normalize_ha_url("")==""

def test_missing_port_is_tried_with_8123_only_for_plain_http():
    assert url_variants("http://192.168.1.5")==["http://192.168.1.5","http://192.168.1.5:8123"]
    assert url_variants("http://ha:8123")==["http://ha:8123"] and url_variants("https://ha.example.org")==["https://ha.example.org"]

# ---- not connected / demo -------------------------------------------------------------------
def test_fresh_with_home_assistant_on_the_network_recommends_it_with_the_address(env):
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False)) as c:
        c.app.state.setup_transport=fake_ha(); c.app.state.ha_candidates=["http://nothing.test:8123","http://ha.test:8123"]
        d=scan(c)
    assert d["scenario"]=="fresh" and d["recommended"]["provider"]=="home_assistant"
    assert d["recommended"]["values"]=={"HA_URL":"http://ha.test:8123"} and d["recommended"]["why"]
    assert any("найден Home Assistant" in f["title"] for f in d["findings"])

def test_fresh_without_anything_recommends_ecovacs_account(env):
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False)) as c:
        c.app.state.setup_transport=fake_ha(hosts=()); c.app.state.ha_candidates=["http://ha.test:8123"]
        d=scan(c)
    # v0.26: the ECOVACS account (e-mail + password) through the built-in Home Assistant.
    assert d["scenario"]=="fresh" and d["recommended"]["provider"]=="account"
    assert d["findings"][0]["status"]=="skip"

def test_a_saved_open_api_key_is_ignored_and_the_account_recommended(env,monkeypatch):
    monkeypatch.setenv("ECOVACS_AK","ak-saved")
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False)) as c:
        c.app.state.setup_transport=fake_ha(hosts=()); c.app.state.ha_candidates=[]
        d=scan(c)
    assert d["recommended"]["provider"]=="account" and not any("ключ" in f["title"] for f in d["findings"])

def test_saved_home_assistant_token_and_address_win(env,monkeypatch):
    monkeypatch.setenv("ECOVACS_AK","ak-saved"); monkeypatch.setenv("HA_TOKEN","t-saved"); monkeypatch.setenv("HA_URL","http://ha.test:8123")
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False)) as c:
        c.app.state.setup_transport=fake_ha(hosts=()); c.app.state.ha_candidates=[]
        d=scan(c)
    assert d["recommended"]=={"provider":"home_assistant","values":{"HA_URL":"http://ha.test:8123"},"why":d["recommended"]["why"]}
    assert "t-saved" not in str(d)

def test_the_developer_simulator_is_treated_as_not_connected(env):
    """People never see a demo: the wizard treats the test double like a fresh start."""
    with TestClient(create_app(Simulator(),str(env/"s.db"),token="",background=False)) as c:
        c.app.state.setup_transport=fake_ha(hosts=()); c.app.state.ha_candidates=[]
        d=scan(c)
    assert d["scenario"]=="fresh" and d["recommended"]["provider"]=="account"

def test_only_this_computer_may_scan(env):
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False),client=("203.0.113.9",5000)) as c:
        d=c.post("/api/setup/scan",headers=H,json={}).json()
    assert d["scenario"]=="blocked" and d["reason"] and d["recommended"] is None and not d["findings"]

# ---- configured: works -----------------------------------------------------------------------
def test_working_connection_is_reported_as_connected(env,monkeypatch):
    monkeypatch.setenv("HA_MAP_ENTITY","image.t30c_map")
    with TestClient(ha_app(env,monkeypatch,fake_ha())) as c: d=scan(real(c))
    assert d["scenario"]=="connected" and d["problem"] is None and d["hint"] is None
    assert any(f["status"]=="ok" and f["title"]=="Робот" for f in d["findings"])

def test_working_connection_without_map_is_connected_with_a_map_hint(env,monkeypatch):
    with TestClient(ha_app(env,monkeypatch,fake_ha())) as c: d=scan(real(c))
    assert d["scenario"]=="connected" and d["hint"]=="map"

# ---- configured: broken, each cause leads to its own fix --------------------------------------
def test_rejected_token_leads_to_sign_in_again(env,monkeypatch):
    with TestClient(ha_app(env,monkeypatch,fake_ha(token="new-token"))) as c: d=scan(real(c))
    assert d["scenario"]=="repair" and d["problem"]["reason"]=="token_rejected" and d["problem"]["fix"]=="token"

def test_home_assistant_that_moved_is_found_at_its_new_address(env,monkeypatch):
    app=ha_app(env,monkeypatch,fake_ha(hosts=("ha.test:8123",)),url="http://old.test:8123")
    with TestClient(app) as c: d=scan(real(c))
    assert d["problem"]["reason"]=="unreachable" and d["problem"]["fix"]=="address"
    assert d["recommended"]["values"]=={"HA_URL":"http://ha.test:8123"}
    assert any(f["title"]=="Home Assistant найден по другому адресу" for f in d["findings"])

def test_unreachable_home_assistant_with_nothing_found_still_points_at_the_address(env,monkeypatch):
    app=ha_app(env,monkeypatch,fake_ha(hosts=()))
    with TestClient(app) as c: d=scan(real(c))
    assert d["problem"]["fix"]=="address" and d["recommended"]=={"provider":"home_assistant","values":{}}

def test_robot_removed_from_home_assistant_is_told_apart_and_others_are_listed(env,monkeypatch):
    with TestClient(ha_app(env,monkeypatch,fake_ha(entities=("vacuum.t30c_omni",)))) as c: d=scan(real(c))
    assert d["problem"]["reason"]=="entity_missing" and d["problem"]["fix"]=="robot"
    assert any("vacuum.t30c_omni" in f["detail"] for f in d["findings"])

def test_robot_unavailable_in_the_integration_asks_to_check_the_robot(env,monkeypatch):
    with TestClient(ha_app(env,monkeypatch,fake_ha(robot="unavailable"))) as c: d=scan(real(c))
    assert d["problem"]["reason"]=="robot_unavailable" and d["problem"]["fix"]=="robot_power"
    assert d["problem"]["advice"]

# ---- discovery helpers used by the automatic steps --------------------------------------------
def ha_discover(c,url,token="ha-token"):
    return c.post("/api/setup/discover",headers=H,json={"provider":"home_assistant","values":{"HA_URL":url,"HA_TOKEN":token}})

def test_discover_corrects_a_pasted_dashboard_address_and_a_missing_port(env):
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False)) as c:
        c.app.state.setup_transport=fake_ha(hosts=("ha.test:8123",))
        r=ha_discover(c,"ha.test/lovelace/0"); assert r.status_code==200,r.text
        assert r.json()["url"]=="http://ha.test:8123" and r.json()["devices"]

def test_discover_tells_wrong_token_from_wrong_device_from_nothing(env):
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False)) as c:
        c.app.state.setup_transport=fake_ha()
        r=ha_discover(c,"http://ha.test:8123","wrong")
        assert r.status_code==422 and r.json()["detail"]=="Home Assistant rejected the token"   # not 401: that would end the app session
        c.app.state.setup_transport=fake_ha(api=False)
        assert ha_discover(c,"http://ha.test:8123").json()["detail"]=="This address answers, but it is not Home Assistant"
        c.app.state.setup_transport=fake_ha(hosts=())
        assert ha_discover(c,"http://ha.test:8123").json()["detail"]=="Home Assistant is not reachable at this address"

def test_ha_probe_uses_the_same_search(env):
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False)) as c:
        c.app.state.setup_transport=fake_ha(); c.app.state.ha_candidates=["http://ha.test:8123"]
        assert c.post("/api/setup/ha-probe",headers=H,json={}).json()=={"url":"http://ha.test:8123"}

def test_scan_reads_only(env):
    with TestClient(create_app(None,str(env/"n.db"),token="",background=False)) as c:
        c.app.state.setup_transport=fake_ha(); c.app.state.ha_candidates=["http://ha.test:8123"]
        scan(c)
    assert not (env/".env").exists()

def test_built_in_home_assistant_down_is_restarted_not_asked_about(env,monkeypatch):
    # v0.26: the saved Home Assistant is Vacuum's own; repair starts it instead of asking for an address.
    monkeypatch.setenv("VACUUM_HA_MANAGED","1"); monkeypatch.setenv("VACUUM_HA_PORT","8123")
    app=ha_app(env,monkeypatch,fake_ha(hosts=()),url="http://127.0.0.1:8123")
    started=[]
    class Local:
        state="off"; managed=True
        def start_background(self): started.append(1)
        async def stop(self): pass
    app.state.local_ha=Local()
    with TestClient(app) as c:
        d=scan(real(c))
        s=c.get("/api/setup").json()
    assert d["scenario"]=="repair" and d["problem"]["fix"]=="local_ha" and d["recommended"]["provider"]=="account"
    assert started and s["local_ha"] is True
