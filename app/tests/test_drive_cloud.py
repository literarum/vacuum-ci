"""Manual drive of a real robot through Home Assistant (v0.36, experimental):
vacuum.send_command "move" {act}; letting go stops; a rejection in Home Assistant's log is shown."""
import asyncio, time
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator

H={"x-vacuum-client":"1"}

class CloudRobot(Simulator):
    name="home_assistant"
    def __init__(self):
        super().__init__(); self.moves=[]
        self.state.update(station=None)
    async def capabilities(self): return {**await super().capabilities(),"drive":"experimental"}
    async def drive(self,act): self.moves.append(act); return {"accepted":True}
    async def pose(self): return {"x":1200,"y":-340,"heading":90,"moving":None,"frame":"robot_raw","invalid":False}

def client(tmp_path,robot):
    app=create_app(robot,str(tmp_path/"db"),token="x"*20,background=False)
    return app,TestClient(app)

def login(c): assert c.post("/api/login",headers=H,json={"token":"x"*20}).status_code==200

def test_real_robot_drives_and_stops(tmp_path):
    robot=CloudRobot(); app,c=client(tmp_path,robot)
    with c:
        login(c); c.get("/api/state")
        d=c.get("/api/drive").json()
        assert d["supported"] and d["experimental"] and not d["simulated"] and d["pose_source"]=="robot"
        lease=c.post("/api/drive/arm",headers=H,json={}).json()["lease"]
        for i,direction in enumerate(("forward","forward","left"),1):
            time.sleep(0.12)
            assert c.post("/api/drive/pulse",headers=H,json={"lease":lease,"seq":i,"direction":direction,"speed":50,"duration_ms":350}).status_code==200
        # v0.47: driving → turning stops first, so the turn is on the spot, not an arc
        assert robot.moves==["forward","stop","SpinLeft"], "the same direction is not resent within a second"
        assert c.post("/api/drive/release",headers=H,json={"lease":lease}).json()["released"]
        time.sleep(0.2)
        assert robot.moves[-1]=="stop"

def test_rejected_move_is_explained(tmp_path,monkeypatch):
    robot=CloudRobot(); app,c=client(tmp_path,robot)
    async def no_wait(s): return None
    with c:
        login(c); c.get("/api/state")
        async def log(): return 'WARNING [deebot_client.commands.json.common] Command "move" was not successfully. body={\'code\': 20003, \'msg\': \'rcp not support\'}'
        app.state.engine.ha_log=log
        import vacuum.drive as drive
        real=asyncio.sleep
        monkeypatch.setattr(drive.asyncio,"sleep",lambda s:real(0))
        lease=c.post("/api/drive/arm",headers=H,json={}).json()["lease"]
        c.post("/api/drive/pulse",headers=H,json={"lease":lease,"seq":1,"direction":"forward","speed":50,"duration_ms":350})
        end=time.time()+5
        while time.time()<end and not c.get("/api/drive").json()["error"]: time.sleep(0.1)
        d=c.get("/api/drive").json()
        assert "20003" in d["error"] and "ECOVACS HOME" in d["error"] and not d["active"]
        assert robot.moves[-1]=="stop"

def test_simulator_drive_is_unchanged(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        c.get("/api/state")
        d=c.get("/api/drive").json()
        assert d["supported"] and d["simulated"] and not d["experimental"] and d["pose"]


def test_quick_second_press_takes_over_an_idle_lease(tmp_path):
    """v0.37: «already open in another window» appeared on a second press while the first
    release was still in flight. A lease nobody pulses for 0.6 s is taken over; a held one is not."""
    robot=CloudRobot(); app,c=client(tmp_path,robot)
    with c:
        login(c); c.get("/api/state")
        first=c.post("/api/drive/arm",headers=H,json={}).json()["lease"]
        assert c.post("/api/drive/arm",headers=H,json={}).status_code==409     # just armed: still held
        time.sleep(0.7)
        second=c.post("/api/drive/arm",headers=H,json={})
        assert second.status_code==200 and second.json()["lease"]!=first
        assert c.post("/api/drive/pulse",headers=H,json={"lease":first,"seq":1,"direction":"forward","speed":50,"duration_ms":350}).status_code==409

def test_release_stops_the_movement_not_the_task_and_shows_the_robots_pose(tmp_path):
    robot=CloudRobot(); app,c=client(tmp_path,robot)
    with c:
        login(c); c.get("/api/state")
        lease=c.post("/api/drive/arm",headers=H,json={}).json()["lease"]
        d=c.post("/api/drive/pulse",headers=H,json={"lease":lease,"seq":1,"direction":"right","speed":50,"duration_ms":350}).json()
        assert d["pose"]["x"]==1200 and d["pose"]["heading"]==90 and d["pose_source"]=="robot"
        c.post("/api/drive/release",headers=H,json={"lease":lease}); time.sleep(0.2)
        assert robot.moves==["SpinRight","stop"]

def test_pose_parser_finds_deebot_pos_in_a_service_response():
    from vacuum.providers import parse_pose
    r={"changed_states":[],"service_response":{"vacuum.t30c":{"ret":"ok","resp":{"body":{"data":{"deebotPos":{"x":-512,"y":2048,"a":271,"invalid":0},"chargePos":[{"x":0,"y":0,"a":90}]}}}}}}
    assert parse_pose(r)=={"x":-512,"y":2048,"heading":271,"moving":None,"frame":"robot_raw","invalid":False}
    assert parse_pose({"service_response":{}}) is None
