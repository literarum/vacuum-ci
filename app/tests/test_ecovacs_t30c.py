"""DEEBOT T30 commands (v0.36.0) and the honest result of a command.

A DEEBOT T30C (class x9ugz3, firmware 1.43.0) answered «Убрать весь дом» with
{'code': 20003, 'msg': 'rcp not support'} and Vacuum only said «Команда принята». Now:
- vacuum/ecovacs_t30c_patch.py gives the built-in Home Assistant the V2 commands (checked
  against deebot-client 18.7.0 and 18.8.0: clean_V2, freeClean rooms, getMapSet_V2, getWorkState);
- Vacuum watches the robot after a movement command and says what really happened."""
import ast, asyncio, json, time
import pytest
from fastapi.testclient import TestClient
from vacuum import ecovacs_t30c_patch as t30
from vacuum.app import create_app, rejection_reason, OUTCOME_EXPECT
from vacuum.providers import Simulator
from test_ha_local import Runner, manager

H={"x-vacuum-client":"1"}
T20="""\"\"\"Deebot T20 Omni Capabilities.\"\"\"
# ...
            clean=CapabilityClean(
                action=CapabilityCleanAction(command=Clean, area=CleanArea),
"""

def hw(tmp_path,**classes):
    d=tmp_path/"hardware"; d.mkdir(); (d/"ulzked.py").write_text("# T30C profile\n")
    for cls,text in classes.items(): (d/(cls+".py")).write_text(text,encoding="utf-8")
    return str(d)

def test_plan_patches_only_the_old_t20_profile(tmp_path):
    d=hw(tmp_path,x9ugz3=T20,qdajz8="from x import CleanV2\n",r0321c="# VACUUM-T30C edition 2\n")
    assert t30.plan(d)=={"x9ugz3":"ok","qdajz8":"upstream","r0321c":"patched","viq3mw":"absent"}
    # v0.54: a patch of an older Vacuum is renewed from the kept original
    (tmp_path/"hardware"/"r0321c.py").write_text("# VACUUM-T30C\n"); (tmp_path/"hardware"/"vacuum_t20_r0321c.py").write_text(T20)
    assert t30.plan(d)["r0321c"]=="old"

def test_unknown_profile_or_missing_t30c_is_left_alone(tmp_path):
    d=hw(tmp_path,x9ugz3=T20.replace("area=CleanArea","area=Other"))
    assert t30.plan(d)["x9ugz3"]=="unsupported" and t30.plan(d)["qdajz8"]=="absent"
    (tmp_path/"hardware"/"ulzked.py").unlink()
    assert set(t30.plan(d).values())=={"unsupported"}

def test_override_is_valid_python_with_the_v2_commands():
    for cls in t30.CLASSES:
        src=t30.OVERRIDE.format(cls=cls)
        ast.parse(src)
        assert t30.MARK in src and "vacuum_t20_"+cls in src
    src=t30.OVERRIDE.format(cls="x9ugz3")
    for needle in ("CleanV2","GetMapSetV2","GetMapInfoV2","GetWorkState","FREE_CLEAN","t30c.station"):
        assert needle in src, needle

def test_report_line_without_deebot_client(capsys,monkeypatch):
    monkeypatch.setattr(t30,"hardware_dir",lambda:(_ for _ in ()).throw(LookupError("deebot_client is not installed")))
    t30.main([])
    assert json.loads(capsys.readouterr().out)["status"]=="error"

def fix_runner(login,t30c):
    class R(Runner):
        async def __call__(self,*args,timeout=60,cwd=None):
            a=[str(x) for x in args]
            if "-c" in a:
                for tag,status in (("vacuum-login2",login),("vacuum-t30c",t30c)):
                    if tag in a[-1]:
                        self.cmds.append(a); return 0,json.dumps({"status":status})+"\n"
            return await super().__call__(*args,timeout=timeout,cwd=cwd)
    return R()

@pytest.mark.parametrize("login,t30c,restarts,result",[("patched","applied",1,"applied"),("applied","applied",1,"applied"),
                                                       ("patched","patched",0,"patched"),("patched","absent",0,"patched")])
def test_both_fixes_one_restart(tmp_path,monkeypatch,login,t30c,restarts,result):
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    monkeypatch.setenv("VACUUM_HA_ENGINE","docker"); monkeypatch.setenv("VACUUM_HA_MANAGED","1")
    m,_=manager(tmp_path,runner=fix_runner(login,t30c)); calls=[]
    async def restart(): calls.append(1)
    m.restart=restart
    assert asyncio.run(m.ecovacs_fix())==result and len(calls)==restarts
    if t30c=="applied": assert any("Команды DEEBOT T30" in e["text"] for e in m.entries())

def test_fixes_run_after_every_start(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    monkeypatch.setenv("VACUUM_HA_ENGINE","docker"); monkeypatch.setenv("VACUUM_HA_MANAGED","1")
    monkeypatch.setenv("HA_ENTITY","vacuum.t30c"); monkeypatch.setenv("VACUUM_PROVIDER","home_assistant")
    m,_=manager(tmp_path); seen=[]
    async def ok(): return True
    async def fix(): seen.append(1); return "patched"
    m.ensure_running=ok; m.ecovacs_fix=fix
    assert asyncio.run(m.start_and_fix()) is True and seen==[1]

LOG="""2026-12-04 08:36:31 WARNING (MainThread) [deebot_client.commands.json.common] Command "clean" was not successfully. body={'code': 20003, 'msg': 'rcp not support'}"""

def test_rejection_reason_names_the_command_and_the_cause():
    r=rejection_reason(LOG)
    assert "«clean»" in r and "20003" in r and "прошивка" in r
    assert rejection_reason("all fine") is None
    assert "код ECOVACS 20011" in rejection_reason(LOG.replace("20003","20011"))

def test_simulator_start_is_verified(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        c.get("/api/state")
        r=c.post("/api/commands",headers=H,json={"action":"start","args":{},"key":"k-start-1"}).json()
        assert r["status"]=="acknowledged"
        assert c.get("/api/commands/k-start-1").json()["status"]=="verified"
        assert c.get("/api/commands/unknown-key").status_code==404

class Stuck(Simulator):
    """Accepts every command and does nothing — like a T30C with the old commands."""
    async def execute(self,action,args): return {"accepted":True}

def test_robot_that_does_not_react_is_reported_with_the_reason(tmp_path):
    app=create_app(Stuck(),str(tmp_path/"db"),token="",background=False)
    with TestClient(app) as c:
        c.get("/api/state")
        e=app.state.engine; e.outcome_seconds=2
        async def log(): return LOG
        e.ha_log=log
        assert c.post("/api/commands",headers=H,json={"action":"start","args":{},"key":"k-stuck-1"}).json()["status"]=="acknowledged"
        end=time.time()+10
        while time.time()<end and c.get("/api/commands/k-stuck-1").json()["status"]=="acknowledged": time.sleep(0.3)
        row=c.get("/api/commands/k-stuck-1").json()
        assert row["status"]=="no_effect" and "20003" in row["detail"]
        assert any(json.loads(x["data"]).get("status")=="no_effect" for x in c.get("/api/history").json()["events"] if x["kind"]=="command")

def test_every_movement_command_has_an_expected_state():
    assert set(OUTCOME_EXPECT)=={"start","rooms","spot","zone","resume","pause","stop","dock","cancel_dock"}
