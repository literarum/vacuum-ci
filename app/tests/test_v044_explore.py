"""v0.44 «Разведка территории»: open edges of the robot's map are found in deebot-client's SVG,
visited one by one, checked after each visit, new edges behind them are visited next; narrow cracks,
unreachable edges and no-go zones are never driven into; the robot always gives way to a person."""
import asyncio, json
import pytest
from fastapi import HTTPException
from vacuum.app import Store, Engine
from vacuum.providers import Simulator, png_indexed_bytes
from vacuum.commands import Command
from vacuum import explore
from vacuum.explore import Start, read_svg, frontiers, path_points, png_indexed, Grid, MapFormat, FLOOR, WALL, UNKNOWN

H = {"X-Vacuum-Client": "1"}


def engine(tmp_path):
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    e.explore.settle = 0
    t = [1e9]; e.explore.clock = lambda: t[0]
    return p, db, e, t


async def ticks(e, p, t, n=80):
    for _ in range(n):
        p.last -= 30; t[0] += 30
        if p.started: p.started -= 30
        async with e.lock:
            await e.refresh(force=True); await e.explore.tick_locked()
        if not e.explore.active(): return


# ------------------------------------------------------------------ the map image
def test_png_palette_is_deebot_clients():
    rows = [[0, 1, 2, 3], [4, 5, 6, 11]]
    w, h, cells, odd = png_indexed(png_indexed_bytes(4, 2, rows))
    assert (w, h, odd) == (4, 2, 0)
    # transparent, floor, wall, carpet | not scanned, possible obstacle, room colour 0, room colour 5
    assert list(cells) == [UNKNOWN, FLOOR, WALL, FLOOR, UNKNOWN, explore.OBSTACLE, FLOOR, FLOOR]


def test_path_parser_reads_deebot_client_paths():
    # points.rs test vectors: relative line-tos, h/v runs, a move for a not-connected point
    assert path_points("M16 256h-16") == [[(16.0, 256.0), (0.0, 256.0)]]
    subs = path_points("M-215-70l3-3h-1l-14 1v2m-29 1l-4-11")
    assert subs == [[(-215.0, -70.0), (-212.0, -73.0), (-213.0, -73.0), (-227.0, -72.0), (-227.0, -70.0)], [(-256.0, -69.0), (-260.0, -80.0)]]


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_coordinates_invert_deebot_client_calc_point(rot):
    def calc(x, y):
        return {0: (x / 50, -y / 50), 90: (y / 50, x / 50), 180: (-x / 50, y / 50), 270: (-y / 50, -x / 50)}[rot]
    g = Grid(1, 1, 0, 0, bytearray(1), "vector", rot)
    for x, y in ((5000, -55000), (15000, 15000), (-1234, 987)):
        mx, my = g.to_mm(*calc(x, y))
        assert abs(mx - x) < 1e-6 and abs(my - y) < 1e-6


def test_simulated_home_edges():
    async def go():
        p = Simulator(); content, mime = await p.map_image()
        assert mime == "image/svg+xml"
        g = read_svg(content)
        found, checked = frontiers(g)
        kinds = sorted(f["kind"] for f in found)
        assert checked and kinds == ["narrow", "target"]
        t = next(f for f in found if f["kind"] == "target")
        assert 6800 < t["center"][0] < 7100 and 3060 < t["center"][1] < 4120       # the end of the hall, robot mm
        x1, y1, x2, y2 = t["rect"]; assert x1 < 7000 < x2 and x2 > 7700            # the zone reaches into the unknown
        assert next(f for f in found if f["kind"] == "narrow")["width_m"] < 0.4
    asyncio.run(go())


def vector_svg(gap):
    walls = "M0 0h40v-30h-40z" if not gap else "M0 0h40v-30h-40v10m0 10v10"   # a 10-unit (50 cm) gap on the left
    return ('<svg viewBox="-5 -35 50 40"><g class="u"><path d="M0 0h40v-30h-40z"/></g>'
            '<g class="o"><path class="r0" d="M0 0h40v-30h-40z"/></g>'
            '<g class="f o s2"><path d="' + walls + '"/></g><use href="#c" x="20" y="-15"/></svg>')


def test_vector_map_gap_in_the_wall_is_an_edge():
    closed = read_svg(vector_svg(False)); assert closed.kind == "vector"
    assert [f for f in frontiers(closed)[0] if f["kind"] == "target"] == []
    found = [f for f in frontiers(read_svg(vector_svg(True)))[0] if f["kind"] == "target"]
    assert len(found) == 1 and found[0]["center"][0] < 300                        # the gap is on the left (x ≈ 0)


def test_unreadable_maps_are_said_not_guessed():
    with pytest.raises(MapFormat): read_svg(b"\x89PNG not an svg")
    p = Simulator()
    content = asyncio.run(p.map_image())[0]
    with pytest.raises(MapFormat, match="повёрнута"): read_svg(content, rotation=90)
    with pytest.raises(MapFormat): read_svg('<svg viewBox="0 0 10 10"><g class="x"></g></svg>')


# ------------------------------------------------------------------ the session
def test_waves_until_nothing_is_left(tmp_path):
    async def go():
        p, db, e, t = engine(tmp_path)
        p.controls.values["true_detect"] = True
        async with e.lock:
            await e.refresh(force=True); await e.refresh_map()
            s = await e.explore.start_locked(Start())
        assert s["phase"] == "run" and len(s["targets"]) == 1
        await ticks(e, p, t)
        last = e.explore.public()["last"]
        assert last["phase"] == "done" and p.revealed == ["pantry", "loggia"]
        assert [(x["status"], x["wave"]) for x in last["targets"]] == [("done", 1), ("done", 2)]
        assert "Кладовая" in last["result"] and "Щелей уже 40 см" in last["result"] and "Робот на станции" in last["result"]
        assert db.rows("SELECT id FROM map_plans WHERE id LIKE 'explore-%'")
        zones = [json.loads(r["args"]) for r in db.rows("SELECT args FROM commands WHERE action='zone' AND key LIKE 'explore-%'")]
        assert len(zones) == 2 and all(z["count"] == 1 for z in zones)
        extras = [json.loads(r["args"])["control"] for r in db.rows("SELECT args FROM commands WHERE action='extra'")]
        assert "true_detect" not in extras                      # safety is never touched
        assert p.state["power"] == "standard"                   # survey profile put back
        assert e.explore.summary() is None
        # nothing left: a second start is refused with the reason
        async with e.lock:
            await e.refresh(force=True)
            with pytest.raises(HTTPException) as ex: await e.explore.start_locked(Start())
        assert "нет открытых границ" in ex.value.detail and "щелей" in ex.value.detail
    asyncio.run(go())


def test_an_edge_that_does_not_move_is_left_after_two_visits(tmp_path):
    async def go():
        p, db, e, t = engine(tmp_path)
        p._reveal = lambda: None                                # a mirror: the lidar sees nothing new
        async with e.lock:
            await e.refresh(force=True); await e.explore.start_locked(Start())
        await ticks(e, p, t)
        last = e.explore.public()["last"]
        assert last["phase"] == "done" and last["visits"] == 2
        assert last["targets"][0]["status"] == "stuck" and "не растёт" in last["targets"][0]["note"]
    asyncio.run(go())


def test_visit_limit(tmp_path):
    async def go():
        p, db, e, t = engine(tmp_path)
        async with e.lock:
            await e.refresh(force=True); await e.explore.start_locked(Start(visits=1))
        await ticks(e, p, t)
        last = e.explore.public()["last"]
        assert last["visits"] == 1 and "предел разведки" in last["result"] and p.revealed == ["pantry"]
    asyncio.run(go())


def test_returning_after_a_zone_is_stopped_and_low_battery_charges_first(tmp_path):
    async def go():
        p, db, e, t = engine(tmp_path)
        async with e.lock:
            await e.refresh(force=True); s = await e.explore.start_locked(Start())
        # the real firmware drives home after a zone: Vacuum stops it there and goes on from that spot
        p.state.update(status="returning", completion="workComplete"); p.started = None
        s["run"]["seen"] = t[0]; e.explore._put("explore_session", s)
        async with e.lock:
            await e.refresh(force=True); await e.explore.tick_locked()
        assert any(r["key"].endswith("-stay-1") for r in db.rows("SELECT key FROM commands WHERE action='stop'"))
        assert e.explore.session()["phase"] == "settle"
        p.state.update(status="idle", battery=25)
        async with e.lock:
            await e.refresh(force=True); await e.explore.tick_locked()
        s = e.explore.session()
        assert s["phase"] == "charge" and db.rows("SELECT 1 FROM commands WHERE action='dock' AND key LIKE 'explore-%'")
        p.state.update(status="docked", battery=81, station="goCharging")
        async with e.lock:
            await e.refresh(force=True); await e.explore.tick_locked(); await e.explore.tick_locked()
        assert e.explore.session()["phase"] == "go"              # the station is still busy: wait, nothing sent
        assert e.explore.session()["targets"][0]["status"] == "queued"
        p.state.update(station="idle"); e.pending_start_until = 0  # hours later: charged, the old start long confirmed
        async with e.lock:
            await e.refresh(force=True); await e.explore.tick_locked()
        assert e.explore.session()["phase"] == "run" and e.explore.session()["visits"] == 2
    asyncio.run(go())


def test_a_person_always_wins(tmp_path):
    async def go():
        p, db, e, t = engine(tmp_path)
        async with e.lock:
            await e.refresh(force=True); await e.explore.start_locked(Start())
            with pytest.raises(HTTPException) as ex:
                await e.run_locked(Command(action="start", key="someone-start"))
            assert "разведка" in ex.value.detail
            with pytest.raises(HTTPException): await e.here.start_locked(e.here.settings())
            assert e.remote.blocked() == "идёт разведка территории" or e.remote.blocked()
            assert e.follow.busy()
            await e.run_locked(Command(action="stop", key="person-stop"))
            await e.explore.tick_locked()
        last = e.explore.public()["last"]
        assert last["phase"] == "cancelled" and "вами" in last["result"]
        assert p.state["power"] == "standard"                   # settings put back on a stop too
    asyncio.run(go())


def test_start_refusals(tmp_path):
    async def go():
        p, db, e, t = engine(tmp_path)
        p.state["battery"] = 35
        async with e.lock:
            await e.refresh(force=True)
            with pytest.raises(HTTPException, match="40"): await e.explore.start_locked(Start())
        p.state["battery"] = 90; p.state["status"] = "cleaning"
        async with e.lock:
            await e.refresh(force=True)
            with pytest.raises(HTTPException, match="уже убирает"): await e.explore.start_locked(Start())
        p.state["status"] = "docked"
        p.revealed = ["pantry", "loggia"]
        async with e.lock:
            await e.refresh(force=True)
            with pytest.raises(HTTPException, match="нет открытых границ"): await e.explore.start_locked(Start())
        assert not db.rows("SELECT 1 FROM commands WHERE key LIKE 'explore-%'")          # nothing was sent
    asyncio.run(go())


def test_api_look_start_cancel(c):
    r = c.post("/api/explore/look", headers=H).json()
    assert r["available"] and r["targets"] == 1 and r["narrow"] == 1 and r["preview"]["rows"]
    assert set("".join(r["preview"]["rows"])) <= set("0123")
    assert c.get("/api/state").json()["explore"] is None
    s = c.post("/api/explore/start", json={"visits": 5}, headers=H).json()["session"]
    assert s["active"] and s["limit"] == 5
    assert c.get("/api/state").json()["explore"]["active"]
    assert c.post("/api/explore/start", json={"visits": 5}, headers=H).status_code == 409
    assert c.post("/api/explore/start", json={"visits": 99}, headers=H).status_code == 422
    last = c.post("/api/explore/cancel", headers=H).json()["last"]
    assert last["phase"] == "cancelled"
    assert c.post("/api/explore/cancel", headers=H).status_code == 409


def test_an_old_work_complete_is_not_a_visit(tmp_path):
    async def go():
        p, db, e, t = engine(tmp_path)
        p.state["completion"] = "workComplete"                    # left over from yesterday's clean
        real = p.execute
        async def slow(action, args):                           # a robot that has not left its station yet
            if action == "zone": return {"accepted": True}
            return await real(action, args)
        p.execute = slow
        async with e.lock:
            await e.refresh(force=True); await e.explore.start_locked(Start())
        t[0] += 30
        async with e.lock:
            await e.refresh(force=True); await e.explore.tick_locked()
        assert e.explore.session()["phase"] == "run"            # not taken for a finished zone
        t[0] += 200
        async with e.lock:
            await e.refresh(force=True); await e.explore.tick_locked()
        s = e.explore.session() or e.explore.public()["last"]
        assert any("не начал поездку" in (x.get("note") or "") for x in s["targets"])
    asyncio.run(go())
