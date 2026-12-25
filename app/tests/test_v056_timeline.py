"""v0.56 «Дом по дням»: versions of the map are kept only when the rooms changed, and told in words."""
import pytest
from fastapi.testclient import TestClient
from test_v054_recipes import cycle, finish, post, recipe
from vacuum import timeline
from vacuum.app import create_app
from vacuum.providers import Simulator


@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "t.db"), background=False)) as client:
        client.get("/api/state"); client.get("/api/map"); yield client


def fresh(c): c.portal.call(c.app.state.engine.refresh_map); return c.get("/api/timeline").json()


def keep(c):
    async def go(): timeline.record(c.app.state.engine)
    c.portal.call(go)


def room(id, name, x=0): return {"id": id, "name": name, "polygon": [[x, 0], [x + 9, 0], [x + 9, 9]]}


def test_an_unchanged_map_is_kept_once_and_a_new_room_is_a_version(c):
    fresh(c); d = fresh(c); assert len(d["maps"]) == 1 and d["maps"][0]["changes"] == []
    c.app.state.engine.p.extra_rooms = [{"id": "annex", "name": "Пристройка", "polygon": [[370, 0], [430, 0], [430, 60]], "area": 4}]
    d = fresh(c); assert len(d["maps"]) == 2 and d["maps"][1]["changes"] == ["Появилась комната «Пристройка»"]


def test_another_floor_is_not_a_change_of_this_one(c):
    e = c.app.state.engine; first = fresh(c)["maps"]
    e.map_data = {"source_frame": "floor-2", "rooms": [room("1", "Спальня")]}; keep(c); d = fresh(c)
    assert len(d["maps"]) == 2 and d["maps"][1]["changes"] == [] and d["frame"] == first[0]["frame"]


def test_changes_in_words():
    old = [room("1", "Кухня"), room("2", "Зал", 10), room("3", "Детская", 20)]
    assert timeline.changes(old, [room("7", "Кухня"), room("2", "Гостиная", 10), room("3", "Детская", 21)]) == ["«Зал» теперь «Гостиная»", "Изменились границы: «Детская»"]
    assert timeline.changes(old, [room("1", "Кухня"), room("2", "Зал", 10), room("3", "Кабинет", 40)]) == ["Появилась комната «Кабинет»", "Нет комнаты «Детская»"]
    assert timeline.changes(old, list(reversed(old))) == []


def test_visits_come_with_the_names_they_had(c):
    id = recipe(c, rooms=[{"id": "kitchen"}]); post(c, f"/api/recipes/{id}/start", {"key": "timeline-visit-1"}); cycle(c); cycle(c); finish(c); cycle(c)
    v = c.get("/api/timeline").json()["visits"]; assert [(x["room"], x["name"]) for x in v] == [("kitchen", "Кухня")]


def test_an_empty_or_temporary_map_is_not_kept(c):
    e = c.app.state.engine; n = len(fresh(c)["maps"]); e.map_data = {"kind": "none", "rooms": []}; keep(c)
    e.here.active = lambda: True; e.map_data = {"source_frame": "temp", "rooms": [room("1", "x")]}; keep(c)
    assert len(c.get("/api/timeline").json()["maps"]) == n


def test_the_number_of_versions_is_bounded(c):
    e = c.app.state.engine
    for i in range(timeline.KEEP + 5): e.map_data = {"source_frame": "a", "rooms": [room("1", "Комната " + str(i))]}; keep(c)
    assert len(c.get("/api/timeline").json()["maps"]) == timeline.KEEP
