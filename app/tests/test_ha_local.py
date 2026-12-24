"""Built-in Home Assistant (v0.26): engine choice, start, provisioning, ECOVACS sign-in, API.

Home Assistant, Docker and the HA WebSocket are fakes here. The same flow was also run against
a real Home Assistant 2026.2.3 (see docs/RELEASE_0.26.md); a real ECOVACS sign-in was not."""
import asyncio, json, os
from pathlib import Path
import httpx, pytest
from fastapi.testclient import TestClient
from vacuum import ha_local
from vacuum.ha_local import LocalHA, EcovacsError
from vacuum.app import create_app
from vacuum.providers import Simulator

@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    for k in list(os.environ):
        if k.startswith(("VACUUM_HA_","HA_LOCAL_","HA_")): monkeypatch.delenv(k,raising=False)
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    monkeypatch.setattr(ha_local,"START_SECONDS",5)
    yield

class FakeHA:
    """Just enough of Home Assistant's HTTP API: onboarding, login, token, config flow, states."""
    def __init__(self,onboarded=False,flow_result="create_entry",robots=("vacuum.deebot_t30c",)):
        self.onboarded=onboarded; self.flow_result=flow_result; self.robots=robots; self.calls=[]; self.up=True
        self.password=None; self.entries=[]
    def __call__(self,req):
        path=req.url.path; self.calls.append((req.method,path))
        if not self.up: raise httpx.ConnectError("down")
        body=json.loads(req.content) if req.content and req.headers.get("content-type","").startswith("application/json") else {}
        if path=="/auth/providers": return httpx.Response(200,json={"providers":[{"type":"homeassistant"}]})
        if path=="/api/onboarding":
            if self.onboarded: return httpx.Response(404,text="404: Not Found")
            return httpx.Response(200,json=[{"step":s,"done":False} for s in ("user","core_config","analytics","integration")])
        if path=="/api/onboarding/users":
            self.password=body["password"]; self.onboarded=True; return httpx.Response(200,json={"auth_code":"code1"})
        if path.startswith("/api/onboarding/"): return httpx.Response(200,json={})
        if path=="/auth/login_flow": return httpx.Response(200,json={"type":"form","flow_id":"lf1","step_id":"init"})
        if path=="/auth/login_flow/lf1":
            ok=body.get("password")==self.password
            return httpx.Response(200,json={"type":"create_entry","result":"code2"} if ok else {"type":"form","errors":{"base":"invalid_auth"}})
        if path=="/auth/token": return httpx.Response(200,json={"access_token":"short","token_type":"Bearer"})
        if path=="/api/": return httpx.Response(200 if req.headers.get("authorization")=="Bearer long-lived-token-for-vacuum-tests" else 401,json={"message":"API running."})
        if path=="/api/config/config_entries/entry": return httpx.Response(200,json=self.entries)
        # The ECOVACS flow of Home Assistant 2026.12 (config_flow.py): mode, account, e-mailed code.
        def form(step,*fields,errors=None):
            return httpx.Response(200,json={"type":"form","flow_id":"f1","step_id":step,"errors":errors or {},
                                            "data_schema":[{"name":f} for f in fields]})
        if path=="/api/config/config_entries/flow": return form("user","mode")
        if path=="/api/config/config_entries/flow/f1":
            if getattr(self,"flow_gone",False): return httpx.Response(404,json={"message":"Flow not found"})
            if body=={"mode":"cloud"}: return form("auth","username","password","country")
            if "verification_code" in (body or {}):
                self.code_sent=body["verification_code"]
                if body["verification_code"]=="123456": return httpx.Response(200,json={"type":"create_entry","result":{"entry_id":"e1"}})
                return form("device_verification","verification_code",errors={"base":"invalid_verification_code"})
            self.submitted=body
            if self.flow_result=="create_entry": return httpx.Response(200,json={"type":"create_entry","result":{"entry_id":"e1"}})
            if self.flow_result=="verify": return form("device_verification","verification_code")
            return form("auth","username","password","country",errors={"base":self.flow_result})
        if path=="/api/states":
            return httpx.Response(200,json=[{"entity_id":r,"state":"docked","attributes":{"friendly_name":"T30C"}} for r in self.robots]
                                  +[{"entity_id":"image.deebot_t30c_map","state":"x"},{"entity_id":"sensor.other","state":"1"}])
        return httpx.Response(404)

class FakeWS:
    """mint_long_lived's WebSocket: auth, then a long-lived token."""
    def __init__(self,*a,**k): self.out=[{"type":"auth_required"}]
    async def __aenter__(self): return self
    async def __aexit__(self,*a): return False
    async def recv(self): return json.dumps(self.out.pop(0))
    async def send(self,raw):
        m=json.loads(raw)
        self.out.append({"type":"auth_ok"} if m["type"]=="auth" else {"id":m["id"],"type":"result","success":True,"result":"long-lived-token-for-vacuum-tests"})

class Runner:
    def __init__(self,docker="running",wsl="missing",distro=False,hass=False):
        self.docker=docker; self.wsl=wsl; self.distro=distro; self.hass=hass; self.cmds=[]
    async def __call__(self,*args,timeout=60,cwd=None):
        args=[str(a) for a in args]; self.cmds.append(args)
        if args[0]=="wsl.exe":
            if self.wsl=="missing": return 127,"not found"
            if args[1:]==["--list","--quiet"]: return 0,"U\x00b\x00u\x00n\x00t\x00u\x00\n"+("VacuumHA\n" if self.distro else "")
            if args[1]=="--import": self.distro=True; return 0,""
            if "test" in args: return (0 if self.hass else 1),""
            if "hostname" in args: return 0,getattr(self,"ip","172.24.1.5 ")
            if "-I" in args: return 0,json.dumps({"requirements":["home-assistant-frontend==1"],"constraints":"/opt/c.txt"})
            if "wslinfo" in args: return 0,getattr(self,"mode","nat")
            if "pip" in args: self.hass=True; return 0,"Resolved 300 packages in 2s\nPrepared 300 packages in 50s\nInstalled 300 packages in 3s"
            return 0,""
        if args[0]=="docker":
            if self.docker=="missing": return 127,"not found"
            if args[1:3]==["desktop","start"]: self.docker="running"; return 0,"started"
            if self.docker=="stopped": return 1,"Cannot connect to the Docker daemon"
            if args[1:3]==["container","inspect"] and "{{.State.Running}} {{.State.ExitCode}}" in args:
                if not (getattr(self,"container",None) or getattr(self,"created",False)): return 1,"no such"
                return 0,("true 0" if getattr(self,"running",False) else "false "+str(getattr(self,"exit",0)))
            if args[1:3]==["container","inspect"]:
                return (0,self.container) if getattr(self,"container",None) else (1,"no such")
            if args[1] in ("start","restart"): self.running=getattr(self,"start_runs",True)
            if args[1]=="exec" and "change_password" in args:
                if getattr(self,"users",["vacuum"]) and args[-2] in getattr(self,"users",["vacuum"]):
                    self.new_password=args[-1]; return 0,"Password changed"
                return 0,"User not found"
            if args[1]=="exec": return getattr(self,"inside",1),""
            if args[1:3]==["rm","-f"]: self.container=None; self.created=False; self.running=False
            if args[1:3]==["image","inspect"]: return 1,"no such"
            if args[1:3]==["volume","inspect"]: return (0,"[]") if getattr(self,"volume",False) else (1,"no such")
            if args[1]=="create": self.volume=True; self.created=True
            return 0,"ok"
        return 0,""

def manager(tmp_path,ha=None,runner=None,platform="linux"):
    ha=ha or FakeHA()
    m=LocalHA(base=tmp_path/"ha",runner=runner or Runner(),platform=platform,transport=httpx.MockTransport(ha))
    m.ws_connector=FakeWS
    return m,ha

def test_engines_explain_what_is_missing(tmp_path):
    m,_=manager(tmp_path,runner=Runner("missing"),platform="win32")
    e=asyncio.run(m.engines())
    assert e["docker"]=={"available":False,"running":False,"reason":"Docker не установлен."}
    assert e["python"]["available"] is False and "Docker" in e["python"]["reason"]
    m,_=manager(tmp_path,runner=Runner("stopped"))
    e=asyncio.run(m.engines())
    assert "не запущен" in e["docker"]["reason"] and e["python"]["available"] is True

def test_windows_without_docker_is_reported_not_attempted(tmp_path):
    m,_=manager(tmp_path,runner=Runner("missing"),platform="win32")
    assert asyncio.run(m.ensure_running()) is False
    assert m.state=="error" and "Docker" in m.error

def test_docker_engine_publishes_only_on_loopback_and_is_not_restarted_by_docker(tmp_path):
    runner=Runner()
    m,ha=manager(tmp_path,runner=runner,platform="win32")
    ha.up=False
    async def go():
        t=asyncio.create_task(m.ensure_running())
        await asyncio.sleep(0.3); ha.up=True
        return await t
    assert asyncio.run(go()) is True and m.state=="running"
    run=next(c for c in runner.cmds if c[:2]==["docker","create"])
    assert f"127.0.0.1:{m.port}:8123" in run and run[run.index("--restart")+1]=="no"
    assert run[run.index("-v")+1]==ha_local.VOLUME+":/config", "never a Windows folder: Docker Desktop breaks HA's writes"
    assert ["docker","cp",str(m.config_dir/"configuration.yaml"),ha_local.CONTAINER+":/config/configuration.yaml"] in runner.cmds
    assert ["docker","start",ha_local.CONTAINER] in runner.cmds
    assert ["docker","pull",ha_local.IMAGE] in runner.cmds
    cfg=(m.config_dir/"configuration.yaml").read_text()
    assert "server_port: 8123" in cfg and "server_host" not in cfg
    env=(tmp_path/".env").read_text()
    assert 'VACUUM_HA_MANAGED="1"' in env and 'VACUUM_HA_ENGINE="docker"' in env
    asyncio.run(m.stop())
    assert ["docker","stop","-t","30",ha_local.CONTAINER] in runner.cmds

def test_python_config_binds_to_loopback_and_keeps_a_user_edited_file(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8125")
    m,_=manager(tmp_path)
    m.write_config("python")
    f=m.config_dir/"configuration.yaml"
    assert "server_host: 127.0.0.1" in f.read_text() and "server_port: 8125" in f.read_text()
    f.write_text("homeassistant:\n  name: Mine\n")
    m.write_config("python")
    assert f.read_text()=="homeassistant:\n  name: Mine\n"

def test_already_running_home_assistant_is_adopted_without_installing(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8126")
    runner=Runner()
    m,_=manager(tmp_path,runner=runner)
    assert asyncio.run(m.ensure_running()) is True
    assert not any("pip" in c or "venv" in c for c in runner.cmds)

def test_fresh_home_assistant_is_onboarded_and_a_token_minted(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8127")
    m,ha=manager(tmp_path)
    assert asyncio.run(m.token())=="long-lived-token-for-vacuum-tests"
    env=(tmp_path/".env").read_text()
    assert 'HA_LOCAL_USER="vacuum"' in env and "HA_LOCAL_PASSWORD=" in env and ha.password and ha.password in env
    for step in ("core_config","analytics","integration"): assert ("POST","/api/onboarding/"+step) in ha.calls
    # Second time: onboarding is gone (404), the saved password signs in.
    ha2=FakeHA(onboarded=True); ha2.password=ha.password
    m2,_=manager(tmp_path,ha=ha2)
    assert asyncio.run(m2.token())=="long-lived-token-for-vacuum-tests" and ("POST","/auth/login_flow/lf1") in ha2.calls

def lost_password(tmp_path,monkeypatch,users=("vacuum",),saved=None):
    """Vacuum's folder replaced by a fresh download: .env gone, Home Assistant (Docker volume) kept."""
    monkeypatch.setenv("VACUUM_HA_PORT","8128"); monkeypatch.setenv("VACUUM_HA_ENGINE","docker")
    if saved: monkeypatch.setenv("HA_LOCAL_PASSWORD",saved)
    runner=Runner(); runner.users=list(users); runner.running=True
    ha=FakeHA(onboarded=True); ha.password="the-one-in-the-old-env"
    m,_=manager(tmp_path,ha=ha,runner=runner,platform="win32"); m.poll=0.01
    orig=runner.__call__
    async def run(*args,timeout=60,cwd=None):
        code,out=await orig(*args,timeout=timeout,cwd=cwd)
        if "change_password" in [str(a) for a in args] and code==0 and "changed" in out: ha.password=runner.new_password
        return code,out
    m.run=run
    return m,ha,runner

def test_lost_password_of_vacuums_own_home_assistant_is_reset_automatically(tmp_path,monkeypatch):
    m,ha,runner=lost_password(tmp_path,monkeypatch)
    assert asyncio.run(m.token())=="long-lived-token-for-vacuum-tests"
    cmd=next(c for c in runner.cmds if "change_password" in c)
    assert cmd[:6]==["docker","exec",ha_local.CONTAINER,"python3","-m","homeassistant"] and cmd[-4:-1]==["/config","change_password","vacuum"]
    assert ["docker","restart","-t","30",ha_local.CONTAINER] in runner.cmds, "a running Home Assistant keeps its users in memory"
    env=(tmp_path/".env").read_text()
    assert runner.new_password in env and os.environ["HA_LOCAL_PASSWORD"]==runner.new_password
    texts=[e["text"] for e in m.entries()]
    assert any("задаём новый" in t for t in texts) and not any(runner.new_password in t for t in texts)

def test_wrong_saved_password_is_reset_too(tmp_path,monkeypatch):
    m,ha,runner=lost_password(tmp_path,monkeypatch,saved="stale")
    assert asyncio.run(m.token())=="long-lived-token-for-vacuum-tests" and any("change_password" in c for c in runner.cmds)

def test_home_assistant_set_up_by_someone_else_is_not_taken_over(tmp_path,monkeypatch):
    m,ha,runner=lost_password(tmp_path,monkeypatch,users=("anna",))
    with pytest.raises(RuntimeError,match="настроен не Vacuum"): asyncio.run(m.token())
    assert ha.password=="the-one-in-the-old-env" and ["docker","restart","-t","30",ha_local.CONTAINER] not in runner.cmds

def test_ecovacs_sign_in_errors_are_plain_and_success_lists_robots(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8129")
    m,ha=manager(tmp_path,ha=FakeHA(flow_result="invalid_auth"))
    with pytest.raises(EcovacsError) as e: asyncio.run(m.add_ecovacs("long-lived-token-for-vacuum-tests","me@example.com","pw","RU"))
    assert e.value.code=="invalid_auth" and "e-mail или пароль" in str(e.value)
    assert ha.submitted=={"username":"me@example.com","password":"pw","country":"RU"}
    m,ha=manager(tmp_path)
    assert asyncio.run(m.add_ecovacs("long-lived-token-for-vacuum-tests","me@example.com","pw","RU"))=="e1"
    robots,maps=asyncio.run(m.entities("long-lived-token-for-vacuum-tests",wait=0))
    assert robots==[{"id":"vacuum.deebot_t30c","name":"T30C","state":"docked"}] and maps==["image.deebot_t30c_map"]

def test_existing_ecovacs_entry_for_the_same_account_is_reused(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8130")
    m,ha=manager(tmp_path)
    ha.entries=[{"domain":"ecovacs","title":"Me@Example.com","state":"loaded","entry_id":"old"}]
    assert asyncio.run(m.add_ecovacs("long-lived-token-for-vacuum-tests","me@example.com","pw","RU"))=="old"
    assert ("POST","/api/config/config_entries/flow") not in ha.calls

def test_api_flow_and_the_password_is_not_kept(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8131")
    m,ha=manager(tmp_path)
    app=create_app(Simulator()); app.state.local_ha=m
    with TestClient(app) as c:
        h={"x-vacuum-client":"1"}
        st=c.get("/api/setup/local-ha").json()
        assert st["state"]=="off" and st["version"]==ha_local.HA_VERSION
        # Not running yet: an immediate, plain "wait" instead of a request held for minutes.
        r=c.post("/api/setup/local-ha/ecovacs",json={"username":"me@example.com","password":"secret-pw","country":"RU"},headers=h)
        assert r.status_code==503 and r.json()["detail"]["code"]=="not_ready"
        for _ in range(50):
            if c.get("/api/setup/local-ha").json()["state"]=="running": break
            asyncio.run(asyncio.sleep(0.05))
        r=c.post("/api/setup/local-ha/ecovacs",json={"username":"me@example.com","password":"secret-pw","country":"RU"},headers=h)
        assert r.status_code==200, r.text
        assert r.json()["robots"][0]["id"]=="vacuum.deebot_t30c" and r.json()["url"]==m.url
        assert "secret-pw" not in (tmp_path/".env").read_text()
        # The token is kept server-side for discover/apply, never sent to the browser.
        assert "long-lived-token-for-vacuum-tests" not in r.text
        from vacuum.ha_login import token_for
        class R: pass
        rq=R(); rq.app=app
        assert token_for(rq,m.url)=="long-lived-token-for-vacuum-tests"
        bad=c.post("/api/setup/local-ha/ecovacs",json={"username":"me@example.com","password":"x","country":"Russia"},headers=h)
        assert bad.status_code==422
        login=c.get("/api/setup/local-ha/login").json()
        assert login["username"]=="vacuum" and login["password"]

def test_setup_api_is_refused_from_the_network(tmp_path):
    m,_=manager(tmp_path)
    app=create_app(Simulator()); app.state.local_ha=m
    with TestClient(app,client=("192.168.1.20",5000)) as c:
        assert c.get("/api/setup/local-ha").status_code==403
        assert c.get("/api/setup/local-ha/login").status_code==403

def test_local_password_can_live_in_the_keychain():
    from vacuum.config import SECRET_KEYS
    assert "HA_LOCAL_PASSWORD" in SECRET_KEYS

def test_quit_stops_the_background_server_only_from_this_computer(tmp_path):
    m,_=manager(tmp_path)
    app=create_app(Simulator()); app.state.local_ha=m
    class Server: should_exit=False
    app.state.uvicorn_server=Server
    with TestClient(app,client=("192.168.1.20",5000)) as c:
        assert c.post("/api/system/quit",headers={"x-vacuum-client":"1"}).status_code==403
    with TestClient(app) as c:
        assert c.post("/api/system/quit",headers={"x-vacuum-client":"1"}).json()["ok"] is True
        for _ in range(30):
            if Server.should_exit: break
            asyncio.run(asyncio.sleep(0.05))
            c.get("/api/health")
    assert Server.should_exit is True

def test_choosing_another_connection_turns_the_built_in_home_assistant_off(tmp_path,monkeypatch):
    from vacuum.config import load_config, save_config
    save_config(tmp_path/".env",{"VACUUM_HA_MANAGED":"1","VACUUM_HA_PORT":"8132","VACUUM_HA_ENGINE":"python"})
    monkeypatch.setenv("VACUUM_HA_MANAGED","1")
    m,_=manager(tmp_path); stopped=[]
    async def stop(): stopped.append(True)
    m.stop=stop; m.start_background=lambda:None
    def own_ha(req):    # the person's own Home Assistant elsewhere on the network
        if req.url.path=="/api/": return httpx.Response(200,json={"message":"API running."})
        if req.url.path=="/api/states/vacuum.mine": return httpx.Response(200,json={"state":"docked","attributes":{"battery_level":50}})
        return httpx.Response(404)
    for k in ("HA_URL","HA_TOKEN","HA_ENTITY","HA_MAP_ENTITY"): monkeypatch.setenv(k,"x"); monkeypatch.delenv(k)
    app=create_app(Simulator()); app.state.local_ha=m; app.state.setup_transport=httpx.MockTransport(own_ha)
    with TestClient(app) as c:
        r=c.post("/api/setup/apply",json={"provider":"home_assistant","values":{"HA_URL":"http://ha.home:8123","HA_TOKEN":"tok","HA_ENTITY":"vacuum.mine"}},headers={"x-vacuum-client":"1"})
        assert r.status_code==200, r.text
    cfg={};load_config(tmp_path/".env",cfg)
    assert cfg["VACUUM_HA_MANAGED"]=="0" and os.environ["VACUUM_HA_MANAGED"]=="0" and stopped
    assert cfg["VACUUM_HA_PORT"]=="8132", "its files and port stay for a quick switch back"


# ---- v0.28: Windows without a Docker window, progress ----------------------------------------
def test_windows_prefers_wsl_over_starting_docker_desktop(tmp_path):
    m,_=manager(tmp_path,runner=Runner("stopped",wsl="ok"),platform="win32")
    engine,e=asyncio.run(m.choose())
    assert engine=="wsl" and e["docker"]["available"] and "сам в фоне" in e["docker"]["reason"]
    m,_=manager(tmp_path,runner=Runner("running",wsl="ok"),platform="win32")
    assert asyncio.run(m.choose())[0]=="docker", "a Docker that already runs is the quickest"

def test_windows_without_wsl_and_docker_offers_to_enable_wsl(tmp_path):
    m,_=manager(tmp_path,runner=Runner("missing"),platform="win32")
    e=asyncio.run(m.engines())
    assert e["wsl"]["installable"] and "разрешение" in e["wsl"]["reason"]
    assert asyncio.run(m.ensure_running()) is False and "Подсистема Windows для Linux" in m.error

def test_stopped_docker_desktop_is_started_in_the_background_and_stopped_again(tmp_path):
    runner=Runner("stopped")
    m,ha=manager(tmp_path,runner=runner,platform="win32")
    ha.up=False
    async def go():
        t=asyncio.create_task(m.ensure_running())
        await asyncio.sleep(0.3); ha.up=True
        return await t
    assert asyncio.run(go()) is True, m.error
    assert ["docker","desktop","start","--timeout","200"] in runner.cmds, "no window, no person"
    asyncio.run(m.stop())
    assert ["docker","desktop","stop"] in runner.cmds

def test_wsl_install_checks_the_image_and_installs_inside_its_own_distribution(tmp_path,monkeypatch):
    import io, tarfile, hashlib
    rootfs=b"fake rootfs"
    monkeypatch.setattr(ha_local,"ROOTFS_SHA256",hashlib.sha256(rootfs).hexdigest())
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode="w:gz") as t:
        data=b"#!uv"; info=tarfile.TarInfo("uv-x86_64-unknown-linux-gnu/uv"); info.size=len(data); t.addfile(info,io.BytesIO(data))
    files={ha_local.ROOTFS_URL:rootfs,ha_local.UV_LINUX_URL:buf.getvalue()}
    dl=httpx.MockTransport(lambda r:httpx.Response(200,content=files[str(r.url)],headers={"content-length":str(len(files[str(r.url)]))}))
    runner=Runner(wsl="ok")
    m=LocalHA(base=tmp_path/"ha",runner=runner,platform="win32",download_transport=dl)
    m.state="installing"; seen=[]
    real_mark=m.mark
    m.mark=lambda f:(real_mark(f),seen.append(m.progress))
    asyncio.run(m.install_wsl())
    imp=next(c for c in runner.cmds if "--import" in c)
    assert imp[2]=="VacuumHA" and imp[-2:]==["--version","2"]
    pip=next(c for c in runner.cmds if "pip" in c)
    assert pip[:6]==["wsl.exe","-d","VacuumHA","--user","root","--exec"] and "homeassistant=="+ha_local.HA_VERSION in pip and "tzdata" in pip
    assert (m.base/"wsl"/"uv").read_bytes()==b"#!uv"
    assert seen==sorted(seen) and m.progress>=70, "progress only goes forward"
    # A corrupted download is refused.
    monkeypatch.setattr(ha_local,"ROOTFS_SHA256","0"*64)
    m2=LocalHA(base=tmp_path/"ha2",runner=Runner(wsl="ok"),platform="win32",download_transport=dl)
    with pytest.raises(RuntimeError,match="контрольная сумма"): asyncio.run(m2.install_wsl())
    # Stopping terminates the distribution (and Home Assistant inside it).
    monkeypatch.setenv("VACUUM_HA_ENGINE","wsl"); monkeypatch.setenv("VACUUM_HA_MANAGED","1")
    asyncio.run(m.stop())
    assert ["wsl.exe","--terminate","VacuumHA"] in runner.cmds

def test_wsl_home_assistant_listens_on_loopback(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8131")
    m,_=manager(tmp_path,platform="win32")
    m.write_config("wsl")
    assert "server_host: 127.0.0.1" in (m.config_dir/"configuration.yaml").read_text()
    assert ha_local.wsl_path(r"C:\Users\Аня\Vacuum\uv")=="/mnt/c/Users/Аня/Vacuum/uv"

def test_progress_uses_real_milestones_and_never_jumps_back(tmp_path):
    m,_=manager(tmp_path)
    m.state="installing"; m.phase(15,82,240)
    assert 15<=m.progress_now()<82
    for line,expected in (("Resolved 300 packages in 2s",23),("Prepared 300 packages in 40s",74),("Installed 300 packages in 3s",82)):
        m.uv_line(line); assert m.progress_now()>=expected
    m.phase(10,82,300); m._layers={}
    for line in ("aaaaaaaaaaaa: Pulling fs layer","bbbbbbbbbbbb: Pulling fs layer","aaaaaaaaaaaa: Pull complete"):
        m.docker_line(line)
    assert m.progress_now()>=82, "an earlier, higher value is kept"
    m._set("running"); assert m.status()["progress"]==100
    m._set("stopped"); assert m.status()["progress"] is None

def test_first_start_reports_progress_while_waiting(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8133")
    m,ha=manager(tmp_path,runner=Runner(),platform="win32")
    ha.up=False; seen=[]
    async def go():
        t=asyncio.create_task(m.ensure_running())
        for _ in range(5):
            await asyncio.sleep(0.05); seen.append(m.status()["progress"])
        ha.up=True; return await t
    assert asyncio.run(go()) is True
    nums=[x for x in seen if x is not None]
    assert nums and all(0<=x<100 for x in nums) and m.status()["progress"]==100

def test_enable_wsl_asks_windows_and_reports_a_restart(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from vacuum.app import create_app
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    runner=Runner("missing")
    from vacuum.providers import NotConnected
    app=create_app(NotConnected(),str(tmp_path/"db"),token="",background=False)
    app.state.local_ha=LocalHA(base=tmp_path/"ha",runner=runner,platform="win32")
    with TestClient(app) as c:
        r=c.post("/api/setup/local-ha/enable-wsl",json={},headers={"x-vacuum-client":"1"})
    assert r.status_code==200 and r.json()["restart"] is True
    ps=next(c for c in runner.cmds if c[0]=="powershell.exe")
    assert "--no-distribution" in ps[-1] and "RunAs" in ps[-1]


def test_fresh_home_assistant_counts_as_responding(tmp_path,monkeypatch):
    """Real HA 2026.2.3 before onboarding: GET /auth/providers -> 400 onboarding_required."""
    monkeypatch.setenv("VACUUM_HA_PORT","8134")
    m=LocalHA(base=tmp_path/"ha",runner=Runner(),transport=httpx.MockTransport(
        lambda r:httpx.Response(400,json={"message":"Onboarding not finished","code":"onboarding_required"})))
    assert asyncio.run(m.responding()) is True
    m=LocalHA(base=tmp_path/"ha",runner=Runner(),transport=httpx.MockTransport(lambda r:httpx.Response(400,json={"message":"nope"})))
    assert asyncio.run(m.responding()) is False

def test_install_needs_no_compiler(tmp_path):
    """lru-dict is lifted to a version with ready-made builds for Python 3.13 everywhere."""
    runner=Runner()
    m=LocalHA(base=tmp_path/"ha",runner=runner,platform="linux")
    asyncio.run(m.install_python())
    pip=next(c for c in runner.cmds if "pip" in c and "install" in c and "homeassistant=="+ha_local.HA_VERSION in c)
    assert pip[pip.index("--override")+1]==str(m.base/"overrides.txt")
    assert (m.base/"overrides.txt").read_text().strip()=="lru-dict==1.4.1" and "tzdata" in pip


# ---- v0.28.1: "Home Assistant не ответил за 15 минут" -------------------------------------------
REAL_LOG="""2026-12-03 14:07:49.732 WARNING (MainThread) [aiohttp_fast_zlib] zlib_ng and isal are not available
2026-12-03 14:07:50.100 INFO (SyncWorker_0) [homeassistant.util.package] Attempting install of home-assistant-frontend==20260128.6
2026-12-03 14:09:50.100 ERROR (SyncWorker_0) [homeassistant.util.package] Unable to install package home-assistant-frontend==20260128.6: error: Failed to fetch
2026-12-03 14:09:51.000 WARNING (MainThread) [homeassistant.bootstrap] Detected that frontend did not load. Activating recovery mode
2026-12-03 14:09:52.000 INFO (MainThread) [homeassistant.bootstrap] Starting in recovery mode
"""

def test_start_signals_read_home_assistant_log_lines():
    sig=ha_local.start_signals(REAL_LOG)
    assert sig["recovery"] and sig["failed"]==["home-assistant-frontend==20260128.6"] and not sig["up"]
    sig=ha_local.start_signals("x INFO [homeassistant.components.http] Now listening on port 8124\n")
    assert sig["up"] and not sig["recovery"]
    assert ha_local.start_signals("x ERROR [homeassistant.components.http] Failed to create HTTP server at port 8123: [Errno 98] address in use")["port_busy"]

def test_requirements_script_follows_dependencies(tmp_path):
    import subprocess, sys
    pkg=tmp_path/"homeassistant"; (pkg/"components").mkdir(parents=True); (pkg/"__init__.py").write_text("")
    (pkg/"package_constraints.txt").write_text("lru-dict==1.3.0\n")
    for d,m in {"frontend":{"requirements":["home-assistant-frontend==1"],"dependencies":["http","backup"]},
                "http":{"requirements":[]},"backup":{"requirements":["cronsim==2.7"]},"unused":{"requirements":["nope==1"]}}.items():
        (pkg/"components"/d).mkdir(); (pkg/"components"/d/"manifest.json").write_text(json.dumps(m))
    script=tmp_path/"s.py"; script.write_text(ha_local.REQS_SCRIPT)
    out=subprocess.run([sys.executable,str(script),"frontend","ecovacs"],env={**os.environ,"PYTHONPATH":str(tmp_path)},capture_output=True,text=True,check=True).stdout
    found=json.loads(out)
    assert found["requirements"]==["cronsim==2.7","home-assistant-frontend==1"] and found["constraints"].endswith("package_constraints.txt")
    assert set(ha_local.FIRST_START)>={"frontend","onboarding","ecovacs","backup","http"}

def test_first_start_packages_are_installed_with_home_assistant_once(tmp_path):
    runner=Runner(wsl="ok",distro=True,hass=True)
    m=LocalHA(base=tmp_path/"ha",runner=runner,platform="win32")
    m.state="installing"; m.progress=60
    asyncio.run(m.install_first_start("wsl"))
    pip=[c for c in runner.cmds if "pip" in c]
    assert len(pip)==1 and "home-assistant-frontend==1" in pip[0]
    assert pip[0][pip[0].index("--constraint")+1]=="/opt/c.txt" and "--override" in pip[0]
    assert m.step=="deps" and m.progress>=70
    asyncio.run(m.install_first_start("wsl"))
    assert len([c for c in runner.cmds if "pip" in c])==1, "once per Home Assistant version"

def test_recovery_mode_is_reported_at_once_not_after_15_minutes(tmp_path,monkeypatch):
    monkeypatch.setattr(ha_local,"START_SECONDS",60)
    monkeypatch.setenv("VACUUM_HA_PORT","8135")
    m,ha=manager(tmp_path); ha.up=False
    m.base.mkdir(parents=True); (m.base/"home-assistant-process.log").write_text(REAL_LOG)
    import time
    t0=time.monotonic()
    with pytest.raises(RuntimeError) as e: asyncio.run(m._wait_until_up("python"))
    assert time.monotonic()-t0<10
    assert "не смог скачать" in str(e.value) and "home-assistant-frontend" in str(e.value) and "15 минут" not in str(e.value)

def test_a_taken_port_is_replaced_and_home_assistant_restarted(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8136")
    m,ha=manager(tmp_path); ha.up=False
    m.base.mkdir(parents=True); log=m.base/"home-assistant-process.log"
    log.write_text("x ERROR [homeassistant.components.http] Failed to create HTTP server at port 8136: address in use\n")
    spawned=[]
    async def spawn(engine):
        spawned.append(m.port); m._log_pos=log.stat().st_size; ha.up=True
    async def kill(engine): pass
    m._spawn=spawn; m._kill=kill
    assert asyncio.run(m._wait_until_up("python")) is True
    assert spawned and spawned[0]!=8136 and m.port==spawned[0]
    assert f"server_port: {m.port}" in (m.config_dir/"configuration.yaml").read_text()
    assert f'VACUUM_HA_PORT="{m.port}"' in (tmp_path/".env").read_text()

def test_wsl_listens_on_its_own_address_too_except_in_mirrored_mode(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8137")
    runner=Runner(wsl="ok",distro=True,hass=True)
    m=LocalHA(base=tmp_path/"ha",runner=runner,platform="win32")
    asyncio.run(m.wsl_config())
    cfg=(m.base/"wsl-configuration.yaml").read_text()
    assert m.wsl_ip=="172.24.1.5" and "- 127.0.0.1" in cfg and "- 172.24.1.5" in cfg and "server_port: 8137" in cfg
    runner.mode="mirrored"; runner.ip="192.168.1.20 "
    asyncio.run(m.wsl_config())
    cfg=(m.base/"wsl-configuration.yaml").read_text()
    assert m.wsl_ip is None and "server_host: 127.0.0.1\n" in cfg and "192.168" not in cfg, "never on the home network"
    assert ha_local.private_ipv4("127.0.0.1 169.254.1.1 8.8.8.8 172.20.0.3")=="172.20.0.3"

def test_relay_reaches_home_assistant_in_wsl_when_forwarding_does_not(tmp_path,monkeypatch):
    """Exercise both real TCP hops, including on macOS without a 127.0.0.2 alias."""
    port=ha_local.free_port(18200)
    monkeypatch.setenv("VACUUM_HA_PORT",str(port))
    m=LocalHA(base=tmp_path/"ha",runner=Runner(),platform="win32"); m.wsl_ip="127.0.0.2"
    async def fake_ha(reader,writer):
        await reader.readuntil(b"\r\n\r\n")
        body=b'{"providers":[]}'
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: %d\r\nconnection: close\r\n\r\n%s" % (len(body),body))
        await writer.drain(); writer.close()
    async def go():
        srv=await asyncio.start_server(fake_ha,"127.0.0.1",0)
        upstream=srv.sockets[0].getsockname()[1]
        assert upstream!=port
        # Only translate the simulated WSL endpoint. The probe and relay must
        # still connect to the correct host and port and exchange real HTTP.
        loop=asyncio.get_running_loop()
        connect=loop.create_connection
        async def connect_local(factory,host=None,port=None,**kwargs):
            if host=="127.0.0.2":
                assert port==m.port
                host,port="127.0.0.1",upstream
            return await connect(factory,host,port,**kwargs)
        monkeypatch.setattr(loop,"create_connection",connect_local)
        try:
            assert await m.responding() is False
            assert await m.relay_to_wsl() is True
            assert await m.responding() is True
        finally:
            await m.stop(); srv.close()
        assert m.relay is None
    asyncio.run(go())

# ---- connection journal (v0.30) ----------------------------------------------------------------
def test_mask_hides_secrets_and_email():
    t=ha_local.mask('password: hunter2 token=abc.def Authorization: Bearer eyJhbGciOi.payload.sig me.name@example.com "access_token":"zzz"')
    for secret in ("hunter2","abc.def","eyJhbGciOi","me.name@","zzz"): assert secret not in t
    assert "m***@example.com" in t and ha_local.mask("Запускаем Home Assistant")=="Запускаем Home Assistant"

def test_journal_records_steps_errors_with_hints_and_survives_a_restart(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8140")
    m,_=manager(tmp_path)
    m._set("installing","python"); m._set("installing","python")          # no duplicate line
    m._set("error",error="Home Assistant запустился в аварийном режиме: не загрузился его интерфейс. Журнал: /x/home-assistant-process.log")
    e=m.entries()
    assert [x["level"] for x in e]==["info","error"] and e[0]["text"]=="Загружаем Python 3.14"
    assert "Журнал:" not in e[1]["text"] and "докачает" in e[1]["hint"]
    assert m.status()["hint"]==e[1]["hint"]
    m2,_=manager(tmp_path)                                                # same folder, new Vacuum run
    m2._set("starting","check")
    assert [x["text"] for x in m2.entries()][:2]==[e[0]["text"],e[1]["text"]] and len(m2.entries())==3
    for i in range(ha_local.JOURNAL_MAX+20): m2.note("info",f"line {i}")
    assert len(m2.entries())==ha_local.JOURNAL_MAX

def test_port_move_and_component_downloads_are_journaled_once(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8141")
    m,ha=manager(tmp_path); ha.up=False
    m.base.mkdir(parents=True); log=m.base/"home-assistant-process.log"
    log.write_text("x ERROR [homeassistant.components.http] Failed to create HTTP server at port 8141: address in use\n")
    async def spawn(engine):
        m._log_pos=log.stat().st_size
        with open(log,"a") as f: f.write("x INFO [homeassistant.util.package] Attempting install of pyfoo==1.0\n")
    async def kill(engine): pass
    calls=[0]
    async def responding():
        calls[0]+=1; return calls[0]>3              # down, then twice "installing", then up
    m._spawn=spawn; m._kill=kill; m.responding=responding
    async def go():
        m.state="starting"; return await m._wait_until_up("python")
    assert asyncio.run(go()) is True
    texts=[x["text"] for x in m.entries()]
    assert any("Порт 8141 занят" in t for t in texts) and texts[-1].startswith("Home Assistant работает")
    assert sum("pyfoo" in t for t in texts)==1

def test_journal_endpoint_masks_and_is_local_only(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8142"); monkeypatch.setenv("VACUUM_HA_ENGINE","python")
    m,ha=manager(tmp_path,ha=FakeHA(flow_result="invalid_auth"))
    m.base.mkdir(parents=True)
    (m.base/"home-assistant-process.log").write_text("".join(f"line {i}\n" for i in range(300))+"login password=topsecret for me@example.com\n")
    app=create_app(Simulator(),str(tmp_path/"db"),token="",background=False); app.state.local_ha=m
    m._set("running")
    with TestClient(app) as c:
        h={"x-vacuum-client":"1"}
        r=c.post("/api/setup/local-ha/ecovacs",json={"username":"me@example.com","password":"secret-pw","country":"RU"},headers=h)
        assert r.status_code==422
        j=c.get("/api/setup/local-ha/journal").json()
        assert "secret-pw" not in json.dumps(j) and "topsecret" not in j["log"] and "me@example.com" not in json.dumps(j)
        assert len(j["log"].splitlines())==80 and j["log_path"].endswith("home-assistant-process.log")
        eco=[x for x in j["entries"] if x["source"]=="ecovacs"]
        assert eco[0]["text"].startswith("Вход в аккаунт ECOVACS: m***@example.com") and eco[-1]["level"]=="error" and eco[-1]["hint"]
        assert j["status"]["state"]=="running" and j["vacuum"]
    remote=TestClient(app,client=("192.168.1.20",5000))
    assert remote.get("/api/setup/local-ha/journal").status_code==403

def test_diagnostic_report_says_how_the_built_in_home_assistant_is_doing(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8143"); monkeypatch.setenv("VACUUM_HA_ENGINE","python")
    m,ha=manager(tmp_path)
    m.base.mkdir(parents=True)
    (m.base/"home-assistant-process.log").write_text("boot\nERROR failure code 1013 password=topsecret me@example.com\n")
    m.note("error","Этот Home Assistant уже настроен вручную"); m._set("error",error="Docker не смог загрузить Home Assistant")
    app=create_app(Simulator(),str(tmp_path/"db"),token="",background=False); app.state.local_ha=m
    with TestClient(app) as c:
        rep=c.get("/api/system/report").json()["home_assistant"]
    assert rep["status"]["state"]=="error" and "загрузить" in rep["status"]["error"]
    assert any("настроен вручную" in e["text"] for e in rep["journal"])
    assert any("1013" in line for line in rep["log"]) and "topsecret" not in json.dumps(rep) and "me@example.com" not in json.dumps(rep)


def layout(port,mount):
    return json.dumps({"8123/tcp":[{"HostIp":"127.0.0.1","HostPort":str(port)}]})+"|"+json.dumps([mount])

VOL={"Type":"volume","Name":ha_local.VOLUME,"Destination":"/config"}

def test_docker_layout_check():
    ok=ha_local.docker_layout_ok
    assert ok(layout(8125,VOL),8125)
    assert not ok(layout(8124,VOL),8125), "a stale port would never answer"
    assert not ok(layout(8125,{"Type":"bind","Source":"C:\\x\\config","Destination":"/config"}),8125)
    assert not ok("garbage",8125) and not ok("null|null",8125)

def run_docker(tmp_path,container,volume=False,storage=False):
    runner=Runner(); runner.container=container; runner.volume=volume
    m,ha=manager(tmp_path,runner=runner,platform="win32")
    if storage:
        st=m.config_dir/".storage"; st.mkdir(parents=True)
        for n in ("onboarding","auth","auth_provider.homeassistant"): (st/n).write_text("{}")
    ha.up=False
    async def go():
        t=asyncio.create_task(m.ensure_running())
        await asyncio.sleep(0.3); ha.up=True
        return await t
    assert asyncio.run(go()) is True
    return runner,m

def test_container_on_a_windows_folder_is_recreated_on_a_volume_with_its_sign_in(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8125")
    runner,m=run_docker(tmp_path,layout(8125,{"Type":"bind","Destination":"/config"}),storage=True)
    assert ["docker","rm","-f",ha_local.CONTAINER] in runner.cmds
    assert any(c[:2]==["docker","create"] for c in runner.cmds)
    assert ["docker","cp",str(m.config_dir)+os.sep+".",ha_local.CONTAINER+":/config"] in runner.cmds
    assert any("пересоздан" in e["text"] for e in m.entries())

def test_incomplete_old_settings_are_not_carried_over(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8125")
    runner,m=run_docker(tmp_path,layout(8125,{"Type":"bind","Destination":"/config"}))
    assert not any(c[:2]==["docker","cp"] and c[-1].endswith(":/config") for c in runner.cmds)

def test_good_container_is_only_started(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8125")
    runner,m=run_docker(tmp_path,layout(8125,VOL),volume=True)
    assert not any(c[:2] in (["docker","rm"],["docker","create"]) for c in runner.cmds)
    assert ["docker","start",ha_local.CONTAINER] in runner.cmds

def test_interrupted_install_does_not_block_the_next_one(tmp_path):
    runner=Runner()
    m,_=manager(tmp_path,runner=runner)
    (m.venv/"lib").mkdir(parents=True); (m.venv/"pyvenv.cfg").write_text("x")   # venv without hass
    async def no_uv(): return "uv"
    m._uv=no_uv
    async def stream(*a,on_line,timeout=60,cwd=None): return 0,""
    m.stream=stream
    asyncio.run(m.install_python())
    assert not (m.venv/"pyvenv.cfg").exists(), "the half-made venv is cleared before uv venv"
    assert ["uv","venv","--python","3.14",str(m.venv)] in runner.cmds


def docker_manager(tmp_path,monkeypatch,runner):
    monkeypatch.setenv("VACUUM_HA_PORT","8125")
    m,ha=manager(tmp_path,runner=runner,platform="win32")
    m.poll=0.01; m.probe_after=0; m.probe_every=0
    return m,ha

def test_running_container_that_does_not_answer_is_restarted(tmp_path,monkeypatch):
    runner=Runner(); runner.container=layout(8125,VOL); runner.volume=True; runner.running=True
    m,ha=docker_manager(tmp_path,monkeypatch,runner); ha.up=False
    async def go():
        t=asyncio.create_task(m.ensure_running())
        await asyncio.sleep(0.3); ha.up=True
        return await t
    assert asyncio.run(go()) is True
    assert ["docker","restart","-t","30",ha_local.CONTAINER] in runner.cmds, "docker start on a running container does nothing"
    assert ["docker","start",ha_local.CONTAINER] not in runner.cmds

def test_home_assistant_answering_only_inside_docker_moves_port_then_explains(tmp_path,monkeypatch):
    runner=Runner(); runner.inside=0          # answers inside the container, never on the host
    m,ha=docker_manager(tmp_path,monkeypatch,runner); ha.up=False
    assert asyncio.run(m.ensure_running()) is False
    assert "не передаёт его адрес" in m.error and "Docker Desktop" in m.error
    creates=[c for c in runner.cmds if c[:2]==["docker","create"]]
    assert len(creates)==3, "two new ports were tried before giving up"
    assert len({c[c.index("-p")+1] for c in creates})==3
    assert any("перенесён на порт" in e["text"] for e in m.entries())

def test_home_assistant_that_stopped_in_docker_is_reported_at_once(tmp_path,monkeypatch):
    runner=Runner(); runner.start_runs=False; runner.exit=1
    m,ha=docker_manager(tmp_path,monkeypatch,runner); ha.up=False
    t0=__import__("time").monotonic()
    assert asyncio.run(m.ensure_running()) is False
    assert "остановился сам (код 1)" in m.error and __import__("time").monotonic()-t0<10

def test_docker_failures_have_their_own_hints():
    assert "Restart" in ha_local.hint_for("Docker не передаёт его адрес 127.0.0.1:8125")
    assert "последние строки" in ha_local.hint_for("Home Assistant в Docker остановился сам (код 1).")


def test_ecovacs_flow_of_ha_2026_12_goes_through_mode_and_account(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8131")
    m,ha=manager(tmp_path)
    assert asyncio.run(m.add_ecovacs("t","me@example.com","pw","TJ"))=="e1"
    assert ha.submitted=={"username":"me@example.com","password":"pw","country":"TJ"}

def test_ecovacs_code_by_e_mail_through_the_api(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8131")
    ha=FakeHA(flow_result="verify")
    app=create_app(Simulator(),str(tmp_path/"v.db"),token="",background=False)
    with TestClient(app) as c:
        m=LocalHA(base=tmp_path/"ha",runner=Runner(),transport=httpx.MockTransport(ha)); m.ws_connector=FakeWS; m.state="running"
        app.state.local_ha=m
        body={"username":"me@example.com","password":"pw","country":"TJ"}
        r=c.post("/api/setup/local-ha/ecovacs",json=body,headers={"x-vacuum-client":"1"})
        assert r.status_code==200 and r.json()=={"verification":True,"email":"m***@example.com"}
        bad=c.post("/api/setup/local-ha/ecovacs/verify",json={"code":"000000"},headers={"x-vacuum-client":"1"})
        assert bad.status_code==422 and bad.json()["detail"]["code"]=="invalid_verification_code" and bad.json()["detail"]["verification"]
        ok=c.post("/api/setup/local-ha/ecovacs/verify",json={"code":"123456"},headers={"x-vacuum-client":"1"})
        assert ok.status_code==200 and ok.json()["robots"][0]["id"]=="vacuum.deebot_t30c"
        assert ha.code_sent=="123456" and m.verification is None
        tokens=[x for x in ha.calls if x==("POST","/auth/token")]
        assert len(tokens)==1, "the token is minted once and reused for the code"
        later=c.post("/api/setup/local-ha/ecovacs/verify",json={"code":"123456"},headers={"x-vacuum-client":"1"})
        assert later.status_code==422 and later.json()["detail"]["code"]=="code_expired"
        assert any("код подтверждения" in e["text"] for e in m.entries())
        assert "pw" not in json.dumps(m.entries())

def test_expired_flow_asks_for_a_new_code(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8131")
    m,ha=manager(tmp_path); ha.flow_result="verify"
    with pytest.raises(ha_local.NeedsCode): asyncio.run(m.add_ecovacs("t","me@example.com","pw","TJ"))
    ha.flow_gone=True
    with pytest.raises(EcovacsError) as e: asyncio.run(m.verify_ecovacs("t","123456"))
    assert e.value.code=="code_expired" and m.verification is None

def test_old_docker_image_is_replaced_and_removed(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_HA_PORT","8125")
    old="ghcr.io/home-assistant/home-assistant:2026.2.3"
    runner=Runner(); runner.container=layout(8125,VOL)+"|"+json.dumps(old); runner.volume=True
    assert not ha_local.docker_layout_ok(runner.container,8125)
    assert ha_local.docker_layout_ok(layout(8125,VOL)+"|"+json.dumps(ha_local.IMAGE),8125)
    m,ha=manager(tmp_path,runner=runner,platform="win32"); ha.up=False
    async def go():
        t=asyncio.create_task(m.ensure_running()); await asyncio.sleep(0.3); ha.up=True; return await t
    assert asyncio.run(go()) is True
    assert ["docker","image","rm",old] in runner.cmds and ["docker","pull",ha_local.IMAGE] in runner.cmds

def test_older_python_install_is_upgraded(tmp_path):
    runner=Runner()
    m,_=manager(tmp_path,runner=runner)
    m.hass_bin().parent.mkdir(parents=True); m.hass_bin().write_text("")   # 2026.2.3, no version mark
    async def no_uv(): return "uv"
    m._uv=no_uv
    async def stream(*a,on_line,timeout=60,cwd=None): return 0,""
    m.stream=stream
    asyncio.run(m.install_python())
    assert ["uv","venv","--python","3.14",str(m.venv)] in runner.cmds
    assert (m.venv/ha_local.VERSION_MARK).read_text()==ha_local.HA_VERSION
    runner.cmds.clear(); m.hass_bin().parent.mkdir(parents=True,exist_ok=True); m.hass_bin().write_text("")
    asyncio.run(m.install_python())
    assert runner.cmds==[], "the current version is not installed again"

def test_a_home_assistant_given_by_path_is_never_reinstalled(tmp_path,monkeypatch):
    own=tmp_path/"elsewhere"; (own/"bin").mkdir(parents=True); (own/"bin"/"hass").write_text("")
    monkeypatch.setenv("VACUUM_HA_VENV",str(own))
    runner=Runner(); m,_=manager(tmp_path,runner=runner)
    asyncio.run(m.install_python())
    assert runner.cmds==[] and (own/"bin"/"hass").exists()


# ---- v0.51: Python 3.14 that arrives on a slow, breaking or blocked line ---------------------
PY_URL="https://releases.astral.sh/github/python-build-standalone/releases/download/20260718/cpython-3.14.6%2B20260718-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
PY_LIST="warning: The `UV_NATIVE_TLS` environment variable is deprecated\n"+json.dumps([{"implementation":"cpython","variant":"default","url":PY_URL}])

class Line:
    """A download server: `answers[host]` is "ok", "break" (cuts after half, resumes on Range),
    a status code, or "bad" (other bytes). Records every request."""
    def __init__(self,body,answers): self.body=body; self.answers=answers; self.seen=[]
    def __call__(self,request):
        host=request.url.host; how=self.answers.get(host,404); rng=request.headers.get("range")
        self.seen.append((host,rng))
        if isinstance(how,int): return httpx.Response(how)
        if how=="bad": return httpx.Response(200,content=b"x"*len(self.body),headers={"content-length":str(len(self.body))})
        start=int(rng.split("=")[1].rstrip("-")) if rng else 0; part=self.body[start:]
        if how=="break" and not rng:
            half=len(part)//2
            async def cut():
                yield part[:half]; raise httpx.ReadError("connection reset")
            return httpx.Response(200,content=cut(),headers={"content-length":str(len(part))})
        return httpx.Response(206 if start else 200,content=part,headers={"content-length":str(len(part))})

def py_manager(tmp_path,line,genuine=lambda body:True,found=False):
    """LocalHA whose uv answers like uv 0.11: `python find`, `python list` (with a warning line)
    and `python install`, which accepts only the genuine archive from the local mirror."""
    cmds=[]
    async def runner(*args,timeout=60,cwd=None):
        args=[str(a) for a in args]; cmds.append(args)
        if "find" in args: return (0 if found else 2),""
        if "list" in args: return 0,PY_LIST
        if args[-3:-1]==["install","3.14"] or args[-2:]==["install","3.14"]:
            mirror=next(a.split("=",1)[1] for a in args if a.startswith("UV_PYTHON_INSTALL_MIRROR="))
            from urllib.request import url2pathname
            f=Path(url2pathname(mirror[len("file://"):]))/"20260718"/"cpython-3.14.6+20260718-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
            return (0,"Installed Python 3.14.6") if f.exists() and genuine(f.read_bytes()) else (1,"error: Hash mismatch")
        return 0,""
    m=LocalHA(base=tmp_path/"Мои файлы"/"ha",runner=runner,download_transport=httpx.MockTransport(line))
    m.state="installing"; m.phase(3,15,90)
    return m,cmds

def test_python_download_resumes_after_a_break_and_shows_megabytes(tmp_path):
    body=bytes(range(256))*4096                          # 1 MB
    line=Line(body,{"releases.astral.sh":"break"})
    m,cmds=py_manager(tmp_path,line,genuine=lambda b:b==body)
    extra=asyncio.run(m.fetch_python(uv="uv"))
    assert line.seen==[("releases.astral.sh",None),("releases.astral.sh","bytes=524288-")], "resumed, not started over"
    assert extra["UV_PYTHON_INSTALL_MIRROR"].startswith("file://") and "%D0%9C" in extra["UV_PYTHON_INSTALL_MIRROR"]   # Cyrillic folder
    assert m.detail=="Python 3.14 готов" and m.progress==15
    m.download_transport=httpx.MockTransport(lambda r:httpx.Response(200,content=body,headers={"content-length":str(len(body))}))
    asyncio.run(m.download("https://x.example/f",tmp_path/"f.bin",label="Python 3.14"))
    assert m.detail=="Python 3.14: 1,0 МБ загружено"
    assert ha_local.rate(150*1024)=="150 КБ/с" and ha_local.rate(3*1048576)=="3,0 МБ/с"
    inst=next(c for c in cmds if "install" in c)
    assert "UV_HTTP_RETRIES=0" in inst, "a refused local file is not retried for minutes"

def test_python_comes_from_the_next_source_when_one_is_blocked_or_wrong(tmp_path,monkeypatch):
    body=b"genuine archive"*1000
    line=Line(body,{"releases.astral.sh":403,"github.com":"bad","registry.npmmirror.com":"ok"})
    m,_=py_manager(tmp_path,line,genuine=lambda b:b==body)
    asyncio.run(m.fetch_python(uv="uv"))
    assert [h for h,_ in line.seen]==["releases.astral.sh","github.com","registry.npmmirror.com"]
    notes=" ".join(e["text"] for e in m.entries())
    assert "releases.astral.sh не подошёл" in notes and "github.com не подошёл (файл не прошёл проверку подлинности)" in notes
    # An own mirror (VACUUM_PYTHON_MIRROR) is tried first.
    monkeypatch.setenv("VACUUM_PYTHON_MIRROR","https://mirror.example/pbs/")
    line2=Line(body,{"mirror.example":"ok"}); m2,_=py_manager(tmp_path/"2",line2,genuine=lambda b:b==body)
    asyncio.run(m2.fetch_python(uv="uv"))
    assert line2.seen[0][0]=="mirror.example" and len(line2.seen)==1

def test_python_error_names_every_source_and_a_dead_one_is_left_quickly(tmp_path):
    line=Line(b"",{})                                    # every host: 404
    m,_=py_manager(tmp_path,line)
    with pytest.raises(RuntimeError) as e: asyncio.run(m.fetch_python(uv="uv"))
    assert "ни из одного источника" in str(e.value) and "github.com" in str(e.value)
    assert len(line.seen)==3, "a 404 is not retried"

def test_python_already_there_is_not_downloaded(tmp_path):
    line=Line(b"",{}); m,cmds=py_manager(tmp_path,line,found=True)
    assert asyncio.run(m.fetch_python(uv="uv"))=={} and line.seen==[]

def test_install_python_gives_uv_the_local_mirror(tmp_path):
    body=b"py"*1000
    line=Line(body,{"releases.astral.sh":"ok"})
    m,cmds=py_manager(tmp_path,line,genuine=lambda b:b==body)
    async def no_uv(): return "uv"
    m._uv=no_uv
    async def stream(*a,on_line,timeout=60,cwd=None): return 0,""
    m.stream=stream
    asyncio.run(m.install_python())
    venv=next(c for c in cmds if "venv" in c and "--python" in c)
    assert venv[0]=="env" and venv[1].startswith("UV_PYTHON_INSTALL_MIRROR=file://") and venv[-4:-1]==["venv","--python","3.14"]

def test_uv_for_wsl_falls_back_to_pypi_and_checks_its_hash(tmp_path):
    import io, zipfile, hashlib
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w") as z: z.writestr("uv-0.13.15.data/scripts/uv",b"\x7fELF uv"*200000)
    wheel=buf.getvalue(); name="uv-0.13.15-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
    meta={"urls":[{"filename":"uv-0.13.15.tar.gz","url":"https://files.pythonhosted.org/uv.tar.gz","digests":{"sha256":"0"}},
                  {"filename":name,"url":"https://files.pythonhosted.org/"+name,"digests":{"sha256":hashlib.sha256(wheel).hexdigest()}}]}
    def answer(r):
        if r.url.host=="github.com": return httpx.Response(503)
        if str(r.url)==ha_local.UV_PYPI_JSON: return httpx.Response(200,json=meta)
        if r.url.path.endswith(".whl"): return httpx.Response(200,content=wheel,headers={"content-length":str(len(wheel))})
        return httpx.Response(404)
    m=LocalHA(base=tmp_path/"ha",runner=Runner(),download_transport=httpx.MockTransport(answer)); m.state="installing"; m.phase(13,15,30)
    f=asyncio.run(m.uv_linux())
    assert f.read_bytes().startswith(b"\x7fELF uv") and "PyPI" in " ".join(e["text"] for e in m.entries())
    # A wheel that does not match PyPI's SHA-256 is refused.
    meta["urls"][1]["digests"]["sha256"]="0"*64
    m2=LocalHA(base=tmp_path/"ha2",runner=Runner(),download_transport=httpx.MockTransport(answer)); m2.state="installing"
    with pytest.raises(RuntimeError,match="контрольная сумма"): asyncio.run(m2.uv_linux())

def test_every_uv_gets_patience_for_slow_lines(tmp_path):
    for k in ("UV_HTTP_TIMEOUT","UV_HTTP_RETRIES"): assert os.environ.get(k), k
    assert int(ha_local.UV_ENV["UV_HTTP_TIMEOUT"])>=120
    src=(Path(ha_local.__file__)).read_text()
    # inside WSL Windows variables do not arrive: the patience is passed with `env`
    assert src.count('self.wsl("env",*patience,')==2 and 'self.wsl("env",*[f"{k}={v}" for k,v in UV_ENV.items()],"uv","pip"' in src
