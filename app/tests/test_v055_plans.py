"""v0.55: what the review of 0.54 found in plans, presence, recovery and rooms after a new scan."""
import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from test_v054_recipes import MSK, at, cycle, last, plan, post, put, recipe, runs, sql, tick, visit
from vacuum.app import create_app
from vacuum.providers import Simulator
from vacuum.recovery import restore_copy


@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "p.db"), token="", background=False)) as client: client.get("/api/state"); yield client


def history(c): return c.get("/api/plans").json()["runs"]


def events(c): return [r["data"]["result"] for r in reversed(c.get("/api/automation/notifications").json()) if r["kind"] == "plan"]


async def refresh_map(e): e.map_data = await e.p.map()


def rename(c, monkeypatch, **names):
    """The robot answers with other names for its room numbers, as after a new scan."""
    e = c.app.state.engine; real = type(e.p).map
    async def answer(self): m = await real(self); return {**m, "rooms": [{**r, "name": names.get(r["id"], r["name"])} for r in m["rooms"]]}
    monkeypatch.setattr(type(e.p), "map", answer); c.portal.call(lambda: refresh_map(e)); return e


def test_a_slow_tick_does_not_lose_the_minute(c):
    plan(c, {"kind": "time", "at": "10:00"}); tick(c, at(9, 59)); tick(c, at(10, 1)); assert last(c)["status"] == "done"
    tick(c, at(10, 2)); assert len(history(c)) == 1


def test_a_start_over_midnight_belongs_to_its_own_day(c):
    plan(c, {"kind": "time", "at": "23:50"}, weekdays=[0]); tick(c, at(23, 40)); tick(c, at(0, 5, 1)); assert last(c)["status"] == "done" and last(c)["day"] == "2026-01-05"
    tick(c, at(0, 10, 1)); assert len(history(c)) == 1


def test_a_sleeping_computer_reports_the_missed_start_and_does_not_clean_in_the_evening(c):
    plan(c, {"kind": "time", "at": "08:00"}); tick(c, at(7)); tick(c, at(19)); assert last(c)["status"] == "skipped" and "не работал" in last(c)["result"]
    tick(c, at(19, 1)); assert len(history(c)) == 1 and not runs(c)
    tick(c, at(8, 0, 1)); assert last(c)["status"] == "done"


def test_waking_soon_after_the_time_still_cleans(c):
    plan(c, {"kind": "time", "at": "08:00"}); tick(c, at(7)); tick(c, at(8, 20)); assert last(c)["status"] == "done"


def test_a_waiting_clean_is_not_started_hours_later(c):
    e = c.app.state.engine; plan(c, {"kind": "time", "at": "08:00"}); e.state = {**e.state, "battery": 5}; tick(c, at(8)); assert last(c)["status"] == "waiting"
    e.state = {**e.state, "battery": 90}; tick(c, at(19)); assert last(c)["status"] == "skipped" and not runs(c)


def test_a_plan_moved_to_later_today_runs_today(c):
    id = plan(c, {"kind": "time", "at": "08:00"})["id"]; tick(c, at(8)); post(c, "/api/workflow-runs/" + runs(c)[0]["id"] + "/cancel")
    put(c, "/api/plans/" + id, {"name": "План", "when": {"kind": "time", "at": "18:00"}, "timezone": MSK}); tick(c, at(18))
    assert [r["status"] for r in history(c)] == ["done", "done"]


def test_quiet_hours_are_waited_out_when_the_person_asked_for_it(c):
    put(c, "/api/quiet-hours", {"enabled": True, "windows": [{"start": "09:00", "end": "14:00"}], "timezone": MSK, "defer": True}); plan(c, {"kind": "time", "at": "10:00"})
    tick(c, at(10)); assert last(c)["status"] == "waiting" and "когда они закончатся" in events(c)[-1]
    for h in (11, 12, 13): tick(c, at(h)); assert last(c)["status"] == "waiting" and not runs(c)
    tick(c, at(14)); assert last(c)["status"] == "done" and runs(c)


def test_everybody_left_works_every_day_when_people_come_back_outside_the_window(c):
    def presence(away): sql(c, "INSERT OR REPLACE INTO metadata VALUES('presence',?)", (json.dumps({"away": away, "at": time.time() - 3600}),))
    presence(False); plan(c, {"kind": "away", "minutes": 10, "since": "10:00", "until": "18:00"})
    for day in (0, 1):
        presence(True); tick(c, at(9, 0, day)); tick(c, at(11, 0, day)); assert last(c)["status"] == "done" and len(history(c)) == day + 1
        post(c, "/api/workflow-runs/" + runs(c)[0]["id"] + "/cancel"); presence(False); tick(c, at(20, 0, day))


def test_coming_back_early_does_not_count_when_the_window_opens(c):
    def presence(away): sql(c, "INSERT OR REPLACE INTO metadata VALUES('presence',?)", (json.dumps({"away": away, "at": time.time()}),))
    presence(True); plan(c, {"kind": "arrive", "since": "17:00", "until": "20:00"}, action="notify")
    tick(c, at(12)); presence(False); tick(c, at(13)); tick(c, at(17)); assert not history(c)
    presence(True); tick(c, at(17, 30)); presence(False); tick(c, at(18)); assert last(c)["result"] == "Напоминание"


def test_a_clean_for_an_empty_home_is_dropped_when_someone_returns(c):
    e = c.app.state.engine
    def presence(away): sql(c, "INSERT OR REPLACE INTO metadata VALUES('presence',?)", (json.dumps({"away": away, "at": time.time() - 3600}),))
    presence(False); plan(c, {"kind": "away", "minutes": 1}); tick(c, at(11)); presence(True); e.state = {**e.state, "battery": 5}; tick(c, at(12)); assert last(c)["status"] == "waiting"
    e.state = {**e.state, "battery": 90}; presence(False); tick(c, at(12, 20)); assert last(c)["status"] == "skipped" and "вернулся" in last(c)["result"] and not runs(c)


def test_rooms_cleaned_meanwhile_are_not_cleaned_again(c):
    c.get("/api/map"); id = recipe(c, then=["dry"]); visit(c, "bath", 5); visit(c, "kitchen", 5); e = c.app.state.engine
    plan(c, {"kind": "overdue", "days": 4}, recipe=id); e.state = {**e.state, "battery": 5}; tick(c, at(11)); assert last(c)["status"] == "waiting"
    e.state = {**e.state, "battery": 90}; visit(c, "bath"); visit(c, "kitchen"); tick(c, at(11, 20)); assert last(c)["status"] == "skipped" and not runs(c)


def test_someone_at_work_is_not_at_home(c):
    from vacuum.senses import home
    assert not home("person.anna", "Работа") and home("person.anna", "home") and not home("zone.home", "0") and home("zone.home", "2") and home("binary_sensor.door", "on")
    e = c.app.state.engine; put(c, "/api/senses", {"people": ["person.anna"]}); e.p.home["person.anna"] = "Работа"
    c.portal.call(lambda: e.senses.refresh(True)); assert c.get("/api/senses").json()["away"] is True


def test_a_restored_copy_starts_nothing_by_itself(c, tmp_path):
    plan(c, {"kind": "time", "at": "10:00"}); sql(c, "INSERT OR REPLACE INTO metadata VALUES('recipe_restore','{\"power\":\"max\"}')")
    copy = tmp_path / "copy.sqlite3"; db = sqlite3.connect(tmp_path / "p.db"); out = sqlite3.connect(copy); db.backup(out); out.close(); db.close()
    new = sqlite3.connect(restore_copy(copy, tmp_path / "new", "simulator"))
    assert [json.loads(r[0])["enabled"] for r in new.execute("SELECT data FROM plans")] == [False] and not new.execute("SELECT 1 FROM metadata WHERE key='recipe_restore'").fetchall(); new.close()


def test_a_rebuilt_map_does_not_send_the_robot_to_another_room(c, monkeypatch):
    c.get("/api/map"); id = recipe(c)
    with monkeypatch.context() as m:                                              # the numbers changed hands
        e = rename(c, m, kitchen="Коридор", hall="Кухня"); check_followed(c, e, id)
    rename(c, monkeypatch, bath="Кладовая"); r = c.get("/api/recipes").json()["recipes"][0]
    assert "«Ванная» теперь «Кладовая»" in r["problems"][0]


def check_followed(c, e, id):
    r = c.get("/api/recipes").json()["recipes"][0]
    assert [x["id"] for x in r["rooms"]] == ["bath", "hall"] and r["problems"] == []
    post(c, f"/api/recipes/{id}/start", {"key": "rebuilt-map-1"}); cycle(c); assert e.p.selected == ["bath", "hall"]
    post(c, "/api/workflow-runs/rebuilt-map-1/cancel")
    post(c, "/api/commands", {"action": "stop", "key": "stop-rebuilt"})


def test_room_history_follows_the_room_not_its_number(c, monkeypatch):
    c.get("/api/map"); e = c.app.state.engine
    async def cleaned(rooms, passes, seconds):
        v = e.visits; now = [1000.0]; v.clock = lambda: now[0]; v.begin(rooms, passes=passes); v.observe("docked", "cleaning"); now[0] += seconds; v.observe("cleaning", "docked")
    c.portal.call(lambda: cleaned(["kitchen", "bath"], {"kitchen": 2, "bath": 1}, 900)); get = lambda: {r["name"]: r for r in c.get("/api/recipes").json()["rooms"]}
    assert (get()["Кухня"]["seconds"], get()["Ванная"]["seconds"]) == (300, 300)             # per pass: 600 s in two passes, 300 s in one
    rename(c, monkeypatch, kitchen="Коридор", hall="Кухня"); r = get(); assert r["Кухня"]["id"] == "hall" and r["Кухня"]["last"] == 1900 and r["Коридор"]["last"] is None and r["Коридор"]["seconds"] is None


def test_a_room_that_stayed_busy_leaves_the_matrix_and_keeps_its_settings(c):
    e = c.app.state.engine; plan_ = {"names": {"1": "Кухня", "2": "Ванная"}, "skip_busy": True, "memory": {}, "recipe": "now", "steps": [
        {"kind": "clean", "rooms": ["1", "2"], "again": 1, "waiting": 1, "settings": {}, "plan": [{"id": "1", "passes": 2, "power": "max", "water": 1, "mode": 0}, {"id": "2", "passes": 1, "power": "quiet", "water": 2, "mode": 0}]}]}
    e.senses.busy = lambda ids: [x for x in ids if x == "1"]
    async def go(): return await e.workflows.prepare("run-1", {"step": 0}, plan_, plan_["steps"][0])
    assert c.portal.call(go) is False
    assert plan_["steps"][0]["rooms"] == ["2"] and [p["id"] for p in plan_["steps"][0]["plan"]] == ["2"] and plan_["missed_how"]["1"]["passes"] == 2


def test_one_broken_plan_does_not_stop_the_others(c, monkeypatch):
    plan(c, {"kind": "time", "at": "10:00"}, action="notify"); post(c, "/api/plans", {"name": "Яркий", "when": {"kind": "time", "at": "10:00"}, "timezone": MSK, "action": "notify"})
    P = c.app.state.engine.plans; real = P.act
    async def act(pid, p, key):
        if p.name == "План": raise KeyError("x")
        return await real(pid, p, key)
    monkeypatch.setattr(P, "act", act); tick(c, at(10)); assert "Напоминание" in events(c) and any("внутренняя ошибка" in t for t in events(c))


def test_the_reason_a_plan_does_not_start_now_is_told(c):
    why = lambda id: c.get(f"/api/plans/{id}/why").json(); e = c.app.state.engine
    late = plan(c, {"kind": "time", "at": "10:00"})["id"]; r = why(late); assert not r["holds"] and "следующий запуск" in r["text"]
    put(c, "/api/senses/presence", {"away": False}); id = plan(c, {"kind": "away", "minutes": 0})["id"]; assert why(id)["text"] == "Дома кто-то есть."
    put(c, "/api/senses/presence", {"away": True}); assert why(id)["text"].startswith("Ничего не мешает") and not runs(c)
    e.state = {**e.state, "battery": 5}; assert "Заряд ниже 30 %" in why(id)["text"]; assert c.get("/api/plans/nope/why").status_code == 404


def test_the_old_history_table_gets_the_name_column(tmp_path):
    from vacuum import visits
    db = sqlite3.connect(tmp_path / "old.db"); db.execute("CREATE TABLE room_visits(id INTEGER PRIMARY KEY, at REAL NOT NULL, room TEXT NOT NULL, seconds REAL, shared INTEGER NOT NULL, passes INTEGER NOT NULL DEFAULT 1)")
    db.execute("INSERT INTO room_visits(at,room,seconds,shared) VALUES(1,'1',60,1)"); visits.init(db); visits.init(db)
    assert db.execute("SELECT room,name FROM room_visits").fetchall() == [("1", None)]; db.close()


def test_a_recipe_of_0_54_learns_the_names_at_its_first_start(c):
    c.get("/api/map"); id = recipe(c); sql(c, "UPDATE recipes SET data=?", (json.dumps({"name": "Старая", "rooms": [{"id": "kitchen"}]}),))
    post(c, f"/api/recipes/{id}/start", {"key": "old-recipe-1"}); assert c.get("/api/recipes").json()["recipes"][0]["rooms"][0]["name"] == "Кухня"
