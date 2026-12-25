"""v0.57: what the owner's robot did on 25.12.2026 — a state stuck at «returning», refused starts,
unnamed rooms, a station that dries for hours — replayed on the emulated home."""
import asyncio
import json

import pytest
from fastapi import HTTPException

from emulator import Home
from vacuum import truth
from vacuum.app import Engine, Store
from vacuum.commands import Command
from vacuum.providers import room_names

ZONE = {"rect": [3500, 1500, 4500, 2500], "count": 1}


def engine(home, monkeypatch, tmp_path):
    e = Engine(home.provider(monkeypatch), Store(str(tmp_path / "t.db"), "home_assistant")); e.trials.pace = 0.02; return e


async def do(e, action, args=None): return await e.run(Command(action=action, args=args or {}))


async def until(e, status, seconds=6.0):
    for _ in range(int(seconds / 0.05)):
        async with e.lock: await e.refresh(force=True)
        if e.state["status"] in status: return True
        await asyncio.sleep(0.05)
    return False


@pytest.mark.parametrize("act", (True, False))
def test_a_robot_stopped_on_its_way_home_is_idle_and_takes_the_next_order(monkeypatch, tmp_path, act):
    async def go():
        h = Home(20, act=act, mended=False); e = engine(h, monkeypatch, tmp_path)
        async with e.lock: await e.refresh(force=True)
        assert e.state["status"] == "docked" and "ha_status" not in e.state
        assert (await do(e, "zone", ZONE))["status"] in ("acknowledged", "verified")
        assert await until(e, ("cleaning",))
        await asyncio.sleep(0.3); await do(e, "dock"); assert await until(e, ("returning",))
        await do(e, "stop"); assert h.ha == "returning"                       # Home Assistant is stuck, as it was
        assert await until(e, ("idle",)); assert e.state["ha_status"] == "returning" and e.state["status_source"] == "robot"
        e.pending_start_until = 0
        assert (await do(e, "zone", ZONE))["status"] in ("acknowledged", "verified")      # it was «Robot or station is not idle»
        kinds = {r["kind"] for r in e.trace.rows()}; assert {"mismatch", "command", "exchange", "state"} <= kinds
        await e.p.close()
    asyncio.run(go())


def test_without_the_bridge_a_robot_that_does_not_move_is_not_returning(monkeypatch, tmp_path):
    async def go():
        h = Home(1, bridge=False); p = h.provider(monkeypatch); now = [0.0]; p.truth.clock = lambda: now[0]
        h.ha = "returning"; h.charging = False; h.x, h.y = 2000, 2000; seen = []
        for _ in range(12): seen.append((await p.read())["status"]); now[0] += 20
        assert seen[0] == "returning" and seen[-1] == "idle"
        h.ha = "docked"; assert (await p.read())["status"] == "docked"; await p.close()
    asyncio.run(go())


def test_the_judge():
    work = lambda r, s, paused=False: {"robot": r, "station": s, "paused": paused}
    assert truth.judge("returning", work("idle", "idle"), False) == "idle" and truth.judge("returning", work("idle", "idle"), True) == "docked"
    assert truth.judge("idle", work("cleaning", "idle"), None) == "cleaning" and truth.judge("cleaning", work("cleaning", "idle", True), None) == "paused"
    assert truth.judge("docked", work("cleaning", "washing"), None) == "docked" and truth.judge("idle", work("idle", "goCharging"), None) == "returning"
    assert truth.judge("cleaning", None, None) is None


def test_the_robots_refusal_is_said_in_words(monkeypatch, tmp_path):
    async def go():
        h = Home(20); e = engine(h, monkeypatch, tmp_path); h.refuses.add("playSound"); r = await do(e, "locate")
        assert r["status"] == "rejected" and "20003" in r["detail"] and "playSound" in r["detail"]
        h.refuses.clear(); r = await do(e, "locate"); assert r["status"] == "acknowledged" and "ответ 0" in r["detail"] and h.voice == 1
        with pytest.raises(HTTPException) as x: await do(e, "resume")
        assert x.value.status_code == 409; await e.p.close()
    asyncio.run(go())


def test_a_clean_does_not_wait_for_hours_of_drying(monkeypatch, tmp_path):
    async def go():
        h = Home(20); e = engine(h, monkeypatch, tmp_path); r = await do(e, "dry"); assert r["status"] == "acknowledged" and h.station == "drying"
        r = await do(e, "zone", ZONE); assert r["status"] in ("acknowledged", "verified"); assert ("stationAction", {"act": 4, "type": 2}) in [x[1:] for x in h.sent]
        assert not e.station.active(); await e.p.close()
    asyncio.run(go())


def test_why_a_start_is_refused(monkeypatch, tmp_path):
    async def go():
        h = Home(5); e = engine(h, monkeypatch, tmp_path); await do(e, "zone", ZONE); assert await until(e, ("cleaning",))
        with pytest.raises(HTTPException) as x: await do(e, "zone", ZONE)
        assert "робот уже убирает" in x.value.detail; await e.p.close()
    asyncio.run(go())


def test_unnamed_rooms_get_names_a_person_can_read(monkeypatch):
    assert room_names([("3", ""), ("4", " 2"), ("5", " 3")]) == [("3", "Комната 1"), ("4", "Комната 2"), ("5", "Комната 3")]
    assert room_names([("1", "Кухня"), ("2", "Кухня")]) == [("1", "Кухня"), ("2", "Кухня (№ 2)")]
    async def go():
        p = Home().provider(monkeypatch); names = [r["name"] for r in (await p.map())["rooms"]]; await p.close(); return names
    assert asyncio.run(go()) == ["Комната 1", "Комната 2", "Комната 3", "Kitchen"]


def test_twenty_thousand_five_is_not_unsupported(monkeypatch, tmp_path):
    async def go():
        h = Home(); e = engine(h, monkeypatch, tmp_path); await e.p.bridge()
        e.firmware.record("getRecognization", await e.firmware.ask("getRecognization", {}), "Распознавание")
        assert e.firmware.state["commands"]["getRecognization"]["status"] == "empty" and not e.firmware.refused("getRecognization")
        assert await e.firmware.read_value("work_mode") == "both"; await e.p.close()
    asyncio.run(go())


def test_the_recorder_is_bounded_and_quiet(tmp_path):
    from vacuum import trace
    s = Store(str(tmp_path / "x.db")); t = trace.Trace(s)
    for i in range(50): t.http("GET", "/api/states/vacuum.x", None, 200, {"state": "docked", "attributes": {"i": i}}, None, 0.01)
    assert len(t.rows()) == 1 and t.exchanges()[0]["count"] == 50
    t.http("POST", "/api/services/x", {"a": "б" * 9000}, 500, None, "HTTPStatusError", 1.2); row = t.rows()[-1]; assert row["body"]["size"] > 9000 and len(json.dumps(row)) < 12000
    old, trace.LIMIT = trace.LIMIT, 20
    try:
        for i in range(100): t.add("x", {"i": i})
        t.flush(); assert len(t.rows()) <= 21
    finally: trace.LIMIT = old
