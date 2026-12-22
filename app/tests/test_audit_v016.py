"""Regression tests for the v0.16.0 code and UX audit."""
import asyncio, json
from datetime import datetime, timezone
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app, Engine, Store
from vacuum.providers import Simulator

ROOT=Path(__file__).resolve().parents[1]
H={"X-Vacuum-Client":"1"}

def test_map_does_not_wait_for_the_command_lock(c):
    # STOP/dock serialize on e.lock; a slow map read must not hold it (and vice versa).
    e=c.app.state.engine
    import threading
    c.portal.call(e.lock.acquire)
    result={}
    worker=threading.Thread(target=lambda:result.setdefault("r",c.get("/api/map")),daemon=True)
    try:
        worker.start(); worker.join(5)
        # A regression would block on the held command lock instead of hanging the suite.
        assert not worker.is_alive(), "/api/map waited for the command lock"
        assert result["r"].status_code==200 and result["r"].json()["rooms"]
    finally:
        c.portal.call(e.lock.release); worker.join(5)

def test_enabling_schedule_in_trigger_minute_does_not_fire_today(c):
    now=datetime.now(timezone.utc)
    sid=c.post("/api/schedules",json={"name":"сейчас","at":now.strftime("%H:%M"),"timezone":"UTC","enabled":False},headers=H).json()["id"]
    c.patch(f"/api/schedules/{sid}",json={"enabled":True},headers=H)
    row=next(r for r in c.get("/api/schedules").json() if r["id"]==sid)
    if datetime.now(timezone.utc).strftime("%H:%M")==now.strftime("%H:%M"):
        assert row["last_day"]==now.date().isoformat()

def test_schedule_list_reports_next_run(c):
    c.post("/api/schedules",json={"name":"утро","at":"09:00","timezone":"Europe/Moscow","weekdays":[0,1,2,3,4]},headers=H)
    row=c.get("/api/schedules").json()[0]
    assert row["next_run"] and datetime.fromisoformat(row["next_run"]).weekday()<5

def test_damaged_rule_does_not_block_other_rules(tmp_path):
    from vacuum.automation import tick
    async def go():
        e=Engine(Simulator(),Store(str(tmp_path/"db")))
        await e.refresh(force=True)
        bad={"name":"bad","at":"09:30","timezone":"Mars/Olympus","weekdays":[0,1,2,3,4,5,6],"min_battery":0,"condition":"idle_or_docked","action":"notify","enabled":True}
        good=dict(bad,name="good",timezone="UTC")
        e.db.write("INSERT INTO local_rules VALUES('a',?,NULL)",(json.dumps(bad),))
        e.db.write("INSERT INTO local_rules VALUES('b',?,NULL)",(json.dumps(good),))
        await tick(e,datetime(2026,11,28,9,30,tzinfo=timezone.utc))
        assert [r["rule_id"] for r in e.db.rows("SELECT rule_id FROM rule_runs")]==["b"]
        e.db.db.close()
    asyncio.run(go())

def test_csv_export_has_dated_filename(c):
    cd=c.get("/api/history.csv").headers["content-disposition"]
    assert "vacuum-telemetry-" in cd and cd.endswith(".csv")

def test_cad_doors_are_numbered(c):
    plan={"name":"П","floor":"1","meters_per_unit":.01,"features":[{"id":"w","name":"Стена","kind":"wall","points":[[0,0],[500,0]]}]}
    r=c.post("/api/map-studio/spatial/cad",json={"plan":plan,"id":"w","operation":"door","fraction":.25,"width_m":.8},headers=H).json()["plan"]
    r=c.post("/api/map-studio/spatial/cad",json={"plan":r,"id":"w","operation":"door","fraction":.75,"width_m":.8},headers=H).json()["plan"]
    assert sorted(f["name"] for f in r["features"] if f["kind"]=="door")==["Дверь 1","Дверь 2"]

def test_sliding_session_is_renewed(tmp_path,monkeypatch):
    import vacuum.app as app_module
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="a"*16,background=False)) as c:
        assert c.post("/api/login",json={"token":"a"*16},headers=H).status_code==200
        monkeypatch.setattr(app_module,"SESSION_SECONDS",10**9)   # remaining time is now < half
        r=c.get("/api/state")
        assert r.status_code==200 and "vacuum_session" in r.headers.get("set-cookie","")

def test_finished_ledgers_are_pruned(tmp_path):
    async def go():
        e=Engine(Simulator(),Store(str(tmp_path/"db")))
        for i in range(520):
            e.db.db.execute("INSERT INTO workflow_runs(id,workflow_id,name,plan,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                            (f"r{i:04}","w","n",'{"steps":[]}',"completed",f"2026-01-01T00:{i//60:02}:{i%60:02}",""))
        e.db.db.commit(); e.db.prune()
        assert e.db.rows("SELECT COUNT(*) AS n FROM workflow_runs")[0]["n"]==500
        indexes={r["name"] for r in e.db.rows("SELECT name FROM sqlite_master WHERE type='index'")}
        assert {"commands_at","workflow_runs_created","station_operations_started","missions_created"}<=indexes
        e.db.db.close()
    asyncio.run(go())

def test_release_404_is_explained():
    from urllib.error import HTTPError
    from release_fetch import latest
    class Client:
        def open(self,*a,**k): raise HTTPError("https://api.github.com",404,"Not Found",None,None)
    with pytest.raises(ValueError,match="Релизы недоступны"): latest(Client())

def test_windows_autostart_has_no_console_and_messages_are_russian(tmp_path):
    from startup import startup_entry
    _,data=startup_entry(tmp_path,python=tmp_path/"python.exe",platform="win32",environ={"APPDATA":str(tmp_path)})
    assert ", 0, False" in data.decode("utf-16")
    import re
    # Desktop dialogs show str(exc) to the user: no English error texts may remain.
    for module in ("startup.py","recovery.py","release_fetch.py","update_manager.py","install_optional.py","native_window.py","tray.py","launch.py"):
        src=(ROOT/module).read_text()
        assert not re.search(r'raise (ValueError|RuntimeError|TimeoutError)\(f?"[A-Z][a-z]+ [a-z]',src), module

def test_ui_contracts_for_round_three():
    html=(ROOT/"vacuum/static/index.html").read_text()
    css=(ROOT/"vacuum/static/style.css").read_text()
    assert 'id="diag-summary"' in html and 'id="events-more"' in html and 'data-days="0,1,2,3,4"' in html
    assert 'data-icon="stop"' in html and 'data-icon="dock"' in html and "Frontier" not in html   # v0.37: glyphs became icons
    assert "input[type=checkbox],input[type=radio]{appearance:none" in css and "width:18px;height:18px" in css and "button.danger" in css

def test_simulated_dock_when_docked_is_a_no_op(c):
    assert c.get("/api/state").json()["state"]["status"]=="docked"
    c.post("/api/commands",json={"action":"dock","key":"dock-on-dock-1"},headers=H)
    assert c.get("/api/state").json()["state"]["status"]=="docked"

def test_schedule_skips_while_a_mission_is_unfinished(tmp_path):
    async def go():
        e=Engine(Simulator(),Store(str(tmp_path/"db")))
        e.db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("s","m","09:30",0,1))
        e.db.write("INSERT INTO missions VALUES('m1',?,'[]',2,'ready','{}','[]','t','t')",(json.dumps({"name":"Генеральная"}),))
        await e.refresh(force=True)
        await e.tick_schedules(datetime(2026,11,28,9,30,tzinfo=timezone.utc))
        assert not e.db.rows("SELECT * FROM commands")
        assert "незавершённая миссия" in e.db.rows("SELECT data FROM events WHERE kind='schedule'")[0]["data"]
        from vacuum.automation import blockers, Rule
        assert any("«Генеральная»" in b for b in blockers(e,Rule(name="r",at="09:30",action="start")))
        e.db.db.close()
    asyncio.run(go())
