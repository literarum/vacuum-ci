"""v0.54: reading answers at the same time, journal codes and what reaches notifications."""
import asyncio

from fastapi.testclient import TestClient
from vacuum import webhook
from vacuum.app import create_app
from vacuum.eventcodes import code
from vacuum.providers import Simulator

H = {"x-vacuum-client": "1"}


def test_an_exchange_that_ends_does_not_switch_the_log_off_under_the_next_one(tmp_path):
    class Slow(Simulator):
        async def set_log_level(self, logger, level):
            # The later «debug» is quick, the earlier «warning» is slow: they used to arrive swapped.
            await asyncio.sleep(.05 if level == "warning" else 0)
            return await super().set_log_level(logger, level)

    with TestClient(create_app(Slow(), str(tmp_path / "db"), token="", background=False)) as c:
        f = c.app.state.engine.firmware; seen = []

        async def one(delay, hold):
            await asyncio.sleep(delay)
            async with f.session():
                await asyncio.sleep(hold); seen.append(f.e.p.log_level)

        async def go(): await asyncio.gather(one(0, .02), one(.03, .1))
        c.portal.call(go)
        assert seen == ["debug", "debug"] and f.e.p.log_level != "debug" and f.depth == 0


def test_new_events_have_codes():
    assert code("plan", {"result": "Пропущено: дома кто-то есть"}) == "plan.skipped"
    assert code("plan", {"result": "Отложено: робот занят. Попробую ещё через 15 минут"}) == "plan.waiting"
    assert code("plan", {"result": "Не выполнено: робот не принял команду"}) == "plan.rejected"
    assert code("plan", {"result": "Запущено: Весь дом"}) == "plan.started"
    assert code("presence", {"result": "Все ушли"}) == "presence.away"
    assert code("cleaning_job", {"result": "Уборка закончена"}) == "cleaning_job.ended"


def test_only_problems_still_tells_of_a_plan_that_did_not_clean():
    assert "plan" in webhook.SENT and "cleaning_job" in webhook.SENT
    assert webhook.important("plan", {"result": "Пропущено: дома кто-то есть"}) and webhook.important("plan", {"result": "Напоминание"})
    assert not webhook.important("plan", {"result": "Запущено: Весь дом"}) and not webhook.important("cleaning_job", {"result": "Уборка закончена"})


def test_a_one_tap_clean_names_its_rooms(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        rooms = c.get("/api/map").json()["rooms"][:2]
        assert c.get("/api/state").json()["cleaning_rooms"] is None
        r = c.post("/api/commands", headers=H, json={"action": "rooms", "args": {"rooms": [rooms[0]["id"]]}, "key": "one-tap-rooms"}); assert r.status_code == 200, r.text
        assert c.get("/api/state").json()["cleaning_rooms"] == {"rooms": [rooms[0]["name"]], "room": rooms[0]["name"]}


def test_stop_before_the_robot_moved_does_not_wait_for_a_change(tmp_path):
    with TestClient(create_app(Simulator(), str(tmp_path / "db"), token="", background=False)) as c:
        r = c.post("/api/commands", headers=H, json={"action": "stop", "args": {}, "key": "stop-at-rest"}); assert r.status_code == 200, r.text
        assert c.get("/api/state").json()["confirming_action"] is None
        assert next(x for x in c.get("/api/history").json()["commands"] if x["key"] == "stop-at-rest")["status"] == "verified"
        # A start whose result is unknown may still set the robot moving: then the stop is watched as before.
        import time
        c.app.state.engine.pending_start_until = time.monotonic() + 60
        c.post("/api/commands", headers=H, json={"action": "stop", "args": {}, "key": "stop-unresolved"})
        assert c.get("/api/state").json()["confirming_action"] == "stop"
