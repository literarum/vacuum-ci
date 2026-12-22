"""v0.41 «Уборка с места»: the robot cleans wherever it was put and never wanders looking for a
station it cannot reach. The simulator plays the firmware's documented behaviour (1068, 1062, 1027)."""
import asyncio, json
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from vacuum import anywhere
from vacuum.anywhere import Settings, where, compare
from vacuum.app import create_app, Store, Engine
from vacuum.commands import Command
from vacuum.providers import Simulator

H = {"X-Vacuum-Client": "1"}


def engine(tmp_path):
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    return p, db, e


async def drive(e, p, rounds=60, until=None):
    for _ in range(rounds):
        p.last -= 30
        if p.started: p.started -= 30          # the simulator's way home runs on the same fast clock
        async with e.lock:
            await e.refresh(force=True)
            await e.here.tick_locked()
        if until and until(): return
    return


def commands(db, prefix="here-"):
    return [(r["action"], json.loads(r["args"])) for r in db.rows("SELECT action,args FROM commands WHERE key LIKE ? ORDER BY rowid", (prefix + "%",))]


def last(e):
    return e.here._get("here_last")


def test_where_is_the_robot():
    m = {"rooms": [{"id": "a", "name": "Кухня", "polygon": [[0, 0], [100, 0], [100, 100], [0, 100]]}], "simulated": True}
    assert where(None, m) == "unknown" and where({"x": 1, "y": 1, "invalid": True, "frame": "sim_mm"}, m) == "unknown"
    assert where({"x": 1000, "y": 1000, "frame": "sim_mm"}, m) == "known"          # 50,50 in map units
    assert where({"x": 4000, "y": 1000, "frame": "sim_mm"}, m) == "outside"        # 200,50: next to the map
    assert where({"x": 1, "y": 1, "frame": "other"}, m) == "known"                  # localised, frames not comparable


def test_map_comparison_says_what_happened():
    a = {"frame": "f", "rooms": {"1": "Кухня"}, "area": 100.0}
    grew, t = compare(a, {"frame": "f", "rooms": {"1": "Кухня", "2": "Терраса"}, "area": 140.0})
    assert grew and "Терраса" in t and "+40%" in t
    grew, t = compare(a, {"frame": "g", "rooms": {"9": "Новая карта"}, "area": 10.0})
    assert not grew and "отдельную карту" in t
    grew, t = compare(a, {"frame": "f", "rooms": {"1": "Кухня"}, "area": 100.0})
    assert not grew and "не выросла" in t


def test_on_the_dock_it_is_an_ordinary_start(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        async with e.lock:
            await e.refresh(force=True)
            s = await e.here.start_locked(Settings())
        assert s["place"] == "dock" and s["phase"] == "clean"
        await drive(e, p, until=lambda: not e.here.active())
        r = last(e)
        assert r["phase"] == "done" and "Робот на станции" in r["result"]
        assert [a for a, _ in commands(db) if a in ("start", "stop", "dock")] == ["start"]
        db.db.close()
    asyncio.run(go())


def test_off_the_dock_in_a_known_room_cleans_and_goes_home(tmp_path):
    async def go():
        p, db, e = engine(tmp_path); p.place("known")
        async with e.lock:
            await e.refresh(force=True)
            s = await e.here.start_locked(Settings(passes=2, mode=0, water=3))
        assert s["place"] == "known" and s["dock_known"] is True
        await drive(e, p, until=lambda: not e.here.active())
        r = last(e)
        assert r["phase"] == "done" and r["pass"] == 2, r["log"]
        acts = [a for a, _ in commands(db) if a in ("start", "stop", "dock")]
        # Between the passes the robot heading home is stopped; after the last one it is let go home.
        assert acts == ["start", "stop", "start"], acts
        assert p.state["status"] == "docked"
        assert ("extra", {"control": "work_mode", "value": "both"}) in commands(db)
        db.db.close()
    asyncio.run(go())


def test_new_ground_next_to_the_map_is_surveyed_first_and_the_map_grows(tmp_path):
    async def go():
        p, db, e = engine(tmp_path); p.place("outside")
        async with e.lock:
            await e.refresh(force=True)
            s = await e.here.start_locked(Settings())
        assert s["place"] == "outside" and s["phase"] == "scan"
        assert ("power", {"value": "quiet"}) in commands(db)                    # survey profile first
        await drive(e, p, until=lambda: not e.here.active())
        r = last(e)
        assert r["phase"] == "done" and r["extended"] is True and "Новая зона" in r["extend_text"], r["log"]
        plan = db.db.execute("SELECT data FROM map_plans WHERE id=?", ("here-" + r["id"],)).fetchone()
        assert plan and "Новая зона" in plan[0]
        acts = [a for a, _ in commands(db) if a in ("start", "stop", "dock")]
        assert acts == ["start", "stop", "start"], acts                          # survey, stop its way home, clean
        assert "Настройки возвращены" in r["result"]
        db.db.close()
    asyncio.run(go())


def test_a_lost_robot_is_stopped_instead_of_searching_and_cleans_on_a_new_map(tmp_path):
    async def go():
        p, db, e = engine(tmp_path); p.place("lost")
        async with e.lock:
            await e.refresh(force=True)
            s = await e.here.start_locked(Settings())
        assert s["place"] == "unknown" and s["phase"] == "locate"               # one relocalisation request first
        assert ("extra", {"control": "relocate"}) in commands(db)
        anywhere.LOCATE_WAIT, old = 0, anywhere.LOCATE_WAIT
        try:
            await drive(e, p, until=lambda: not e.here.active())
        finally:
            anywhere.LOCATE_WAIT = old
        r = last(e)
        assert r["phase"] == "done" and r["tries"] == 1, r["log"]
        acts = [a for a, _ in commands(db) if a in ("start", "stop", "dock", "zone")]
        # 1068 «returning to charge» → stopped, started again (temporary map), at the end 1027 → stopped there.
        assert acts == ["start", "stop", "start", "stop"], acts
        assert p.state["status"] == "idle" and "остался" in r["result"]
        assert any("поехал искать станцию" in x["text"] for x in r["log"])
        db.db.close()
    asyncio.run(go())


def test_lost_twice_cleans_a_square_around_the_robot(tmp_path, monkeypatch):
    async def go():
        p, db, e = engine(tmp_path); p.place("lost")
        real = p.execute
        async def never_new_map(action, args):          # this firmware never starts a temporary map
            if action == "start": p.lost_starts = 0
            out = await real(action, args)
            if action == "zone": p.temp_map = True      # the square is cleaned around where it stands
            return out
        p.execute = never_new_map
        async def pose(): return {"x": 18000, "y": 18000, "frame": "sim_mm", "invalid": False}
        monkeypatch.setattr(anywhere, "LOCATE_WAIT", 0)
        async with e.lock:
            await e.refresh(force=True)
            await e.here.start_locked(Settings(area_m=4, extend=False))
        p.pose = pose
        await drive(e, p, until=lambda: not e.here.active())
        r = last(e)
        zones = [x for a, x in commands(db) if a == "zone"]
        assert zones == [{"rect": [16000, 16000, 20000, 20000], "count": 1}], r["log"]
        assert r["tries"] == 2, "\n".join(x["text"] for x in r["log"])
        db.db.close()
    asyncio.run(go())


def test_low_battery_in_a_field_stops_on_the_spot(tmp_path, monkeypatch):
    async def go():
        p, db, e = engine(tmp_path); p.place("lost")
        p.lost_starts = 1                                   # this start makes a temporary map at once (1062)
        monkeypatch.setattr(anywhere, "LOCATE_WAIT", 0)
        async with e.lock:
            await e.refresh(force=True)
            await e.here.start_locked(Settings(extend=False))
        await drive(e, p, rounds=1)                         # locate gives up, the pass starts
        await drive(e, p, rounds=1)                         # cleaning on the temporary map
        assert p.state["status"] == "cleaning", e.here.session()["log"]
        p.state["battery"] = 14                             # the firmware heads home — but there is none here
        await drive(e, p, until=lambda: not e.here.active())
        r = last(e)
        assert r["phase"] == "failed" and "станции рядом нет" in r["result"], r["log"]
        assert p.state["status"] == "idle"
        assert any(a["key"] == "here:failed" for a in e.alerts.list())
        db.db.close()
    asyncio.run(go())


def test_the_person_stopping_the_robot_ends_the_session(tmp_path):
    async def go():
        p, db, e = engine(tmp_path); p.place("known")
        async with e.lock:
            await e.refresh(force=True)
            await e.here.start_locked(Settings(passes=3))
            await e.refresh(force=True)
            await e.run_locked(Command(action="dock", args={}, key="person-dock-1"))
            await e.here.tick_locked()
        r = last(e)
        assert r["phase"] == "cancelled" and "станцию" in r["result"]
        with pytest.raises(HTTPException):
            async with e.lock: await e.here.cancel_locked()
        db.db.close()
    asyncio.run(go())


def test_other_starts_wait_and_low_battery_refuses(tmp_path):
    async def go():
        p, db, e = engine(tmp_path); p.place("known")
        async with e.lock:
            await e.refresh(force=True)
            await e.here.start_locked(Settings())
            with pytest.raises(HTTPException) as busy:
                await e.run_locked(Command(action="start", args={}, key="schedule-x-1"))
            assert "уборка с места" in busy.value.detail
            await e.here.cancel_locked()
        p.state["battery"] = 12
        async with e.lock:
            await e.refresh(force=True)
            with pytest.raises(HTTPException) as low: await e.here.start_locked(Settings())
        assert "Заряд" in low.value.detail
        db.db.close()
    asyncio.run(go())


def test_api_settings_start_and_state(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        r = c.get("/api/here").json()
        assert r["settings"]["finish"] == "auto" and r["session"] is None
        assert c.put("/api/here/settings", headers=H, json={**r["settings"], "passes": 2, "finish": "stay"}).json()["settings"]["passes"] == 2
        assert c.put("/api/here/settings", headers=H, json={**r["settings"], "passes": 11}).status_code == 422
        assert c.post("/api/here/simulate", headers=H, json={"place": "known"}).json()["state"]["status"] == "idle"
        s = c.post("/api/here/start", headers=H, json={}).json()
        assert s["settings"]["passes"] == 2 and s["place"] == "known" and s["title"]
        assert c.get("/api/state").json()["here"]["active"] is True
        assert c.post("/api/here/start", headers=H, json={}).status_code == 409
        assert c.post("/api/here/cancel", headers=H).json()["phase"] == "cancelled"
        assert c.get("/api/state").json()["here"] is None
        html = c.get("/").text
        assert 'id="here-panel"' in html and "/static/here.js" in html


def test_without_a_position_channel_the_firmware_way_home_is_left_alone(tmp_path, monkeypatch):
    """A connection without getPos cannot tell a known room from a field: Vacuum does not stop the
    robot going home after the job, unless the robot itself says it has no station (1027)."""
    async def go():
        p, db, e = engine(tmp_path); p.place("known")
        async def no_pose(): raise __import__("vacuum.providers", fromlist=["ProviderError"]).ProviderError("no getPos")
        p.pose = no_pose
        monkeypatch.setattr(anywhere, "LOCATE_WAIT", 0)
        async with e.lock:
            await e.refresh(force=True)
            s = await e.here.start_locked(Settings())
        assert s["place"] == "unknown" and s["dock_known"] is None
        await drive(e, p, until=lambda: not e.here.active())
        r = last(e)
        assert r["phase"] == "done" and "Робот на станции" in r["result"], r["log"]
        assert "не сообщает положение" in " ".join(x["text"] for x in r["log"])
        assert [a for a, _ in commands(db) if a in ("start", "stop", "dock")] == ["start"]
        db.db.close()
    asyncio.run(go())


def test_a_real_fault_is_named_instead_of_fought(tmp_path):
    async def go():
        p, db, e = engine(tmp_path); p.place("known"); p.state.update(status="error", error="109")
        async with e.lock:
            await e.refresh(force=True)
            await e.here.start_locked(Settings())
        r = last(e)
        assert r["phase"] == "failed" and "Основная щётка запуталась" in r["result"]
        assert not [a for a, _ in commands(db) if a in ("start", "stop")]
        db.db.close()
    asyncio.run(go())
