"""v0.46 «Колёса, щётка, мопы и проходимость»: odometry from the robot's track (jumps skipped,
carpet metres from the lidar layer, mops from the mop sensor), care by mileage with one reminder,
trouble spots from stuck and wheel/brush/mop errors with their place, passability modes that set
the existing fine-tuning values together."""
import asyncio, json, time
from fastapi.testclient import TestClient
from vacuum.app import Store, Engine, create_app
from vacuum.providers import Simulator
from vacuum.commands import Command
from vacuum import tuning
from vacuum.chassis import distance, MODES

H = {"X-Vacuum-Client": "1"}


def engine(tmp_path):
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    asyncio.run(e.refresh(force=True)); e.map_data = asyncio.run(p.map())
    return p, db, e


def clean(e, p):
    async def go():
        await e.run(Command(action="start", key="ch-clean-" + str(time.time_ns())))
        for _ in range(80):
            p.last -= 5; e.coverage.last = -1e9; e.sensing.read_at = -1e9
            await e.refresh(force=True); await e.coverage.tick(); await e.sensing.tick(); e.chassis.tick()
            if e.state["status"] != "cleaning": break
        e.coverage.close()
    asyncio.run(go())


def test_distance_skips_jumps_and_breaks():
    pts = [(0, 0), (1000, 0), None, (5000, 0), (5000, 500), (9000, 500)]      # break, then a 4 m jump
    m, rug = distance(pts, lambda p: p[0] < 600)            # judged by each segment's middle: (500, 0)
    assert m == 1.5 and rug == 1.0


def test_a_simulated_clean_adds_odometry_with_carpet_and_mops(tmp_path):
    p, db, e = engine(tmp_path)
    asyncio.run(e.sensing.lidar())                     # the lidar carpet layer
    clean(e, p)
    rows = db.rows("SELECT * FROM chassis_runs")
    assert len(rows) == 1 and rows[0]["km"] > 0.05 and rows[0]["mops"] == 1
    assert 0 < rows[0]["carpet_km"] < rows[0]["km"]
    t = e.chassis.totals()
    assert t["km"] == round(rows[0]["km"], 2) and t["mops_km"] == t["km"] and t["parts"]["brush"]["carpet_km"] > 0


def test_care_reminder_once_and_reset(tmp_path):
    p, db, e = engine(tmp_path)
    db.write("INSERT INTO chassis_runs VALUES('r1',?,1.2,0.3,1,40)", (time.time(),))
    e.chassis._put("chassis_care", {"wheels_km": 1, "brush_km": 0, "mops_km": 5})
    e.chassis.reminders(); e.chassis.reminders()
    text = json.dumps(db.rows("SELECT data FROM events WHERE kind='chassis'"), ensure_ascii=False)
    assert text.count("Колёса: пройдено 1,2 км") == 1 and "Мопы" not in text
    assert e.chassis.totals()["parts"]["wheels"]["due"] is True
    e.chassis.mark("wheels")
    w = e.chassis.totals()["parts"]["wheels"]
    assert w["km"] == 0 and not w["due"] and w["since"]


def test_errors_and_stuck_are_stored_where_they_happened(tmp_path):
    p, db, e = engine(tmp_path)
    e.coverage.run = "run-x"
    db.write("INSERT INTO pose_runs(id,started_at,source,frame) VALUES('run-x','x','simulator','sim_mm')")
    db.write("INSERT INTO pose_track VALUES('run-x',?,2400,4100,0,0)", (time.time(),))     # bedroom (units 120, 205)
    e.state = {"status": "cleaning", "error": "204"}
    e.chassis.tick(); e.chassis.tick()                       # the same error twice: stored once
    e.state = {"status": "cleaning", "error": None}; e.chassis.tick()
    e.state = {"status": "cleaning", "error": "113"}; e.chassis.tick()          # main brush
    e.chassis.stuck(2500, 4000); e.chassis.stuck(2450, 4050)
    e.state = {"status": "cleaning", "error": "305"}; e.chassis.tick()          # station tank: not a moving part
    spots, checked = e.chassis.spots()
    assert len(spots) == 1
    s = spots[0]
    assert s["room"] == "Спальня" and s["count"] == 4 and s["stuck"] == 2 and s["no_go"]
    assert s["parts"] == {"wheels": 3, "brush": 1} and s["codes"] == ["113", "204"]
    t = e.chassis.totals()["parts"]
    assert t["wheels"]["errors"] == 1 and t["wheels"]["stuck"] == 2 and t["brush"]["errors"] == 1


def test_error_without_a_position_is_counted_but_not_placed(tmp_path):
    p, db, e = engine(tmp_path)
    e.state = {"status": "idle", "error": "203"}; e.chassis.tick()
    assert e.chassis.totals()["parts"]["wheels"]["errors"] == 1 and e.chassis.spots()[0] == []


def test_passability_modes_set_fine_tuning_together(tmp_path):
    p, db, e = engine(tmp_path)
    assert e.chassis.mode() == "standard"                     # the defaults are «Обычный»
    for k, m in MODES.items():
        t = tuning.Tuning.model_validate({**tuning.load(db).model_dump(), **m["tuning"]})
        tuning.save(db, t)
        assert e.chassis.mode() == k
    t = tuning.load(db); t.guard = 0; tuning.save(db, t)
    assert e.chassis.mode() is None                           # changed by hand
    for m in MODES.values():                                  # safety is never part of a mode
        assert not set(m["tuning"]) & set(tuning.SAFETY)


def test_api(tmp_path, monkeypatch):
    monkeypatch.setenv("VACUUM_PROVIDER", "simulator"); monkeypatch.setenv("VACUUM_DEV_SIMULATOR", "1")
    monkeypatch.setenv("VACUUM_DB", str(tmp_path / "api.db")); monkeypatch.setenv("VACUUM_CONFIG_FILE", str(tmp_path / ".env"))
    with TestClient(create_app()) as c:
        r = c.get("/api/chassis").json()
        assert r["mode"] == "standard" and len(r["modes"]) == 4 and r["totals"]["runs"] == 0
        r = c.put("/api/chassis/mode", headers=H, json={"mode": "offroad", "key": "pass-test-0001"}).json()
        assert r["mode"] == "offroad"
        s = c.get("/api/tuning").json()["settings"]
        assert (s["guard"], s["reach"], s["carpet"], s["guard_default"]) == (1, 2, 2, "soften")
        assert c.put("/api/chassis/mode", headers=H, json={"mode": "turbo", "key": "pass-test-0002"}).status_code == 422
        r = c.put("/api/chassis/care", headers=H, json={"wheels_km": 20, "brush_km": 10, "mops_km": 15}).json()
        assert r["care"] == {"wheels_km": 20, "brush_km": 10, "mops_km": 15}
        assert c.post("/api/chassis/care/brush", headers=H).json()["totals"]["parts"]["brush"]["since"]
        assert c.post("/api/chassis/care/engine", headers=H).status_code == 404
