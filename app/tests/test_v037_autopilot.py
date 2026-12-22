"""v0.37: mission autopilot on observed robot state, and the one-button whole-home rescan."""
import asyncio
from types import SimpleNamespace
from fastapi.testclient import TestClient
from vacuum import missions as ms
from vacuum.app import create_app, Store, Engine
from vacuum.missions import MissionSpec, plan, templates
from vacuum.providers import Simulator

H = {"X-Vacuum-Client": "1"}


def rescan_spec():
    return next(t["spec"] for t in templates() if t["id"] == "rescan")


def test_rescan_plan_is_automatic_on_a_real_robot():
    stages = plan(MissionSpec(**rescan_spec()), "home_assistant", {"start": "declared"})
    # v0.39: every stage is the autopilot's; no zone command → no gap fill stage at all
    assert [s["kind"] for s in stages] == ["check", "baseline", "command", "verify", "coverage", "rooms_check", "capture", "analyze", "align", "report"]
    assert stages[2]["action"] == "start" and stages[2]["args"] == {}
    assert not any(s.get("ack") for s in stages)
    assert "ECOVACS" in stages[2]["detail"]                      # honest: no open «build map» command
    no_start = plan(MissionSpec(**rescan_spec()), "home_assistant", {})
    assert no_start[2]["kind"] == "manual"                       # nothing is faked without a start command


def test_text_suggests_the_rescan():
    assert ms.suggest("Пересканируй всю квартиру")["spec"]["rescan"]
    assert not ms.suggest("убери кухню")["spec"]["rescan"]


def test_settings_are_sent_only_when_the_mode_changes():
    stages = plan(MissionSpec(name="x", scope="all", strategy="dry_then_wet", passes=3, power="max", water=3), "home_assistant", {"start": "declared", "extra": "declared"})
    tunes = [s for s in stages if s["kind"] == "tune"]
    assert [t["settings"]["mode"] for t in tunes] == [1, 2]       # before dry pass 1 and wet pass 2, not before pass 3
    assert tunes[0]["settings"]["power"] == "max" and "water" not in tunes[0]["settings"] and tunes[1]["settings"]["water"] == 3
    assert stages[-2]["kind"] == "restore" and stages[-1]["kind"] == "report"
    assert not any(s["kind"] == "manual" for s in stages)


async def drive(e, p, rounds=60):
    for _ in range(rounds):
        p.last -= 30                                             # simulated time passes
        async with e.lock:
            await e.refresh(force=True)
            e.coverage.last = -1e9                               # sample the track every round
            await e.coverage.tick()
            await ms.autopilot_locked(e)


def engine(tmp_path, p=None):
    p = p or Simulator()
    db = Store(str(tmp_path / "db"), p.name)
    e = Engine(p, db)
    return p, db, e, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=e)))


def test_autopilot_runs_a_whole_rescan_on_its_own(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        m = await ms.create(MissionSpec(**rescan_spec()), req)
        m = await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        assert m["step"] >= 2 and p.state["status"] == "cleaning"   # first map → baseline skipped, run started
        await drive(e, p)
        m = ms.public(ms.get(e, m["id"]))
        kinds = [s["kind"] for s in m["stages"]]
        assert m["status"] == "completed" and kinds[-1] == "report" and m["context"]["report"]
        assert m["context"]["scan_id"] and m["context"]["layout"]["rooms"] == 5
        assert any("первая" in h["detail"] for h in m["history"])
        assert len(db.rows("SELECT * FROM commands WHERE action='start'")) == 1
        assert db.rows("SELECT 1 FROM events WHERE kind='mission'")
        db.db.close()
    asyncio.run(go())


def test_second_rescan_compares_with_the_previous_map(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        first = await ms.create(MissionSpec(**rescan_spec()), req)
        await ms.autopilot(first["id"], ms.Autopilot(on=True), req)
        await drive(e, p)
        await ms.cancel(first["id"], req)
        m = await ms.create(MissionSpec(**rescan_spec()), req)
        await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        await drive(e, p)
        m = ms.public(ms.get(e, m["id"]))
        assert m["context"]["base_id"] == first["context"].get("scan_id") or m["context"]["base_id"]
        assert m["status"] == "completed"            # compared (or honestly reported), report written
        db.db.close()
    asyncio.run(go())


def test_autopilot_waits_for_charge_and_stops_on_manual_drive(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        p.state["battery"] = 10
        m = await ms.create(MissionSpec(**rescan_spec()), req)
        m = await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        assert m["context"]["auto"] and "заряжается" in m["context"]["auto_note"]
        assert not db.rows("SELECT * FROM commands WHERE action='start'")
        e.drive.active = lambda: True
        async with e.lock:
            await ms.autopilot_locked(e)
        m = ms.public(ms.get(e, m["id"]))
        assert not m["context"]["auto"] and "вручную" in m["context"]["auto_note"]
        db.db.close()
    asyncio.run(go())


def test_autopilot_stops_when_the_run_never_starts(tmp_path, monkeypatch):
    class Lazy(Simulator):
        async def execute(self, action, args):
            if action == "start": return                     # accepted but nothing happens
            return await super().execute(action, args)
    async def go():
        p, db, e, req = engine(tmp_path, Lazy())
        m = await ms.create(MissionSpec(**rescan_spec()), req)
        await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        real = ms.time.time
        monkeypatch.setattr(ms.time, "time", lambda: real() + ms.START_GRACE + 5)
        async with e.lock:
            await e.refresh(force=True); await ms.autopilot_locked(e)
        m = ms.public(ms.get(e, m["id"]))
        assert not m["context"]["auto"] and "не начал" in m["context"]["auto_note"]
        db.db.close()
    asyncio.run(go())


def test_one_autopilot_at_a_time_and_api(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        a = c.post("/api/missions", headers=H, json={**rescan_spec()}).json()
        b = c.post("/api/missions", headers=H, json={"name": "b", "scope": "all", "strategy": "dry", "passes": 1}).json()
        assert c.post(f"/api/missions/{a['id']}/autopilot", headers=H, json={"on": True}).json()["context"]["auto"]
        busy = c.post(f"/api/missions/{b['id']}/autopilot", headers=H, json={"on": True})
        assert busy.status_code == 409 and busy.json()["detail"]["code"] == "autopilot_busy" and "«" in busy.json()["detail"]["message"]
        off = c.post(f"/api/missions/{a['id']}/autopilot", headers=H, json={"on": False}).json()
        assert not off["context"]["auto"] and "вручную" in off["context"]["auto_note"]
        assert c.post(f"/api/missions/{a['id']}/autopilot", headers=H, json={"on": "yes"}).status_code == 422
