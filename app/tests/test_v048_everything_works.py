"""v0.48: functions that used to be greyed out on a real T30C (through Home Assistant) now work:
water level and work mode (the ECOVACS entity takes neither as an argument), the mode of a room or
whole-home clean, and spot cleaning (the modern ECOVACS entity has no CLEAN_SPOT)."""
import asyncio, json
import httpx, pytest
from vacuum.providers import HomeAssistant
from vacuum.controls import ControlRejected

# Modern ECOVACS entity (homeassistant/components/ecovacs/vacuum.py): PAUSE|STOP|RETURN_HOME|
# SEND_COMMAND|LOCATE|STATE|START (+FAN_SPEED). No CLEAN_SPOT (1024).
FEATURES = 4 | 8 | 16 | 256 | 512 | 4096 | 8192 | 32


def provider(monkeypatch, states=None, controls=""):
    monkeypatch.setenv("HA_URL", "http://ha.local:8123"); monkeypatch.setenv("HA_TOKEN", "x" * 40); monkeypatch.setenv("HA_ENTITY", "vacuum.t30c")
    for k in ("HA_ROOM_AREAS", "HA_GEOMETRY_ENTITY", "HA_MAP_ENTITY"): monkeypatch.delenv(k, raising=False)
    if controls: monkeypatch.setenv("HA_CONTROLS", controls)
    else: monkeypatch.delenv("HA_CONTROLS", raising=False)
    states = states or {}
    sent = []
    def handler(req):
        path = req.url.path
        if req.method == "POST":
            body = json.loads(req.content or b"{}"); sent.append((path, body))
            if path.endswith("raw_get_positions"):
                return httpx.Response(200, json={"service_response": {"vacuum.t30c": {"resp": {"body": {"data": {"deebotPos": {"x": 1200, "y": -300, "a": 90}}}}}}})
            if path.endswith("/select/select_option"): states[body["entity_id"]]["state"] = body["option"]
            return httpx.Response(200, json=[])
        if path == "/api/config": return httpx.Response(200, json={"components": ["ecovacs", "vacuum"]})
        ent = path.rsplit("/", 1)[-1]
        if ent in states: return httpx.Response(200, json={"entity_id": ent, **states[ent]})
        return httpx.Response(200, json={"entity_id": "vacuum.t30c", "state": "docked",
                                         "attributes": {"supported_features": FEATURES, "battery_level": 90, "fan_speed": "normal", "fan_speed_list": ["quiet", "normal", "max", "max_plus"]}})
    p = HomeAssistant()
    p.http = httpx.AsyncClient(base_url="http://ha.local:8123", transport=httpx.MockTransport(handler))
    return p, sent


def raw(sent, command):
    return [b["params"] for path, b in sent if path.endswith("/vacuum/send_command") and b.get("command") == command]


def test_water_and_mode_are_offered_and_sent_as_the_robots_settings(monkeypatch):
    p, sent = provider(monkeypatch)
    async def go():
        caps = await p.capabilities()
        assert {"water", "mode"} <= set(caps)
        await p.execute("water", {"value": 4})
        await p.execute("mode", {"value": 2})
        assert raw(sent, "setWaterInfo") == [{"customAmount": 50}]          # level 4 = the top of 0–50
        assert raw(sent, "setWorkMode") == [{"mode": 2}]                     # deebot-client WorkMode.MOP
        await p.execute("water", {"value": 1})
        assert raw(sent, "setWaterInfo")[-1]["customAmount"] > 0             # «low» is never dry
    asyncio.run(go())


def test_mode_with_a_home_assistant_entity_and_read_back(monkeypatch):
    states = {"select.t30c_work_mode": {"state": "vacuum", "attributes": {"options": ["vacuum", "mop", "both", "vacuum_then_mop"]}}}
    p, sent = provider(monkeypatch, states, json.dumps({"work_mode": "select.t30c_work_mode"}))
    async def go():
        assert (await p.read())["mode"] == 1
        await p.execute("start", {"mode": 0})                              # mode first, then the clean
        paths = [x for x, _ in sent]
        assert paths.index("/api/services/select/select_option") < paths.index("/api/services/vacuum/start")
        assert states["select.t30c_work_mode"]["state"] == "both"
        assert (await p.read())["mode"] == 0
    asyncio.run(go())


def test_spot_clean_is_a_square_around_the_robot(monkeypatch):
    p, sent = provider(monkeypatch)
    async def go():
        assert "spot" in await p.capabilities()
        await p.execute("spot", {})
        assert raw(sent, "clean_V2") == [{"act": "start", "content": {"type": "customArea", "value": "450,-1050,1950,450", "count": 1, "donotClean": 0, "total": 0}, "mode": "", "router": "plan"}]
    asyncio.run(go())


def test_changed_room_does_not_change_mode(monkeypatch):
    p, sent = provider(monkeypatch)
    async def changed_map():
        return {"room_source":"ecovacs", "revision":"new", "rooms":[{"id":"1"}]}
    p.map = changed_map
    async def go():
        await p.capabilities()
        with pytest.raises(ControlRejected):
            await p.execute("rooms", {"rooms":["1"], "revision":"old", "mode":2})
        assert not raw(sent, "setWorkMode")
        assert not raw(sent, "clean_V2")
    asyncio.run(go())


def test_rooms_clean_in_the_chosen_mode(monkeypatch):
    p, sent = provider(monkeypatch)
    async def fake_map():
        return {"kind": "rooms", "room_source": "ecovacs", "revision": "r1", "rooms": [{"id": "1", "name": "Кухня"}]}
    p.map = fake_map
    async def go():
        await p.capabilities()
        await p.execute("rooms", {"rooms": ["1"], "revision": "r1", "mode": 3})
        assert raw(sent, "setWorkMode") == [{"mode": 3}]
        assert raw(sent, "clean_V2")[0]["content"]["type"] == "spotArea"
        with pytest.raises(ControlRejected): await p.execute("mode", {"value": 7})
    asyncio.run(go())


def test_cancel_return_stops_the_trip(monkeypatch):
    p, sent = provider(monkeypatch)
    async def go():
        assert (await p.capabilities()).get("cancel_dock") == "experimental"
        await p.execute("cancel_dock", {})
        assert sent[-1] == ("/api/services/vacuum/stop", {"entity_id": "vacuum.t30c"})
    asyncio.run(go())


def test_station_actions_without_home_assistant_buttons(monkeypatch):
    """No station buttons in Home Assistant (older deebot-client, or the T20 OMNI profile before
    Vacuum's patch): the command of deebot-client's own DEEBOT T30C profile, stationAction with
    EMPTY_DUSTBIN 1 / WASH_MOP 4 / DRY_MOP 2."""
    p, sent = provider(monkeypatch)
    async def go():
        caps = await p.capabilities()
        assert all(caps.get(k) == "experimental" for k in ("empty", "wash", "dry")), caps
        for k in ("empty", "wash", "dry"): await p.execute(k, {})
        assert raw(sent, "stationAction") == [{"act": 1, "type": 1}, {"act": 1, "type": 4}, {"act": 1, "type": 2}]
    asyncio.run(go())


def test_a_station_without_a_sensor_is_served_and_said_so(tmp_path):
    from fastapi.testclient import TestClient
    from vacuum.app import create_app
    from vacuum.providers import Simulator
    class Blind(Simulator):
        station_entity = ""                       # like the T30C: no station state at all
        async def read(self): return {**(await super().read()), "station": None}
    H = {"X-Vacuum-Client": "1"}
    with TestClient(create_app(Blind(), str(tmp_path / "db"), token="", background=False)) as c:
        r = c.post("/api/commands", headers=H, json={"action": "wash", "key": "blind-wash-1"})
        assert r.status_code == 200 and r.json()["status"] == "acknowledged", r.text
        c.get("/api/state")
        op = c.get("/api/station").json()["history"][0]
        assert op["status"] == "ended" and "не сообщает" in op["detail"], op


def test_sent_is_not_observed_and_can_be_reapplied(monkeypatch):
    p,sent=provider(monkeypatch)
    async def go():
        await p.execute("mode",{"value":2})
        await p.execute("water",{"value":4})
        state=await p.read()
        assert state.get("mode") is None and state.get("water") is None
        assert state["last_requested"]=={"mode":2,"water":4}
        await p.execute("mode",{"value":2})
        assert raw(sent,"setWorkMode")==[{"mode":2},{"mode":2}]
    asyncio.run(go())


def test_dry_water_sensor_is_not_low(monkeypatch):
    states={"number.flow":{"state":"0","attributes":{"min":0,"max":50,"step":1}}}
    p,_=provider(monkeypatch,states,json.dumps({"water_flow":"number.flow"}))
    assert asyncio.run(p.read())["water"]==0


def test_implicit_start_preserves_mode(c):
    for key,action,args in [("mode-test-01","mode",{"value":2}),("mode-test-02","start",{})]:
        response=c.post("/api/commands",headers={"X-Vacuum-Client":"1"},json={"action":action,"key":key,"args":args})
        assert response.json()["status"]=="acknowledged"
    assert c.get("/api/state").json()["state"]["mode"]==2


def test_limited_mode_list_and_rejected_start(monkeypatch):
    states = {"select.t30c_work_mode": {"state": "vacuum", "attributes": {"options": ["vacuum", "mop"]}}}
    p, sent = provider(monkeypatch, states, json.dumps({"work_mode": "select.t30c_work_mode"}))

    async def check():
        snapshot = await p.read()
        assert snapshot["mode_options"] == [1, 2]
        assert snapshot["mode"] == 1
        with pytest.raises(ControlRejected):
            await p.execute("start", {"mode": 0})
        assert not sent
    asyncio.run(check())


@pytest.mark.parametrize(("action", "args"), [
    ("mode", {"value": 0}),
    ("start", {"mode": 0}),
    ("rooms", {"rooms": ["kitchen"], "mode": 0}),
])
def test_unsupported_mode_never_reaches_robot(c, action, args):
    robot = c.app.state.engine.p
    robot.state.update(mode=1, mode_options=[1, 2])
    headers = {"X-Vacuum-Client": "1"}
    refused = c.post("/api/commands", headers=headers, json={
        "key": "unsupported-01", "action": action, "args": args})
    assert refused.status_code == 409
    assert "режим" in refused.json()["detail"].lower()
    assert robot.state["mode"] == 1 and robot.state["status"] == "docked"
    assert not c.get("/api/state").json()["start_pending"]
    assert not c.get("/api/history").json()["commands"]
    robot.state["mode_options"] = [0, 2]
    accepted = c.post("/api/commands", headers=headers, json={
        "key": "supported-02", "action": action, "args": args})
    assert accepted.json()["status"] == "acknowledged"
    assert robot.state["mode"] == 0
