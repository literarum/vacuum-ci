"""v0.19: quiet hours, cleaning ETA, layered connection check, offline shell, login audit."""
import asyncio, json
from datetime import datetime, timezone
from fastapi.testclient import TestClient
from vacuum.app import Engine, Store
from vacuum.providers import Simulator
from vacuum.quiet import Quiet, inside

H={"X-Vacuum-Client":"1"}
def at(h,m): return datetime(2026,11,28,h,m,tzinfo=timezone.utc)

def test_quiet_window_crosses_midnight_and_respects_zone():
    q=Quiet(enabled=True,start="22:00",end="08:00",timezone="UTC")
    assert inside(q,at(23,0)) and inside(q,at(7,59)) and not inside(q,at(8,0)) and not inside(q,at(12,0))
    assert not inside(Quiet(enabled=False),at(23,0))
    day=Quiet(enabled=True,start="13:00",end="15:00",timezone="Europe/Moscow")   # UTC+3
    assert inside(day,at(10,30)) and not inside(day,at(13,30))
    assert inside(Quiet(enabled=True,start="09:00",end="09:00"),at(3,0))       # equal = all day

def test_quiet_hours_api_validates_and_logs(c):
    assert c.get("/api/quiet-hours").json()["enabled"] is False
    assert c.put("/api/quiet-hours",json={"enabled":True,"start":"25:00","end":"08:00","timezone":"UTC"},headers=H).status_code==422
    assert c.put("/api/quiet-hours",json={"enabled":True,"start":"22:00","end":"08:00","timezone":"Mars/Base"},headers=H).status_code==422
    r=c.put("/api/quiet-hours",json={"enabled":True,"start":"00:00","end":"00:00","timezone":"UTC"},headers=H).json()
    assert r["enabled"] and r["active"]
    assert c.get("/api/quiet-hours").json()["start"]=="00:00"
    assert any("Тихие часы включены" in json.dumps(x,ensure_ascii=False) for x in c.get("/api/history").json()["events"])

def test_quiet_hours_skip_schedules_and_rules_but_not_manual(tmp_path):
    from vacuum.automation import tick
    async def go():
        e=Engine(Simulator(),Store(str(tmp_path/"db")))
        e.db.write("INSERT INTO metadata VALUES('quiet_hours',?)",(Quiet(enabled=True,start="22:00",end="10:00").model_dump_json(),))
        e.db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("s","Утро","09:30",0,1))
        rule={"name":"r","at":"09:30","timezone":"UTC","weekdays":list(range(7)),"min_battery":0,"condition":"idle_or_docked","action":"start","enabled":True}
        e.db.write("INSERT INTO local_rules VALUES('a',?,NULL)",(json.dumps(rule),))
        await e.refresh(force=True)
        await e.tick_schedules(at(9,30)); await tick(e,at(9,30))
        assert not e.db.rows("SELECT * FROM commands")
        assert "тихие часы" in e.db.rows("SELECT data FROM events WHERE kind='schedule'")[0]["data"]
        assert "Тихие часы" in e.db.rows("SELECT result FROM rule_runs")[0]["result"]
        # Outside the window the same schedule runs on the next day.
        await e.tick_schedules(datetime(2026,11,29,9,30,tzinfo=timezone.utc).replace(hour=10,minute=30)) # not the schedule minute
        e.db.write("UPDATE schedules SET at='10:30'")
        await e.tick_schedules(datetime(2026,11,29,10,30,tzinfo=timezone.utc))
        assert e.db.rows("SELECT * FROM commands")
        e.db.db.close()
    asyncio.run(go())

def test_damaged_quiet_value_fails_open(tmp_path):
    from vacuum.quiet import active
    s=Store(str(tmp_path/"db")); s.write("INSERT INTO metadata VALUES('quiet_hours','{broken')")
    assert active(s,at(23,0)) is False
    s.db.close()

def test_manual_start_allowed_during_quiet_hours(c):
    c.put("/api/quiet-hours",json={"enabled":True,"start":"00:00","end":"00:00","timezone":"UTC"},headers=H)
    r=c.post("/api/commands",json={"action":"start","key":"manual-quiet-1"},headers=H)
    assert r.status_code==200, r.text

# ---- SYS-04 ETA -------------------------------------------------------------
from datetime import timedelta
from vacuum.insights import eta
T0=datetime(2026,12,1,9,0,tzinfo=timezone.utc)
def row(minutes,**state): return {"at":(T0+timedelta(minutes=minutes)).isoformat(),"data":json.dumps(state)}
def finished(start,length,area):
    return [row(start,status="cleaning",battery=90,area=0),row(start+length/2,status="cleaning",battery=80,area=area/2),
            row(start+length,status="cleaning",battery=70,area=area),row(start+length+1,status="docked",battery=70)]

def test_eta_needs_history_and_an_ongoing_cleaning():
    assert eta([row(0,status="docked")],now=T0)["reason"]=="not_cleaning"
    rows=finished(0,40,30)+[row(600,status="cleaning",area=0)]
    r=eta(rows,now=T0+timedelta(minutes=605))
    assert not r["available"] and r["reason"]=="not_enough_history" and r["finished_sessions"]==1 and r["needed"]==3

def test_eta_uses_cleaning_rate_against_usual_area():
    rows=finished(0,40,30)+finished(120,40,30)+finished(240,40,30)
    rows+= [row(600,status="cleaning",area=0),row(610,status="cleaning",area=10)]   # 1 m²/min, 20 m² left
    r=eta(rows,now=T0+timedelta(minutes=610))
    assert r["available"] and r["estimate"] and r["method"]=="area" and r["minutes_left"]==20 and r["sessions_used"]==3

def test_eta_falls_back_to_duration_and_admits_overrun():
    rows=finished(0,40,30)+finished(120,40,30)+finished(240,40,30)+[row(600,status="cleaning")]
    r=eta(rows+[row(601,status="cleaning")],now=T0+timedelta(minutes=601))
    assert r["method"]=="duration" and r["minutes_left"]==40   # 41 min usual (dock seen at +41), 1 min elapsed
    late=eta(rows+[row(620,status="cleaning"),row(645,status="cleaning")],now=T0+timedelta(minutes=645))
    assert late["longer_than_usual"] and late["minutes_left"] is None

def test_eta_endpoint_requires_login(tmp_path):
    from vacuum.app import create_app
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="this-is-a-secret-key",background=False)) as c:
        assert c.get("/api/analytics/eta").status_code==401
        assert c.get("/api/system/check").status_code==401

# ---- DEV-05 layered check ------------------------------------------------------
import httpx
from vacuum.check import run_check
from vacuum.setup import overlay

def ha_provider(handler):
    from vacuum.providers import HomeAssistant
    with overlay({"HA_URL":"http://ha.local:8123","HA_TOKEN":"t","HA_ENTITY":"vacuum.t30c","HA_MAP_ENTITY":""}):
        p=HomeAssistant()
    p.http=httpx.AsyncClient(base_url="http://ha.local:8123",headers=p.http.headers,transport=httpx.MockTransport(handler))
    return p

def ha_handler(token_ok=True,robot="docked"):
    def h(req):
        if not token_ok: return httpx.Response(401)
        if req.url.path=="/api/": return httpx.Response(200,json={"message":"API running."})
        if req.url.path=="/api/states/vacuum.t30c": return httpx.Response(200,json={"state":robot,"attributes":{"battery_level":64}})
        return httpx.Response(404)
    return h

def check(tmp_path,p):
    async def go():
        e=Engine(p,Store(str(tmp_path/"c.db")))
        try: return {x["id"]:x for x in await run_check(e)}
        finally: e.db.db.close()
    return asyncio.run(go())

def test_check_points_at_the_rejected_token(tmp_path):
    r=check(tmp_path,ha_provider(ha_handler(token_ok=False)))
    assert r["server"]["status"]=="ok" and r["service"]["status"]=="fail" and "токен" in r["service"]["detail"]
    assert r["robot"]["status"]=="skip" and r["map"]["status"]=="skip"

def test_check_separates_service_from_offline_robot(tmp_path):
    r=check(tmp_path,ha_provider(ha_handler(robot="unavailable")))
    assert r["service"]["status"]=="ok" and r["robot"]["status"]=="fail" and "Wi" in r["robot"]["advice"]

def test_check_healthy_robot_and_missing_map(tmp_path):
    r=check(tmp_path,ha_provider(ha_handler()))
    assert r["robot"]["status"]=="ok" and "64%" in r["robot"]["detail"] and "на станции" in r["robot"]["detail"]
    assert r["fresh"]["status"]=="warn"                  # background poll has not run in this test
    assert r["station"]["status"]=="skip" and r["map"]["status"]=="warn" and "image." in r["map"]["advice"]

def test_check_not_connected_and_demo(tmp_path):
    from vacuum.providers import NotConnected
    r=check(tmp_path,NotConnected())
    assert r["adapter"]["status"]=="fail" and "Подключить робота" in r["adapter"]["advice"] and "robot" not in r
    d=check(tmp_path,Simulator())
    assert d["adapter"]["status"]=="warn" and d["robot"]["status"]=="ok"

def test_check_endpoint_summary(c):
    r=c.get("/api/system/check").json()
    assert r["ok"] and r["layers"][0]["id"]=="server" and r["first_problem"]=="adapter"   # demo mode is a warning

# ---- UX-07 offline shell ---------------------------------------------------------
def test_service_worker_is_served_from_root_and_never_caches_api(c):
    r=c.get("/sw.js")
    assert r.status_code==200 and "javascript" in r.headers["content-type"] and r.headers["service-worker-allowed"]=="/"
    assert 'startsWith("/api/")' in r.text and "fetch(e.request).then" in r.text      # network first, API passthrough
    from pathlib import Path
    static=Path(__file__).resolve().parents[1]/"vacuum/static"
    html=(static/"index.html").read_text()
    import re
    for src in re.findall(r'src="(/static/[^"]+\.js)"',html):
        assert '"'+src+'"' in r.text, src+" missing from the offline shell"

# ---- SYS-01 login audit ------------------------------------------------------------
def test_login_attempts_are_logged_without_the_password(tmp_path):
    from vacuum.app import create_app
    import time as _t
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="this-is-a-secret-key",background=False)) as c:
        assert c.post("/api/login",headers=H,json={"token":"wrong-password-123"}).status_code==401
        _t.sleep(1.05)
        assert c.post("/api/login",headers=H,json={"token":"this-is-a-secret-key"}).status_code==200
        c.post("/api/logout",headers=H)
        rows=c.portal.call(lambda:c.app.state.engine.db.rows("SELECT data FROM events WHERE kind='login' ORDER BY id"))
        text=json.dumps([r["data"] for r in rows],ensure_ascii=False)
        assert [json.loads(r["data"])["result"] for r in rows]==["Неверный пароль","Вход выполнен","Выход"]
        assert "wrong-password" not in text and "secret-key" not in text
