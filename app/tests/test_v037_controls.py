"""v0.37: ECOVACS settings Home Assistant has no entity for (water, scrubbing, mop rinsing, drying),
sent as ECOVACS JSON commands through vacuum.send_command; manual drive acts."""
import asyncio, pytest
from vacuum.controls import HAControls, DIRECT, ControlRejected

class FakeHA:
    def __init__(self, components=("ecovacs","vacuum")):
        self.components=list(components); self.calls=[]
    async def _call(self, method, path, **kw):
        if path=="/api/config": return {"components":self.components}
        raise AssertionError(path)
    async def raw(self, command, params=None): self.calls.append((command, params))

def run(c): return asyncio.run(c)

def test_direct_settings_send_the_t30c_commands():
    ha=FakeHA(); c=HAControls(ha,{})
    rows=run(c.list()); keys={r["key"] for r in rows}
    assert {"water_flow","scrub_mode","mop_wash_mode","wash_interval","drying_duration"}<=keys
    assert all(r["status"]=="command" for r in rows)
    for key,value in (("water_flow",30),("scrub_mode","deep"),("mop_wash_mode","deep"),("wash_interval","10"),("wash_interval","by_room"),
                      ("drying_duration","180"),("dust_power","quiet"),("mop_expand",True),("carpet_first",False)):
        run(c.execute(key,value))
    assert ha.calls==[("setWaterInfo",{"customAmount":30}),("setWaterInfo",{"sweepType":2}),("setWashInfo",{"mode":2}),
                      ("setWashInfo",{"wiseMode":0,"interval":10}),("setWashInfo",{"wiseMode":1}),("setDryingDuration",{"duration":180}),
                      ("setAutoEmpty",{"intensity":0,"enable":1}),("setMopExpandState",{"enable":1}),("setSwitchState",{"carpetCleaningFirst":0})]
    assert {r["key"]:r.get("value") for r in run(c.list())}["water_flow"]==30      # last sent value is shown

def test_direct_settings_validate_and_need_the_ecovacs_integration():
    c=HAControls(FakeHA(),{})
    for key,value in (("water_flow",51),("water_flow",2.5),("scrub_mode","max"),("wash_interval","0"),("wash_interval","61"),("mop_expand","yes")):
        with pytest.raises(ControlRejected): run(c.execute(key,value))
    other=HAControls(FakeHA(components=("roborock",)),{})
    assert run(other.list())==[]
    with pytest.raises(ControlRejected): run(other.execute("water_flow",10))

def test_every_direct_setting_has_a_label_and_a_builder():
    for key,(label,kind,meta,build) in DIRECT.items():
        assert label and kind in ("number","select","switch")
        sample={"number":meta.get("min",0),"switch":True,"select":(meta.get("options") or [None])[0]}[kind]
        command,params=build(sample); assert command.startswith("set") and isinstance(params,dict)
