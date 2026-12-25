"""v0.56 roles (SYS-01): a device of the family cleans, and changes nothing else."""
import re

import pytest
from fastapi.testclient import TestClient
from test_lan_access import PC, phone
from test_v054_recipes import H, post, recipe
from vacuum import roles
from vacuum.app import create_app
from vacuum.providers import Simulator


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The owner's computer and a phone of the family, signed in with a code for cleaning only."""
    monkeypatch.setenv("VACUUM_LAN", "1"); app = create_app(Simulator(), str(tmp_path / "r.db"), background=False)
    with TestClient(app) as pc:
        PC.append(pc)
        pc.get("/api/state"); pc.get("/api/map")
        post(pc, "/api/lan/code", {"role": "home"}); code = app.state.lan.code
        p = phone(app); assert p.post("/api/pair", json={"code": code}, headers=H).status_code == 200
        yield pc, p


def test_the_family_cleans(home):
    pc, p = home; id = recipe(pc); assert p.get("/api/auth").json()["role"] == "home"
    for url in ("/api/state", "/api/map", "/api/recipes", "/api/station"): assert p.get(url).status_code == 200, url
    assert p.post(f"/api/recipes/{id}/start", json={"key": "family-run-1"}, headers=H).status_code == 200
    assert p.post("/api/commands", json={"action": "stop", "key": "family-stop"}, headers=H).status_code == 200
    assert p.put("/api/senses/presence", json={"away": True}, headers=H).status_code == 200


def test_the_family_cleans_also_away_from_the_station(home):
    pc, p = home; r = p.post("/api/here/start", json={}, headers=H); assert r.status_code != 403, r.text


def test_everything_that_is_not_listed_is_closed(home):
    """Every endpoint of Vacuum, also a future one: the family's device gets 403 unless it is in the list."""
    pc, p = home; checked = 0
    free = {"/api/auth", "/api/login", "/api/health", "/api/pair", "/api/setup/password/request", "/api/setup/password/reset", "/api/setup/ha-callback"}
    for path, methods in pc.app.openapi()["paths"].items():
        if not path.startswith("/api/") or path in free: continue
        url = re.sub(r"\{\w+\}", "x", path)
        for m in methods:
            if roles.allowed("home", m.upper(), url): continue
            r = p.request(m, url, headers=H, json={}) if m != "get" else p.get(url)
            assert r.status_code == 403 and r.json()["detail"] == roles.REFUSED, (m, path, r.status_code); checked += 1
    assert checked > 180


def test_the_list_names_only_real_endpoints(home):
    paths = {(m.upper(), re.sub(r"\{\w+\}", "x", p)) for p, ms in home[0].app.openapi()["paths"].items() for m in ms}
    assert {("GET", x) for x in roles.READ} | roles.WRITE <= paths
    for method, pattern in roles.PATTERNS: assert any(m == method and re.fullmatch(pattern, u) for m, u in paths), pattern


def test_settings_of_the_robot_are_not_a_cleaning_command(home):
    r = home[1].post("/api/commands", json={"action": "extra", "args": {"control": "volume", "value": 5}, "key": "family-extra"}, headers=H)
    assert r.status_code == 403 and r.json()["detail"] == roles.REFUSED


def test_a_path_cannot_be_written_another_way(home):
    for url in ("/api/plans/", "/api//plans", "/api/recipes/../plans", "/api/recipes/x/start/../../../system/backup", "/API/plans", "/api/%70lans"):
        assert home[1].get(url).status_code in (403, 404), url


def test_the_next_code_is_what_the_owner_chose_and_the_owner_sees_it(home):
    pc, p = home; row = next(s for s in pc.get("/api/sessions").json()["sessions"] if s["address"] == "192.168.1.20"); assert row["role"] == "home"
    assert post(pc, "/api/lan/code")["role"] == "home" and post(pc, "/api/lan/code", {"role": "full"})["role"] == "full"
    q = phone(pc.app, ip="192.168.1.21"); assert q.post("/api/pair", json={"code": pc.app.state.lan.code}, headers=H).status_code == 200
    assert q.get("/api/plans").status_code == 200 and p.get("/api/plans").status_code == 403
    post(pc, "/api/lan/code", {"role": "admin"}, 422)
