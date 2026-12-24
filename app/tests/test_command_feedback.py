"""Exercise the public command API against delayed and failed device replies."""
import asyncio
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.controls import ControlRejected
from vacuum.providers import Simulator, ProviderError

H={"X-Vacuum-Client":"1"}


class Delayed(Simulator):
    def __init__(self):
        super().__init__()
        self.actions=[]
        self.reply="silent"

    async def execute(self,action,args):
        self.actions.append(action)
        if self.reply=="refuse":
            raise ControlRejected("Проверьте бак для воды.")
        if self.reply=="normal":
            return await super().execute(action,args)
        if self.reply=="lost":
            raise ProviderError("transport")
        if self.reply=="pause_instead":
            self.state["status"]="paused"

    async def read(self):
        if self.actions and self.reply=="offline":
            raise ProviderError("connection unavailable")
        return await super().read()


@pytest.fixture
def robot(tmp_path):
    device=Delayed()
    with TestClient(create_app(device,str(tmp_path/"robot.db"),token="",background=False)) as c:
        assert c.get("/api/state").json()["online"]
        c.app.state.engine.outcome_seconds=0.05
        yield c,device


def send(c,action="start",key="movement-001"):
    return c.post("/api/commands",headers=H,json={"key":key,"action":action,"args":{}})


def wait(c):
    async def finish():
        await asyncio.wait_for(asyncio.gather(*c.app.state.engine.outcome_tasks),4)
    c.portal.call(finish)
    return c.get("/api/commands/movement-001").json()


def test_refusal_does_not_hold_robot(robot):
    c,p=robot
    p.reply="refuse"
    assert send(c).json()["status"]=="rejected"
    assert not c.get("/api/state").json()["start_pending"]
    p.reply="normal"
    assert send(c,key="movement-002").is_success
    assert c.get("/api/state").json()["state"]["status"]=="cleaning"


def test_offline_is_not_a_negative_confirmation(robot):
    c,p=robot
    p.reply="offline"
    assert send(c).json()["status"]=="acknowledged"
    row=wait(c)
    assert row["status"]=="uncertain" and "связ" in row["detail"].lower()
    assert p.actions==["start"]


def test_pending_and_transport_uncertainty_prevent_duplicate_start(robot):
    c,p=robot
    p.reply="lost"
    assert send(c).json()["status"]=="uncertain"
    s=c.get("/api/state").json()
    assert s["start_pending"] and 0<s["start_wait_seconds"]<=120
    assert send(c,key="movement-002").status_code==409
    assert p.actions==["start"]


@pytest.mark.parametrize("reply",["silent","lost"])
def test_unconfirmed_start_blocks_manual_drive_until_expiry(robot,reply):
    c,p=robot
    p.reply=reply
    assert send(c).is_success
    assert c.get("/api/state").json()["start_pending"]
    result=c.post("/api/drive/arm",headers=H,json={})
    assert result.status_code==409
    assert result.json()["detail"]=="Previous start has not been reconciled"
    assert not c.get("/api/drive").json()["active"]
    assert send(c,"stop","movement-002").is_success
    assert p.actions==["start","stop"]
    c.app.state.engine.pending_start_until=0
    assert c.post("/api/drive/arm",headers=H,json={}).is_success


def test_superseded_start_not_verified_by_later_motion(robot):
    c,p=robot
    assert send(c).is_success
    assert send(c,"stop","movement-002").is_success
    p.state.update(status="cleaning")
    assert wait(c)["status"]=="uncertain"
    assert p.actions==["start","stop"]


def test_stop_does_not_claim_paused_robot_has_stopped(robot):
    c,p=robot
    p.state.update(status="cleaning")
    p.reply="pause_instead"
    assert send(c,"stop").is_success
    assert wait(c)["status"]!="verified"


def test_shutdown_settles_pending_commands(tmp_path):
    path=str(tmp_path/"reopen.db")
    p=Delayed()
    with TestClient(create_app(p,path,token="",background=False)) as c:
        assert send(c).is_success
    with TestClient(create_app(p,path,token="",background=False)) as c:
        assert c.get("/api/commands/movement-001").json()["status"]=="uncertain"
        assert c.get("/api/state").json()["start_pending"]
        assert send(c,key="movement-002").status_code==409
        assert p.actions==["start"]


def test_cancel_return_requires_telemetry(robot):
    c,p=robot
    p.state.update(status="returning",station="goCharging")
    assert send(c,"cancel_dock").json()["status"]=="acknowledged"
    assert wait(c)["status"]=="no_effect"
    p.reply="normal"
    assert send(c,"cancel_dock","movement-002").is_success
    assert c.get("/api/commands/movement-002").json()["status"]=="verified"
    assert c.get("/api/state").json()["state"]["status"]=="idle"
