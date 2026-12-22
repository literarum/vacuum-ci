"""v0.45 «Датчики и лидар»: every layer of the lidar map (carpet, possible obstacles, room colours),
changes between two snapshots without wall jitter, the Wi-Fi coverage map from the robot's RSSI
sensor paired with stored positions, mops on/off, and binding the Home Assistant sensors."""
import asyncio, json, os, time
import pytest
from fastapi.testclient import TestClient
from vacuum.app import Store, Engine, create_app
from vacuum.providers import Simulator, HomeAssistant, png_indexed_bytes
from vacuum import sensing
from vacuum.explore import Grid, png_indexed, read_svg, FLOOR, WALL, OBSTACLE, UNKNOWN
from tests.test_v042_errors import FakeWS

H = {"X-Vacuum-Client": "1"}


def engine(tmp_path):
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    asyncio.run(e.refresh(force=True)); e.map_data = asyncio.run(p.map())
    return p, db, e


def grid(rows):
    h = len(rows); w = len(rows[0])
    g = Grid(w, h, 0, 0, bytearray(int(c) for r in rows for c in r), "raster"); g.detail = bytearray(w * h)
    return g


# ------------------------------------------------------------------ the lidar layers
def test_detail_layer_keeps_carpet_and_room_colours_apart():
    rows = [[0, 1, 2, 3], [4, 5, 6, 11]]
    layers = []
    w, h, cells, odd = png_indexed(png_indexed_bytes(4, 2, rows), layers)
    assert list(cells) == [UNKNOWN, FLOOR, WALL, FLOOR, UNKNOWN, OBSTACLE, FLOOR, FLOOR]       # exploration unchanged
    assert list(layers[0]) == [0, 0, 0, 1, 0, 0, 10, 15]                                     # carpet, room colours 0 and 5


def test_simulated_home_layers_name_rooms(tmp_path):
    p, db, e = engine(tmp_path)
    r = asyncio.run(e.sensing.lidar())
    lay = r["layers"]
    assert lay["map_kind"] == "raster" and 1.5 <= lay["carpet_m2"] <= 1.9
    assert [c["room"] for c in lay["carpets"]] == ["Гостиная"]
    assert {t["room"] for t in lay["things"]} == {"Кухня", "Спальня"}
    assert lay["carpet_rooms"] == [{"id": "living", "name": "Гостиная", "area_m2": pytest.approx(1.7, abs=0.2)}]
    assert r["changes"] is None and r["rooms_checked"] is True
    pic = lay["picture"]; assert pic["w"] == 200 and len(pic["rows"]) == pic["h"] and any("4" in row for row in pic["rows"])


def test_moved_furniture_is_seen_and_said(tmp_path):
    p, db, e = engine(tmp_path)
    asyncio.run(e.sensing.lidar())
    p.things = [[220, 60, 228, 68], [60, 200, 72, 212]]          # the box moved from x=120 to x=60 in the bedroom
    r = asyncio.run(e.sensing.lidar())
    kinds = sorted((x["kind"], x["room"]) for x in r["changes"]["items"])
    assert kinds == [("gone", "Спальня"), ("new", "Спальня")]
    text = json.dumps(db.rows("SELECT data FROM events WHERE kind='sensing'"), ensure_ascii=False)
    assert "появилось препятствие · Спальня" in text and "освободилось место · Спальня" in text


def test_wall_jitter_is_not_a_change():
    a = ["0000000000", "2222222222", "1111111111", "1111111111", "1111111111", "2222222222"]
    b = ["0000000000", "1111111111", "2222222222", "1111111111", "1111111111", "2222222222"]   # the wall line moved 5 cm
    r = sensing.compare(grid(a), grid(b), [])
    assert r["comparable"] and r["items"] == []


def test_a_new_thing_and_a_grown_map_are_found():
    old = ["2222222222222222222222", *["2" + "1" * 20 + "0" for _ in range(20)], "2222222222222222222222"]
    new = [list(r) for r in old]
    for j in range(5, 9):
        for i in range(5, 9): new[j][i] = "3"                                  # 20 × 20 cm obstacle
    for j in range(1, 21): new[j][21] = "1"                                  # the edge was opened up
    r = sensing.compare(grid(old), grid(["".join(x) for x in new]), [])
    kinds = sorted(x["kind"] for x in r["items"])
    assert kinds == ["new"]                                                    # 20 cells: under 0.5 m², not «grown»
    assert r["items"][0]["size_cm"] == [20, 20]


def test_a_different_map_is_not_compared():
    a = ["1" * 20] * 20
    b = ["0" * 20] * 10 + ["1" * 20] * 10
    b2 = grid(b); b2.oy = 30
    r = sensing.compare(grid(a), b2, [])
    assert r["comparable"] is False and "другая" in r["reason"]


def test_snapshot_round_trip():
    g = grid(["0123", "3210"]); g.detail[1] = 1
    back = sensing.unpack(json.loads(json.dumps(sensing.snapshot(g))))
    assert bytes(back.cells) == bytes(g.cells) and bytes(back.detail) == bytes(g.detail) and (back.w, back.h) == (4, 2)


def test_vector_map_says_it_has_no_carpet_layer():
    svg = ('<svg viewBox="0 0 40 40"><g class="u"><path d="M2 2h30v30h-30z"/></g>'
           '<g class="f o s2"><path d="M2 2h30v30h-30z"/></g></svg>')
    lay = sensing.layers(read_svg(svg), [])
    assert lay["carpet_m2"] is None and "Векторная" in lay["note"]


# ------------------------------------------------------------------ Wi-Fi and mops
def test_wifi_map_pairs_rssi_with_stored_positions(tmp_path):
    p, db, e = engine(tmp_path)
    e.coverage.run = "run-1"
    db.write("INSERT INTO pose_runs(id,started_at,source,frame) VALUES('run-1','2026-12-05T10:00:00Z','simulator','sim_mm')")
    spots = [(600, 600, -40), (650, 620, -42), (8600, 4200, -82), (8650, 4300, -84), (3000, 3500, -60)]
    for k, (x, y, rssi) in enumerate(spots):
        db.write("INSERT INTO pose_track VALUES(?,?,?,?,?,?)", ("run-1", time.time() + k * 1e-3, x, y, 0, 0))
        e.sensing.values = {"rssi": {"state": str(rssi)}}; e.sensing.sample(time.time())
    db.write("INSERT INTO pose_track VALUES(?,?,?,?,?,?)", ("run-1", time.time() - 100, 1, 1, 0, 0))
    w = e.sensing.wifi()
    assert w["samples"] == 5 and w["min"] == -84 and w["max"] == -40 and w["frame"] == "sim_mm"
    assert [c["rssi"] for c in w["weak"]] == [-83] and w["weak"][0]["n"] == 2
    assert {r["name"] for r in w["rooms"]} >= {"Гостиная"}
    e.sensing.values = {"rssi": {"state": "unavailable"}}; e.sensing.sample(time.time())
    assert e.sensing.wifi()["samples"] == 5


def test_stale_position_is_never_paired(tmp_path):
    p, db, e = engine(tmp_path)
    e.coverage.run = "run-2"
    db.write("INSERT INTO pose_runs(id,started_at,source,frame) VALUES('run-2','x','simulator','sim_mm')")
    db.write("INSERT INTO pose_track VALUES(?,?,?,?,?,?)", ("run-2", time.time() - 120, 5, 5, 0, 0))
    e.sensing.values = {"rssi": {"state": "-50"}}; e.sensing.sample(time.time())
    assert e.sensing.wifi()["samples"] == 0


def test_clean_without_mops_is_said_and_lidar_is_read_after(tmp_path):
    p, db, e = engine(tmp_path)
    t = [1e9]; e.sensing.clock = lambda: t[0]
    p.mops = False
    async def go():
        await e.sensing.tick()                       # docked
        e.state["status"] = "cleaning"; t[0] += 20; await e.sensing.tick()
        e.state["status"] = "docked"; t[0] += 20; await e.sensing.tick()
        assert e.sensing._get("sensing_lidar") is None
        t[0] += sensing.SNAP_AFTER + 1; await e.sensing.tick()
    asyncio.run(go())
    text = json.dumps(db.rows("SELECT data FROM events WHERE kind='sensing'"), ensure_ascii=False)
    assert "без установленных мопов" in text
    assert e.sensing._get("sensing_lidar")["auto"] is True
    assert e.sensing.public()["mops"] is False


def test_carpet_rooms_go_to_fine_tuning(tmp_path, monkeypatch):
    monkeypatch.setenv("VACUUM_PROVIDER", "simulator"); monkeypatch.setenv("VACUUM_DEV_SIMULATOR", "1")
    monkeypatch.setenv("VACUUM_DB", str(tmp_path / "api.db")); monkeypatch.setenv("VACUUM_CONFIG_FILE", str(tmp_path / ".env"))
    with TestClient(create_app()) as c:
        e = c.app.state.engine; e.map_data = asyncio.run(e.p.map())
        assert c.post("/api/sensing/carpets", headers=H).status_code == 409
        r = c.post("/api/sensing/lidar", headers=H).json()
        assert r["available"] and r["layers"]["carpets"]
        r = c.post("/api/sensing/carpets", headers=H).json()
        assert r["added"] == ["Гостиная"] and "living" in c.get("/api/tuning").json()["settings"]["carpet_rooms"]
        s = c.get("/api/sensing").json()
        assert s["mops"] in (True, None) and any(x["use"] == "Карта Wi-Fi" for x in s["inventory"])
        assert c.get("/api/sensing/wifi").json()["samples"] == 0
        assert c.post("/api/sensing/bind", headers=H).status_code == 409


# ------------------------------------------------------------------ Home Assistant binding
REG = [{"entity_id": "vacuum.t30c", "platform": "ecovacs", "device_id": "d1"},
       {"entity_id": "sensor.t30c_wi_fi_rssi", "platform": "ecovacs", "device_id": "d1", "translation_key": "network_rssi", "disabled_by": "integration", "original_name": "Wi-Fi RSSI"},
       {"entity_id": "sensor.t30c_wi_fi_ssid", "platform": "ecovacs", "device_id": "d1", "translation_key": "network_ssid", "disabled_by": "integration"},
       {"entity_id": "binary_sensor.t30c_mop_attached", "platform": "ecovacs", "device_id": "d1", "translation_key": "water_mop_attached", "disabled_by": None},
       {"entity_id": "sensor.other_wi_fi_rssi", "platform": "ecovacs", "device_id": "d2", "translation_key": "network_rssi", "disabled_by": "integration"}]


def ha_engine(tmp_path, monkeypatch, status="docked"):
    monkeypatch.setenv("VACUUM_CONFIG_FILE", str(tmp_path / ".env"))
    monkeypatch.setenv("HA_URL", "http://ha.local:8123"); monkeypatch.setenv("HA_TOKEN", "x" * 40); monkeypatch.setenv("HA_ENTITY", "vacuum.t30c")
    monkeypatch.delenv("HA_SENSOR_ENTITIES", raising=False)
    p = HomeAssistant(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    e.state = {"status": status}
    async def call(method, path, **kw):
        if path == "/api/states": return [{"entity_id": "vacuum.t30c"}, {"entity_id": "sensor.t30c_wi_fi_rssi"}, {"entity_id": "binary_sensor.t30c_mop_attached"}]
        if path == "/api/states/sensor.t30c_wi_fi_rssi": return {"entity_id": "sensor.t30c_wi_fi_rssi", "state": "-71", "attributes": {"unit_of_measurement": "dBm"}}
        if path == "/api/states/binary_sensor.t30c_mop_attached": return {"entity_id": "binary_sensor.t30c_mop_attached", "state": "off"}
        raise AssertionError(path)
    p._call = call
    return p, db, e


def test_rssi_sensor_is_switched_on_only_it_and_only_when_idle(tmp_path, monkeypatch):
    p, db, e = ha_engine(tmp_path, monkeypatch, status="cleaning")
    ws = FakeWS(REG)
    ch = asyncio.run(e.sensing.bind(connector=ws, force=True))
    assert ch["status"] == "waiting_idle" and not any(m["type"] == "config/entity_registry/update" for m in ws.sent)
    assert p.sensor_entities == {"mop_attached": "binary_sensor.t30c_mop_attached"}
    e.state = {"status": "docked"}; ws = FakeWS(REG)
    ch = asyncio.run(e.sensing.bind(connector=ws, force=True))
    upd = [m["entity_id"] for m in ws.sent if m["type"] == "config/entity_registry/update"]
    assert upd == ["sensor.t30c_wi_fi_rssi"]                          # not the SSID, not another robot's
    assert p.sensor_entities == {"rssi": "sensor.t30c_wi_fi_rssi", "mop_attached": "binary_sensor.t30c_mop_attached"}
    assert json.loads(os.environ["HA_SENSOR_ENTITIES"])["rssi"] == "sensor.t30c_wi_fi_rssi"
    assert len(ch["inventory"]) == 4 and "Включён датчик уровня Wi-Fi" in json.dumps(db.rows("SELECT data FROM events"), ensure_ascii=False)
    values = asyncio.run(p.sensors())
    assert values["rssi"]["state"] == "-71" and values["mop_attached"]["state"] == "off"


def test_rssi_disabled_by_the_person_stays_off(tmp_path, monkeypatch):
    p, db, e = ha_engine(tmp_path, monkeypatch)
    reg = [dict(r, disabled_by="user") if r["entity_id"] == "sensor.t30c_wi_fi_rssi" else r for r in REG]
    ws = FakeWS(reg)
    ch = asyncio.run(e.sensing.bind(connector=ws, force=True))
    assert not any(m["type"] == "config/entity_registry/update" for m in ws.sent)
    assert "rssi" not in p.sensor_entities and any("выключен вами" in n for n in ch["notes"])


def test_without_registry_sensors_are_found_by_name(tmp_path, monkeypatch):
    p, db, e = ha_engine(tmp_path, monkeypatch)
    class NoWS:
        def __call__(self, *a, **k): raise OSError("refused")
    ch = asyncio.run(e.sensing.bind(connector=NoWS(), force=True))
    assert ch["status"] == "no_registry"
    assert p.sensor_entities == {"rssi": "sensor.t30c_wi_fi_rssi", "mop_attached": "binary_sensor.t30c_mop_attached"}


def test_bound_entities_survive_a_restart_and_bad_values_are_dropped(monkeypatch):
    monkeypatch.setenv("HA_URL", "http://ha.local:8123"); monkeypatch.setenv("HA_TOKEN", "x" * 40); monkeypatch.setenv("HA_ENTITY", "vacuum.t30c")
    monkeypatch.setenv("HA_SENSOR_ENTITIES", json.dumps({"rssi": "sensor.t30c_wi_fi_rssi", "evil": "sensor.x", "ssid": "../api"}))
    assert HomeAssistant().sensor_entities == {"rssi": "sensor.t30c_wi_fi_rssi"}


def test_a_real_simulated_clean_fills_the_wifi_map(tmp_path):
    from vacuum.commands import Command
    p, db, e = engine(tmp_path)
    t = [1e9]; e.sensing.clock = lambda: t[0]
    async def go():
        await e.run(Command(action="start", key="wifi-clean"))
        for _ in range(60):
            p.last -= 5; t[0] += 16; e.coverage.last = -1e9      # a reading every 5 s of cleaning
            await e.refresh(force=True); await e.coverage.tick(); await e.sensing.tick()
            if e.state["status"] != "cleaning": break
    asyncio.run(go())
    w = e.sensing.wifi()
    assert w["samples"] >= 5 and w["frame"] == "sim_mm" and w["min"] < w["max"]
    assert all(-120 <= c["rssi"] <= 0 for c in w["cells"])


def test_sensor_entities_never_leave_in_the_support_report(monkeypatch):
    from vacuum.health import secrets_in_env, redact, settings_view
    monkeypatch.setenv("HA_SENSOR_ENTITIES", json.dumps({"rssi": "sensor.t30c_wi_fi_rssi", "mop_attached": "binary_sensor.t30c_mop_attached"}))
    text = redact("Включён датчик уровня Wi-Fi робота в Home Assistant: sensor.t30c_wi_fi_rssi.", secrets_in_env())
    assert "t30c_wi_fi_rssi" not in text and "‹скрыто›" in text
    assert settings_view()["HA_SENSOR_ENTITIES"] == "задано"


def test_waiting_for_the_dock_is_retried_at_the_next_round(tmp_path, monkeypatch):
    p, db, e = ha_engine(tmp_path, monkeypatch, status="cleaning")
    assert asyncio.run(e.sensing.bind(connector=FakeWS(REG), now=1000))["status"] == "waiting_idle"
    e.state = {"status": "docked"}; ws = FakeWS(REG)
    asyncio.run(e.sensing.bind(connector=ws, now=1120))                  # 2 minutes later, not 30
    assert any(m["type"] == "config/entity_registry/update" for m in ws.sent)
    on = [dict(r, disabled_by=None) if r["entity_id"] == "sensor.t30c_wi_fi_rssi" else r for r in REG]
    assert asyncio.run(e.sensing.bind(connector=FakeWS(on), now=1240))["status"] == "ok"     # confirmed on
    ws = FakeWS(on)
    asyncio.run(e.sensing.bind(connector=ws, now=1360))                  # then no registry round for 30 min
    assert ws.sent == []
