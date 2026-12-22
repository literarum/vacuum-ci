"""ECOVACS sign-in fix for the built-in Home Assistant (v0.34.2).

Since ~26-28 Nov 2026 ECOVACS answers the old confirmation of a new sign-in with
"0003 Parameter error"; vacuum/ecovacs_login2_patch.py makes Home Assistant sign in the way the
ECOVACS app does. Checked end to end against Home Assistant 2026.12.0 + deebot-client 18.7.0
and an imitation of ECOVACS (docs/RELEASE_0.34.md); here: the patch's safety rules and how
Vacuum applies it."""
import asyncio, json, subprocess, sys
from pathlib import Path
import pytest
from vacuum import ecovacs_login2_patch as patch
from test_ha_local import Runner, manager

def fake_install(tmp_path,auth_extra=""):
    """The three files with exactly the lines the patch expects (as in 18.7.0 / 18.8.0)."""
    files={}
    for name,edits in (("auth",patch.AUTH),("config_flow",patch.FLOW),("controller",patch.CONTROLLER)):
        p=tmp_path/(name+".py")
        p.write_text("# head\n"+"\n# ...\n".join(old for old,_ in edits)+"\n# tail\n"+(auth_extra if name=="auth" else ""),encoding="utf-8")
        files[name]=(str(p),edits)
    return files

def run(files,monkeypatch,capsys,*argv):
    monkeypatch.setattr(patch,"locate",lambda:files)
    patch.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])

def test_patch_applies_once_and_only_completely(tmp_path,monkeypatch,capsys):
    files=fake_install(tmp_path)
    before={n:Path(p).read_text() for n,(p,_) in files.items()}
    assert run(files,monkeypatch,capsys,"--check")["status"]=="ok"
    assert {n:Path(p).read_text() for n,(p,_) in files.items()}==before, "--check changes nothing"
    assert run(files,monkeypatch,capsys)["status"]=="applied"
    auth=Path(files["auth"][0]).read_text()
    for needle in ('"user/login2"','EMAIL_LOGIN_RISK_CHECK','"user/loginByRiskVerify"','api_version="v2"',patch.MARK):
        assert needle in auth
    assert "password=user_input[CONF_PASSWORD]" in Path(files["config_flow"][0]).read_text()
    assert "password=config[CONF_PASSWORD]" in Path(files["controller"][0]).read_text()
    assert run(files,monkeypatch,capsys)["status"]=="patched", "idempotent"

def test_unknown_version_is_left_alone(tmp_path,monkeypatch,capsys):
    files=fake_install(tmp_path)
    p=files["controller"][0]; Path(p).write_text("something else entirely\n")
    before={n:Path(q).read_text() for n,(q,_) in files.items()}
    assert run(files,monkeypatch,capsys)["status"]=="unsupported:controller"
    assert {n:Path(q).read_text() for n,(q,_) in files.items()}==before, "all or nothing"

def test_fixed_upstream_or_half_patched_is_left_alone(tmp_path,monkeypatch,capsys):
    files=fake_install(tmp_path,auth_extra='x="user/login2"\n')
    assert run(files,monkeypatch,capsys)["status"]=="upstream"
    (tmp_path/"b").mkdir(); files=fake_install(tmp_path/"b")
    Path(files["config_flow"][0]).write_text("# "+patch.MARK+"\n")
    assert run(files,monkeypatch,capsys)["status"]=="partial"

def test_china_and_self_hosted_keep_the_old_sign_in():
    new=next(n for o,n in patch.AUTH if "def __use_login2" in n)
    assert "COUNTRY_CHINA" in new and '".ecovacs." in self._config.login_url' in new

def payload_runner(status):
    class R(Runner):
        async def __call__(self,*args,timeout=60,cwd=None):
            a=[str(x) for x in args]
            if "-c" in a and "vacuum-login2" in a[-1]:
                self.cmds.append(a); self.payload=a[-1]
                return 0,"some warning\n"+json.dumps({"status":status,"deebot_client":"18.7.0"})+"\n"
            return await super().__call__(*args,timeout=timeout,cwd=cwd)
    return R()

@pytest.mark.parametrize("engine,status,restarts",[("docker","applied",1),("docker","patched",0),("python","applied",1),("wsl","upstream",0)])
def test_vacuum_applies_the_fix_before_signing_in(tmp_path,monkeypatch,engine,status,restarts):
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    monkeypatch.setenv("VACUUM_HA_ENGINE",engine); monkeypatch.setenv("VACUUM_HA_MANAGED","1")
    r=payload_runner(status); m,_=manager(tmp_path,runner=r)
    calls=[]
    async def restart(): calls.append(1)
    m.restart=restart
    assert asyncio.run(m.ecovacs_fix())==status
    assert len(calls)==restarts
    cmd=r.cmds[-1]
    assert {"docker":cmd[:4]==["docker","exec","vacuum-home-assistant","python3"],
            "python":Path(cmd[0]).as_posix().endswith(("bin/python","python.exe")),"wsl":cmd[0]=="wsl.exe"}[engine]
    assert len(r.payload)<12000, "fits a Windows command line"
    if status=="applied": assert any("обновляем вход" in e["text"] for e in m.entries())

def test_a_broken_answer_never_stops_the_sign_in(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    monkeypatch.setenv("VACUUM_HA_ENGINE","docker"); monkeypatch.setenv("VACUUM_HA_MANAGED","1")
    m,_=manager(tmp_path)          # the default runner answers nothing useful
    assert asyncio.run(m.ecovacs_fix())=="error"

def test_the_command_vacuum_sends_runs_the_patch(tmp_path,monkeypatch):
    """The compressed one-liner really executes the patch (here without Home Assistant: it reports)."""
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    monkeypatch.setenv("VACUUM_HA_ENGINE","docker"); monkeypatch.setenv("VACUUM_HA_MANAGED","1")
    r=payload_runner("patched"); m,_=manager(tmp_path,runner=r)
    asyncio.run(m.ecovacs_fix())
    out=subprocess.run([sys.executable,"-I","-c",r.payload],capture_output=True,text=True,timeout=60)
    result=json.loads(out.stdout.strip().splitlines()[-1])
    assert result["status"] in ("error","ok","patched","upstream"), out
