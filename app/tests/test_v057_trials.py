"""v0.57: «Полная проверка» runs every group on the emulated home, finds what is broken there,
puts everything back and packs the archive without private data."""
import asyncio
import contextlib
import io
import json
import time
import zipfile

from fastapi.testclient import TestClient

from emulator import Home
from vacuum.app import create_app

TOKEN = "a-long-enough-token-for-tests"
H={"X-Vacuum-Client":"1"}


@contextlib.contextmanager
def opened(home, monkeypatch, tmp_path, living=False):
    """(client, trials) of a Vacuum connected to the emulated home, living at its speed; `living` —
    with its background cycle, which the programs, plans and schedules need."""
    app = create_app(home.provider(monkeypatch), str(tmp_path / "t.db"), token=TOKEN, background=False)
    with TestClient(app, headers=H) as c:
        assert c.post("/api/login", json={"token": TOKEN}).status_code == 200
        e = app.state.engine; t = e.trials; t.pace = 1 / home.speed; e.start_seconds = max(3, 120 / home.speed); e.outcome_seconds = max(2, 45 / home.speed)
        if living:
            async def live():
                while True:
                    await app.state.engine.cycle(); await asyncio.sleep(0.15)
                    if app.state.engine.state.get("status") in ("idle", "docked"): app.state.engine.db.write("UPDATE schedules SET last_day=NULL WHERE name='Проверка Vacuum'")   # «the next minute»
            job = c.portal.start_task_soon(live)
        try: yield c, t
        finally:
            if living: job.cancel()


def run(c, body, limit=50):
    r = c.post("/api/trials/start", json=body); assert r.status_code == 200, r.text
    return finish(c, limit)


def finish(c, limit=50):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        d = c.get("/api/trials").json()
        if not d.get("active"): break
        time.sleep(0.1)
    else: raise AssertionError("still running: " + json.dumps(d.get("active"), ensure_ascii=False)[:500])
    rows = c.get("/api/trials").json()["runs"]; return c.get("/api/trials/runs/" + rows[0]["id"]).json()


def brief(r): return {t["id"]: (t["verdict"], t["note"]) for t in r["tests"]}


def test_still_profile_finds_a_working_robot_working(monkeypatch, tmp_path):
    h = Home(40)
    with opened(h, monkeypatch, tmp_path) as (c, t):
        r = run(c, {"groups": ["link", "firmware", "settings", "app"], "consent": True, "beside": False}); b = brief(r)
        assert not [k for k, v in b.items() if v[0] == "failed"], {k: v for k, v in b.items() if v[0] == "failed"}
        assert b["fw.getCleanPreference"][0] == "absent" and b["fw.getWorkState"][0] == "passed"
        assert r.get("ended_by") is None and not t.active()
        zipped = c.get("/api/trials/runs/" + r["id"] + "/archive"); assert zipped.status_code == 200 and zipped.headers["content-type"] == "application/zip"
        z = zipfile.ZipFile(io.BytesIO(zipped.content)); names = set(z.namelist())
        assert {"README.txt", "report.html", "summary.csv", "commands.csv", "run.json", "trace.jsonl", "trace.csv", "before/state.json", "after/map.json", "now/check.json", "app/endpoints.csv", "history/commands.jsonl"} <= names
        assert sum(n.startswith("tests/") for n in names) == len(r["tests"])
        whole = "\n".join(z.read(n).decode("utf-8", "replace") for n in names)
        for secret in ("t30c_battery", "HomeNet", "192.168.1.77", "aa:bb:cc", "x" * 40, TOKEN, "Пылесос"): assert secret not in whole, secret
        ends = z.read("app/endpoints.csv").decode("utf-8-sig").splitlines(); assert len(ends) > 150 and all(line.split(";")[2] != "0" or line.split(";")[5] for line in ends[1:])
        report = c.get("/api/trials/runs/" + r["id"] + "/report"); assert report.status_code == 200 and "Полная проверка робота" in report.text and "<script" not in report.text
        assert zipfile.ZipFile(io.BytesIO(c.get("/api/trials/archive").content)).testzip() is None
        for path in ("/api/recipes", "/api/plans", "/api/schedules", "/api/workflows", "/api/hooks"): assert "Проверка Vacuum" not in c.get(path).text
        assert c.delete("/api/trials/runs/" + r["id"]).status_code == 200 and c.get("/api/trials").json()["runs"] == []


def test_the_robot_really_drives_and_gets_its_settings_back(monkeypatch, tmp_path):
    h = Home(25)
    with opened(h, monkeypatch, tmp_path) as (c, t):
        assert c.post("/api/trials/start", json={"groups": ["motion"], "consent": False}).status_code == 409
        r = run(c, {"groups": ["motion", "series", "drive"], "consent": True}); b = brief(r)
        assert not [k for k, v in b.items() if v[0] not in ("passed", "skipped")], b
        assert h.fw["getWorkMode"] == {"mode": 0} and h.charging and [x["setting"] for x in r["restored"]] == ["mode"]
        assert sum(x[1] == "clean_V2" and x[2]["act"] == "start" for x in h.sent) >= 8
        # What Home Assistant shows while the robot moves depends on the moment; the finding is made from the record.
        from vacuum import trialreport
        async def said():
            t.e.trace.differs("returning", "idle", "robot"); return trialreport.findings(t, {**t.load(r["id"]), "finished_at": None})
        found = c.portal.call(said)
        assert any("Home Assistant показывал не то" in f["title"] for f in found)


def test_the_station_works_and_a_clean_interrupts_its_drying(monkeypatch, tmp_path):
    with opened(Home(40), monkeypatch, tmp_path) as (c, t):
        b = brief(run(c, {"groups": ["station"], "consent": True})); assert set(b) == {"dock.empty", "dock.wash", "dock.dry", "dock.stop", "dock.interrupt"} and {v[0] for v in b.values()} == {"passed"}, b


def test_recipes_programs_and_schedules_start_by_themselves(monkeypatch, tmp_path):
    from vacuum import trial_tests
    monkeypatch.setattr(trial_tests, "LEAD", 0)
    with opened(Home(20), monkeypatch, tmp_path, living=True) as (c, t):
        r = run(c, {"groups": ["work"], "consent": True}); b = brief(r)
        assert not [k for k, v in b.items() if v[0] not in ("passed", "skipped")], b
        assert b["work.recipe"][0] == b["work.schedule"][0] == "passed"


def test_a_broken_robot_is_called_broken(monkeypatch, tmp_path):
    h = Home(200, moves=False); h.stubborn |= {"setWashInfo"}; h.refuses |= {"setDryingDuration", "playSound"}; h.silent |= {"getBattery"}
    with opened(h, monkeypatch, tmp_path) as (c, t):
        only = ["set.wash_interval", "set.drying_duration", "say.locate", "fw.getBattery", "move.zone", "set.mop_expand"]
        b = brief(run(c, {"groups": ["settings", "feedback", "firmware", "motion"], "only": only, "consent": True}))
        assert b["set.wash_interval"][0] == "failed" and "ожидали 11" in b["set.wash_interval"][1]
        assert b["set.drying_duration"][0] == "absent" and b["say.locate"][0] == "failed" and b["fw.getBattery"][0] == "unproven"
        assert b["move.zone"][0] == "failed" and b["set.mop_expand"][0] == "passed"


def test_the_person_is_asked_and_stop_ends_everything(monkeypatch, tmp_path):
    h = Home(20)
    with opened(h, monkeypatch, tmp_path) as (c, t):
        assert c.post("/api/trials/start", json={"groups": ["feedback"], "beside": True}).status_code == 200
        end = time.monotonic() + 8
        while not ((a := c.get("/api/trials").json()["active"]) and a["question"]): assert time.monotonic() < end; time.sleep(0.05)
        assert c.post("/api/trials/answer", json={"id": a["question"]["id"], "result": "yes"}).status_code == 200
        assert brief(finish(c))["say.locate"][0] == "passed"
        c.post("/api/trials/start", json={"groups": ["motion"], "consent": True}); end = time.monotonic() + 10
        while h.robot != "cleaning": assert time.monotonic() < end; time.sleep(0.05)
        assert c.post("/api/recipes/here/start", json={}).status_code in (404, 405, 409, 422)
        r = c.post("/api/commands", json={"action": "stop", "key": "person-stop-1"}); assert r.status_code == 200
        r = finish(c); assert r["ended_by"] and "вами" in r["ended_by"] and h.robot == "idle" and h.fw["getWorkMode"] == {"mode": 0}


def test_borrowed_settings_return_after_a_crash(monkeypatch, tmp_path):
    from vacuum.app import Store
    db = str(tmp_path / "t.db"); store = Store(db, "home_assistant")
    run_ = {"id": "a" * 32, "started": "2026-12-25T20:00:00+00:00", "began": 1.0, "status": "running", "tests": [], "memory": {"extra:clean_count": 4}, "planned": 3, "groups": ["settings"], "finished": None}
    store.write("INSERT INTO trial_runs VALUES(?,?,?,?,?)", (run_["id"], run_["started"], None, "running", json.dumps(run_))); store.db.close()
    h = Home(20)
    with opened(h, monkeypatch, tmp_path, living=True) as (c, t):
        end = time.monotonic() + 8
        while h.fw["getCleanCount"]["count"] != 4: assert time.monotonic() < end; time.sleep(0.05)
        d = c.get("/api/trials/runs/" + run_["id"]).json(); assert d["status"] == "interrupted" and "закрыт" in d["ended_by"]


def test_a_clean_shorter_than_the_programs_own_look_is_seen(monkeypatch, tmp_path):
    """A square metre was cleaned between two looks of the program, which then said «робот не начал»."""
    with opened(Home(20), monkeypatch, tmp_path) as (c, t):
        e = t.e

        def go(tick):
            async def one():
                async with e.lock:
                    await e.refresh(force=True)
                    if tick: await e.workflows.tick_locked()
            c.portal.call(one); return e.state["status"], c.get("/api/workflow-runs").json()[0]

        c.portal.call(e.refresh); c.portal.call(e.refresh_map)
        rid = c.post("/api/recipes", json={"name": "Пятно", "zones": [{"name": "Пятно", "rect": [3475, 4425, 4475, 5425]}], "how": {"passes": 1}}).json()["id"]
        r = c.post("/api/recipes/" + rid + "/start", json={"key": "short-clean-0001"}); assert r.status_code == 200, r.text
        end = time.monotonic() + 20
        while time.monotonic() < end and "waiting" != go(True)[1]["status"]: time.sleep(.02)
        c.portal.call(e.db.write, "UPDATE workflow_runs SET job='run:0',deadline=? WHERE id=?", (time.monotonic() + 180, "short-clean-0001"))     # it did not see the start itself
        while time.monotonic() < end and go(False)[0] != "cleaning": time.sleep(.02)
        while time.monotonic() < end and go(False)[0] != "docked": time.sleep(.02)
        assert e.state["status"] == "docked"
        while time.monotonic() < end and go(True)[1]["status"] in ("waiting", "queued"): time.sleep(.02)
        assert go(True)[1]["status"] == "completed", go(True)
