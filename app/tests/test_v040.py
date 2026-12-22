"""v0.40: quiet hours for «внимание», repeat the last good mission, door sill line, map changes alert."""
import asyncio, json
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from vacuum import missions as ms, mapstudio
from vacuum.app import create_app, Store, Engine
from vacuum.missions import MissionSpec
from vacuum.providers import Simulator
from vacuum.quiet import Quiet, Window

H = {"X-Vacuum-Client": "1"}
ALL_DAY = Quiet(enabled=True, windows=[Window(start="00:00", end="00:00")]).model_dump_json()


def engine(tmp_path):
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    return p, db, e, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=e)))


async def drive(e, p, rounds=80):
    for _ in range(rounds):
        p.last -= 30
        async with e.lock:
            await e.refresh(force=True); e.coverage.last = -1e9
            await e.coverage.tick(); await ms.autopilot_locked(e)


def test_warnings_wait_for_morning_but_danger_always_goes_out(tmp_path, monkeypatch):
    from vacuum import webhook
    sent = []
    monkeypatch.setattr(webhook.sender, "forward", lambda kind, data: sent.append((kind, data.get("level"))))
    db = Store(str(tmp_path / "db"))
    db.event("alert", {"kind": "battery", "level": "warning", "text": "x"})
    assert sent == [("alert", "warning")]                              # quiet hours off: sent
    db.write("INSERT INTO metadata VALUES('quiet_hours',?)", (ALL_DAY,))
    sent.clear()
    db.event("alert", {"kind": "battery", "level": "warning", "text": "x"})
    db.event("alert", {"kind": "battery", "level": "resolved", "was": "warning", "text": "x"})
    db.event("alert", {"kind": "error:102", "level": "danger", "text": "x"})
    db.event("alert", {"kind": "error:102", "level": "resolved", "was": "danger", "text": "x"})
    assert sent == [("alert", "danger"), ("alert", "resolved")]
    journal = [json.loads(r["data"]) for r in db.rows("SELECT data FROM events WHERE kind='alert' ORDER BY id")]
    assert len(journal) == 5 and [j.get("muted") for j in journal[1:3]] == ["тихие часы", "тихие часы"]


def test_resolved_alert_remembers_its_level(tmp_path):
    p, db, e, req = engine(tmp_path)
    e.alerts.raise_("battery", "Заряд 10%", "…", level="warning"); e.alerts.clear("battery")
    last = json.loads(db.rows("SELECT data FROM events WHERE kind='alert' ORDER BY id DESC LIMIT 1")[0]["data"])
    assert last["level"] == "resolved" and last["was"] == "warning"


def test_the_last_good_mission_repeats_with_one_button(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        assert (await ms.last_good(req)) == {"id": None}
        m = await ms.create(MissionSpec(name="Кухня вечером", scope="all", strategy="dry", passes=1, dock=False), req)
        with pytest.raises(Exception): await ms.repeat(m["id"], ms.Repeat(), req)        # not finished yet
        await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        await drive(e, p)
        assert ms.public(ms.get(e, m["id"]))["status"] == "completed"
        last = await ms.last_good(req)
        assert last["id"] == m["id"] and last["name"] == "Кухня вечером"
        again = await ms.repeat(m["id"], ms.Repeat(), req)
        assert again["id"] != m["id"] and again["spec"] == ms.public(ms.get(e, m["id"]))["spec"] and again["context"]["auto"]
        # A second repeat while the first one runs asks before taking over, and leaves nothing behind.
        before = len(db.rows("SELECT id FROM missions"))
        with pytest.raises(Exception) as busy: await ms.repeat(m["id"], ms.Repeat(), req)
        assert busy.value.detail["code"] == "autopilot_busy" and len(db.rows("SELECT id FROM missions")) == before
        took = await ms.repeat(m["id"], ms.Repeat(takeover=True), req)
        assert took["context"]["auto"] and ms.public(ms.get(e, again["id"]))["status"] == "cancelled"
        db.db.close()
    asyncio.run(go())


def test_the_overview_button_and_api(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        assert c.get("/api/missions/last-good").json() == {"id": None}
        html = c.get("/").text
        assert 'id="ov-repeat"' in html and "/static/repeat.js" in html and 'data-ms-quick="threshold"' in html and 'id="ms-rotate"' in html
        assert c.get("/static/repeat.js").status_code == 200


def test_a_door_sill_line_keeps_the_gap_fill_20_cm_away(tmp_path):
    async def go():
        p, db, e, req = engine(tmp_path)
        cap = await mapstudio.capture_locked(e, e.db.db, mapstudio.Capture(name="Мой дом", floor="1"))
        plan = mapstudio.Plan.model_validate(cap["plan"])
        # A sill line just next to the simulator's missed pocket (mm/20 plan units): 20 cm = 10 units.
        sill = {"id": "t1", "name": "Порог", "kind": "threshold", "points": [(190, 150), (250, 150)]}
        mapstudio.save(e.db.db, cap["id"], mapstudio.Plan.model_validate({**plan.model_dump(), "features": [*[f.model_dump() for f in plan.features], sill]}), revision=cap["revision"])
        m = await ms.create(MissionSpec(name="x", scope="all", strategy="dry", passes=1, coverage=True, dock=False), req)
        await ms.autopilot(m["id"], ms.Autopilot(on=True), req)
        await drive(e, p)
        m = ms.public(ms.get(e, m["id"]))
        assert m["status"] == "completed" and m["context"]["coverage"]["skipped_no_go"] == 1
        assert not db.rows("SELECT 1 FROM commands WHERE action='zone'")
        db.db.close()
    asyncio.run(go())


def test_a_sill_is_a_line():
    mapstudio.Feature(id="a", name="Порог", kind="threshold", points=[(0, 0), (10, 0)])
    with pytest.raises(ValueError): mapstudio.Feature(id="a", name="Порог", kind="threshold", points=[(0, 0), (10, 0), (10, 10)])


def test_changed_rooms_on_the_robot_map_are_reported_once_and_acknowledged(tmp_path):
    p = Simulator()
    with TestClient(create_app(p, str(tmp_path / "db"), token="", background=False)) as c:
        e = c.app.state.engine
        check = lambda m: c.portal.call(e.alerts.map_check, m)      # the database lives on the server's thread
        rooms = [{"id": "1", "name": "Кухня"}, {"id": "2", "name": "Спальня"}]
        check({"source_frame": "f", "rooms": rooms})
        assert not [a for a in e.alerts.list() if a["key"] == "map:changed"]          # first sight
        check({"source_frame": "f", "rooms": rooms})
        assert not [a for a in e.alerts.list() if a["key"] == "map:changed"]          # nothing changed
        check({"source_frame": "f", "rooms": [{"id": "1", "name": "Кухня-столовая"}, {"id": "3", "name": "Детская"}]})
        a = next(a for a in e.alerts.list() if a["key"] == "map:changed")
        assert a["level"] == "warning" and "Детская" in a["hint"] and "Спальня" in a["hint"] and "Кухня → Кухня-столовая" in a["hint"]
        check({"source_frame": "other", "rooms": rooms})                  # another map: no comparison
        assert c.post("/api/alerts/ack", headers=H, json={"key": "battery"}).status_code == 422
        r = c.post("/api/alerts/ack", headers=H, json={"key": "map:changed"}).json()
        assert not [x for x in r["alerts"] if x["key"] == "map:changed"]


def test_robot_settings_bind_by_themselves_from_the_ecovacs_integration():
    """Entity ids as Home Assistant derives them from the ECOVACS integration's English names."""
    from vacuum.ha_bindings import suggest
    r = "deebot_t30c"
    ids = ["vacuum." + r, f"select.{r}_work_mode", f"switch.{r}_carpet_auto_boost_suction", f"switch.{r}_border_switch",
           f"switch.{r}_border_spin", f"switch.{r}_true_detect", f"switch.{r}_continuous_cleaning", f"switch.{r}_advanced_mode",
           f"switch.{r}_child_lock", f"switch.{r}_move_up_warning", f"switch.{r}_cross_map_border_warning", f"number.{r}_volume",
           f"number.{r}_water_flow_level", f"select.{r}_auto_empty_frequency", f"switch.{r}_auto_empty", f"button.{r}_relocate",
           f"button.{r}_reset_main_brush_lifespan", f"button.{r}_reset_side_brush_lifespan", f"button.{r}_reset_filter_lifespan",
           f"button.{r}_reset_station_filter_lifespan", f"button.{r}_empty_dustbin", f"select.{r}_efficiency_mode"]
    c = suggest([{"entity_id": i, "state": "on", "attributes": {}} for i in ids], "vacuum." + r)["controls"]
    assert c["work_mode"] == f"select.{r}_work_mode" and c["carpet_boost"] == f"switch.{r}_carpet_auto_boost_suction"
    assert c["border_switch"] == f"switch.{r}_border_switch" and c["true_detect"] == f"switch.{r}_true_detect"
    assert c["continuous"] == f"switch.{r}_continuous_cleaning" and c["advanced"] == f"switch.{r}_advanced_mode"
    assert c["water_flow"] == f"number.{r}_water_flow_level"            # a numeric level when there is no select
    assert c["empty_frequency"] == f"select.{r}_auto_empty_frequency" and c["auto_empty"] == f"switch.{r}_auto_empty"
    assert c["reset_filter"] == f"button.{r}_reset_filter_lifespan" and c["reset_brush"] == f"button.{r}_reset_main_brush_lifespan"
    assert c["volume"] == f"number.{r}_volume" and c["relocate"] == f"button.{r}_relocate" and c["efficiency"] == f"select.{r}_efficiency_mode"
    # A select wins over a number for the same setting.
    c = suggest([{"entity_id": i, "state": "x", "attributes": {}} for i in (f"select.{r}_water_amount", f"number.{r}_water_flow_level")], "vacuum." + r)["controls"]
    assert c["water_flow"] == f"select.{r}_water_amount"


def test_model_class_and_firmware_come_from_the_device_registry(tmp_path):
    from vacuum.providers import HomeAssistant
    sent = []
    ha = HomeAssistant.__new__(HomeAssistant); ha.entity = "vacuum.deebot_t30c"
    async def call(method, path, **kw):
        sent.append((method, path, kw["json"]["template"]))
        return {"manufacturer": "Ecovacs", "model": "DEEBOT T30C OMNI", "model_id": "x9ugz3", "sw_version": "1.43.0", "hw_version": None, "name": "Робик"}
    ha._call = call
    d = asyncio.run(ha.device_info())
    assert d["model_id"] == "x9ugz3" and d["sw_version"] == "1.43.0" and d["hw_version"] is None
    assert sent[0][:2] == ("POST", "/api/template") and "device_attr('vacuum.deebot_t30c','sw_version')" in sent[0][2]
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        r = c.get("/api/device-info").json()
        assert r["available"] is False and r["reason"]
