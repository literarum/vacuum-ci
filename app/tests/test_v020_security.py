"""v0.20 items 21–32: connection check guard/latency, uptime, auto check, redacted report,
lockout, sessions, trusted proxies, OS keychain, DNS rebinding, sign-in log pruning."""
import asyncio, json, sys, time, types
from types import SimpleNamespace
import httpx, pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app, Engine, Store
from vacuum.check import checked
from vacuum.providers import Simulator, ProviderError
from vacuum import health, security, config

H={"X-Vacuum-Client":"1"}
KEYS=("VACUUM_PROVIDER","VACUUM_TOKEN","ECOVACS_AK","ECOVACS_NICK","ECOVACS_REGION","HA_TOKEN","HA_ENTITY","HA_URL","HA_MAP_ENTITY",
      "VACUUM_DB","HA_EVENTS","VACUUM_SETUP","HA_TLS_CERT","VACUUM_TRUSTED_PROXIES","VACUUM_SECRET_STORE","VACUUM_KEYRING_ID","VACUUM_ALLOWED_HOSTS")

@pytest.fixture
def env(tmp_path,monkeypatch):
    for k in KEYS: monkeypatch.setenv(k,"x"); monkeypatch.delenv(k)
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env")); monkeypatch.setenv("HA_EVENTS","0")
    return tmp_path

class Counting(Simulator):
    name="custom"
    def __init__(self): super().__init__(); self.reads=0; self.fail=False
    async def read(self):
        self.reads+=1; await asyncio.sleep(0.05)
        if self.fail: raise ProviderError("down")
        return await super().read()

# ---- 21/23: one check at a time, short reuse, time per step --------------------------------
def test_check_is_shared_cached_and_timed(tmp_path):
    async def go():
        e=Engine(Counting(),Store(str(tmp_path/"c.db")))
        a,b=await asyncio.gather(checked(e),checked(e))
        assert e.p.reads==1 and b.get("shared") and a["layers"]==b["layers"]
        c=await checked(e); assert c.get("cached") and e.p.reads==1
        e._check["at"]-=10
        await checked(e); assert e.p.reads==2
        robot=next(x for x in a["layers"] if x["id"]=="robot"); assert isinstance(robot["ms"],int) and robot["ms"]>=40
        e.db.db.close()
    asyncio.run(go())

# ---- 22: one deviceList per check for the official API; commands still re-verify ---------
def official(rows,calls):
    def handler(req):
        body=json.loads(req.content)
        if req.url.path.endswith("deviceList"): calls.append("list"); return httpx.Response(200,json={"code":0,"data":rows})
        calls.append(body["ctl"]["cmd"])
        d={"GetWorkState":{"robotState":{"state":"idle"},"stationState":{"state":"idle"}},"GetBatteryInfo":{"power":70},"GetAreaList":{"mid":"1","list":[{"mssid":"1","name":"Кухня"}]}}.get(body["ctl"]["cmd"],{})
        return httpx.Response(200,json={"code":0,"data":{"code":0,"data":{"ctl":{"data":d}}}})
    return handler

# ---- 24: uptime ledger only counts observed time ------------------------------------------
def test_uptime_counts_observed_time_and_disconnects(tmp_path):
    from datetime import datetime, timezone
    db=Store(str(tmp_path/"u.db")); e=SimpleNamespace(db=db,online=True)
    now=datetime(2026,12,3,10,15,tzinfo=timezone.utc)
    for mono in (0,30,60,90): health.record(e,now,mono)          # 90 s online
    e.online=False
    health.record(e,now,120); health.record(e,now,1000)           # 30 s offline, then a gap not observed
    db.event("connection",{"status":"offline"}); db.event("connection",{"status":"online"})
    s=health.summary(db,24,now)
    assert s["online_seconds"]==90 and s["offline_seconds"]==30 and s["percent"]==75.0 and s["disconnects"]==1
    assert s["coverage"]<0.01
    assert health.outages(db)[0]["to"] is not None
    db.db.close()

# ---- 26: automatic check after the connection drops ----------------------------------------
def test_auto_check_runs_once_when_connection_drops(tmp_path):
    async def go():
        e=Engine(Counting(),Store(str(tmp_path/"a.db"))); e.background=True
        await e.refresh(force=True); assert e.online
        e.p.fail=True; await e.refresh(force=True)
        assert not e.online and e._auto_check_task
        await e._auto_check_task
        h=health.offline_hint(e); assert h and h["title"]=="Робот"
        assert "Автопроверка: шаг «Робот»" in e.db.rows("SELECT data FROM events WHERE kind='connection' ORDER BY id DESC LIMIT 1")[0]["data"]
        e.online=True; await e.refresh(force=True)            # second drop within 10 min: no new check
        assert health.schedule_auto_check(e) is None
        e.db.db.close()
    asyncio.run(go())

# ---- 25: report hides secrets and personal values ------------------------------------------
def test_report_is_redacted(env,monkeypatch):
    monkeypatch.setenv("ECOVACS_NICK","МойСекретныйРобот"); monkeypatch.setenv("HA_URL","http://ha.home.lan:8123")
    monkeypatch.setenv("HA_TOKEN","tok-abcdefghijklmnop"); monkeypatch.setenv("VACUUM_PROVIDER","simulator")
    with TestClient(create_app(Simulator(),str(env/"r.db"),token="",background=False)) as c:
        db=c.app.state.engine.db
        c.portal.call(lambda:db.event("login",{"result":"Вход выполнен","address":"192.168.1.77"}))
        c.portal.call(lambda:db.event("command",{"action":"start","status":"ok","note":"from 10.1.2.3 МойСекретныйРобот"}))
        r=c.get("/api/system/report")
        assert r.status_code==200 and "attachment" in r.headers["content-disposition"]
        text=r.text; data=json.loads(text)
        for secret in ("МойСекретныйРобот","ha.home.lan","tok-abcdefghijklmnop","192.168.1.77","10.1.2.3"): assert secret not in text, secret
        assert data["settings"]["HA_TOKEN"]=="задано" and data["check"]["layers"] and data["version"]

# ---- 27: lockout after repeated wrong passwords --------------------------------------------
def test_lockout_blocks_one_address():
    lo=security.Lockout()
    for i in range(9): assert not lo.fail("1.1.1.1",now=i)
    assert lo.fail("1.1.1.1",now=9)
    with pytest.raises(Exception) as err: lo.check("1.1.1.1",now=10)
    assert err.value.status_code==429
    lo.check("2.2.2.2",now=10)                                     # other addresses unaffected
    lo.check("1.1.1.1",now=10+security.LOCK_SECONDS)               # expires
    for i in range(9): lo.fail("3.3.3.3",now=i*200)                # spread out: never locks
    assert not lo.fail("3.3.3.3",now=2000)

def test_locked_address_cannot_sign_in_even_with_right_password(env):
    with TestClient(create_app(Simulator(),str(env/"l.db"),token="right-password",background=False)) as c:
        c.app.state.lockout.locked["testclient"]=time.monotonic()+60
        r=c.post("/api/login",headers=H,json={"token":"right-password"})
        assert r.status_code==429 and "15 minutes" in r.json()["detail"]
        c.app.state.lockout.locked.clear()
        assert c.post("/api/login",headers=H,json={"token":"right-password"}).status_code==200

# ---- 28: sessions list and sign out elsewhere -----------------------------------------------
def test_sessions_are_listed_and_revoked(env):
    with TestClient(create_app(Simulator(),str(env/"s.db"),token="pw",background=False)) as c:
        assert c.post("/api/login",headers={**H,"User-Agent":"Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537"},json={"token":"pw"}).status_code==200
        st=c.app.state
        for n in range(2):
            sid=f"other-{n}"; st.sessions[sid]=time.time()+999; st.session_info[sid]={"created":time.time(),"seen":time.time(),"address":"192.168.1.9","agent":"Firefox/120 Android"}
        d=c.get("/api/sessions").json()
        assert len(d["sessions"])==3 and d["sessions"][0]["current"] and d["sessions"][0]["browser"]=="Chrome · Windows"
        other=d["sessions"][1]["id"]
        assert c.post("/api/sessions/revoke",headers=H,json={"id":other}).json()=={"ended":1,"current_ended":False}
        assert c.post("/api/sessions/revoke",headers=H,json={"id":other}).status_code==404
        assert c.post("/api/sessions/revoke",headers=H,json={"others":True}).json()["ended"]==1
        assert len(c.get("/api/sessions").json()["sessions"])==1
        mine=c.get("/api/sessions").json()["sessions"][0]["id"]
        assert c.post("/api/sessions/revoke",headers=H,json={"id":mine}).json()["current_ended"]
        assert c.get("/api/sessions").status_code==401

# ---- 29: X-Forwarded-For only from a trusted proxy ------------------------------------------
def req(peer,xff=None): return SimpleNamespace(client=SimpleNamespace(host=peer),headers={"x-forwarded-for":xff} if xff else {})

def test_forwarded_for_needs_a_trusted_proxy(monkeypatch):
    assert security.client_ip(req("203.0.113.5","127.0.0.1"))=="203.0.113.5"      # spoofing ignored
    monkeypatch.setenv("VACUUM_TRUSTED_PROXIES","127.0.0.1, 10.0.0.2")
    assert security.client_ip(req("127.0.0.1","198.51.100.7, 203.0.113.9, 10.0.0.2"))=="203.0.113.9"
    assert security.client_ip(req("127.0.0.1"))=="127.0.0.1"

def test_setup_is_closed_to_clients_behind_a_local_proxy(env,monkeypatch):
    with TestClient(create_app(None,str(env/"p.db"),token="",background=False)) as c:
        assert c.get("/api/setup").json()["allowed"]
        monkeypatch.setenv("VACUUM_TRUSTED_PROXIES","testclient")
        assert not c.get("/api/setup",headers={"X-Forwarded-For":"203.0.113.9"}).json()["allowed"]
        assert c.post("/api/setup/password/request",headers={**H,"X-Forwarded-For":"203.0.113.9"}).status_code==403
    with TestClient(create_app(None,str(env/"p2.db"),token="",background=False),client=("203.0.113.9",5000)) as c:
        assert not c.get("/api/setup",headers={"X-Forwarded-For":"127.0.0.1"}).json()["allowed"]

# ---- 31: DNS rebinding: a foreign Host header never reaches setup ----------------------------
@pytest.mark.parametrize("path,method",[("/api/setup","GET"),("/api/setup/discover","POST"),("/api/setup/apply","POST"),
                                        ("/api/setup/password/request","POST"),("/api/setup/ha-login?url=http://h:8123","GET"),("/api/setup/secret-store","GET")])
def test_foreign_host_header_is_rejected(env,path,method):
    with TestClient(create_app(None,str(env/"d.db"),token="",background=False)) as c:
        r=c.request(method,path,headers={**H,"Host":"attacker.example"},json={} if method=="POST" else None)
        assert r.status_code==400 and r.json()["detail"]=="Host not allowed"
        ok=c.request(method,path,headers={**H,"Host":"127.0.0.1:8765"},json={} if method=="POST" else None,follow_redirects=False)
        assert ok.status_code==302 or ok.json().get("detail")!="Host not allowed"

# ---- 30: optional OS keychain ---------------------------------------------------------------
@pytest.fixture
def fake_keyring(monkeypatch):
    store={}
    mod=types.ModuleType("keyring")
    mod.set_password=lambda s,k,v:store.__setitem__((s,k),v)
    mod.get_password=lambda s,k:store.get((s,k))
    mod.delete_password=lambda s,k:store.pop((s,k))
    monkeypatch.setitem(sys.modules,"keyring",mod)
    return store

def test_secrets_move_to_keychain_and_back(env,fake_keyring):
    path=env/".env"
    assert config.save_config(path,{"VACUUM_SECRET_STORE":"keyring","VACUUM_TOKEN":"pw-123456","HA_URL":"http://h:8123"})=="keyring"
    text=path.read_text(); assert "pw-123456" not in text and 'VACUUM_TOKEN="keyring:' in text
    got={}; config.load_config(path,got); assert got["VACUUM_TOKEN"]=="pw-123456" and got["HA_URL"]=="http://h:8123"
    config.save_config(path,got); assert "pw-123456" not in path.read_text()                  # round trip stays in keychain
    with TestClient(create_app(None,str(env/"k.db"),token="",background=False)) as c:
        assert c.get("/api/setup/secret-store").json()=={"store":"keyring","available":True,"wanted":True}
        assert c.post("/api/setup/secret-store",headers=H,json={"keyring":False}).json()["store"]=="file"
        assert 'VACUUM_TOKEN="pw-123456"' in path.read_text() and not fake_keyring               # copies removed
        assert c.post("/api/setup/secret-store",headers=H,json={"keyring":True}).json()["store"]=="keyring"

def test_notification_secrets_follow_storage_choice(env, fake_keyring):
    path=env/".env"
    key="VACUUM_MQTT"
    params={"mode":"all","host":"127.0.0.1","port":1883,"topic":"robot","tls":False}
    config.save_config(path,{"VACUUM_SECRET_STORE":"keyring","VACUUM_TOKEN":"unrelated"})
    with TestClient(create_app(None,str(env/"notify.db"),token="",background=False)) as c:
        assert c.post("/api/notifications/mqtt",headers=H,json=params).is_success
        assert "robot" not in path.read_text()
        assert any(k==key for _,k in fake_keyring)
        assert c.delete("/api/notifications/mqtt",headers=H).is_success
        assert not any(k==key for _,k in fake_keyring)
        assert list(fake_keyring.values())==["unrelated"]
        assert c.post("/api/notifications/mqtt",headers=H,json=params).is_success
        assert c.post("/api/setup/secret-store",headers=H,json={"keyring":False}).is_success
        assert "robot" in path.read_text() and not fake_keyring


def test_unavailable_keyring_does_not_overwrite_settings(env,fake_keyring,monkeypatch):
    path=env/".env"
    config.save_config(path,{"VACUUM_SECRET_STORE":"keyring","VACUUM_GITHUB_TOKEN":"unrelated"})
    original=path.read_bytes()
    monkeypatch.setitem(sys.modules,"keyring",None)
    with TestClient(create_app(None,str(env/"guard.db"),token="",background=False)) as c:
        params={"mode":"all","host":"127.0.0.1","port":1883,"topic":"robot","tls":False}
        assert c.post("/api/notifications/mqtt",headers=H,json=params).status_code==409
        assert path.read_bytes()==original
        assert c.post("/api/setup/secret-store",headers=H,json={"keyring":False}).status_code==409
        assert path.read_bytes()==original


def test_keychain_missing_keeps_file_and_says_so(env,monkeypatch):
    monkeypatch.setitem(sys.modules,"keyring",None)                 # import fails
    path=env/".env"
    assert config.save_config(path,{"VACUUM_SECRET_STORE":"keyring","VACUUM_TOKEN":"pw-123456"})=="file"
    assert 'VACUUM_TOKEN="pw-123456"' in path.read_text()
    with TestClient(create_app(None,str(env/"k.db"),token="",background=False)) as c:
        assert c.get("/api/setup/secret-store").json()["available"] is False
        assert c.post("/api/setup/secret-store",headers=H,json={"keyring":True}).status_code==409

# ---- 32: sign-in log is bounded on its own ---------------------------------------------------
def test_login_events_are_pruned_separately(tmp_path):
    db=Store(str(tmp_path/"p.db"))
    db.db.execute("INSERT INTO events(at,kind,data) VALUES('2020-01-01T00:00:00','login','{}')")
    db.db.executemany("INSERT INTO events(at,kind,data) VALUES(?,?,?)",[("2099-01-01T00:00:00","login","{}")]*600+[("2020-01-01T00:00:00","command","{}")]*5)
    db.db.commit(); db.prune()
    n=lambda k:db.rows("SELECT COUNT(*) AS n FROM events WHERE kind=?",(k,))[0]["n"]
    assert n("login")==500 and n("command")==5
    db.db.close()
