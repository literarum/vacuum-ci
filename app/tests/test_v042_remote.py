"""v0.42: a robot driven with the Pult keeps its path, joins new ground to the map by a survey of
exactly that ground, and can start cleaning where it was driven."""
import asyncio, json
from vacuum.app import Store, Engine
from vacuum.drive import Pulse
from vacuum.providers import Simulator
from vacuum import remote as remote_mod


def engine(tmp_path):
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    return p, db, e


async def drive_to(e, p, x, y=80.0):
    """Press the Pult a few times; the simulated robot ends at (x, y) after the presses."""
    async with e.lock:
        await e.refresh(force=True)
        lease = (await e.drive.arm())["lease"]
        p.motion.x, p.motion.y = 330.0, y                 # start inside the kitchen, heading east
        p.motion.angle = 0
        seq = 0
        while p.motion.x < x:
            seq += 1; e.drive.last_pulse -= 1
            await e.drive.pulse(Pulse(lease=lease, seq=seq, direction="forward", speed=100, duration_ms=400))
            p.motion.until = p.motion.clock(); p.motion.x = min(x, p.motion.x + 12)   # deterministic, no wall clock
        e.drive.release()


async def cycle(e, p, rounds=40, until=None, shift=0):
    for _ in range(rounds):
        p.last -= 30
        if p.started: p.started -= 30
        if e.remote.last_release: e.remote.last_release -= shift
        o = e.remote.offer()
        if o and o.get("due"): o["due"] -= 30; e.remote.put(o)
        async with e.lock:
            await e.refresh(force=True)
            await e.here.tick_locked()
            await e.remote.tick_locked()
        if until and until(): return


def test_path_on_known_ground_is_kept_without_an_offer(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        p.place("known")
        async with e.lock:
            await e.refresh(force=True)
            lease = (await e.drive.arm())["lease"]
            for i in range(1, 6):
                e.drive.last_pulse -= 1
                await e.drive.pulse(Pulse(lease=lease, seq=i, direction="forward", speed=100, duration_ms=400))
                p.motion.until = p.motion.clock(); p.motion.x += 10
            e.drive.release()
        assert e.remote.segments and not db.rows("SELECT * FROM pose_runs WHERE purpose='remote'")
        await cycle(e, p, rounds=1, shift=remote_mod.QUIET)
        runs = db.rows("SELECT * FROM pose_runs WHERE purpose='remote'")
        assert len(runs) == 1 and runs[0]["points"] >= 5 and runs[0]["frame"] == "sim_mm"
        assert e.remote.offer() is None
        assert "по известной карте" in json.dumps(db.rows("SELECT data FROM events WHERE kind='remote'"), ensure_ascii=False)
    asyncio.run(go())


def test_new_ground_is_surveyed_and_joined_by_itself(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        p.place("known")
        await drive_to(e, p, 420)                    # out of the kitchen onto ground the map lacks
        assert p.away == "outside"
        await cycle(e, p, rounds=1, shift=remote_mod.QUIET)
        o = e.remote.offer()
        assert o and o["new_m"] >= remote_mod.MIN_NEW_M and o["mode"] == "auto" and o["due"]
        x1, y1, x2, y2 = o["rect"]
        assert x1 < 7200 and x2 >= 8400 + remote_mod.MARGIN_MM - 1          # the driven new ground, in mm, plus margin
        pub = e.remote.public(); assert pub["in_s"] is not None
        await cycle(e, p, rounds=60, until=lambda: e.here._get("here_last") is not None)
        last = e.here._get("here_last")
        assert last["kind"] == "extend" and last["phase"] == "done", last.get("result")
        assert last["extended"] and "Карта дополнена" in last["result"]
        cmds = [(r["action"], json.loads(r["args"])) for r in db.rows("SELECT action,args FROM commands WHERE key LIKE 'here-%' ORDER BY rowid")]
        assert ("zone", {"rect": o["rect"], "count": 1}) in cmds
        assert not any(a == "start" for a, _ in cmds)            # never the whole home
        assert not any(a == "dock" for a, _ in cmds)             # stays where it was driven
        assert any(r["id"] == "annex" for r in (await p.map())["rooms"])
        assert e.remote.offer() is None and p.state["status"] == "idle"
    asyncio.run(go())


def test_driving_again_cancels_the_countdown_and_busy_waits_as_a_question(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        p.place("known")
        await drive_to(e, p, 420)
        await cycle(e, p, rounds=1, shift=remote_mod.QUIET)
        assert e.remote.offer()["due"]
        async with e.lock:
            await e.drive.arm()
        o = e.remote.offer(); assert o["due"] is None and o["paused"]
        e.drive.release()
        # battery too low for an automatic survey: it becomes a question, never a surprise
        p2, db2, e2 = engine((tmp_path / "b").mkdir() or tmp_path / "b"); p2.place("known")
        await drive_to(e2, p2, 420)
        p2.state["battery"] = 25
        await cycle(e2, p2, rounds=2, shift=remote_mod.QUIET)
        o2 = e2.remote.offer()
        assert o2 and o2["due"] is None and "мало заряда" in o2["waiting"] and not e2.here.active()
    asyncio.run(go())


def test_ask_mode_and_clean_here_surveys_driven_ground_first(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        s = e.here.settings().model_copy(update={"remote_extend": "ask", "passes": 1})
        e.here._put("here_settings", s.model_dump())
        p.place("known")
        await drive_to(e, p, 420)
        await cycle(e, p, rounds=1, shift=remote_mod.QUIET)
        o = e.remote.offer(); assert o and o["due"] is None and o["mode"] == "ask"
        async with e.lock:
            st = await e.here.start_locked(e.here.settings())
        assert st["zone_scan"] == o["rect"] and e.remote.offer() is None
        await cycle(e, p, rounds=80, until=lambda: e.here._get("here_last") is not None)
        last = e.here._get("here_last")
        assert last["phase"] == "done" and last["scanned"] and last["pass"] == 1, last.get("result")
        acts = [r["action"] for r in db.rows("SELECT action FROM commands WHERE key LIKE 'here-%' ORDER BY rowid") if r["action"] in ("zone", "start")]
        assert acts[:2] == ["zone", "start"]                       # survey of the driven ground, then cleaning
    asyncio.run(go())


def test_off_keeps_only_the_track(tmp_path):
    async def go():
        p, db, e = engine(tmp_path)
        e.here._put("here_settings", e.here.settings().model_copy(update={"remote_extend": "off"}).model_dump())
        p.place("known")
        await drive_to(e, p, 420)
        await cycle(e, p, rounds=1, shift=remote_mod.QUIET)
        assert e.remote.offer() is None and db.rows("SELECT * FROM pose_runs WHERE purpose='remote'")
        assert "выключено" in json.dumps(db.rows("SELECT data FROM events WHERE kind='remote'"), ensure_ascii=False)
    asyncio.run(go())


def test_api_extend_and_dismiss(c):
    r = c.post("/api/here/extend", headers={"X-Vacuum-Client": "1"})
    assert r.status_code == 409 and "пульта" in r.json()["detail"]
    assert c.post("/api/here/extend/dismiss", headers={"X-Vacuum-Client": "1"}).json() == {"remote": None}
    assert "remote" in c.get("/api/here").json()
    assert c.get("/api/here").json()["settings"]["remote_extend"] == "auto"
