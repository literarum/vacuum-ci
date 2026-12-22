"""«Завершить работу и выйти» (v0.34.1): one button stops everything Vacuum started."""
import threading, time
import httpx
from fastapi.testclient import TestClient
import launch
from vacuum.app import create_app
from vacuum.providers import Simulator

H={"x-vacuum-client":"1"}

class FakeHA:
    """The built-in Home Assistant as the quit button sees it."""
    managed=True; state="running"; proc=object()
    def __init__(self): self.stops=0
    def start_background(self): pass
    async def stop(self): self.stops+=1; self.state="stopped"; self.proc=None

def make(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    monkeypatch.setenv("VACUUM_LAN_BIND","127.0.0.1")
    monkeypatch.delenv("VACUUM_LAN",raising=False)
    app=create_app(Simulator(),str(tmp_path/"db"),token="",background=False)
    ha=FakeHA(); app.state.local_ha=ha
    class Server: should_exit=False
    app.state.uvicorn_server=Server
    return app,ha,Server

def wait_exit(c,server):
    for _ in range(40):
        if server.should_exit: return True
        time.sleep(0.05); c.get("/api/health")
    return server.should_exit

def test_quit_stops_home_assistant_the_network_listener_and_the_server(tmp_path,monkeypatch):
    app,ha,server=make(tmp_path,monkeypatch)
    with TestClient(app) as c:
        port=c.post("/api/lan",json={"enabled":True},headers=H).json()["port"]
        assert httpx.get(f"http://127.0.0.1:{port}/api/health").status_code==200
        r=c.post("/api/system/quit",headers=H)     # no body: what launcher_smoke.py sends
        assert r.status_code==200
        d=r.json()
        assert d["ok"] and set(d["stopped"])=={"lan","home_assistant"} and d["home_assistant"] is True
        # Both are stopped before the answer, not later by the shutdown.
        assert ha.stops==1
        try: httpx.get(f"http://127.0.0.1:{port}/api/health",timeout=2); gone=False
        except httpx.HTTPError: gone=True
        assert gone, "phones lose access at once"
        assert wait_exit(c,server)

def test_a_running_program_or_drive_needs_a_second_confirmation(tmp_path,monkeypatch):
    app,ha,server=make(tmp_path,monkeypatch)
    with TestClient(app) as c:
        e=app.state.engine
        e.drive.lease="x"*24; e.drive.deadline=e.drive.clock()+60
        r=c.post("/api/system/quit",json={},headers=H)
        assert r.status_code==409 and "quit anyway" in r.json()["detail"]
        assert ha.stops==0 and not server.should_exit, "nothing stopped on a refusal"
        r=c.post("/api/system/quit",json={"force":True},headers=H)
        assert r.status_code==200 and "drive" in r.json()["stopped"]
        assert not e.drive.active()
        assert wait_exit(c,server)

def test_quit_is_refused_from_a_phone(tmp_path,monkeypatch):
    app,ha,server=make(tmp_path,monkeypatch)
    async def tagged(scope,receive,send):
        if scope["type"]=="http": scope=dict(scope,vacuum_lan=True)
        await app(scope,receive,send)
    with TestClient(app) as c:
        p=TestClient(tagged,client=("192.168.1.20",5000),base_url="http://192.168.1.5:8001")
        p._transport.portal_factory=c._portal_factory
        assert p.post("/api/system/quit",json={"force":True},headers=H).status_code in (401,403)
        assert ha.stops==0 and not server.should_exit

def test_window_and_tray_close_when_the_server_is_gone(monkeypatch):
    answers=iter([True,True,False,False,False]+[False]*20)
    monkeypatch.setattr(launch,"read_url",lambda:"http://127.0.0.1:8000" if next(answers) else None)
    gone=threading.Event()
    launch.watch_server(gone.set,interval=0.01).join(2)
    assert gone.is_set()

def test_the_watcher_waits_for_a_server_that_is_still_starting(monkeypatch):
    monkeypatch.setattr(launch,"read_url",lambda:None)
    gone=threading.Event(); stop=threading.Event()
    t=launch.watch_server(gone.set,interval=0.01,stop=stop)
    time.sleep(0.2); stop.set(); t.join(2)
    assert not gone.is_set(), "the tray started before the server must not close"
