import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

import launch
from vacuum.app import create_app
from vacuum.providers import Simulator

ROOT = Path(__file__).resolve().parents[1]
H = {"X-Vacuum-Client": "1"}


def test_config_is_literal_and_environment_wins(tmp_path):
    path = tmp_path / ".env"
    path.write_text('VACUUM_PROVIDER=simulator\nHA_TOKEN="a#b=c"\nHA_CONTROLS={"foo":"bar"}\nVACUUM_DB=$(echo nope)\n')
    env = {"VACUUM_PROVIDER": "official"}
    launch.load_config(path, env)
    assert env == {"VACUUM_PROVIDER":"official", "HA_TOKEN":"a#b=c",
                   "HA_CONTROLS":'{"foo":"bar"}', "VACUUM_DB":"$(echo nope)"}


def test_config_rejects_non_project_settings(tmp_path):
    path = tmp_path / ".env"
    path.write_text("PYTHONPATH=bad\n")
    with pytest.raises(ValueError, match="строка 1"):
        launch.load_config(path, {})


def test_file_lock_exclusive(tmp_path):
    lock = tmp_path / "run.lock"
    with launch.lock(lock):
        with pytest.raises(launch.Locked):
            with launch.lock(lock):
                pass
    with launch.lock(lock):
        pass


def test_port_fallback():
    blocker = socket.socket()
    try:
        try:
            if os.name != "nt":   # bind despite a recent TIME_WAIT; a listener still blocks 8000
                blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            blocker.bind(("127.0.0.1", 8000))
            blocker.listen()
        except OSError:
            pass  # already occupied by another process
        with launch.reserve() as sock:
            assert sock.getsockname()[0] == "127.0.0.1"
            assert sock.getsockname()[1] != 8000
    finally:
        blocker.close()


def test_prepare_install_then_reuse(tmp_path, monkeypatch):
    root = tmp_path
    env = root / "env"
    py = env / ("Scripts/python.exe" if os.name=="nt" else "bin/python")
    py.parent.mkdir(parents=True)
    py.touch()
    req = root / "requirements.txt"
    req.write_text("test==1\n")
    monkeypatch.setattr(launch,"VENV",env)
    monkeypatch.setattr(launch,"REQUIREMENTS",req)
    calls=[]
    monkeypatch.setattr(launch,"call",lambda args:calls.append([str(x) for x in args]))
    assert launch.prepare()==py
    assert any("install" in c for c in calls)
    calls.clear()
    launch.prepare()
    assert not any("install" in c for c in calls)
    req.write_text("test==2\n")
    calls.clear()
    launch.prepare()
    assert any("install" in c for c in calls)


def test_failed_install_not_marked(tmp_path, monkeypatch):
    env = tmp_path/"env"
    py = env / ("Scripts/python.exe" if os.name=="nt" else "bin/python")
    py.parent.mkdir(parents=True);py.touch()
    req=tmp_path/"requirements.txt";req.write_text("test==1\n")
    monkeypatch.setattr(launch,"VENV",env);monkeypatch.setattr(launch,"REQUIREMENTS",req)
    def call(args):
        if "install" in args:raise subprocess.CalledProcessError(1,args)
    monkeypatch.setattr(launch,"call",call)
    with pytest.raises(subprocess.CalledProcessError):launch.prepare()
    assert not (env/".vacuum-requirements").exists()


def test_actual_server_and_second_click(tmp_path, monkeypatch):
    shutil.copy(ROOT/"launch.py", tmp_path)
    shutil.copytree(ROOT/"vacuum", tmp_path/"vacuum",ignore=shutil.ignore_patterns("__pycache__"))
    state = tmp_path/".vacuum-runtime"/"server.json"
    monkeypatch.setattr(launch,"STATE",state)
    env = {k:v for k,v in os.environ.items() if not k.startswith(("VACUUM_","HA_","ECOVACS_"))}
    env.update(VACUUM_PROVIDER="simulator",VACUUM_DEV_SIMULATOR="1",VACUUM_DB=str(tmp_path/"test.sqlite3"),VACUUM_TOKEN="")
    args = [sys.executable,str(tmp_path/"launch.py"),"--serve","--no-browser"]
    with (tmp_path/"server.log").open("w+") as logs:
        proc = subprocess.Popen(args,cwd=tmp_path,env=env,stdout=logs,stderr=logs)
        try:
            url=launch.wait_url(18)
            assert url, (proc.poll(),(tmp_path/"server.log").read_text(errors="replace"))
            with launch.HTTP.open(url,timeout=3) as res:
                assert res.status==200
            other=subprocess.run(args,cwd=tmp_path,env=env,capture_output=True,text=True,timeout=20)
            assert other.returncode==0,other.stderr
            assert url in other.stdout
            assert proc.poll() is None
        finally:
            proc.terminate()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()


def test_backup_consistent_and_counts(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"live.sqlite3"),token="",background=False)) as c:
        assert c.post("/api/maintenance",headers=H,json={"text":"test backup note"}).status_code==200
        d=c.get("/api/system/overview").json()
        assert d["counts"]["maintenance"]==1
        assert d["counts"]["plans"]==0 and d["counts"]["versions"]==0
        res=c.get("/api/system/backup")
        assert res.status_code==200
        assert res.content[:16]==b"SQLite format 3\0"
        assert "attachment" in res.headers["content-disposition"]
        dest=tmp_path/"restored.sqlite3";dest.write_bytes(res.content)
        with sqlite3.connect(dest) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            assert db.execute("SELECT text FROM notes").fetchone()[0]=="test backup note"
            assert db.execute("SELECT value FROM metadata WHERE key='provider'").fetchone()[0]=="simulator"
        assert c.get("/api/system/overview").json()["counts"]["maintenance"]==1


def test_backup_auth_required(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"live.sqlite3"),token="secret-1234567890123",background=False)) as c:
        assert c.get("/api/system/backup").status_code==401
        assert c.get("/api/system/overview").status_code==401
        assert c.post("/api/login",headers=H,json={"token":"secret-1234567890123"}).status_code==200
        assert c.get("/api/system/backup").status_code==200


def test_backup_memory_database():
    with TestClient(create_app(Simulator(),":memory:",token="",background=False)) as c:
        assert c.get("/api/system/backup").content.startswith(b"SQLite format 3\0")


def test_save_config_round_trip(tmp_path):
    path=tmp_path/".env"
    config={"VACUUM_PROVIDER":"official","ECOVACS_AK":'a"b#c=d',"VACUUM_TOKEN":"abc123 456789000"}
    launch.save_config(path,config)
    restored={};launch.load_config(path,restored)
    assert restored==config
    if os.name!="nt":assert path.stat().st_mode&0o077==0


def test_configure_switch_preserves_files(tmp_path,monkeypatch):
    monkeypatch.setattr(launch,"ROOT",tmp_path)
    launch.save_config(tmp_path/".env",{"VACUUM_PROVIDER":"official","VACUUM_DB":"original.sqlite3","ECOVACS_AK":"original"})
    (tmp_path/"original.sqlite3").write_bytes(b"unchanged")
    # v0.27: the terminal fallback only sets up the person's own Home Assistant.
    choices=iter(["д","http://ha.local:8123","vacuum.t30c","д"])
    monkeypatch.setattr("builtins.input",lambda _:next(choices))
    secrets=iter(["a"*16,"ha-token"])
    monkeypatch.setattr(launch.getpass,"getpass",lambda _:next(secrets))
    assert launch.configure()==0
    data={};launch.load_config(tmp_path/".env",data)
    assert data["VACUUM_PROVIDER"]=="home_assistant" and "VACUUM_DB" not in data and "ECOVACS_AK" not in data
    assert (tmp_path/"original.sqlite3").read_bytes()==b"unchanged"


def test_ha_url_validation():
    assert launch.validate_ha_url("http://localhost:8123/")=="http://localhost:8123"
    for u in ("file:///tmp/x","http://user:pass@localhost","http://localhost?secret=1","http://localhost:bad"):
        with pytest.raises(ValueError):launch.validate_ha_url(u)
