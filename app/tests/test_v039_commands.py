"""v0.39 command audit: what the robot really receives from missions, wash levels and the zone command."""
import asyncio
from types import SimpleNamespace
from vacuum import autotune
from vacuum.controls import direct_descriptor
from vacuum.mopcare import water_number, plan as mop_plan
from vacuum.providers import Simulator

T30_WATER = direct_descriptor("water_flow")          # ECOVACS customAmount 0-50, unreadable through HA


def test_low_water_is_never_dry_on_a_scale_that_starts_at_zero():
    # 0 on the T30 scale means «no water»: level 1 («низкая») must still be wet.
    assert [water_number(T30_WATER, l) for l in (1, 2, 3, 4)] == [12, 25, 38, 50]
    assert all(water_number(T30_WATER, l) > 0 for l in (1, 2, 3, 4))
    # A scale without a «dry» point keeps the old mapping: level 1 = its minimum, 4 = maximum.
    d = {"min": 1, "max": 4, "step": 1}
    assert [water_number(d, l) for l in (1, 2, 3, 4)] == [1, 2, 3, 4]
    rows = {k: c for k, _, c, _ in mop_plan("standard", {"water_flow": T30_WATER}, {})}
    assert rows["water"].args == {"control": "water_flow", "value": water_number(T30_WATER, 2)}


class FakeEngine:
    """Records what autotune would send; every command is accepted."""
    def __init__(self, ctl, caps):
        self.caps = caps; self.state = {"power": "normal", "power_options": ["quiet", "normal", "max", "max_plus"]}
        self.sent = []
        async def list_(): return list(ctl.values())
        self.p = SimpleNamespace(controls=SimpleNamespace(list=list_))
    async def run_locked(self, cmd, **kw):
        self.sent.append((cmd.action, cmd.args)); return {"status": "acknowledged"}


def ha_controls():
    work = {"key": "work_mode", "kind": "select", "status": "declared", "options": ["vacuum", "mop", "vacuum_and_mop", "mop_after_vacuum"], "value": "vacuum_and_mop"}
    boost = {"key": "carpet_boost", "kind": "switch", "status": "declared", "value": True}
    edge = {**direct_descriptor("mop_expand")}            # sent as a command, its value never read back
    return {"water_flow": T30_WATER, "work_mode": work, "carpet_boost": boost, "mop_expand": edge}


def test_survey_does_not_leave_the_water_at_zero_when_it_cannot_be_read_back():
    e = FakeEngine(ha_controls(), {"power": "declared", "extra": "declared"})
    memory = {}
    done, skipped = asyncio.run(autotune.apply(e, {"survey": True}, "k", memory))
    assert ("extra", {"control": "work_mode", "value": "vacuum"}) in e.sent     # mops out of use
    assert ("power", {"value": "quiet"}) in e.sent
    assert not any(a == "extra" and x["control"] == "water_flow" for a, x in e.sent)
    assert any("подача воды 0" in s and "не нужна" in s for s in skipped)
    e.sent.clear()
    done, skipped = asyncio.run(autotune.restore(e, memory, "r"))
    assert ("extra", {"control": "work_mode", "value": "vacuum_and_mop"}) in e.sent
    assert ("power", {"value": "normal"}) in e.sent and ("extra", {"control": "carpet_boost", "value": True}) in e.sent


def test_without_a_work_mode_the_survey_still_dries_and_says_it_cannot_put_it_back():
    ctl = ha_controls(); ctl.pop("work_mode")
    e = FakeEngine(ctl, {"extra": "declared"})
    memory = {}
    asyncio.run(autotune.apply(e, {"survey": True}, "k", memory))
    assert ("extra", {"control": "water_flow", "value": 0}) in e.sent
    done, skipped = asyncio.run(autotune.restore(e, memory, "r"))
    text = autotune.text(done, skipped, "Возвращено")
    assert "Не возвращено: подача воды" in text.lower() or "Не возвращено: расход воды" in text


def test_unreadable_settings_changed_by_a_mission_are_reported_not_silently_kept():
    e = FakeEngine(ha_controls(), {"extra": "declared"})
    memory = {}
    asyncio.run(autotune.apply(e, {"edge": True, "mode": 2}, "k", memory))
    assert ("extra", {"control": "mop_expand", "value": True}) in e.sent
    done, skipped = asyncio.run(autotune.restore(e, memory, "r"))
    text = autotune.text(done, skipped, "Возвращено")
    assert "Возвращено: режим работы" in text and "Не возвращено: моп у плинтусов — робот не сообщает" in text


def test_a_retried_stage_whose_command_the_robot_already_confirmed_moves_on(tmp_path):
    from vacuum import missions as ms
    from vacuum.app import Store, Engine
    p = Simulator(); db = Store(str(tmp_path / "db"), p.name); e = Engine(p, db)
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=e)))
    async def go():
        m = await ms.create(ms.MissionSpec(name="a", scope="all", strategy="dry", passes=1, dock=False), req)
        cmd = [s["kind"] for s in m["stages"]].index("command")
        for i in range(cmd + 1):
            m = await ms.advance(m["id"], ms.Advance(step=i, confirm=True), req)
        assert m["step"] == cmd + 1
        # The robot's state confirmed the start; then a crash lost the saved progress.
        db.write("UPDATE commands SET status='verified' WHERE key=?", (f"ms-{m['id']}-{cmd}",))
        db.write("UPDATE missions SET step=? WHERE id=?", (cmd, m["id"]))
        r = await ms.advance(m["id"], ms.Advance(step=cmd, confirm=True), req)
        assert r["step"] == cmd + 1 and r["status"] == "ready" and "повторной отправки нет" in r["history"][-1]["detail"]
        assert len(db.rows("SELECT * FROM commands WHERE action='start'")) == 1
    asyncio.run(go())
