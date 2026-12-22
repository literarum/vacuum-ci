"""v0.42 «Тонкая настройка» and «Переговоры»: every level sends only what the robot has, safety
switches are never touched, the robot that rubs in one place is paused and asked, and the
after-clean visits (carpets, missed places) run one at a time and give way to anybody."""
import asyncio, json, time
import pytest
from vacuum.app import Store, Engine
from vacuum.providers import Simulator
from vacuum import tuning
from vacuum.tuning import Tuning, SAFETY, wanted

H = {"X-Vacuum-Client": "1"}


def engine(tmp_path):
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    return p, db, e


@pytest.mark.parametrize("edges", [0, 1, 2, 3])
@pytest.mark.parametrize("carpet", [0, 1, 2, 3])
@pytest.mark.parametrize("reach", [0, 1, 2])
def test_no_level_ever_touches_safety(edges, carpet, reach):
    t = Tuning(edges=edges, carpet=carpet, reach=reach, carpet_first=True)
    keys = [k for k, _, _ in wanted(t)]
    assert not set(keys) & set(SAFETY)
    assert dict((k, v) for k, v, _ in wanted(t))["border_switch"] is (edges >= 1)


def test_edges_levels_map_to_firmware_switches(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        async with e.lock:
            await e.refresh(force=True)
            res = await tuning.apply_locked(e, Tuning(edges=2, carpet=1, reach=2), "tune-test-1")
        got = {r["control"]: (r["status"], r["value"]) for r in res}
        assert got["border_switch"] == ("applied", True) and got["border_spin"] == ("applied", True)
        assert got["carpet_boost"] == ("applied", True) and got["efficiency"] == ("applied", "standard")
        assert got["mop_expand"] == ("applied", True)         # v0.43: TruEdge through the simulated firmware
        assert p.fw["getMopExpandState"]["enable"] == 1 and p.fw["switches"]["carpetCleaningFine"] == 0
        assert p.controls.values["border_spin"] is True and p.controls.values["true_detect"] is True
        sent = [json.loads(r["args"]).get("control") for r in db.rows("SELECT args FROM commands WHERE action='extra'")]
        assert not set(sent) & set(SAFETY)
    asyncio.run(go())


def test_api_saves_and_applies(c):
    body = {"settings": {"edges": 3, "carpet": 2, "carpet_rooms": ["living"], "reach": 1, "guard": 3, "guard_timeout_min": 2, "guard_default": "dock"},
            "key": "tune-api-0001"}
    r = c.put("/api/tuning", json=body, headers=H).json()
    assert r["settings"]["edges"] == 3 and r["settings"]["guard_default"] == "dock" and r["results"]
    assert c.get("/api/tuning").json()["settings"]["carpet_rooms"] == ["living"]
    assert "Распознавание препятствий (TrueDetect)" in r["safety"]
    assert c.put("/api/tuning", json={**body, "settings": {"edges": 4}}, headers=H).status_code == 422


def test_rinse_up_to_ten(c):
    v = c.get("/api/mop-care").json()["profiles"][2]["values"]
    r = c.put("/api/mop-care/profiles/max", json={**v, "rinse_after": 10}, headers=H)
    assert r.status_code == 200 and r.json()["profiles"][2]["values"]["rinse_after"] == 10
    assert c.put("/api/mop-care/profiles/max", json={**v, "rinse_after": 11}, headers=H).status_code == 422


# ------------------------------------------------------------------ Переговоры
def struggle(e, x=2000, y=1000, seconds=100, spread=120):
    now = time.time()
    e.coverage.open({"frame": "sim_mm", "x": x, "y": y}, time.monotonic())
    rows = [(e.coverage.run, now - seconds + i * 4, x + (spread if i % 2 else -spread) / 2, y + (i % 3) * 20, 0, 0) for i in range(seconds // 4 + 1)]
    e.db.db.executemany("INSERT INTO pose_track VALUES(?,?,?,?,?,?)", rows); e.db.db.commit()


def test_rubbing_in_one_place_pauses_and_asks(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        p.controls.values["border_spin"] = True
        async with e.lock:
            await e.refresh(force=True)
            await e.run_locked(__import__("vacuum.commands", fromlist=["Command"]).Command(action="start", key="t-start-1"))
            await e.refresh(force=True)
            struggle(e)
            await e.guard.tick_locked()
        q = e.guard.question
        assert q and q["paused_by_me"] and p.state["status"] == "paused" and "трётся" in q["text"]
        assert any(a["key"] == "guard:ask" for a in e.alerts.list())
        async with e.lock:
            await e.refresh(force=True); await e.guard.tick_locked()          # still waiting for the person
            assert e.guard.question
            r = await e.guard.answer_locked("soften")
        assert "Мягче у стен" in r["result"] and p.controls.values["border_spin"] is False and p.state["status"] == "cleaning"
        assert not any(a["key"] == "guard:ask" for a in e.alerts.list())
        async with e.lock:                                       # same spot: not asked again
            await e.refresh(force=True); await e.guard.tick_locked()
        assert e.guard.question is None
        p.state.update(status="docked")
        async with e.lock:
            await e.refresh(force=True); await e.guard.tick_locked()
        assert p.controls.values["border_spin"] is True           # put back at home
    asyncio.run(go())


def test_no_answer_uses_the_default_and_off_means_off(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        tuning.save(db, Tuning(guard=2, guard_default="dock", guard_timeout_min=1))
        from vacuum.commands import Command
        async with e.lock:
            await e.refresh(force=True)
            await e.run_locked(Command(action="start", key="t-start-2")); await e.refresh(force=True)
            struggle(e)
            await e.guard.tick_locked()
            e.guard.question["deadline"] = time.time() - 1
            await e.refresh(force=True); await e.guard.tick_locked()
        assert e.guard.last["by"] == "timeout" and "станцию" in e.guard.last["result"] and p.state["status"] == "returning"
        p2, db2, e2 = engine((tmp_path / "b").mkdir() or tmp_path / "b")
        tuning.save(db2, Tuning(guard=0))
        async with e2.lock:
            await e2.refresh(force=True)
            await e2.run_locked(Command(action="start", key="t-start-3")); await e2.refresh(force=True)
            struggle(e2); await e2.guard.tick_locked()
        assert e2.guard.question is None
    asyncio.run(go())


def test_normal_cleaning_and_the_station_are_never_trouble(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        from vacuum.commands import Command
        async with e.lock:
            await e.refresh(force=True)
            await e.run_locked(Command(action="start", key="t-start-4")); await e.refresh(force=True); await e.refresh_map()
            struggle(e, spread=2000)                        # moving around a room: fine
            await e.guard.tick_locked()
            assert e.guard.question is None
            e.coverage.run = None
            struggle(e, x=175 * 20, y=185 * 20)            # at the station (mid-clean mop wash): fine
            await e.guard.tick_locked()
            assert e.guard.question is None
    asyncio.run(go())


def test_obstacle_storm_asks(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        tuning.save(db, Tuning(guard=3))
        from vacuum.commands import Command
        async with e.lock:
            await e.refresh(force=True)
            await e.run_locked(Command(action="start", key="t-start-5"))
            for _ in range(3):
                p.state["error"] = "2036"; await e.refresh(force=True); await e.guard.tick_locked()
                if e.guard.question: break
                p.state["error"] = None; await e.refresh(force=True); await e.guard.tick_locked()
        assert e.guard.question and "препятствии" in e.guard.question["text"]
    asyncio.run(go())


# ------------------------------------------------------------------ after-clean visits
def square_track(e, x0=2000, y0=1000, side=1000):
    rid = "run-test-sq"
    e.db.write("INSERT INTO pose_runs(id,started_at,ended_at,source,frame,points) VALUES(?,?,?,?,?,?)", (rid, "2026-12-05T10:00:00+00:00", "2026-12-05T10:30:00+00:00", "simulator", "sim_mm", 0))
    pts = []
    for i in range(0, side + 1, 50): pts.append((x0 + i, y0))
    for i in range(0, side + 1, 50): pts.append((x0 + side, y0 + i))
    for i in range(0, side + 1, 50): pts.append((x0 + side - i, y0 + side))
    for i in range(0, side + 1, 50): pts.append((x0, y0 + side - i))
    t = time.time() - 3600
    e.db.db.executemany("INSERT INTO pose_track VALUES(?,?,?,?,?,?)", [(rid, t + k, x, y, 0, 0) for k, (x, y) in enumerate(pts)]); e.db.db.commit()


async def cycles(e, p, n=40, until=None):
    for _ in range(n):
        p.last -= 30
        if p.started: p.started -= 30
        async with e.lock:
            await e.refresh(force=True); await e.follow.tick_locked()
        if until and until(): return


def test_after_clean_visits_the_missed_middle(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        tuning.save(db, Tuning(reach=1))
        square_track(e)
        async with e.lock: await e.refresh(force=True)
        e.follow.observe("docked", "cleaning"); p.state["completion"] = "workComplete"
        e.follow.observe("cleaning", "docked")
        assert e.follow.state and e.follow.state["steps"] == [{"do": "gaps", "round": 1}]
        await cycles(e, p, until=lambda: e.follow.state is None)
        assert e.follow.last["status"] == "done", e.follow.last
        zones = [json.loads(r["args"]) for r in db.rows("SELECT args FROM commands WHERE action='zone' AND key LIKE 'follow-%'")]
        assert zones and all(z["count"] == 1 for z in zones)
        x1, y1, x2, y2 = zones[0]["rect"]
        assert x1 < 2500 < x2 and y1 < 1500 < y2                  # the middle of the square
    asyncio.run(go())


def test_carpet_pass_and_giving_way(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        tuning.save(db, Tuning(carpet=3, carpet_rooms=["living"], reach=0))
        async with e.lock: await e.refresh(force=True); await e.refresh_map()
        e.follow.observe("docked", "cleaning"); p.state["completion"] = "workComplete"; e.follow.observe("cleaning", "docked")
        assert [s["do"] for s in e.follow.state["steps"]] == ["carpet", "carpet"]
        await cycles(e, p, n=10, until=lambda: db.rows("SELECT 1 FROM commands WHERE action='rooms' AND key LIKE 'follow-%'"))
        rooms = [json.loads(r["args"]) for r in db.rows("SELECT args FROM commands WHERE action='rooms' AND key LIKE 'follow-%'")]
        assert rooms and rooms[0]["rooms"] == ["living"] and rooms[0]["mode"] == 1
        powers = [json.loads(r["args"])["value"] for r in db.rows("SELECT args FROM commands WHERE action='power' AND key LIKE 'follow-%'")]
        assert powers[0] == "max"
        # the person takes the Pult: the rest gives way at once and settings go back
        e.drive.lease = "x" * 30; e.drive.deadline = e.drive.clock() + 5
        async with e.lock: await e.follow.tick_locked()
        assert e.follow.state is None and e.follow.last["status"] == "cancelled"
        assert e.follow.pending                                  # refused while the Pult owns the robot: kept
        e.drive.lease = None; p.state["status"] = "docked"
        async with e.lock: await e.refresh(force=True); await e.follow.tick_locked()
        assert not e.follow.pending
        assert any(json.loads(r["args"])["value"] == "standard" for r in db.rows("SELECT args FROM commands WHERE action='power' AND key LIKE 'follow-%restore%'"))
    asyncio.run(go())
