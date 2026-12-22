"""Dock station binds itself (v0.36.0): the person only corrects."""
import json
from test_v020 import env as setup_env, client, connect_ha, load_config_dict, H

env = setup_env
from vacuum.ha_bindings import suggest
from vacuum.setup import auto_bind

# Entity names exactly as Home Assistant's ECOVACS integration creates them (strings.json).
REAL = [{"entity_id": "vacuum.deebot_t30c", "state": "docked", "attributes": {"supported_features": 8192}},
        {"entity_id": "button.deebot_t30c_empty_dustbin", "state": "x", "attributes": {"friendly_name": "DEEBOT T30C Empty dustbin"}},
        {"entity_id": "button.deebot_t30c_wash_mop", "state": "x", "attributes": {}},
        {"entity_id": "button.deebot_t30c_dry_mop", "state": "x", "attributes": {}},
        {"entity_id": "button.deebot_t30c_clean_base", "state": "x", "attributes": {}},
        {"entity_id": "button.deebot_t30c_reset_dust_bag_lifespan", "state": "x", "attributes": {}},
        {"entity_id": "sensor.deebot_t30c_station_state", "state": "idle", "attributes": {}},
        {"entity_id": "sensor.deebot_t30c_battery", "state": "80", "attributes": {}},
        {"entity_id": "sensor.deebot_t30c_dust_bag_lifespan", "state": "70", "attributes": {}},
        {"entity_id": "sensor.deebot_t30c_round_mop_lifespan", "state": "50", "attributes": {}},
        {"entity_id": "number.deebot_t30c_mop_wash_interval", "state": "10", "attributes": {}},
        {"entity_id": "select.deebot_t30c_water_flow_level", "state": "high", "attributes": {}},
        {"entity_id": "select.deebot_t30c_auto_empty_frequency", "state": "auto", "attributes": {}},
        {"entity_id": "switch.deebot_t30c_auto_empty", "state": "on", "attributes": {}},
        {"entity_id": "switch.deebot_t30c_continuous_cleaning", "state": "on", "attributes": {}},
        {"entity_id": "sensor.phone_battery", "state": "40", "attributes": {}}]


def test_real_ecovacs_names_are_found_and_lifespan_is_not_a_fill_level():
    s = suggest(REAL, "vacuum.deebot_t30c")
    c = s["controls"]
    assert (c["empty"], c["wash"], c["dry"], c["clean_base"]) == ("button.deebot_t30c_empty_dustbin", "button.deebot_t30c_wash_mop",
                                                                   "button.deebot_t30c_dry_mop", "button.deebot_t30c_clean_base")
    assert c["wash_interval"] == "number.deebot_t30c_mop_wash_interval" and c["water_flow"] == "select.deebot_t30c_water_flow_level"
    assert c["empty_frequency"] == "select.deebot_t30c_auto_empty_frequency" and c["auto_empty"] == "switch.deebot_t30c_auto_empty"
    assert s["station"] == "sensor.deebot_t30c_station_state" and s["battery"] == "sensor.deebot_t30c_battery"
    assert s["sensors"]["dust_bag"] == ""                                       # not the dust bag lifespan
    assert s["sensors"]["bag_life"] == "sensor.deebot_t30c_dust_bag_lifespan"
    assert s["sensors"]["mop_life"] == "sensor.deebot_t30c_round_mop_lifespan"
    assert s["options"]["battery"][0]["own"] and not s["options"]["battery"][-1]["own"]


def test_station_binds_itself_and_never_overrides_the_person(env, monkeypatch):
    with client(env) as c:
        connect_ha(c)
        e = c.app.state.engine
        assert c.get("/api/setup/ha-bindings/summary").json()["bound"] == 0
        filled = c.portal.call(auto_bind, e)
        assert "control:empty" in filled and "station" in filled and "battery" in filled
        saved = load_config_dict(env / ".env")
        assert json.loads(saved["HA_CONTROLS"])["empty"] == "button.t30c_empty_station"
        assert e.p.controls.mapping["wash"] == "button.t30c_wash_mop" and e.p.battery_entity == "sensor.t30c_battery"
        summary = c.get("/api/setup/ha-bindings/summary").json()
        assert summary["auto"] == summary["bound"] > 3 and set(summary["actions"]) >= {"empty", "wash", "dry"}
        assert any("Станция настроена автоматически" in x["data"] for x in c.get("/api/history").json()["events"])
        assert c.portal.call(auto_bind, e) == []                                 # nothing new: nothing changes
        # The person switches "empty" off: it stays off, also after the next background pass.
        cur = c.get("/api/setup/ha-bindings").json()["current"]
        cur["controls"]["empty"] = ""
        r = c.post("/api/setup/ha-bindings", headers=H, json=cur)
        assert r.status_code == 200, r.text
        assert "control:empty" in c.get("/api/setup/ha-bindings").json()["manual"]
        assert c.portal.call(auto_bind, c.app.state.engine) == []
        assert "empty" not in c.app.state.engine.p.controls.mapping
        assert c.get("/api/setup/ha-bindings/summary").json()["manual"] == 0      # an empty choice is not "bound"
