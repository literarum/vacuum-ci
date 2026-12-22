"""Regression tests for the v0.14.0 audit fixes."""
import asyncio, re, time
from pathlib import Path
from fastapi.testclient import TestClient
from vacuum.app import create_app, Engine, Store
from vacuum.providers import Simulator

ROOT=Path(__file__).resolve().parents[1]
STATIC=ROOT/"vacuum"/"static"

def client(tmp_path):
    return TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False))

def test_first_poll_not_skipped_right_after_boot(tmp_path,monkeypatch):
    # time.monotonic() is near 0 shortly after boot (autostart); a 0 sentinel skipped the first poll.
    async def go():
        e=Engine(Simulator(),Store(str(tmp_path/"db")))
        monkeypatch.setattr(time,"monotonic",lambda:0.5)
        await e.refresh()
        assert e.online and e.state["status"]=="docked"
        assert e.caps, "capabilities must be read on the first poll"
        e.db.db.close()
    asyncio.run(go())

def test_map_not_served_from_empty_cache_after_boot(tmp_path,monkeypatch):
    with client(tmp_path) as c:
        monkeypatch.setattr(time,"monotonic",lambda:0.5)
        c.get("/api/state")
        m=c.get("/api/map").json()
        assert m["kind"]=="vector" and m["rooms"]

def test_simulated_stop_on_dock_keeps_robot_docked(tmp_path):
    with client(tmp_path) as c:
        assert c.get("/api/state").json()["state"]["status"]=="docked"
        r=c.post("/api/commands",json={"action":"stop","key":"stop-docked-1"},headers={"X-Vacuum-Client":"1"})
        assert r.json()["status"]=="acknowledged"
        assert c.get("/api/state").json()["state"]["status"]=="docked"

def test_maintenance_note_delete_and_missing_records(tmp_path):
    h={"X-Vacuum-Client":"1"}
    with client(tmp_path) as c:
        c.post("/api/maintenance",json={"text":"Фильтр заменён"},headers=h)
        note=c.get("/api/maintenance").json()[0]
        assert c.delete(f"/api/maintenance/{note['id']}",headers=h).status_code==200
        assert c.get("/api/maintenance").json()==[]
        assert c.delete(f"/api/maintenance/{note['id']}",headers=h).status_code==404
        assert c.delete("/api/schedules/missing",headers=h).status_code==404
        assert c.delete("/api/presets/missing",headers=h).status_code==404

def test_schedule_events_are_user_readable(tmp_path):
    from datetime import datetime,timezone
    async def go():
        e=Engine(Simulator(),Store(str(tmp_path/"db")))
        e.db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("s","low","09:30",100,1))
        await e.tick_schedules(datetime(2026,11,28,9,30,tzinfo=timezone.utc))
        data=e.db.rows("SELECT data FROM events WHERE kind='schedule'")[0]["data"]
        assert "Пропущено" in data and "skipped" not in data
        e.db.db.close()
    asyncio.run(go())

def test_every_backend_error_has_russian_translation():
    i18n=(STATIC/"i18n.js").read_text()
    known=set(re.findall(r'^\s*"([^"]+)":"',i18n,re.M))
    details=set()
    # Every server text that can reach the browser: HTTP errors, geometry rejections,
    # pydantic ValueErrors, route search reasons, workflow failures and engine errors.
    patterns=[r'HTTPException\(\s*\d+\s*,\s*"([A-Z][^"]*)"',r'reject\("([A-Z][^"]*)"\)',r'raise ValueError\("([A-Z][^"]*)"\)',
              r'return \[\],"([A-Z][^"]*)"',r'finish\([^,]+,\s*"failed",\s*"([A-Z][^"]*)"',r'self\.error="([A-Z][^"]*)"']
    for f in (ROOT/"vacuum").glob("*.py"):
        src=f.read_text()
        for pattern in patterns: details|=set(re.findall(pattern,src))
    missing=sorted(d for d in details if d not in known)
    assert not missing, missing

def test_ui_shell_has_no_english_eyebrows_and_loads_vocabulary_first():
    html=(STATIC/"index.html").read_text()
    assert html.index("/static/i18n.js")<html.index("/static/app.js")
    eyebrows=re.findall(r"<small>([^<]+)</small>",html)
    english=[t for t in eyebrows if re.fullmatch(r"[A-Z0-9 ·/&-]{4,}",t.strip())]
    assert not english, english
    assert "Map Studio" not in html

def test_station_note_inputs_not_squeezed():
    css=(STATIC/"style.css").read_text()
    assert ".station-maint-row input{max-width" not in css
    assert "#page-title:focus{outline:none}" in css

def test_vocabulary_formats_events_and_validation():
    import json, shutil, subprocess, pytest
    node=shutil.which("node")
    if not node: pytest.skip("node not installed")
    script=(STATIC/"i18n.js").read_text()+"""
const out={
 cmd:I18N.eventText("command",'{"action":"dock","status":"acknowledged"}'),
 wf:I18N.eventText("workflow",{"id":"x","status":"cancelled","detail":"Future steps cancelled; use Stop to stop current cleaning"}),
 rej:I18N.message("Отклонено: Robot or station is not idle"),
 val:I18N.validation({type:"string_too_short",loc:["body","name"],msg:"String should have at least 1 character"}),
 verr:I18N.validation({type:"value_error",loc:["body","timezone"],msg:"Value error, Unknown IANA timezone"}),
 opt:I18N.option("energy_efficient"),unknown:I18N.option("custom_mode")};
console.log(JSON.stringify(out));"""
    # Keep the complete UTF-8 bundle out of the Windows command line.
    r=json.loads(subprocess.run([node,"-"],input=script,encoding="utf-8",capture_output=True,check=True).stdout)
    assert r["cmd"]=="Возврат на станцию · Принята"
    assert "Отменена" in r["wf"] and "Future" not in r["wf"] and "\"id\"" not in r["wf"]
    assert r["rej"]=="Отклонено: Робот или станция заняты."
    assert r["val"]=="Название: слишком короткое значение"
    assert r["verr"].startswith("Часовой пояс: Неизвестный часовой пояс")
    assert r["opt"]=="Энергосбережение" and r["unknown"]=="custom_mode"
