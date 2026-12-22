"""v0.39: fully automatic missions, autopilot takeover and safety, doors, alerts, wash levels, pose."""
import asyncio, json, time
from types import SimpleNamespace
from fastapi.testclient import TestClient
from vacuum import missions as ms, providers, alerts
from vacuum.app import create_app, Store, Engine
from vacuum.missions import MissionSpec, templates
from vacuum.providers import Simulator

H = {"X-Vacuum-Client": "1"}


def engine(tmp_path, p=None):
    p = p or Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    return p, db, e, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=e)))


async def drive(e, p, rounds=60, until=None):
    for _ in range(rounds):
        p.last -= 30
        async with e.lock:
            await e.refresh(force=True); e.coverage.last = -1e9
            await e.coverage.tick(); await ms.autopilot_locked(e)
        if until and until(): return


def spec(id):
    return MissionSpec(**next(t["spec"] for t in templates() if t["id"] == id))


def test_takeover_cancels_the_other_mission_and_stops_its_run(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        a = c.post("/api/missions", headers=H, json={"name": "a", "scope": "all", "strategy": "dry", "passes": 1, "dock": False}).json()
        b = c.post("/api/missions", headers=H, json={"name": "b", "scope": "all", "strategy": "dry", "passes": 1, "dock": False}).json()
        assert c.post(f"/api/missions/{a['id']}/autopilot", headers=H, json={"on": True}).json()["context"]["auto"]
        busy = c.post(f"/api/missions/{b['id']}/autopilot", headers=H, json={"on": True})
        assert busy.status_code == 409 and "«a»" in busy.json()["detail"]["message"]
        took = c.post(f"/api/missions/{b['id']}/autopilot", headers=H, json={"on": True, "takeover": True}).json()
        assert took["context"]["auto"] and took["context"]["armed_at"]
        old = c.get(f"/api/missions/{a['id']}").json()
        assert old["status"] == "cancelled" and not old["context"]["auto"] and "«b»" in old["context"]["auto_note"]
        stops = [x for x in c.get("/api/history").json()["commands"] if x["action"] == "stop"]
        assert len(stops) == 1                                      # a's run was stopped, not left half-way


def test_an_old_armed_mission_never_starts_cleaning_by_surprise(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        m = await ms.create(MissionSpec(name="x", scope="all", strategy="dry", passes=1, dock=False), req)
        m["context"]["auto"] = True                                  # armed by v0.38: no armed_at
        ms.save_progress(e, m, m["context"], m["history"], 0, "ready")
        async with e.lock: await e.refresh(force=True); await ms.autopilot_locked(e)
        m = ms.public(ms.get(e, m["id"]))
        assert not m["context"]["auto"] and "после обновления" in m["context"]["auto_note"]
        m = await ms.autopilot(m["id"], ms.Autopilot(on=True), req)    # re-armed: it works
        assert db.rows("SELECT 1 FROM commands WHERE action='start'")
        # stale: armed 3 h ago, never progressed → no dispatch
        m2 = await ms.create(MissionSpec(name="y", scope="all", strategy="dry", passes=1, dock=False), req)
        m2["context"].update(auto=True, armed_at=time.time() - 3 * 3600, progress_at=time.time() - 3 * 3600)
        m2["step"] = 2
        r = ms.public(ms.get(e, m2["id"])); r["context"] = m2["context"]; r["step"] = 2
        r = ms.save_progress(e, r, r["context"], r["history"], 2, "ready")
        assert r["stages"][2]["kind"] == "command"
        r = await ms.auto_one(e, r)
        assert not r["context"]["auto"] and "2 часов" in r["context"]["auto_note"]
        db.db.close()
    asyncio.run(go())


def test_busy_robot_is_waited_for_at_most_30_minutes(tmp_path, monkeypatch):
    async def go():
        p, db, e, req = engine(tmp_path)
        p.state["status"] = "cleaning"; p.target = 10 ** 9
        m = await ms.create(MissionSpec(name="x", scope="all", strategy="dry", passes=1, dock=False), req)
        m = await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        assert m["context"]["auto"] and "освободятся" in m["context"]["auto_note"]
        real = ms.time.time
        monkeypatch.setattr(ms.time, "time", lambda: real() + ms.BUSY_LIMIT + 5)
        async with e.lock: await e.refresh(force=True); await ms.autopilot_locked(e)
        m = ms.public(ms.get(e, m["id"]))
        assert not m["context"]["auto"] and "30 минут" in m["context"]["auto_note"]
        db.db.close()
    asyncio.run(go())


def test_survey_runs_without_mops_and_restores_settings(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        p.state["power"] = "max"
        m = await ms.create(spec("survey"), req)
        kinds = [s["kind"] for s in m["stages"]]
        assert kinds[:5] == ["check", "baseline", "tune", "command", "verify"] and "restore" in kinds and kinds[-1] == "report"
        assert not any(s["kind"] == "manual" for s in m["stages"])
        m = await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        assert p.state["power"] == "quiet" and p.state["mode"] == 1          # survey: lowest suction, vacuum only
        await drive(e, p)
        m = ms.public(ms.get(e, m["id"]))
        assert m["status"] == "completed", (m["context"].get("auto_note"), m["context"].get("auto_reason"), m["stages"][m["step"]]["kind"])
        assert p.state["power"] == "max"                                     # put back
        assert m["context"]["layout"]["doors"] >= 4 and m["context"]["report"]
        db.db.close()
    asyncio.run(go())


def test_a_closed_room_asks_to_open_the_door_and_is_surveyed_after(tmp_path, monkeypatch):
    # The bedroom door is closed: no path of the simulated robot gets in until it is opened.
    lanes = providers.sim_lanes; bedroom = (400, 3060, 3100, 5700); closed = [True]
    def outside(pts): return [pt for pt in pts if not (closed[0] and bedroom[0] <= pt[0] <= bedroom[2] and bedroom[1] <= pt[1] <= bedroom[3])]
    monkeypatch.setattr(providers, "sim_lanes", lambda *a, **k: outside(lanes(*a, **k)))
    async def go():
        p, db, e, req = engine(tmp_path)
        m = await ms.create(spec("rescan"), req)
        await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        await drive(e, p, until=lambda: "door_wait" in ms.public(ms.get(e, m["id"]))["context"])
        m = ms.public(ms.get(e, m["id"]))
        assert m["context"]["door_wait"]["rooms"] == ["bedroom"] and "Спальня" in m["context"]["auto_note"]
        alert = [json.loads(r["data"]) for r in db.rows("SELECT data FROM events WHERE kind='alert'")]
        assert any(a["kind"] == "door" and "Спальня" in a["text"] for a in alert)
        closed[0] = False
        await ms.door(m["id"], ms.Door(action="open"), req)
        await drive(e, p)
        m = ms.public(ms.get(e, m["id"]))
        assert m["status"] == "completed", m["context"].get("auto_note")
        rooms = [json.loads(r["args"]) for r in db.rows("SELECT args FROM commands WHERE action='rooms'")]
        assert rooms and rooms[0]["rooms"] == ["bedroom"] and rooms[0]["mode"] == 1
        assert m["context"]["layout"]["closed"] == []                         # surveyed after the door opened
        db.db.close()
    asyncio.run(go())


def test_no_go_zone_keeps_the_gap_fill_out(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        from vacuum import mapstudio
        cap = await mapstudio.capture_locked(e, e.db.db, mapstudio.Capture(name="Мой дом", floor="1"))
        plan = mapstudio.Plan.model_validate(cap["plan"])
        zone = {"id": "z1", "name": "Под диваном", "kind": "no_go", "points": [(195, 95), (245, 95), (245, 145), (195, 145)]}   # covers SIM_POCKET (mm/20)
        mapstudio.save(e.db.db, cap["id"], mapstudio.Plan.model_validate({**plan.model_dump(), "features": [*[f.model_dump() for f in plan.features], zone]}), revision=cap["revision"])
        m = await ms.create(MissionSpec(name="x", scope="all", strategy="dry", passes=1, coverage=True, dock=False), req)
        await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        await drive(e, p)
        m = ms.public(ms.get(e, m["id"]))
        assert m["status"] == "completed"
        assert m["context"]["coverage"]["skipped_no_go"] == 1 and not db.rows("SELECT 1 FROM commands WHERE action='zone'")
        db.db.close()
    asyncio.run(go())


def test_alerts_describe_the_robot_in_russian_and_clear():
    assert alerts.describe(None) is None and alerts.describe("100") is None and alerts.describe("NoError") is None
    assert "колёса не касаются пола" in alerts.describe(102)[1]
    assert alerts.describe("Wheel abnormal")[0] == "103" and alerts.describe("LDS error")[0] == "112"
    assert alerts.describe("999")[1].startswith("Робот сообщает об ошибке")


def test_alerts_on_state_and_api(tmp_path):
    p = Simulator()
    with TestClient(create_app(p, str(tmp_path / "db"), token="", background=False)) as c:
        p.state["error"] = "102"; p.state["status"] = "error"
        s = c.get("/api/state").json()
        assert s["alerts"][0]["key"] == "error:102" and s["alerts"][0]["level"] == "danger"
        p.state["error"] = None; p.state["status"] = "docked"; c.app.state.engine.last_poll = -1e9
        assert c.get("/api/state").json()["alerts"] == []
        kinds = [json.loads(r["data"])["level"] for r in c.get("/api/history?kind=alert").json()["events"]]
        assert kinds == ["resolved", "danger"]


def test_wash_levels_are_editable_and_reset(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        body = {"water": 4, "clean_count": 10, "scrub_mode": 2, "wash_interval": 5, "mop_wash_mode": 2, "hot_water_wash": True, "rinse_after": 2}
        r = c.put("/api/mop-care/profiles/standard", headers=H, json=body).json()
        std = next(x for x in r["profiles"] if x["id"] == "standard")
        assert std["custom"] and std["values"]["clean_count"] == 10
        assert c.put("/api/mop-care/profiles/standard", headers=H, json={**body, "clean_count": 11}).status_code == 422
        applied = c.post("/api/mop-care", headers=H, json={"profile": "standard", "key": "mop-test-1"}).json()
        assert any(x["key"] == "water" and x["value"] == "максимальная" for x in applied["results"])
        r = c.delete("/api/mop-care/profiles/standard", headers=H).json()
        assert not next(x for x in r["profiles"] if x["id"] == "standard")["custom"]


def test_pose_panel_says_why_it_is_empty(tmp_path):
    class Real(Simulator):
        name = "home_assistant"
        async def pose(self): raise providers.ProviderError("Service ecovacs.raw_get_positions not found")
    async def go():
        p, db, e, req = engine(tmp_path, Real())
        e.drive.simulated = lambda: False
        await e.drive.refresh_pose(every=0)
        st = e.drive.status()
        assert st["pose"] is None and "raw_get_positions" in st["pose_error"]
        db.db.close()
    asyncio.run(go())


def test_error_codes_follow_the_ecovacs_table():
    """Checked against ecovacs-deebot.js library/errorCodes.json: 312 is «dust bag full», reports are not faults."""
    assert alerts.describe("312")[1] == "Мешок для пыли полон"
    assert alerts.describe("301")[1] == "Бак чистой воды пуст" and alerts.describe("301")[3] == "warning"
    assert alerts.describe("102")[3] == "danger" and alerts.describe("204")[3] == "danger"
    for report in ("1021", "1024", "1071", "1094"):        # cleaning complete, returning to charge, position updated, drying
        assert alerts.describe(report) is None, report
    assert alerts.describe("4711")[3] == "danger"           # unknown: shown as reported, treated as serious
    assert "3000" not in alerts.CODES


def test_webhook_only_problems_mode(tmp_path, monkeypatch):
    from vacuum import webhook as wh
    sent = []
    s = wh.Sender(); s.q.put_nowait = lambda item: sent.append(item[1]["kind"])
    s.thread = type("T", (), {"is_alive": lambda self: True})()
    monkeypatch.setenv(wh.KEY, "http://192.168.1.10:1880/vacuum")
    monkeypatch.setenv(wh.MODE_KEY, "problems")
    assert not s.forward("mission", {"autopilot": "completed"})        # no «good job» messages
    assert not s.forward("command", {"action": "start", "status": "verified"})
    assert s.forward("mission", {"autopilot": "stopped", "detail": "Робот застрял"})
    assert s.forward("alert", {"kind": "error:102", "level": "danger"}) and s.forward("connection", {"status": "offline"})
    assert s.forward("station", {"action": "empty", "status": "failed"})
    monkeypatch.setenv(wh.MODE_KEY, "all")
    assert s.forward("mission", {"autopilot": "completed"})
    monkeypatch.setenv("VACUUM_CONFIG_FILE", str(tmp_path / ".env"))
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        assert c.post("/api/webhook/mode", headers=H, json={"mode": "loud"}).status_code == 422
        assert c.post("/api/webhook/mode", headers=H, json={"mode": "problems"}).json()["mode"] == "problems"
        assert "VACUUM_WEBHOOK_MODE=\"problems\"" in (tmp_path / ".env").read_text()
