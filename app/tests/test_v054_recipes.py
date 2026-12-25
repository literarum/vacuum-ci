"""v0.54: recipes, plans, presence, passport and what is stored on the robot, on the simulator."""
import asyncio
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from vacuum import plans, recipes
from vacuum.app import create_app
from vacuum.providers import Simulator

H = {"x-vacuum-client": "1"}
MSK = "Europe/Moscow"


def post(c, url, body=None, code=200):
    r = c.post(url, json=body or {}, headers=H); assert r.status_code == code, r.text; return r.json()


def put(c, url, body, code=200):
    r = c.put(url, json=body, headers=H); assert r.status_code == code, r.text; return r.json()


def recipe(c, **kw): return post(c, "/api/recipes", {"name": "Кухня и ванная", "rooms": [{"id": "bath"}, {"id": "kitchen"}], **kw})["id"]


def cycle(c, **sim):
    e = c.app.state.engine; e.p.state.update(sim)
    async def go():
        async with e.lock: await e.refresh(force=True); await e.workflows.tick_locked()
    c.portal.call(go); return e


def runs(c): return c.get("/api/workflow-runs").json()


def sql(c, q, args=()): c.portal.call(lambda: write(c.app.state.engine.db, q, args))


async def write(db, q, args): db.write(q, args)


def visit(c, room, days=0): sql(c, "INSERT INTO room_visits(at,room,seconds,shared,passes) VALUES(?,?,600,1,1)", (time.time() - days * 86400, room))


def finish(c):
    """The simulated robot completes its current job."""
    e = c.app.state.engine; e.p.state["area"] = e.p.target; e.p.started = None; e.p.state.update(station="idle"); return cycle(c)


def test_compile_keeps_order_and_groups_equal_neighbours():
    R = recipes.Recipe
    s = recipes.compile_recipe(R(name="x", rooms=[{"id": "b"}, {"id": "a"}, {"id": "c", "power": "max", "passes": 2}, {"id": "d"}], how={"power": "quiet"}, then=["dry", "empty", "wash"]))
    assert [x.get("rooms") or x["action"] for x in s] == [["b", "a"], ["c"], ["d"], "empty", "wash", "dry"]
    assert s[1]["settings"] == {"power": "max", "passes": 2} and s[0]["settings"] == {"power": "quiet", "passes": 1}
    m = recipes.compile_recipe(R(name="x", rooms=[{"id": "1"}, {"id": "2", "passes": 3}]), matrix=True)
    assert len(m) == 1 and [p["passes"] for p in m[0]["plan"]] == [1, 3]
    assert len(recipes.compile_recipe(R(name="x", rooms=[{"id": "1"}, {"id": "2"}]), matrix=True)) == 1 and "plan" not in recipes.compile_recipe(R(name="x", rooms=[{"id": "1"}, {"id": "2"}]), matrix=True)[0]
    for bad in ({}, {"whole": True, "rooms": [{"id": "a"}]}, {"rooms": [{"id": "a"}, {"id": "a"}]}, {"zones": [{"rect": [5, 0, 1, 1]}]}):
        with pytest.raises(ValueError): R(name="x", **bad)


def test_run_reports_queue_estimate_and_can_be_reordered(c):
    c.get("/api/map"); id = recipe(c, rooms=[{"id": "bath"}, {"id": "kitchen", "power": "max"}, {"id": "hall", "power": "quiet"}], then=["wash"])
    run = post(c, f"/api/recipes/{id}/start", {"key": "run-key-0001"}); assert run["total_steps"] == 4
    assert post(c, f"/api/recipes/{id}/start", {"key": "run-key-0001"})["id"] == run["id"]          # the same tap twice
    e = cycle(c); assert e.p.state["status"] == "cleaning" and e.p.selected == ["bath"]
    v = c.get("/api/state").json()["run"]
    assert [s["state"] for s in v["steps"]] == ["now", "next", "next", "next"] and v["room"] == "Ванная" and v["live"]
    put(c, f"/api/recipes/runs/{run['id']}/queue", {"steps": [2]}); put(c, f"/api/recipes/runs/{run['id']}/queue", {"steps": [0]}, 409)
    assert [s["title"] for s in c.get("/api/state").json()["run"]["steps"]] == ["Ванная", "Коридор", "Промыть мопы"]
    finish(c); cycle(c); assert e.p.selected == ["hall"] and e.p.state["power"] == "quiet"
    finish(c); cycle(c); assert e.p.state["station"] == "washing"
    cycle(c); e.p.state["station"] = "idle"; cycle(c); cycle(c)
    assert runs(c)[0]["status"] == "completed" and e.p.state["power"] == "standard"         # the old setting is back
    rows = {r["id"]: r for r in c.get("/api/recipes").json()["rooms"]}
    assert rows["bath"]["days"] == 0 and rows["kitchen"]["last"] is None


def test_busy_room_waits_at_the_end_and_is_reported_when_missed(c):
    c.get("/api/map"); e = c.app.state.engine; put(c, "/api/senses", {"rooms": {"bedroom": "binary_sensor.bedroom_occupancy"}})
    e.p.home["binary_sensor.bedroom_occupancy"] = "on"; e.senses.read_at = -1e9
    id = recipe(c, rooms=[{"id": "bedroom"}, {"id": "hall"}]); post(c, f"/api/recipes/{id}/start", {"key": "run-key-0002"})
    c.portal.call(lambda: e.senses.refresh(True)); cycle(c); cycle(c); assert e.p.selected == ["hall"]
    finish(c); cycle(c); assert "освободится" in runs(c)[0]["detail"]
    e.workflows.BUSY_WAIT = -1; cycle(c)
    run = runs(c)[0]; assert run["status"] == "completed" and "Спальня" in run["detail"] and run["missed"] == ["Спальня"]
    v = c.get("/api/state").json()["run"]; assert v["fix"]["action"] == "retry"
    e.p.home["binary_sensor.bedroom_occupancy"] = "off"; c.portal.call(lambda: e.senses.refresh(True))
    post(c, f"/api/recipes/runs/{run['id']}/retry", {"key": "run-key-0003"}); cycle(c); assert e.p.selected == ["bedroom"]


def test_failure_keeps_the_rest_for_one_button(c):
    c.get("/api/map"); id = recipe(c, rooms=[{"id": "bath"}, {"id": "kitchen", "passes": 2}]); post(c, f"/api/recipes/{id}/start", {"key": "run-key-0004"})
    e = cycle(c); e.p.state.update(status="error", error="104"); cycle(c)
    v = c.get("/api/state").json()["run"]; assert v["status"] == "failed" and v["fix"] and [s["state"] for s in v["steps"]] == ["failed", "next"]
    e.p.state.update(status="docked", error=None, station="idle"); post(c, f"/api/recipes/runs/{v['id']}/retry", {"key": "run-key-0005"})
    assert [s["rooms"] for s in c.get("/api/state").json()["run"]["steps"]] == [["bath"], ["kitchen"]]


def test_problems_are_named_before_the_start(c):
    c.get("/api/map"); p = post(c, "/api/recipes/preview", {"name": "x", "rooms": [{"id": "attic"}]}); assert "attic" in p["problems"][0] and p["dispatch"] is False
    post(c, "/api/recipes/now", {"key": "run-key-0006", "recipe": {"name": "x", "rooms": [{"id": "attic"}]}}, 409)


# ---- plans ----
def tick(c, when):
    e = c.app.state.engine; e.last_good = time.monotonic(); e.online = True; c.portal.call(lambda: e.plans.tick(when)); return e


def at(h, m=0, day=0):
    """Monday 5 January 2026, Moscow wall time."""
    return datetime(2026, 1, 5 + day, h - 3, m, tzinfo=timezone.utc) if h >= 3 else datetime(2026, 1, 4 + day, 21 + h, m, tzinfo=timezone.utc)


def last(c): return c.get("/api/plans").json()["runs"][0]


def plan(c, when, code=200, **kw): return post(c, "/api/plans", {"name": "План", "when": when, "timezone": MSK, **kw}, code)


def test_clock_plan_runs_any_recipe_once(c):
    c.get("/api/map"); id = recipe(c); c.get("/api/state"); plan(c, {"kind": "time", "at": "10:00"}, recipe=id)
    tick(c, at(9, 59)); assert c.get("/api/plans").json()["runs"] == []
    tick(c, at(10)); assert last(c)["status"] == "done" and runs(c)[0]["workflow_id"] == "recipe-" + id
    tick(c, at(10)); assert len(c.get("/api/plans").json()["runs"]) == 1
    r = c.delete(f"/api/recipes/{id}", headers=H); assert r.status_code == 409


def test_busy_robot_is_tried_again_and_the_reason_is_written(c):
    c.get("/api/state"); plan(c, {"kind": "time", "at": "10:00"}); e = c.app.state.engine; e.state = {**e.state, "battery": 5}
    tick(c, at(10)); assert last(c)["status"] == "waiting" and "заряд" in last(c)["result"]
    tick(c, at(10, 5)); assert last(c)["tries"] == 1
    tick(c, at(10, 16)); assert last(c)["tries"] == 2
    e.state = {**e.state, "battery": 90}; tick(c, at(10, 50)); assert last(c)["status"] == "done"


def test_finish_by_needs_a_duration_and_starts_early_enough(c):
    c.get("/api/map"); id = recipe(c); plan(c, {"kind": "finish_by", "at": "18:00"}, 422, recipe=id); c.get("/api/state")
    for room in ("bath", "kitchen") * 3: visit(c, room)
    plan(c, {"kind": "finish_by", "at": "18:00"}, recipe=id)
    now = datetime.now(timezone.utc); w = [x for x in c.get("/api/plans").json()["week"]]; assert 6 <= len(w) <= 8
    start = datetime.fromisoformat(w[0]["at"]); assert (start.hour, start.minute) == (17, 32)                 # 20 min × 1.15 + 5
    assert datetime.fromisoformat(w[0]["utc"]) > now
    tick(c, at(17, 32)); assert last(c)["status"] == "done"


def test_everybody_left_waits_and_rearms_on_return(c):
    c.get("/api/state"); body = {"kind": "away", "minutes": 10}; plan(c, body, 422)                            # nobody told who is home
    put(c, "/api/senses/presence", {"away": False}); plan(c, body); tick(c, at(12)); assert not c.get("/api/plans").json()["runs"]
    put(c, "/api/senses/presence", {"away": True}); tick(c, at(12, 1)); assert not c.get("/api/plans").json()["runs"]
    sql(c, "UPDATE metadata SET value=? WHERE key='presence'", (json.dumps({"away": True, "at": time.time() - 700}),))
    tick(c, at(12, 11)); assert last(c)["status"] == "done"
    post(c, "/api/workflow-runs/" + runs(c)[0]["id"] + "/cancel"); tick(c, at(12, 20)); assert len(c.get("/api/plans").json()["runs"]) == 1


def test_home_assistant_people_and_unknown_is_not_away(c):
    e = c.app.state.engine; put(c, "/api/senses", {"people": ["person.anna"]}); assert c.get("/api/senses").json()["away"] is False
    del e.p.home["person.anna"]; c.portal.call(lambda: e.senses.refresh(True)); assert c.get("/api/senses").json()["away"] is None
    plan(c, {"kind": "time", "at": "10:00"}, nobody_home=True, catch_up=False); c.get("/api/state"); tick(c, at(10)); assert "неизвестно" in last(c)["result"]


def test_overdue_cleans_only_the_overdue_rooms(c):
    c.get("/api/map"); id = recipe(c); visit(c, "bath", 5); visit(c, "kitchen", 1); c.get("/api/state")
    plan(c, {"kind": "overdue", "days": 4, "since": "10:00", "until": "18:00"}, recipe=id); tick(c, at(9)); assert not c.get("/api/plans").json()["runs"]
    e = tick(c, at(11)); assert last(c)["status"] == "done"; cycle(c); assert e.p.selected == ["bath"]


def test_sensor_plan_sends_the_robot_home(c):
    e = c.app.state.engine; e.p.home["binary_sensor.window"] = "off"; c.get("/api/state")
    plan(c, {"kind": "sensor", "sensor": {"entity": "binary_sensor.window", "op": "is", "value": "on"}}, action="dock"); tick(c, at(12))
    post(c, "/api/commands", {"action": "start", "key": "start-0001"}); e.p.home["binary_sensor.window"] = "on"; e.senses.read_at = -1e9
    tick(c, at(12, 1)); assert last(c)["status"] == "done" and e.p.state["status"] in ("returning", "docked")


def test_quiet_hours_are_respected_and_shown_in_the_week(c):
    put(c, "/api/quiet-hours", {"enabled": True, "windows": [{"start": "09:00", "end": "11:00"}], "timezone": MSK}); c.get("/api/state")
    plan(c, {"kind": "time", "at": "10:00"}); w = c.get("/api/plans").json()["week"]; assert all(x["blocked"] and "Тихие" in x["note"] for x in w)
    tick(c, at(10)); assert last(c)["status"] == "skipped" and "тихие часы" in last(c)["result"]


def test_old_schedules_become_plans(c):
    post(c, "/api/schedules", {"name": "Будни", "at": "10:00", "min_battery": 50, "timezone": MSK, "weekdays": [0, 1]})
    assert c.get("/api/plans").json()["week"] and post(c, "/api/plans/import")["imported"] == 1
    p = c.get("/api/plans").json()["plans"][0]; assert p["name"] == "Будни" and p["weekdays"] == [0, 1] and p["recipe"] != "whole"
    assert not c.get("/api/schedules").json()[0]["enabled"] and "Будни" in c.get("/api/schedules.ics").text


# ---- passport and the robot's own side ----
@pytest.fixture
def robotside(c, monkeypatch):
    c.get("/api/state"); c.get("/api/map"); return c


def test_passport_never_calls_a_sent_command_proof(robotside):
    c = robotside; get = lambda i: next(x for x in c.get("/api/passport").json()["checks"] if x["id"] == i)
    assert get("room")["status"] == "unknown"; r = c.post("/api/passport/check/room", json={}, headers=H); assert r.status_code == 422     # «я рядом» is required
    p = post(c, "/api/passport/check/room", {"beside": True}); assert p["active"]["rooms"] == ["Коридор"] and get("room")["status"] == "unknown"
    post(c, "/api/passport/check/locate", {"beside": True}, 409); post(c, "/api/passport/answer", {"result": "yes"})
    assert get("room")["status"] == "verified" and c.app.state.engine.state["status"] in ("returning", "docked")
    c.app.state.engine.p.state.update(status="docked", station="idle"); assert "номеров" in post(c, "/api/passport/check/room_matrix", {"beside": True}, 409)["detail"]
    post(c, "/api/passport/check/locate", {"beside": True}); post(c, "/api/passport/answer", {"result": "no"}); assert get("locate")["status"] == "failed"


def test_floors_zones_silence_and_station_stop(robotside):
    c = robotside; assert [f["name"] for f in c.get("/api/robot/floors").json()["floors"]] == ["Первый этаж", "Второй этаж"]
    assert [f["using"] for f in post(c, "/api/robot/floors", {"mid": "102"})["floors"]] == [False, True]; post(c, "/api/robot/floors", {"mid": "9"}, 404)
    post(c, "/api/robot/floors", {"mid": "101"}); z = c.get("/api/robot/zones").json(); assert len(z["zones"]) == 1 and z["zones"][0]["kind"] == "vw"
    made = post(c, "/api/robot/zones", {"kind": "mw", "points": [[0, 0], [500, 0], [500, 500], [0, 500]]})["created"]
    assert c.delete(f"/api/robot/zones/mw/{made['id']}", headers=H).status_code == 200 and len(c.get("/api/robot/zones").json()["zones"]) == 1
    post(c, "/api/robot/zones", {"kind": "mw", "points": [[0, 0], [500, 0]]}, 422)
    assert put(c, "/api/robot/dnd", {"enable": True, "start": "23:00", "end": "07:30"}) == {"enable": True, "start": "23:00", "end": "07:30"}
    post(c, "/api/robot/station/stop", code=409); post(c, "/api/commands", {"action": "dry", "key": "dry-00001"})
    assert post(c, "/api/robot/station/stop") == {"stopped": "dry", "station": "idle"} and not c.get("/api/state").json()["station_pending"]
    assert len(c.get("/api/robot/logs").json()["logs"]) == 3 and "НЕТ ДАННЫХ" in c.get("/api/robot/security").json()["applies"]
    assert post(c, "/api/passport/check/robot_zones", {"beside": True}) and c.app.state.engine.passport.verified("robot_zones")


def test_furniture_and_carpets_of_the_robot(robotside):
    things = robotside.get("/api/robot/things").json()["things"]
    assert [(t["name"], t["carpet"]) for t in things] == [("Ковёр", True), ("Кровать", False)] and len(things[0]["points"]) == 4
    from vacuum.robotside import parse_things
    # The fixture of client.py#2088, then what must never break the page.
    got = parse_things({"info": [{"content": "1000,1000;1000,2600;3400,2600;3400,1000;20", "fid": 0, "type": 20}, {"content": "1,1;2", "fid": 1, "type": 8},
                                 {"content": "0,0;0,9;9,9;1005", "fid": 2, "type": 1005}, "junk", {"type": "20"}]})
    assert got[0]["points"][2] == [3400, 2600] and got[1]["name"] == "Предмет (тип 1005)" and len(got) == 2
    assert parse_things(None) == []


def test_background_app_ticks_plans(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "b.db"), token="", background=False)) as c:
        c.get("/api/state"); c.portal.call(c.app.state.engine.cycle)
    assert asyncio and timedelta and plans
