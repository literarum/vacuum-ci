"""v0.54 against a robot that behaves like the sources describe (tests/robot.py)."""
import asyncio
import json

import pytest
from fastapi import HTTPException
from vacuum import protocol, recipes, robotside
from vacuum.app import Engine, Store
from vacuum.commands import Command
from vacuum.controls import ControlRejected
from robot import T30C


class Clock:
    def __init__(self): self.t = 1_800_000_000.0
    def __call__(self): return self.t


def make(tmp_path, monkeypatch, name="r.db", **kw):
    robot = T30C(**kw); store = Store(str(tmp_path / name), "home_assistant"); e = Engine(robot.provider(monkeypatch), store)
    e.outcome_seconds = 0; e.jobs.clock = Clock(); e.visits.clock = e.jobs.clock; return robot, e


async def cycle(e, minutes=1):
    e.jobs.clock.t += minutes * 60; e.p._work_at = -1e9
    async with e.lock:
        await e.refresh(force=True); await e.workflows.tick_locked()


async def rooms(e, ids, key="key-rooms-1", **args):
    m = await e.refresh_map(); return await e.run(Command(action="rooms", args={"rooms": ids, "revision": m["revision"], **args}, key=key))


def test_rooms_go_as_free_clean_and_the_form_is_remembered(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch)
    async def go():
        assert (await rooms(e, ["3", "1"]))["status"] in ("acknowledged", "verified")
        assert robot.cleans() == [{"type": "freeClean", "value": "1,3;1,1"}] and robot.state == "cleaning"
        assert e.firmware.dialect("rooms") == "freeClean" and e.passport.public()["checks"][2]["status"] == "accepted"
    asyncio.run(go())


def test_a_refused_form_is_replaced_and_never_tried_first_again(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch, accepts=("spotArea",))
    async def go():
        await rooms(e, ["1"])
        assert [c["type"] for c in robot.cleans()] == ["freeClean", "spotArea"] and robot.state == "cleaning"
        robot.finish("finished"); robot.station = "idle"; await cycle(e); e.pending_start_until = 0
        await rooms(e, ["2"], "key-rooms-2")
        assert [c["type"] for c in robot.cleans()][2:] == ["spotArea"]
    asyncio.run(go())


def test_a_refusal_is_said_in_words_and_starts_nothing(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch, accepts=())
    async def go():
        row = await rooms(e, ["1"])
        assert row["status"] == "rejected" and "20011" in row["detail"] and robot.state == "docked" and not e.jobs.open
        assert e.passport.public()["checks"][2]["status"] == "unsupported" and e.pending_start_until == 0
    asyncio.run(go())


def test_silence_is_not_a_refusal(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch); robot.silent = True
    async def go():
        await rooms(e, ["1"]); assert len(robot.cleans()) == 1                         # nothing sent twice
    asyncio.run(go())


def test_without_the_bridge_the_next_start_uses_another_form(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch, bridge=False, accepts=("spotArea",))
    async def go():
        await rooms(e, ["1"]); assert robot.state == "docked"
        await asyncio.gather(*e.outcome_tasks); e.pending_start_until = 0
        await rooms(e, ["1"], "key-rooms-2"); assert [c["type"] for c in robot.cleans()] == ["freeClean", "spotArea"] and robot.state == "cleaning"
    asyncio.run(go())


@pytest.mark.parametrize("bridge,event,station", [(True, True, True), (False, True, True), (True, False, True), (False, False, True), (False, True, False)])
def test_one_cleaning_with_washes_is_one_record(tmp_path, monkeypatch, bridge, event, station):
    robot, e = make(tmp_path, monkeypatch, bridge=bridge, event=event, station=station, wash_every=1)
    async def go():
        await rooms(e, ["1", "2", "3", "4"]); seen = []
        for _ in range(8):
            robot.tick(); await cycle(e, 3); seen.append(e.state["status"])
        assert seen[:6] == ["servicing", "cleaning"] * 3, seen
        for _ in range(12): await cycle(e, 3)
        assert e.state["status"] == "docked" and not e.jobs.open
        assert len(e.db.rows("SELECT 1 FROM events WHERE kind='cleaning_job'")) == 1
        assert e.state["cleaning_job"]["visits"] >= 3
        assert sorted(r["room"] for r in e.db.rows("SELECT room FROM room_visits")) == ["1", "2", "3", "4"]
    asyncio.run(go())


def test_a_recipe_does_not_take_a_wash_for_the_end_of_a_step(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch, wash_every=1)
    async def go():
        await e.refresh(force=True); await e.refresh_map()
        r = recipes.Recipe(name="Две настройки", rooms=[{"id": "1", "power": "quiet"}, {"id": "2", "power": "quiet"}, {"id": "3", "power": "max", "passes": 2}], then=["dry"])
        async with e.lock: await recipes.launch_locked(e, "now", "run-000001", recipe=r)
        for _ in range(30):
            await cycle(e); robot.tick()
            if not e.workflows.active(): break
        await cycle(e)
        run = e.workflows.runs()[0]; assert run["status"] == "completed", run
        assert robot.jobs == [["1,1", "1,2"], ["1,3"]]                     # two trips, no third one, no repeat
        fans = [p for c, p in robot.sent if c == "fan"]; assert fans == ["quiet", "max_plus", "normal"]     # and put back at the end
        assert [p["count"] for c, p in robot.sent if c == "setCleanCount"] == [1, 2, 1]     # one pass, two, and back
        assert ("stationAction", {"act": 4, "type": 2}) in robot.sent      # drying between the trips was stopped
    asyncio.run(go())


def test_stopping_on_the_robot_cancels_the_rest(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch)
    async def go():
        await e.refresh(force=True); await e.refresh_map()
        async with e.lock: await recipes.launch_locked(e, "now", "run-000002", recipe=recipes.Recipe(name="x", rooms=[{"id": "1"}, {"id": "2", "passes": 3}]))
        await cycle(e); await cycle(e); robot.finish("manually_stopped"); await cycle(e)
        run = e.workflows.runs()[0]; assert run["status"] == "cancelled" and "остановили" in run["detail"] and len(robot.jobs) == 1
    asyncio.run(go())


def test_dock_ends_the_task_first(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch)
    async def go():
        await rooms(e, ["1", "2"]); await e.run(Command(action="dock", key="key-dock-1"))
        acts = [c for c, _ in robot.sent if c in ("stop", "return_to_base")]; assert acts == ["stop", "return_to_base"]
        robot.station = "idle"; await cycle(e); e.pending_start_until = 0
        assert (await rooms(e, ["1"], "key-rooms-9"))["status"] != "rejected" and robot.state == "cleaning"
    asyncio.run(go())


def test_lost_connection_in_a_wash_keeps_the_job(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch, wash_every=1)
    async def go():
        await rooms(e, ["1", "2"]); robot.tick(); await cycle(e); robot.offline = True; await cycle(e); assert not e.online
        robot.offline = False; await cycle(e); assert e.state["status"] == "servicing"
        restarted = Engine(robot.provider(monkeypatch), e.db); restarted.jobs.clock = e.jobs.clock
        assert restarted.jobs.open                                         # a restart of Vacuum too
    asyncio.run(go())


def test_low_battery_recharge_is_the_same_job(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch, bridge=False, wash_every=99)
    async def go():
        await rooms(e, ["1", "2"]); await cycle(e); robot.battery = 15; robot.state = "docked"; await cycle(e)
        for _ in range(20): robot.battery = min(80, robot.battery + 4); await cycle(e, 6)
        assert e.state["status"] == "servicing" and e.state["cleaning_job"]["phase"] == "recharging"
        robot.state = "cleaning"; await cycle(e); assert e.state["status"] == "cleaning" and e.jobs.open
    asyncio.run(go())


def test_robot_zones_are_proved_by_reading_back(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch)
    async def go():
        await e.refresh(force=True); s = e.robotside
        z = robotside.Zone(kind="vw", points=[(0, 0), (500, 0), (500, 400), (0, 400)])
        made, now = await s.add(z); assert made["points"] == [[0, 0], [500, 0], [500, 400], [0, 400]] and e.passport.verified("robot_zones")
        assert await s.remove("vw", made["id"]) == []
        robot.ignore_zones = True
        with pytest.raises(HTTPException) as bad: await s.add(z)
        assert "не появилась" in bad.value.detail
        await s.prove_zones(); assert next(c for c in e.passport.public()["checks"] if c["id"] == "robot_zones")["status"] == "failed"
        assert [f["using"] for f in await s.switch("12")] == [False, True]
        robot.queue = ["1,1"]; robot.state = "cleaning"; await e.refresh(force=True)
        with pytest.raises(HTTPException): await s.switch("11")
    asyncio.run(go())


def test_matrix_only_after_a_person_confirmed_it(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch)
    r = recipes.Recipe(name="Матрица", rooms=[{"id": "1", "power": "quiet"}, {"id": "2", "power": "max", "passes": 2, "water": 4, "mode": 1}])
    async def go():
        await e.refresh(force=True); await e.refresh_map()
        await e.passport.begin_locked("room_matrix", ["1", "2"])
        assert robot.cleans()[-1]["value"] == "1,1,,1,1000,20,0,1,0;1,2,,1,2,20,0,1,0"
        assert not e.passport.verified("room_matrix"); robot.finish("finished"); robot.station = "idle"; await cycle(e); e.pending_start_until = 0
        await e.passport.answer_locked("yes"); assert e.passport.verified("room_matrix")
        async with e.lock: await recipes.launch_locked(e, "now", "run-000003", recipe=r)
        await cycle(e); assert robot.cleans()[-1]["value"] == "1,1,,1,1000,20,0,1,0;1,2,,2,2,50,1,1,0"
    asyncio.run(go())


def test_payloads():
    assert protocol.payload("rooms", "freeClean", rooms=["7", "2"]) == {"act": "start", "content": {"type": "freeClean", "value": "1,7;1,2"}}
    assert protocol.payload("zone", "freeClean", zones=[[1, 2, 3, 4]])["content"]["value"] == "3,null,1,2,3,4"
    assert protocol.payload("zone", "customArea", zones=[[1, 2, 3, 4]] * 2) is None and protocol.order("rooms", "spotArea") == ("spotArea", "freeClean")


def test_security_says_only_what_is_known():
    s = robotside.security({"model": "DEEBOT T30C", "sw_version": "1.41.0"}); assert "НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА" in s["applies"]
    assert "старше" in robotside.security({"model": "DEEBOT T30", "sw_version": "1.41.0"})["applies"]


def test_robot_log_and_plans_calendar(tmp_path, monkeypatch):
    robot, e = make(tmp_path, monkeypatch)
    async def go():
        await e.refresh(force=True); await e.p.bridge(); rows = robotside.logs(await e.p.clean_logs())
        assert rows == [{"at": 1766600000, "area": 41, "seconds": 2400, "type": "spotArea", "reason": "закончена"}]
    asyncio.run(go()); assert json and ControlRejected


def test_zones_are_read_with_either_kind_of_lzma_library(monkeypatch):
    """Python on Windows and macOS refuses «size named and end mark present»; seen in CI."""
    import lzma
    from vacuum import robotside
    real = lzma.LZMADecompressor

    class Strict:
        def __init__(self, fmt): self.d = real(fmt)
        def decompress(self, data, limit):
            if data[5:13] != b"\xff" * 8: raise lzma.LZMAError("Corrupt input data")
            return self.d.decompress(data, limit)

    rows = [["0", "1", "10", "20", "30", "40"]]
    assert robotside.unpack(robotside.pack(rows)) == rows
    monkeypatch.setattr(robotside.lzma, "LZMADecompressor", Strict)
    assert robotside.unpack(robotside.pack(rows)) == rows
