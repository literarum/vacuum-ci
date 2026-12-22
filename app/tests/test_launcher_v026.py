"""v0.26: one double-click starts everything in the background (launch.py --background)."""
import json, os, subprocess, sys, urllib.request
from pathlib import Path
import pytest
import launch

INSTALL=Path(__file__).resolve().parents[2]

def test_folder_has_one_launcher_per_system_and_app():
    visible={p.name for p in INSTALL.iterdir() if not p.name.startswith(".")}
    assert {"app","README.md","Запустить Vacuum.cmd","Запустить Vacuum.command"}<=visible
    assert not any(n.startswith(("START-VACUUM","CONFIGURE-VACUUM","VACUUM-DESKTOP")) for n in visible)
    assert not (INSTALL/"launch.py").exists(), "code lives in app/"

def test_launchers_start_in_the_background():
    cmd=(INSTALL/"Запустить Vacuum.cmd").read_text(encoding="utf-8")
    sh=(INSTALL/"Запустить Vacuum.command").read_text(encoding="utf-8")
    assert 'cd /d "%~dp0app"' in cmd and cmd.count("launch.py --background")>=3
    assert 'cd "$(dirname "$0")/app"' in sh and "launch.py --background" in sh
    assert "python.org" in sh and "python.org" in cmd, "a missing Python is explained, not a stack trace"
    if os.name!="nt":
        assert os.access(INSTALL/"Запустить Vacuum.command",os.X_OK)
        assert subprocess.run(["sh","-n",str(INSTALL/"Запустить Vacuum.command")]).returncode==0
    attrs=(INSTALL/".gitattributes").read_text()
    assert "*.cmd text eol=crlf" in attrs and "*.command text eol=lf" in attrs

def test_old_data_is_moved_into_app_once(tmp_path):
    app=tmp_path/"app";app.mkdir()
    (tmp_path/".env").write_text("VACUUM_PROVIDER=simulator\n");(tmp_path/"vacuum-simulator.sqlite3").write_text("db")
    (tmp_path/"vacuum-simulator.sqlite3-wal").write_text("wal");(tmp_path/"recovered").mkdir()
    (app/"vacuum-official.sqlite3").write_text("new");(tmp_path/"vacuum-official.sqlite3").write_text("old")
    moved=launch.migrate_old_layout(tmp_path,app)
    assert set(moved)=={".env","vacuum-simulator.sqlite3","vacuum-simulator.sqlite3-wal","recovered"}
    assert (app/".env").read_text().startswith("VACUUM_PROVIDER") and (app/"vacuum-simulator.sqlite3").read_text()=="db"
    assert (app/"vacuum-official.sqlite3").read_text()=="new" and (tmp_path/"vacuum-official.sqlite3").exists(), "never overwritten"
    assert launch.migrate_old_layout(tmp_path,tmp_path/"elsewhere")==[], "only for the app/ layout"

def test_folder_is_tidied_once_on_linux(tmp_path):
    for name in ("app","README.md","Запустить Vacuum.cmd","Запустить Vacuum.command",".github"): (tmp_path/name).touch()
    marker=tmp_path/"app.marker"
    hidden=launch.tidy_folder(tmp_path,"linux",marker)
    assert "Запустить Vacuum.command" not in hidden and {"app","README.md","Запустить Vacuum.cmd"}<=set(hidden)
    listed=(tmp_path/".hidden").read_text(encoding="utf-8").split()
    assert "app" in listed and "README.md" in listed and ".github" not in listed
    (tmp_path/".hidden").write_text("app\n",encoding="utf-8")      # the person shows things again
    assert launch.tidy_folder(tmp_path,"linux",marker)==[] and (tmp_path/".hidden").read_text()=="app\n"

def test_tidy_needs_the_launcher_for_this_system(tmp_path):
    (tmp_path/"app").mkdir()
    assert launch.tidy_folder(tmp_path,"linux",tmp_path/"m")==[] and not (tmp_path/".hidden").exists()

def test_double_click_opens_the_running_vacuum(monkeypatch):
    opened,started=[],[]
    monkeypatch.setattr(launch,"read_url",lambda:"http://127.0.0.1:8000")
    monkeypatch.setattr(launch,"open_browser",opened.append)
    assert launch.background(True,popen=lambda *a,**k:started.append(a))==0
    assert opened==["http://127.0.0.1:8000"] and not started

def test_double_click_starts_a_detached_worker_and_returns(monkeypatch,tmp_path):
    calls=[]
    monkeypatch.setattr(launch,"read_url",lambda:None)
    monkeypatch.setattr(launch,"RUNTIME",tmp_path);monkeypatch.setattr(launch,"LOG",tmp_path/"vacuum.log")
    launch.background(False,popen=lambda argv,**kw:calls.append((argv,kw)))
    argv,kw=calls[0]
    assert argv[-2:]==["--worker","--no-browser"] and kw["stdin"]==subprocess.DEVNULL
    assert kw.get("start_new_session") or kw.get("creationflags"), "outlives the launcher window"
    assert kw["stdout"].name==str(tmp_path/"vacuum.log")

def test_log_is_rotated(monkeypatch,tmp_path):
    monkeypatch.setattr(launch,"RUNTIME",tmp_path);monkeypatch.setattr(launch,"LOG",tmp_path/"vacuum.log")
    (tmp_path/"vacuum.log").write_bytes(b"x"*(2*1024*1024+1))
    launch.open_log().close()
    assert (tmp_path/"vacuum.log.1").exists() and (tmp_path/"vacuum.log").stat().st_size==0

def test_progress_page(monkeypatch,tmp_path):
    monkeypatch.setattr(launch,"LOG",tmp_path/"vacuum.log")
    (tmp_path/"vacuum.log").write_text("pip says hi\nHA_TOKEN=secret-value\nlast line\n")
    p=launch.Progress()
    try:
        with urllib.request.urlopen(p.url) as r:
            assert "Запускаем Vacuum" in r.read().decode() and "connect-src 'self'" in r.headers["Content-Security-Policy"]
        p.step("Устанавливаем компоненты Vacuum","1–3 минуты")
        state=json.loads(urllib.request.urlopen(p.url+"status").read())
        assert state["title"]=="Устанавливаем компоненты Vacuum" and state["url"] is None
        p.fail("Нет интернета")
        state=json.loads(urllib.request.urlopen(p.url+"status").read())
        assert state["error"]=="Нет интернета" and "last line" in state["log"] and "secret-value" not in state["log"]
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(urllib.request.Request(p.url+"retry",data=b"",method="POST"))   # no header: refused
        assert not p.retry.is_set()
        urllib.request.urlopen(urllib.request.Request(p.url+"retry",data=b"",method="POST",headers={"x-vacuum-client":"1"}))
        assert p.retry.is_set()
        p.done("http://127.0.0.1:8000")
        assert json.loads(urllib.request.urlopen(p.url+"status").read())["url"]=="http://127.0.0.1:8000"
    finally:
        p.close()

def test_worker_reports_a_failure_and_gives_up_without_a_browser(monkeypatch):
    def fail(progress): raise subprocess.CalledProcessError(1,["pip"])
    monkeypatch.setattr(launch,"bring_up",fail)
    monkeypatch.setattr(launch,"migrate_old_layout",lambda:[])
    monkeypatch.setattr(launch,"tidy_folder",lambda:[])
    assert launch.worker(browser=False)==1

def test_worker_hands_over_to_the_server(monkeypatch):
    monkeypatch.setattr(launch,"bring_up",lambda progress:"http://127.0.0.1:8000")
    monkeypatch.setattr(launch,"migrate_old_layout",lambda:[])
    monkeypatch.setattr(launch,"tidy_folder",lambda:[])
    assert launch.worker(browser=False)==0

def test_login_start_is_quiet():
    from startup import startup_entry
    path,data=startup_entry(INSTALL/"app",platform="linux",home=Path("/tmp/x"),environ={})
    assert b"--background" in data and b"--no-browser" in data

@pytest.mark.skipif(sys.platform=="win32",reason="POSIX process groups")
def test_background_returns_immediately(tmp_path):
    """The real script: --background must not wait for installation or the server."""
    import time
    start=time.monotonic()
    r=subprocess.run([sys.executable,"-c","import launch,subprocess;launch.read_url=lambda:None;"
                      "launch.RUNTIME=launch.Path(r'%s');launch.LOG=launch.RUNTIME/'v.log';"
                      "raise SystemExit(launch.background(False,popen=lambda *a,**k:None))"%tmp_path],
                     cwd=INSTALL/"app",timeout=30)
    assert r.returncode==0 and time.monotonic()-start<10
