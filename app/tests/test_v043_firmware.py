"""v0.43 «Скрытые возможности прошивки» and the new «приёмы»: the robot's own answer to a hidden
command is read from Home Assistant's log; a refusal (20003) is remembered and never sent again;
values of hidden settings are read; ECOVACS app scenarios start; «Плинтусный проход» and «Дожим»."""
import asyncio, json
import pytest
from vacuum.app import Store, Engine
from vacuum.providers import Simulator, HomeAssistant
from vacuum.commands import Command
from vacuum import firmware, tuning
from vacuum.firmware import parse_answer, failure_line, scenarios_of
from vacuum.tuning import Tuning, wanted, perimeter_rects

H = {"X-Vacuum-Client": "1"}


def engine(tmp_path):
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db); e.firmware.WAIT = 1
    return p, db, e


# Lines exactly as deebot-client 18.7 logs them (device.py «Try to handle message %s: %s»,
# commands/json/common.py «Command "%s" was not successfully. body=%s»), with colours of a console.
REAL_OK = "2026-12-05 18:01:02.345 DEBUG (MainThread) [deebot_client.device] Try to handle message getWashInfo: {'header': {'pri': 1, 'tzm': 180, 'ts': '1764946862345', 'ver': '0.0.1', 'fwVer': '1.41.0', 'hwVer': '0.1.1'}, 'body': {'code': 0, 'msg': 'ok', 'data': {'mode': 2, 'wiseMode': 1, 'interval': 15, 'dryMop': 0, 'hotWashAmount': 1}}}"
REAL_NO = "\x1b[36m2026-12-05 18:01:03.000 DEBUG (MainThread) [deebot_client.device] Try to handle message setCfState: {'header': {'ver': '0.0.1'}, 'body': {'code': 20003, 'msg': 'rcp not support'}}\x1b[0m"
REAL_WARN = "2026-12-05 18:01:04.000 WARNING (MainThread) [deebot_client.commands.json.custom] Command \"setBlock\" was not successfully: {'ret': 'fail', 'errno': 500, 'error': 'wait for response timed out'}"


def test_parse_real_log_lines():
    a = parse_answer(REAL_OK, "getWashInfo")
    assert a["code"] == 0 and a["data"]["mode"] == 2
    assert firmware._wash(a["data"]) == {"mop_wash_mode": "deep", "wash_interval": "by_room", "dry_mop": False}
    assert parse_answer(REAL_NO, "setCfState")["code"] == 20003
    assert parse_answer(REAL_OK, "getAutoEmpty") is None                         # another command's answer
    assert parse_answer("... Try to handle message getWashInfo: {broken", "getWashInfo") is None
    assert failure_line(REAL_WARN, "setBlock")["code"] is None                   # no answer: silent, not «refused»
    assert failure_line('Command "setX" was not successfully. body={\'code\': 20003}', "setX")["code"] == 20003
    assert scenarios_of([{"type": 1, "array": [{"qcid": "77", "name": "Утро"}, {"qcid": "bad id!", "name": "x"}]}]) == [{"qcid": "77", "name": "Утро"}]


def test_check_reads_values_refusals_and_scenarios(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        p.fw["getMopExpandState"]["enable"] = 1; p.fw["getWashInfo"].update(mode=2, wiseMode=1)
        async with e.lock:
            await e.refresh(force=True)
            r = await e.firmware.check_locked()
        st = {x["id"]: x["status"] for x in r["rows"] if x["kind"] == "read"}
        assert st["getMopExpandState"] == "ok" and st["getCfState"] == "refused"
        assert r["values"]["mop_expand"] is True and r["values"]["mop_wash_mode"] == "deep" and r["values"]["wash_interval"] == "by_room"
        assert r["values"]["water_flow"] == 20 and [s["qcid"] for s in r["scenarios"]] == ["5510", "5511"]
        assert p.log_level == "warning"                                           # debug only for the exchange
        ctl = {c["key"]: c for c in await p.controls.list()}
        assert ctl["mop_expand"]["value"] is True                                 # the page shows the robot's value
        # the memory survives a restart
        e2 = Engine(p, db)
        assert e2.firmware.public()["values"]["mop_expand"] is True
    asyncio.run(go())


def test_refused_setting_is_rejected_then_never_sent_again(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        async with e.lock:
            await e.refresh(force=True)
            r1 = await e.run_locked(Command(action="extra", args={"control": "cleaning_solution", "value": True}, key="fw-cf-00001"))
            n = len(p.log)
            r2 = await e.run_locked(Command(action="extra", args={"control": "cleaning_solution", "value": True}, key="fw-cf-00002"))
            m = len(p.log)
            ok = await e.run_locked(Command(action="extra", args={"control": "carpet_fine", "value": True}, key="fw-cf-00003"))
        assert r1["status"] == "rejected" and "20003" in r1["detail"]
        assert r2["status"] == "rejected" and "не поддерживает" in r2["detail"] and m == n   # nothing sent
        assert ok["status"] == "acknowledged" and p.fw["switches"] == {"carpetCleaningFine": 1}
        rows = {x["id"]: x for x in e.firmware.public()["rows"]}
        assert rows["cleaning_solution"]["status"] == "refused" and rows["carpet_fine"]["status"] == "ok"
        assert rows["carpet_detect"]["status"] is None          # setSwitchState of another key: its own record
    asyncio.run(go())


def test_without_the_log_it_is_sent_unconfirmed(tmp_path):
    async def go():
        p, db, e = engine(tmp_path); e.ha_log = None            # a person's own Home Assistant
        async with e.lock:
            await e.refresh(force=True)
            r = await e.run_locked(Command(action="extra", args={"control": "mop_expand", "value": True}, key="fw-nolog-001"))
            with pytest.raises(Exception): await e.firmware.check_locked()
        assert r["status"] == "acknowledged" and p.fw["getMopExpandState"]["enable"] == 1 and not p.log
        assert e.firmware.public()["can_read"] is False
    asyncio.run(go())


def test_home_assistant_log_level_is_the_admin_logger_service():
    calls = []
    ha = HomeAssistant.__new__(HomeAssistant)
    async def call(method, path, **kw): calls.append((method, path, kw.get("json")))
    ha._call = call
    asyncio.run(ha.set_log_level("deebot_client.device", "debug"))
    assert calls == [("POST", "/api/services/logger/set_level", {"deebot_client.device": "debug"})]
    with pytest.raises(Exception): asyncio.run(ha.set_log_level("x; rm", "debug"))


def test_scenario_start_and_its_guards(c):
    assert c.post("/api/firmware/scenario", json={"qcid": "5510"}, headers=H).status_code == 404     # not read yet
    r = c.post("/api/firmware/check", headers=H)
    assert r.status_code == 200 and len(r.json()["scenarios"]) == 2
    r = c.post("/api/firmware/scenario", json={"qcid": "5510"}, headers=H)
    assert r.status_code == 200 and r.json()["started"] == "После ужина"
    assert c.get("/api/state").json()["state"]["status"] == "cleaning"
    assert c.post("/api/firmware/scenario", json={"qcid": "5511"}, headers=H).status_code == 409     # busy now
    assert c.post("/api/firmware/scenario", json={"qcid": "../x"}, headers=H).status_code == 422


# ------------------------------------------------------------------ the new levels and «приёмы»
def test_new_settings_are_firmware_settings_never_safety():
    t = Tuning(carpet=2, carpet_detect="sensitive", floor_direction="on")
    w = {k: v for k, v, _ in wanted(t)}
    assert w["carpet_fine"] is True and w["carpet_detect"] == ("sensitive",) and w["floor_direction"] is True
    assert "carpet_fine" not in {k for k, _, _ in wanted(Tuning(carpet=0))}        # «как решит робот»: untouched
    assert "floor_direction" not in {k for k, _, _ in wanted(Tuning())}           # «как в приложении»: untouched


def test_perimeter_bands_follow_every_wall(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        async with e.lock: await e.refresh(force=True); await e.refresh_map()
        rects = perimeter_rects(e, ["living"], e.follow.nogo)
        # the living room is 162×125 map units = 3240×2500 mm: four walls, four bands of 450 mm
        assert len(rects) == 4
        for x1, y1, x2, y2 in rects:
            assert min(x2 - x1, y2 - y1) == 450 and 400 <= x1 and x2 <= 3640 and 400 <= y1 and y2 <= 2900
        assert len(perimeter_rects(e, [], e.follow.nogo)) == 20                    # every room: five rooms, four walls each
        e.map_data = {"kind": "image", "rooms": []}
        assert perimeter_rects(e, [], e.follow.nogo) is None                       # no geometry: said, not guessed
    asyncio.run(go())


async def cycles(e, p, n=60, until=None):
    for _ in range(n):
        p.last -= 30
        if p.started: p.started -= 30
        async with e.lock:
            await e.refresh(force=True); await e.follow.tick_locked()
        if until and until(): return


def test_after_clean_scrub_then_perimeter(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        tuning.save(db, Tuning(scrub=1, scrub_rooms=["kitchen"], perimeter=1, perimeter_rooms=["bath"]))
        async with e.lock: await e.refresh(force=True); await e.refresh_map()
        e.follow.observe("docked", "cleaning"); p.state["completion"] = "workComplete"; e.follow.observe("cleaning", "docked")
        assert [s["do"] for s in e.follow.state["steps"]] == ["scrub", "perimeter"]
        await cycles(e, p, until=lambda: e.follow.state is None)
        assert e.follow.last["status"] == "done", e.follow.last
        rooms = [json.loads(r["args"]) for r in db.rows("SELECT args FROM commands WHERE action='rooms' AND key LIKE 'follow-%'")]
        assert rooms[0] == {"rooms": ["kitchen"], "mode": 2}
        water = [json.loads(r["args"])["value"] for r in db.rows("SELECT args FROM commands WHERE action='water' AND key LIKE 'follow-%scrub%'")]
        assert water[0] == 4
        sent = [json.loads(r["args"]) for r in db.rows("SELECT args FROM commands WHERE action='extra' AND key LIKE 'follow-%scrub%'")]
        assert {"control": "mop_wash_mode", "value": "intensive"} in sent             # the strongest wash the robot has
        assert {"control": "wash_interval", "value": 5} in sent                       # the simulator has minutes: the shortest
        zones = [json.loads(r["args"])["rect"] for r in db.rows("SELECT args FROM commands WHERE action='zone' AND key LIKE 'follow-%wall%'")]
        assert len(zones) == 4                                                       # the bathroom's four walls
        assert p.state["water"] == 2                                                 # put back afterwards
    asyncio.run(go())


def test_tuning_api_round_trip(c):
    body = {"settings": {"carpet": 2, "carpet_detect": "sensitive", "floor_direction": "off", "perimeter": 2, "perimeter_rooms": ["bath"],
                         "scrub": 1, "scrub_rooms": ["kitchen"]}, "key": "tune-v043-0001"}
    r = c.put("/api/tuning", json=body, headers=H).json()
    assert r["settings"]["perimeter"] == 2 and r["levels"]["scrub"]["1"][0] == "Один проход"
    plan = {x["control"]: x for x in r["plan"]}
    assert plan["carpet_detect"]["value"] == "sensitive" and plan["floor_direction"]["value"] is False and plan["carpet_fine"]["available"]
    assert c.put("/api/tuning", json={**body, "settings": {"perimeter": 3}}, headers=H).status_code == 422


def test_the_same_answer_twice_is_still_new(tmp_path):
    """Two identical answers (same value, same second) must not make Vacuum wait for nothing."""
    async def go():
        p, db, e = engine(tmp_path); e.firmware.WAIT = 5
        line = "2026-12-05 18:00:00.000 DEBUG (MainThread) [deebot_client.device] Try to handle message setSwitchState: {'body': {'code': 0, 'msg': 'ok'}}"
        async def raw(command, params=None): p.log.append(line)
        p.raw = raw; p.log.append(line)
        import time as _t
        t0 = _t.monotonic()
        async with e.firmware.session():
            ans = await e.firmware.exchange("setSwitchState", {"floorDirectionClean": 1})
        assert ans["code"] == 0 and _t.monotonic() - t0 < 2
    asyncio.run(go())


def test_one_debug_session_for_a_whole_apply(tmp_path):
    async def go():
        p, db, e = engine(tmp_path); levels = []
        orig = p.set_log_level
        async def spy(logger, level): levels.append(level); await orig(logger, level)
        p.set_log_level = spy
        async with e.lock:
            await e.refresh(force=True)
            res = await tuning.apply_locked(e, Tuning(edges=2, carpet=2, floor_direction="on"), "tune-sess-1")
        assert levels == ["debug", "warning"] and all(r["status"] == "applied" for r in res if r["available"])
    asyncio.run(go())


def test_settings_are_judged_by_their_getter_until_changed(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        async with e.lock:
            await e.refresh(force=True); await e.firmware.check_locked()
        rows = {r["id"]: r for r in e.firmware.public()["rows"] if r["kind"] == "set"}
        assert rows["mop_expand"]["status"] == "ok" and rows["mop_expand"]["via"] == "read"
        assert rows["cleaning_solution"]["status"] == "refused"                 # getCfState refused: no detergent tank
        assert rows["carpet_first"]["status"] is None and not rows["carpet_first"]["readable"]
    asyncio.run(go())


def test_discovery_only_asks(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        before = json.dumps(p.fw, sort_keys=True)
        async with e.lock:
            await e.refresh(force=True); await e.firmware.check_locked()
        rows = {r["id"]: r["status"] for r in e.firmware.public()["rows"] if r["kind"] == "discover"}
        assert rows["getBlock"] == "ok" and rows["getCarpetInfo"] == "refused" and len(rows) == len(firmware.DISCOVER)
        assert json.dumps(p.fw, sort_keys=True) == before                       # nothing changed on the robot
        assert not [l for l in p.log if "Try to handle message set" in l or "clean_V2" in l]
    asyncio.run(go())


def test_debug_left_on_is_switched_off_after_a_restart(tmp_path):
    async def go():
        p, db, e = engine(tmp_path); p.log_level = "debug"           # a previous run stopped mid-exchange
        await e.cycle()
        assert p.log_level == "warning" and e.firmware.settled
        p.log_level = "debug"; await e.cycle()
        assert p.log_level == "debug"                                 # only once: not fighting a person who wants DEBUG
    asyncio.run(go())


def test_scenario_refused_while_another_task_runs(tmp_path):
    import asyncio
    from fastapi import HTTPException
    from vacuum.app import Store, Engine
    from vacuum.providers import Simulator
    async def go():
        p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
        async with e.lock:
            await e.refresh(force=True); await e.firmware.check_locked()
            e.follow.state = {"steps": [{"do": "gaps", "round": 1}]}
            with pytest.raises(HTTPException) as ex: await e.firmware.start_scenario_locked("5510")
            assert ex.value.status_code == 409
            e.follow.state = None
            assert (await e.firmware.start_scenario_locked("5510"))["started"]
            with pytest.raises(HTTPException): await e.firmware.start_scenario_locked("5510")   # start not yet reconciled / robot busy
    asyncio.run(go())
