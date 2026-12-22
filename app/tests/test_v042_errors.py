"""v0.42: the robot's own errors reach Vacuum exactly — water tanks, dust bag, wheels, sensors,
brushes — and each one is named correctly (deebot-client's whole error table)."""
import asyncio, json, os
import pytest
from vacuum import robot_errors
from vacuum.alerts import describe, TEXTS, CODES, INFO
from vacuum.app import Store, Engine
from vacuum.providers import Simulator, HomeAssistant

H = {"X-Vacuum-Client": "1"}


def test_every_text_of_the_ecovacs_table_is_named_exactly():
    """Each English text Home Assistant can pass maps to its own code (or to «not a fault»)."""
    for code, text in TEXTS.items():
        d = describe(text)
        if code in INFO: assert d is None, text
        elif code == "318": assert d[0] == "305"          # the same text as 305 in the table
        elif code in CODES: assert d and d[0] == code, (code, text, d)


@pytest.mark.parametrize("text,code", [
    ("Dirty Water Tank is full", "305"), ("Clean Water Tank is empty or not installed", "322"), ("FreshWaterBox empty", "301"),
    ("Side Brushes have expired", "106"), ("Main brush has expired", "113"), ("Dust case filter expired", "107"),
    ("Robot is off the floor", "102"), ("WheelHang", "204"), ("SmallWheelError", "203"), ("Excess dust on the Anti-Drop Sensors", "104"),
    ("Dust Bag Full", "312"), ("Dust bin full", "114"), ("Robot is stuck", "105"), ("Time to change the mop", "1052"),
    ("dirty water tank needs emptying", "302"), ("clean water low", "301"),
])
def test_texts_that_used_to_be_misnamed(text, code):
    assert describe(text)[0] == code


@pytest.mark.parametrize("text", ["Low battery, returning to charge", "Cleaning complete", "no_error", "0", "100", "Obstacle detected", "unavailable"])
def test_reports_are_not_faults(text):
    assert describe(text) is None


def test_unknown_code_keeps_the_robots_own_words():
    d = describe("777", "Something new happened")
    assert d[0] == "777" and "Something new happened" in d[1]
    assert describe("777", "Dirty Water Tank is full")[1] == CODES["305"][0]


class FakeWS:
    def __init__(self, registry, allow=True):
        self.registry = registry; self.allow = allow; self.sent = []; self.queue = [{"type": "auth_required"}]
    def __call__(self, url, **kw): return self
    async def __aenter__(self):
        self.queue = [{"type": "auth_required"}]; return self
    async def __aexit__(self, *a): return False
    async def recv(self): return json.dumps(self.queue.pop(0))
    async def send(self, raw):
        m = json.loads(raw); self.sent.append(m)
        if m["type"] == "auth": self.queue.append({"type": "auth_ok"}); return
        if m["type"] == "config/entity_registry/list": self.queue.append({"id": m["id"], "type": "result", "success": True, "result": self.registry})
        elif m["type"] == "config/entity_registry/update":
            self.queue.append({"id": m["id"], "type": "result", "success": self.allow, "result": {"entity_entry": {}} if self.allow else None})


REG = [{"entity_id": "vacuum.t30c", "platform": "ecovacs", "device_id": "d1"},
       {"entity_id": "sensor.t30c_error", "platform": "ecovacs", "device_id": "d1", "translation_key": "error", "disabled_by": "integration"},
       {"entity_id": "sensor.other_error", "platform": "ecovacs", "device_id": "d2", "translation_key": "error", "disabled_by": "integration"}]


def ha_engine(tmp_path, monkeypatch, status="docked"):
    monkeypatch.setenv("VACUUM_CONFIG_FILE", str(tmp_path / ".env"))
    monkeypatch.setenv("HA_URL", "http://ha.local:8123"); monkeypatch.setenv("HA_TOKEN", "x" * 40); monkeypatch.setenv("HA_ENTITY", "vacuum.t30c")
    monkeypatch.delenv("HA_ERROR_ENTITY", raising=False)
    p = HomeAssistant(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    e.state = {"status": status}
    async def call(method, path, **kw):
        if path == "/api/states": return [{"entity_id": "vacuum.t30c", "state": status}]
        raise AssertionError(path)
    p._call = call
    return p, db, e


def test_disabled_error_sensor_is_switched_on_and_bound(tmp_path, monkeypatch):
    p, db, e = ha_engine(tmp_path, monkeypatch)
    ws = FakeWS(REG)
    assert asyncio.run(robot_errors.ensure(e, connector=ws)) == "bound"
    assert p.error_entity == "sensor.t30c_error" and os.environ["HA_ERROR_ENTITY"] == "sensor.t30c_error"
    upd = [m for m in ws.sent if m["type"] == "config/entity_registry/update"]
    assert upd == [{"id": 1, "type": "config/entity_registry/update", "entity_id": "sensor.t30c_error", "disabled_by": None}]
    assert "Включён датчик ошибок" in json.dumps(db.rows("SELECT data FROM events WHERE kind='setup'"), ensure_ascii=False)


def test_never_switched_on_mid_clean_nor_against_the_person(tmp_path, monkeypatch):
    p, db, e = ha_engine(tmp_path, monkeypatch, status="cleaning")
    ws = FakeWS(REG)
    assert asyncio.run(robot_errors.ensure(e, connector=ws)) == "waiting_idle"
    assert not any(m["type"] == "config/entity_registry/update" for m in ws.sent) and not p.error_entity
    reg = [dict(r, disabled_by="user") if r["entity_id"] == "sensor.t30c_error" else r for r in REG]
    e.state = {"status": "docked"}; e.errors_channel = None
    ws = FakeWS(reg)
    assert asyncio.run(robot_errors.ensure(e, connector=ws)) == "user_disabled"
    assert not any(m["type"] == "config/entity_registry/update" for m in ws.sent)
    ok, text = robot_errors.channel(e)
    assert not ok and "выключен вручную" in text


def test_no_admin_rights_is_said(tmp_path, monkeypatch):
    p, db, e = ha_engine(tmp_path, monkeypatch)
    assert asyncio.run(robot_errors.ensure(e, connector=FakeWS(REG, allow=False))) == "not_allowed"
    assert not p.error_entity


def test_read_takes_the_code_from_the_error_sensor(tmp_path, monkeypatch):
    p, db, e = ha_engine(tmp_path, monkeypatch)
    p.error_entity = "sensor.t30c_error"
    async def call(method, path, **kw):
        if path == "/api/states/vacuum.t30c": return {"entity_id": "vacuum.t30c", "state": "docked", "attributes": {"battery_level": 80}}
        if path == "/api/states/sensor.t30c_error": return {"entity_id": "sensor.t30c_error", "state": "302", "attributes": {"description": "WasteWaterBox full"}}
        raise AssertionError(path)
    p._call = call
    s = asyncio.run(p.read())
    assert s["error"] == "302" and s["error_text"] == "WasteWaterBox full"
    e.state = s; e.online = True; e.alerts.observe()
    assert [a["title"] for a in e.alerts.list()] == ["Бак грязной воды полон"]


def test_systems_summary(c, tmp_path):
    r = c.get("/api/systems").json()
    assert {s["key"] for s in r["systems"]} >= {"move", "sensors", "clean_water", "dirty_water", "dust_bag", "brushes"}
    p = Simulator(); db = Store(str(tmp_path / "db2"), p.name); e = Engine(p, db)
    asyncio.run(e.refresh(force=True))
    r = robot_errors.systems(e)
    assert r["channel"]["ok"] and all(s["status"] == "ok" for s in r["systems"])
    p.state["error"] = "204"
    asyncio.run(e.refresh(force=True))
    r = robot_errors.systems(e)
    move = next(s for s in r["systems"] if s["key"] == "move")
    assert move["status"] == "problem" and move["title"] == "Колесо повисло" and move["level"] == "danger" and move["since"]
    assert all(s["status"] == "ok" for s in r["systems"] if s["key"] != "move")
