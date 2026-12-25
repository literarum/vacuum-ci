"""v0.38 «Комбайн»: own coverage track, gap analysis, zone gap fill, watchdog, thorough rescan."""
import asyncio, json, time
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from vacuum import missions as ms, coverage
from vacuum.app import Store, Engine, OUTCOME_EXPECT
from vacuum.commands import Command, validate
from vacuum.coverage import analyze, combined
from vacuum.missions import MissionSpec, plan, templates
from vacuum.providers import Simulator, sim_home_path, sim_lanes, HomeAssistant


def rescan_spec():
    return next(t["spec"] for t in templates() if t["id"] == "rescan")


def engine(tmp_path):
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    return p, db, e, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=e)))


async def drive(e, p, rounds=400, step=1.0):
    for _ in range(rounds):
        p.last -= step
        async with e.lock:
            await e.refresh(force=True)
            await ms.autopilot_locked(e)
        e.coverage.last = -1e9                                   # same order as Engine.cycle
        await e.coverage.tick()


def test_analysis_finds_the_skipped_pocket_and_a_fill_closes_it():
    path = sim_home_path()
    r = analyze(path)
    assert 90 < r["coverage_pct"] < 99 and len(r["gaps"]) == 1
    x1, y1, x2, y2 = r["gaps"][0]["rect"]
    assert x1 <= 4000 and y1 <= 2000 and x2 >= 4800 and y2 >= 2800      # the rectangle holds the whole pocket
    after = combined([path, sim_lanes(x1, y1, x2, y2)])
    assert after["coverage_pct"] > 99.5 and after["gaps"] == []


def test_breaks_are_not_lines():
    a = [(0, 0), (1000, 0)]; b = [(0, 1500), (1000, 1500)]
    joined = analyze(a + b)                      # a 1.5 m jump is drawn as a line…
    split = analyze(a + [None] + b)              # …a break is not
    assert split["covered_m2"] < joined["covered_m2"]
    assert analyze([(0, 0)])["coverage_pct"] is None


def test_zone_command_is_validated():
    validate(Command(action="zone", args={"rect": [0, 0, 1000, 800], "count": 2}))
    for bad in ({"rect": [0, 0, 0, 10]}, {"rect": [0, 0, 10]}, {"rect": [0, 0, 1.5, 9]}, {"rect": [0, 0, 10, 10], "count": 5},
                {"rect": [0, 0, 10, 10], "x": 1}, {"rect": [0, 0, 2_000_000, 10]}):
        with pytest.raises(HTTPException): validate(Command(action="zone", args=bad))
    assert OUTCOME_EXPECT["zone"] == ("cleaning", "servicing")


def test_home_assistant_zone_uses_free_clean():
    sent = []
    ha = HomeAssistant.__new__(HomeAssistant)
    async def caps(): return {"zone": "experimental"}
    async def raw(c, params=None): sent.append((c, params)); return {"accepted": True}
    passes = []
    async def control(k, v): passes.append((k, v))
    ha.capabilities = caps; ha.raw = raw; ha._bridge = False; ha._bridge_at = time.monotonic()
    ha.controls = SimpleNamespace(firmware=None, sent={}, execute=control)
    asyncio.run(ha.execute("zone", {"rect": [-1200, 300, 800, 2100], "count": 2}))
    assert passes == [("clean_count", 2)]            # v0.54: passes are the robot's own setting
    assert sent == [("clean_V2", {"act": "start", "content": {"type": "freeClean", "value": "3,null,-1200,300,800,2100"}})]


def test_thorough_rescan_fills_every_gap_on_its_own(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        stages = plan(MissionSpec(**rescan_spec()), "simulator", {k: "simulated" for k in ("start", "mode", "extra", "zone")})
        assert [s["kind"] for s in stages] == ["check", "baseline", "tune", "command", "verify", "coverage", "gapfill", "coverage", "rooms_check", "restore", "capture", "analyze", "align", "report"]
        m = await ms.create(MissionSpec(**rescan_spec()), req)
        await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        await drive(e, p)
        m = ms.public(ms.get(e, m["id"]))
        assert m["status"] == "completed", m["context"].get("auto_reason")
        before, after = m["context"]["coverage"], m["context"]["coverage_after"]
        assert len(before["gaps"]) == 1 and before["coverage_pct"] < 99
        assert after["coverage_pct"] > 99 and after["unreachable"] == [] and after["before_pct"] == before["coverage_pct"]
        zones = db.rows("SELECT args,status FROM commands WHERE action='zone'")
        assert len(zones) == 1 and zones[0]["status"] == "verified"
        assert {r["purpose"] for r in db.rows("SELECT purpose FROM pose_runs")} == {"scan", "gapfill"}
        assert "99" in m["context"]["report"] or "100" in m["context"]["report"]
        db.db.close()
    asyncio.run(go())


def test_gap_fill_by_hand_skips_and_says_so(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        m = await ms.create(MissionSpec(**rescan_spec()), req)
        await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        for _ in range(400):
            m = ms.public(ms.get(e, m["id"]))
            if m["stages"][m["step"]]["kind"] == "gapfill": break
            await drive(e, p, rounds=1)
        await ms.autopilot(m["id"], ms.Autopilot(on=False), req)
        async with e.lock:
            m = await ms.step_locked(e, m["id"], ms.Advance(step=m["step"], confirm=True))
        assert "пропущена пользователем" in m["history"][-1]["detail"]
        db.db.close()
    asyncio.run(go())


def test_watchdog_reports_a_stuck_robot_and_lost_position(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        async with e.lock:
            await e.run_locked(Command(action="start"))
        e.coverage.path = None
        poses = iter([{"x": 100, "y": 100, "frame": "t"}] * 8 + [{"x": 0, "y": 0, "invalid": True}] * 5)
        async def pose(): return next(poses)
        p.pose = pose
        import time as T
        real = T.time; clock = [real()]
        coverage.time.time = lambda: clock[0]
        try:
            for _ in range(13):
                clock[0] += 30; p.last = T.monotonic(); p.state["area"] = 0
                await e.refresh(force=True); e.coverage.last = -1e9; await e.coverage.tick()
        finally:
            coverage.time.time = real
        kinds = [json.loads(r["data"])["kind"] for r in db.rows("SELECT data FROM events WHERE kind='watchdog'")]
        assert kinds == ["stuck", "relocalize"]
        db.db.close()
    asyncio.run(go())


def test_coverage_api_lists_runs_and_cleans_a_zone(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        m = await ms.create(MissionSpec(**rescan_spec()), req)
        await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        await drive(e, p, rounds=200)
        listing = await coverage.runs(req)
        assert listing["channel"] and listing["runs"][0]["summary"]["coverage_pct"]
        one = await coverage.run(listing["runs"][-1]["id"], req)
        assert one["track"] and one["analysis"]["gaps"] is not None
        with pytest.raises(HTTPException): await coverage.run("run-0", req)
        db.db.close()
    asyncio.run(go())


def test_gaps_from_mission_plans_only_the_fill():
    spec = MissionSpec(name="Дочистить", gaps_from="run-20261204-120000-1", strategy="none", dock=False)
    kinds = [s["kind"] for s in plan(spec, "home_assistant", {"zone": "experimental"})]
    assert kinds == ["check", "coverage", "gapfill", "coverage", "report"]
    with pytest.raises(ValueError): MissionSpec(name="x", gaps_from="../etc")


def test_old_tracks_are_pruned(tmp_path, monkeypatch):
    p, db, e, req = engine(tmp_path)
    monkeypatch.setattr(coverage, "KEEP_RUNS", 2)
    for i in range(4):
        e.coverage.run = f"run-{i}"
        db.write("INSERT INTO pose_runs(id,started_at,source,frame) VALUES(?,?,?,?)", (f"run-{i}", f"2026-01-0{i+1}", "simulator", "t"))
        db.write("INSERT INTO pose_track VALUES(?,?,?,?,?,?)", (f"run-{i}", i, 0, 0, None, 0))
        e.coverage.close()
    assert [r["id"] for r in db.rows("SELECT id FROM pose_runs ORDER BY id")] == ["run-2", "run-3"]
    assert {r["run"] for r in db.rows("SELECT run FROM pose_track")} == {"run-2", "run-3"}
    db.db.close()


def test_fastapi_native_telemetry_is_off(tmp_path):
    """opentelemetry-api 1.46 broke FastAPI's native telemetry on every request; Vacuum keeps it off."""
    from vacuum.app import create_app
    app = create_app(Simulator(), str(tmp_path / "db"), token="", background=False)
    native = getattr(app, "_native_telemetry", None)
    assert native is None or not native.enabled()
    from pathlib import Path
    assert "opentelemetry-api!=1.46.0" in (Path(__file__).parents[1] / "requirements.txt").read_text()
