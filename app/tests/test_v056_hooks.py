"""v0.56 «Запуск извне»: an address does its one thing, and nothing else can be done with it."""
import json
import sqlite3
import time
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from test_v054_recipes import H, cycle, post, put, recipe, runs
from vacuum.app import create_app
from vacuum.providers import Simulator
from vacuum.recovery import restore_copy


@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "h.db"), token="a-long-enough-password", background=False)) as client:
        assert client.post("/api/login", json={"token": "a-long-enough-password"}, headers=H).status_code == 200
        client.get("/api/state"); client.get("/api/map"); yield client


def make(c, action, **kw): return urlsplit(post(c, "/api/hooks", {"name": "Метка", "action": action, **kw})["url"]).path


def call(c, path, code=200):
    """As Shortcuts does it: no cookie, no Vacuum header."""
    c.app.state.hook_last = {}; saved = dict(c.cookies); c.cookies.clear(); r = c.post(path); c.cookies.update(saved)
    assert r.status_code == code, r.text; return r.json()


def test_one_address_starts_one_saved_clean(c):
    id = recipe(c); path = make(c, "clean", recipe=id); r = call(c, path); assert r == {"ok": True, "text": "Запущено: Кухня и ванная"}
    cycle(c); assert runs(c)[0]["workflow_id"] == "recipe-" + id and c.app.state.engine.p.selected == ["bath", "kitchen"]
    assert "занят" in call(c, path, 409)["text"]; h = c.get("/api/hooks").json()["hooks"][0]; assert h["last_ok"] is False and h["what"] == "Кухня и ванная"


def test_stop_works_in_the_middle_of_a_clean_and_is_never_delayed(c):
    call(c, make(c, "clean")); cycle(c); assert c.app.state.engine.state["status"] == "cleaning"
    path = make(c, "stop"); assert call(c, path)["ok"] and c.app.state.engine.p.state["status"] != "cleaning"
    assert not [r for r in runs(c) if r["status"] in ("queued", "waiting")]; c.post(path); assert c.post(path).status_code != 429


def test_the_secret_is_kept_only_as_a_hash_and_opens_nothing_else(c):
    path = make(c, "dock"); secret = path.rsplit("/", 1)[1]; row = c.app.state.engine
    dump = json.dumps(c.portal.call(lambda: rows(row))); assert secret not in dump and secret not in c.get("/api/hooks").text
    c.cookies.clear(); assert c.get("/api/hooks").status_code == 401 and c.get("/api/state", headers={"Authorization": "Bearer " + secret}).status_code == 401
    assert c.post("/api/commands", json={"action": "start", "key": "no-session-1"}).status_code == 403


async def rows(e): return [dict(r) for t in ("hooks", "events", "commands") for r in e.db.rows("SELECT * FROM " + t)]


def test_a_link_preview_never_moves_the_robot(c):
    path = make(c, "clean"); assert c.get(path).status_code == 405 and c.head(path).status_code == 405 and not runs(c)


def test_guessing_is_locked_out_without_locking_the_sign_in(c):
    for _ in range(10): call(c, "/hook/wrong", 404)
    call(c, "/hook/wrong", 429); assert call(c, make(c, "dock"), 429)
    time.sleep(1.1)     # the sign-in itself takes one attempt a second
    assert c.post("/api/login", json={"token": "a-long-enough-password"}, headers=H).status_code == 200


def test_calls_are_spaced_switched_off_and_removed(c):
    path = make(c, "home"); id = c.get("/api/hooks").json()["hooks"][0]["id"]; call(c, path); assert c.post(path).status_code == 429
    put(c, "/api/hooks/" + id, {"enabled": False}); call(c, path, 403); assert c.delete("/api/hooks/" + id, headers=H).json()["hooks"] == []; call(c, path, 404)


def test_presence_from_outside(c):
    assert call(c, make(c, "away"))["ok"] and c.get("/api/senses").json()["away"] is True
    call(c, make(c, "home")); assert c.get("/api/senses").json()["away"] is False
    put(c, "/api/senses", {"people": ["person.anna"]}); assert "Home Assistant" in call(c, make(c, "away"), 409)["text"]


def test_a_clean_used_by_an_address_is_not_deleted(c):
    id = recipe(c); make(c, "clean", recipe=id); r = c.delete("/api/recipes/" + id, headers=H); assert r.status_code == 409 and "Метка" in r.json()["detail"]
    post(c, "/api/hooks", {"name": "x", "action": "clean", "recipe": "0" * 32}, 404); post(c, "/api/hooks", {"name": "x", "action": "power"}, 422)


def test_a_restored_copy_has_the_addresses_switched_off(c, tmp_path):
    make(c, "clean"); copy = tmp_path / "copy.sqlite3"; db = sqlite3.connect(tmp_path / "h.db"); out = sqlite3.connect(copy); db.backup(out); out.close(); db.close()
    new = sqlite3.connect(restore_copy(copy, tmp_path / "new", "simulator")); assert new.execute("SELECT enabled FROM hooks").fetchall() == [(0,)]; new.close()


def test_only_this_computer_manages_addresses(c):
    from vacuum import lan
    class Far: client = type("C", (), {"host": "192.168.1.20"}); headers = {}; scope = {"vacuum_lan": True}
    with pytest.raises(Exception) as err: lan.local_only(Far())
    assert err.value.status_code == 403
