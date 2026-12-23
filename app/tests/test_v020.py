"""v0.20 first-launch items: name conflicts, region auto, HA address, password reset,
station bindings, pinned self-signed certificate, HA sign-in."""
import asyncio, base64, json, os, shutil, ssl, stat, subprocess, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import httpx, pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.config import load_config

H={"X-Vacuum-Client":"1"}
KEYS=("VACUUM_PROVIDER","VACUUM_TOKEN","ECOVACS_AK","ECOVACS_NICK","ECOVACS_REGION","HA_TOKEN","HA_ENTITY","HA_URL","HA_MAP_ENTITY",
      "VACUUM_DB","HA_EVENTS","VACUUM_SETUP","HA_TLS_CERT","HA_CONTROLS","HA_STATION_SENSORS","HA_STATION_ENTITY","HA_BATTERY_ENTITY")

@pytest.fixture
def env(tmp_path,monkeypatch):
    for k in KEYS: monkeypatch.setenv(k,"x"); monkeypatch.delenv(k)
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env")); monkeypatch.setenv("HA_EVENTS","0")
    return tmp_path

def client(tmp_path,token=""):
    return TestClient(create_app(None,str(tmp_path/"vacuum-none.sqlite3"),token=token,background=False))

def ecovacs(by_host):
    def handler(req):
        body=json.loads(req.content)
        if body.get("ak")!="ak-test-0001": return httpx.Response(200,json={"code":1})
        devices=by_host.get(req.url.host,[])
        if req.url.path.endswith("deviceList"): return httpx.Response(200,json={"code":0,"data":devices})
        cmd=body["ctl"]["cmd"]
        d={"GetWorkState":{"robotState":{"state":"idle"},"stationState":{"state":"idle"}},"GetBatteryInfo":{"power":70},
           "GetAreaList":{"mid":"1","list":[]}}.get(cmd,{"ret":"ok"})
        return httpx.Response(200,json={"code":0,"data":{"code":0,"data":{"ctl":{"data":d}}}})
    return httpx.MockTransport(handler)

# ---- 2: names contained in other names are flagged like the runtime does -----------------
# ---- 3: region is found automatically ------------------------------------------------------
# ---- 4: Home Assistant address on the local network ----------------------------------------
def test_ha_address_probe_uses_fixed_candidates(env):
    seen=[]
    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(401) if req.url.host=="homeassistant.local" else httpx.Response(404)
    with client(env) as c:
        c.app.state.setup_transport=httpx.MockTransport(handler)
        assert c.post("/api/setup/ha-probe",headers=H).json()["url"]=="http://homeassistant.local:8123"
        assert all(u.endswith("/api/") for u in seen)
        c.app.state.setup_transport=httpx.MockTransport(lambda req:httpx.Response(404))
        assert c.post("/api/setup/ha-probe",headers=H).json()["url"] is None

# ---- 1: password reset with a code shown on this computer -----------------------------------
def test_password_reset_needs_local_code_and_signs_out_others(env,capsys):
    (env/".env").write_text('VACUUM_TOKEN="old-password-1234567"\n')
    with client(env,token="old-password-1234567") as c:
        c.app.state.sessions["other-browser"]=9e12          # a browser signed in with the old password
        assert c.post("/api/setup/password/reset",headers=H,json={"code":"000000"}).status_code==409   # nothing requested
        r=c.post("/api/setup/password/request",headers=H)
        assert r.status_code==200, r.text
        f=env/"vacuum-reset-code.txt"; code=[w for w in f.read_text().split() if w.isdigit() and len(w)==6][0]
        if os.name=="nt":
            import win32api, win32security as sec, win32con, ntsecuritycon
            token=sec.OpenProcessToken(win32api.GetCurrentProcess(),win32con.TOKEN_QUERY)
            user=sec.GetTokenInformation(token,sec.TokenUser)[0]
            sd=sec.GetFileSecurity(str(f),sec.DACL_SECURITY_INFORMATION)
            acl=sd.GetSecurityDescriptorDacl()
            assert acl is not None and acl.GetAceCount()==1
            flags,mask,sid=acl.GetAce(0)
            assert flags==(sec.ACCESS_ALLOWED_ACE_TYPE,0) and sid==user
            assert mask & ntsecuritycon.FILE_GENERIC_READ==ntsecuritycon.FILE_GENERIC_READ
        else:
            assert stat.S_IMODE(f.stat().st_mode)==0o600
        assert code in capsys.readouterr().err
        assert c.post("/api/setup/password/reset",headers=H,json={"code":"999999" if code!="999999" else "111111"}).status_code==422
        ok=c.post("/api/setup/password/reset",headers=H,json={"code":code})
        assert ok.status_code==200 and len(ok.json()["password"])>=16 and not f.exists()
        new=ok.json()["password"]
        assert load_config_dict(env/".env")["VACUUM_TOKEN"]==new
        assert c.get("/api/state").status_code==200            # this browser is signed in
        assert "other-browser" not in c.app.state.sessions    # others must use the new password
        assert c.post("/api/setup/password/reset",headers=H,json={"code":code}).status_code==409   # one use

def test_password_reset_limits_attempts_and_env_passwords(env,monkeypatch):
    (env/".env").write_text('VACUUM_TOKEN="old-password-1234567"\n')
    with client(env,token="old-password-1234567") as c:
        c.post("/api/setup/password/request",headers=H); code=c.app.state.reset["code"]
        wrong="123456" if code!="123456" else "654321"
        for _ in range(5): c.post("/api/setup/password/reset",headers=H,json={"code":wrong})
        assert c.post("/api/setup/password/reset",headers=H,json={"code":code}).status_code==409
    with client(env,token="set-by-environment-123") as c:
        r=c.post("/api/setup/password/request",headers=H)
        assert r.status_code==409 and "outside" in r.json()["detail"]
    monkeypatch.setenv("VACUUM_SETUP","0")
    with client(env,token="old-password-1234567") as c:
        assert c.post("/api/setup/password/request",headers=H).status_code==403

def load_config_dict(path):
    d={}; load_config(path,d); return d

# ---- 6: station bindings suggested by name, confirmed, applied live -------------------------------
STATES=[{"entity_id":"vacuum.t30c","state":"docked","attributes":{"battery_level":80,"supported_features":8192|16}},
        {"entity_id":"button.t30c_empty_station","state":"x","attributes":{"friendly_name":"Опустошить"}},
        {"entity_id":"button.t30c_wash_mop","state":"x","attributes":{}},
        {"entity_id":"button.t30c_dry_mop","state":"x","attributes":{}},
        {"entity_id":"switch.t30c_auto_empty","state":"on","attributes":{}},
        {"entity_id":"sensor.t30c_station_state","state":"idle","attributes":{}},
        {"entity_id":"sensor.t30c_battery","state":"80","attributes":{}},
        {"entity_id":"sensor.t30c_clean_water","state":"ok","attributes":{}},
        {"entity_id":"sensor.t30c_mop_life","state":"50","attributes":{}},
        {"entity_id":"sensor.other_battery","state":"10","attributes":{}}]

def ha_transport():
    def handler(req):
        if req.headers.get("authorization")!="Bearer ha-token": return httpx.Response(401)
        if req.url.path=="/api/": return httpx.Response(200,json={"message":"API running."})
        if req.url.path=="/api/states": return httpx.Response(200,json=STATES)
        for x in STATES:
            if req.url.path=="/api/states/"+x["entity_id"]: return httpx.Response(200,json=x)
        return httpx.Response(404)
    return httpx.MockTransport(handler)

def connect_ha(c):
    c.app.state.setup_transport=ha_transport()
    r=c.post("/api/setup/apply",headers=H,json={"provider":"home_assistant","values":{"HA_URL":"http://ha.local:8123","HA_TOKEN":"ha-token","HA_ENTITY":"vacuum.t30c"}})
    assert r.status_code==200, r.text
    rt=c.app.state.runtime; p=c.app.state.engine.p
    p.http=httpx.AsyncClient(base_url=p.http.base_url,headers=p.http.headers,transport=ha_transport())
    return rt

def test_bindings_are_suggested_validated_and_applied(env):
    with client(env) as c:
        connect_ha(c)
        r=c.get("/api/setup/ha-bindings").json(); s=r["suggested"]
        assert s["controls"]["empty"]=="button.t30c_empty_station" and s["controls"]["wash"]=="button.t30c_wash_mop"
        assert s["controls"]["auto_empty"]=="switch.t30c_auto_empty" and s["sensors"]["clean_water"]=="sensor.t30c_clean_water"
        assert s["station"]=="sensor.t30c_station_state" and s["battery"]=="sensor.t30c_battery"   # robot's own, not other_battery
        assert s["sensors"]["mop_life"]=="sensor.t30c_mop_life"
        dup=c.post("/api/setup/ha-bindings",headers=H,json={"controls":{"empty":"button.t30c_wash_mop","wash":"button.t30c_wash_mop"}})
        assert dup.status_code==422
        bad=c.post("/api/setup/ha-bindings",headers=H,json={"controls":{"empty":"switch.t30c_auto_empty"}})
        assert bad.status_code==422
        ok=c.post("/api/setup/ha-bindings",headers=H,json={"controls":{"empty":s["controls"]["empty"],"wash":s["controls"]["wash"]},
                                                         "sensors":{"clean_water":s["sensors"]["clean_water"]},"station":s["station"],"battery":""})
        assert ok.status_code==200, ok.text
        saved=load_config_dict(env/".env")
        assert json.loads(saved["HA_CONTROLS"])=={"empty":"button.t30c_empty_station","wash":"button.t30c_wash_mop"}
        assert saved["HA_STATION_ENTITY"]=="sensor.t30c_station_state" and saved["HA_TOKEN"]=="ha-token"
        assert c.app.state.engine.p.controls.mapping["empty"]=="button.t30c_empty_station"   # applied without restart

def test_bindings_need_home_assistant(env):
    with client(env) as c:
        assert c.get("/api/setup/ha-bindings").status_code==409

# ---- 7: a self-signed Home Assistant certificate can be pinned ------------------------------------
@pytest.fixture
def tls_ha(tmp_path):
    if not shutil.which("openssl"): pytest.skip("openssl not available")
    key,crt=tmp_path/"k.pem",tmp_path/"c.pem"
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-keyout",str(key),"-out",str(crt),"-days","2",
                    "-subj","/CN=homeassistant.lan","-addext","subjectAltName=DNS:homeassistant.lan"],check=True,capture_output=True)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a): pass
        def do_GET(self):
            ok=self.headers.get("Authorization")=="Bearer ha-token"
            body=json.dumps(STATES if self.path=="/api/states" else STATES[0] if self.path=="/api/states/vacuum.t30c" else {"message":"API running."}).encode()
            self.send_response(200 if ok else 401); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
    srv=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(str(crt),str(key))
    srv.socket=ctx.wrap_socket(srv.socket,server_side=True)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    yield f"https://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()

def test_self_signed_certificate_is_shown_then_pinned(env,tls_ha):
    from vacuum import tlspin
    with client(env) as c:
        body={"provider":"home_assistant","values":{"HA_URL":tls_ha,"HA_TOKEN":"ha-token"}}
        r=c.post("/api/setup/discover",headers=H,json=body).json()
        cert=r["certificate"]; der=base64.b64decode(cert["der"])
        assert cert["fingerprint"]==tlspin.fingerprint(der) and not r["devices"]
        body["values"]["HA_TLS_CERT"]=cert["der"]
        found=c.post("/api/setup/discover",headers=H,json=body).json()
        assert [d["id"] for d in found["devices"]]==["vacuum.t30c"]
        body["values"]["HA_ENTITY"]="vacuum.t30c"
        assert c.post("/api/setup/apply",headers=H,json=body).status_code==200
        assert load_config_dict(env/".env")["HA_TLS_CERT"]==cert["der"]
        body["values"]["HA_TLS_CERT"]="bm90LWEtY2VydA=="
        assert c.post("/api/setup/discover",headers=H,json=body).status_code==422

def test_pinned_certificate_rejects_a_different_server(tls_ha, tmp_path):
    from vacuum import tlspin
    # Some Windows OpenSSL builds create a literal file named nul for os.devnull.
    key = tmp_path / "other-server.key"
    try:
        other = subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
            "-subj", "/CN=x", "-days", "1", "-outform", "DER",
        ], capture_output=True, check=True).stdout
    finally:
        key.unlink(missing_ok=True)
    async def go():
        async with httpx.AsyncClient(verify=tlspin.context(base64.b64encode(other).decode())) as c:
            with pytest.raises(httpx.ConnectError): await c.get(tls_ha+"/api/")
    asyncio.run(go())

# ---- 5: Home Assistant sign-in window -------------------------------------------------------------
def test_ha_sign_in_mints_a_long_lived_token_kept_server_side(env):
    from websockets.asyncio.server import serve
    minted="long-lived-token-for-vacuum-0123456789"
    async def handler(ws):
        await ws.send(json.dumps({"type":"auth_required"}))
        assert json.loads(await ws.recv())=={"type":"auth","access_token":"short-access"}
        await ws.send(json.dumps({"type":"auth_ok"}))
        m=json.loads(await ws.recv())
        assert m["type"]=="auth/long_lived_access_token" and m["client_name"].startswith("Vacuum")
        await ws.send(json.dumps({"id":1,"type":"result","success":True,"result":minted}))
    loop=asyncio.new_event_loop(); ready=threading.Event(); port={}; stop={}
    def run():
        asyncio.set_event_loop(loop)
        async def main():
            stop["e"]=asyncio.Event()
            async with serve(handler,"127.0.0.1",0) as s:
                port["p"]=s.sockets[0].getsockname()[1]; ready.set(); await stop["e"].wait()
        loop.run_until_complete(main())
    threading.Thread(target=run,daemon=True).start(); ready.wait(5)
    url=f"http://127.0.0.1:{port['p']}"
    def http(req):
        if req.url.path=="/auth/token":
            form=dict(x.split("=") for x in req.content.decode().split("&"))
            assert form["grant_type"]=="authorization_code" and form["code"]=="the-code"
            return httpx.Response(200,json={"access_token":"short-access","token_type":"Bearer"})
        if req.headers.get("authorization")!="Bearer "+minted: return httpx.Response(401)
        if req.url.path=="/api/": return httpx.Response(200,json={"message":"API running."})
        if req.url.path=="/api/states": return httpx.Response(200,json=STATES)
        return httpx.Response(404)
    with client(env) as c:
        c.app.state.setup_transport=httpx.MockTransport(http)
        r=c.get("/api/setup/ha-login",params={"url":url},follow_redirects=False)
        assert r.status_code==302 and r.headers["location"].startswith(url+"/auth/authorize?")
        state=dict(x.split("=") for x in r.headers["location"].split("?")[1].split("&"))["state"]
        assert not c.get("/api/setup/ha-login/status",params={"url":url}).json()["ready"]
        bad=c.get("/api/setup/ha-callback",params={"state":"forged","code":"the-code"})
        assert bad.status_code==400
        ok=c.get("/api/setup/ha-callback",params={"state":state,"code":"the-code"})
        assert ok.status_code==200 and "Вход выполнен" in ok.text and minted not in ok.text
        assert c.get("/api/setup/ha-login/status",params={"url":url}).json()["ready"]
        assert c.get("/api/setup/ha-callback",params={"state":state,"code":"the-code"}).status_code==400   # one use
        # Discovery works with no token typed: the signed-in token is used server-side.
        d=c.post("/api/setup/discover",headers=H,json={"provider":"home_assistant","values":{"HA_URL":url}}).json()
        assert [x["id"] for x in d["devices"]]==["vacuum.t30c"]
        assert minted not in json.dumps(c.get("/api/setup").json())
    loop.call_soon_threadsafe(stop["e"].set)

def test_ha_sign_in_rejects_bad_addresses_and_remote_clients(env):
    with client(env) as c:
        assert c.get("/api/setup/ha-login",params={"url":"http://user:pw@ha.local"},follow_redirects=False).status_code==422
        assert c.get("/api/setup/ha-login",params={"url":"ftp://ha.local"},follow_redirects=False).status_code==422
    os.environ["VACUUM_SETUP"]="0"
    try:
        with client(env) as c: assert c.get("/api/setup/ha-login",params={"url":"http://ha.local"},follow_redirects=False).status_code==403
    finally: os.environ.pop("VACUUM_SETUP")

# ---- 11-20: quiet hours, schedules, estimates ------------------------------------------------
from datetime import datetime, timedelta, timezone
from vacuum.app import Engine, Store
from vacuum.providers import Simulator
from vacuum.quiet import Quiet, Window, inside, ends_at
def utc(d,h,m=0): return datetime(2026,11,d,h,m,tzinfo=timezone.utc)   # 2026-11-23 is a Monday

def test_windows_per_weekday_and_midnight_belongs_to_start_day():
    q=Quiet(enabled=True,windows=[Window(start="23:00",end="07:00",weekdays=[4,5]),Window(start="13:00",end="15:00",weekdays=[6])])
    assert inside(q,utc(27,23,30)) and inside(q,utc(28,6,0))      # Fri night -> Sat morning
    assert inside(q,utc(29,6,0))                                  # Sat night -> Sun morning
    assert not inside(q,utc(30,6,0))                              # Sun night not selected
    assert not inside(q,utc(23,23,30)) and inside(q,utc(29,14,0)) and not inside(q,utc(28,14,0))
    assert ends_at(q,utc(28,6,0))==utc(28,7,0)
    legacy=Quiet.model_validate({"enabled":True,"start":"22:00","end":"08:00","timezone":"UTC"})
    assert legacy.windows[0].start=="22:00" and legacy.start=="22:00"

def test_quiet_api_rejects_empty_and_bad_days(env):
    with client(env) as c:
        assert c.put("/api/quiet-hours",headers=H,json={"enabled":True,"windows":[]}).status_code==422
        assert c.put("/api/quiet-hours",headers=H,json={"enabled":True,"windows":[{"start":"22:00","end":"08:00","weekdays":[7]}]}).status_code==422
        r=c.put("/api/quiet-hours",headers=H,json={"enabled":True,"windows":[{"start":"00:00","end":"00:00","weekdays":[0,1,2,3,4,5,6]}],"timezone":"UTC"}).json()
        assert r["active"] and r["until"] is None                         # every day, all day: no end

def engine(tmp_path,q):
    e=Engine(Simulator(),Store(str(tmp_path/"q.db")))
    e.db.write("INSERT INTO metadata VALUES('quiet_hours',?)",(q.model_dump_json(),))
    return e

def test_deferred_schedule_runs_after_quiet_hours(tmp_path):
    async def go():
        e=engine(tmp_path,Quiet(enabled=True,defer=True,windows=[Window(start="06:00",end="08:00")]))
        e.db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("s","Утро","07:00",0,1))
        await e.refresh(force=True)
        await e.tick_schedules(utc(24,7,0))
        assert not e.db.rows("SELECT * FROM commands") and "Отложено" in e.db.rows("SELECT data FROM events WHERE kind='schedule'")[-1]["data"]
        await e.run_deferred(utc(24,7,30)); assert not e.db.rows("SELECT * FROM commands")   # still quiet
        await e.run_deferred(utc(24,8,1))
        cmds=e.db.rows("SELECT * FROM commands")
        assert len(cmds)==1 and cmds[0]["key"].startswith("deferred-s-")
        await e.run_deferred(utc(24,8,2)); assert len(e.db.rows("SELECT * FROM commands"))==1   # once only
        e.db.db.close()
    asyncio.run(go())

def test_deferred_start_expires_and_respects_busy_robot(tmp_path):
    async def go():
        e=engine(tmp_path,Quiet(enabled=True,defer=True,windows=[Window(start="00:00",end="23:00")]))
        e.db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("s","Утро","07:00",0,1))
        await e.refresh(force=True)
        await e.tick_schedules(utc(24,7,0))
        await e.run_deferred(utc(24,23,30))          # 16.5 h later: too late, cancelled
        assert not e.db.rows("SELECT * FROM commands")
        assert "отменён" in e.db.rows("SELECT data FROM events WHERE kind='schedule'")[-1]["data"]
        e.db.db.close()
    asyncio.run(go())

def test_notify_rules_are_muted_in_quiet_hours(tmp_path):
    from vacuum.automation import tick
    async def go():
        e=engine(tmp_path,Quiet(enabled=True,windows=[Window(start="09:00",end="10:00")]))
        rule={"name":"n","at":"09:30","timezone":"UTC","weekdays":list(range(7)),"min_battery":0,"condition":"idle_or_docked","action":"notify","enabled":True}
        e.db.write("INSERT INTO local_rules VALUES('a',?,NULL)",(json.dumps(rule),))
        await e.refresh(force=True); await tick(e,utc(24,9,30))
        assert "приглушено" in e.db.rows("SELECT result FROM rule_runs")[0]["result"]
        e.db.db.close()
    asyncio.run(go())

def test_schedule_reports_quiet_conflict_and_state_flag(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        c.put("/api/quiet-hours",headers=H,json={"enabled":True,"windows":[{"start":"21:00","end":"23:00","weekdays":[0,1,2,3,4,5,6]}],"timezone":"UTC"})
        r=c.post("/api/schedules",headers=H,json={"name":"Вечер","at":"22:00","timezone":"UTC","enabled":False,"weekdays":[0,1,2,3,4]}).json()
        assert r["quiet_blocked_days"]==5
        ok=c.post("/api/schedules",headers=H,json={"name":"Утро","at":"10:00","timezone":"UTC","enabled":False}).json()
        assert ok["quiet_blocked_days"]==0
        rows={x["name"]:x for x in c.get("/api/schedules").json()}
        assert rows["Вечер"]["quiet_blocked_days"]==5
        assert "quiet_hours_active" in c.get("/api/state").json()

def test_estimate_before_start_uses_same_selection_or_single_rooms():
    from vacuum.insights import estimate
    T=datetime(2026,12,1,9,0,tzinfo=timezone.utc)
    def row(m,**s): return {"at":(T+timedelta(minutes=m)).isoformat(),"data":json.dumps(s)}
    def cmd(m,action,rooms=None): return {"at":(T+timedelta(minutes=m)).isoformat(),"action":action,"args":json.dumps({"rooms":rooms} if rooms else {}),"status":"acknowledged"}
    rows=[]; cmds=[]
    for start,length,act,rooms in ((0,30,"start",None),(100,10,"rooms",["k"]),(200,14,"rooms",["b"]),(300,22,"rooms",["k","b"])):
        cmds.append(cmd(start-1,act,rooms)); rows+= [row(start,status="cleaning"),row(start+length,status="docked")]
    assert estimate(rows,cmds)["minutes"]==30
    assert estimate(rows,cmds,("b","k"))["method"]=="same_selection" and estimate(rows,cmds,("b","k"))["minutes"]==22
    cmds=cmds[:3]   # forget the combined run: fall back to the sum of single-room runs
    r=estimate(rows,cmds,("k","b"))
    assert r["method"]=="sum_of_rooms" and r["minutes"]==24 and r["estimate"]
    assert not estimate(rows,cmds,("x",))["available"]

def test_insight_cache_refreshes_on_new_telemetry(tmp_path):
    from vacuum.insights import cached
    s=Store(str(tmp_path/"c.db")); calls=[]
    f=lambda:calls.append(1) or len(calls)
    assert cached(s,"k",f)==1 and cached(s,"k",f)==1
    s.write("INSERT INTO telemetry(at,data) VALUES('2026-12-01T00:00:00+00:00','{}')")
    assert cached(s,"k",f)==2
    s.db.close()

def test_charging_uses_learned_curve_near_full():
    from vacuum.insights import charging
    T=datetime(2026,12,1,9,0,tzinfo=timezone.utc)
    def row(m,b): return {"at":(T+timedelta(minutes=m)).isoformat(),"data":json.dumps({"status":"docked","battery":b})}
    history=[row(i*5,80+i) for i in range(21)]          # past: 80->100 at 12 %/h (1 % per 5 min)
    now_rows=[row(200,50),row(210,55)]                  # now: 30 %/h at 55 %
    r=charging(now_rows,now=T+timedelta(minutes=210),history=history)
    assert r["basis"]=="measured_curve" and r["curve_deciles"]==2 and not r["optimistic"]
    assert r["minutes_to_full"]==round(25/30*60+20/12*60)
    lin=charging(now_rows,now=T+timedelta(minutes=210))
    assert lin["basis"]=="measured_rate" and lin["optimistic"] and lin["minutes_to_full"]==90
