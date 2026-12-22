"""Floor washing quality profiles and extra mop rinses after a wet clean (v0.31)."""
import time
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator
from vacuum import mopcare
from vacuum.mopcare import pick_option

H={"X-Vacuum-Client":"1"}

class FastStation(Simulator):
    """Station work ends one read after it is seen (the real simulator takes 8 s)."""
    def __init__(self):
        super().__init__(); self.calls=[]; self.busy_reads=0
    async def execute(self,action,args):
        self.calls.append(action); return await super().execute(action,args)
    async def read(self):
        if self.state["station"] in ("washing","drying","emptying"):
            self.busy_reads+=1
            if self.busy_reads>1: self.state["station"]="idle"; self.busy_reads=0
        return await super().read()

@pytest.fixture
def c(tmp_path,monkeypatch):
    monkeypatch.setattr(mopcare.Rinser,"POLL",0.02)
    with TestClient(create_app(FastStation(),str(tmp_path/"db"),token="",background=False)) as client:
        client.get("/api/state"); yield client

def test_options_are_ranked_from_gentle_to_strong():
    opts=["low","medium","high","ultrahigh"]
    assert pick_option(opts,2)=="ultrahigh" and pick_option(opts,1)=="high" and pick_option(opts,0)=="low"
    assert pick_option(["deep","standard"],0)=="standard" and pick_option(["deep","standard"],2)=="deep"
    assert pick_option(["quick","standard","intensive","deep"],1)=="intensive"

def test_profiles_list_what_this_connection_can_set(c):
    r=c.get("/api/mop-care").json()
    assert [p["id"] for p in r["profiles"]]==["standard","thorough","max"] and r["profile"] is None
    mx=next(p for p in r["profiles"] if p["id"]=="max")
    assert all(i["available"] for i in mx["items"])
    assert {i["key"]:i["value"] for i in mx["items"]}["rinse_after"]=="2 раза + сушка"

def test_max_profile_sets_every_supported_setting(c):
    r=c.post("/api/mop-care",json={"profile":"max","key":"mopcare-test-1"},headers=H)
    assert r.status_code==200, r.text
    assert {x["status"] for x in r.json()["results"]}<={"applied","saved"}, r.json()
    ctl={x["key"]:x.get("value") for x in c.get("/api/controls").json()}
    assert ctl["scrub_mode"]=="deep" and ctl["mop_wash_mode"]=="deep" and ctl["hot_water_wash"] is True
    assert ctl["wash_interval"]==5 and ctl["clean_count"]==2
    assert c.get("/api/state").json()["state"]["water"]==4
    assert c.get("/api/mop-care").json()["profile"]=="max"
    # Back to ordinary: rinse after cleaning is switched off again.
    c.post("/api/mop-care",json={"profile":"standard","key":"mopcare-test-2"},headers=H)
    ctl={x["key"]:x.get("value") for x in c.get("/api/controls").json()}
    assert ctl["scrub_mode"]=="standard" and ctl["hot_water_wash"] is False and c.get("/api/mop-care").json()["rinse_after"]==0

def test_settings_are_not_changed_while_cleaning(c):
    c.post("/api/commands",json={"action":"start","args":{},"key":"mopcare-start-1"},headers=H)
    r=c.post("/api/mop-care",json={"profile":"max","key":"mopcare-test-3"},headers=H)
    assert r.status_code==409

def wait(c,cond,seconds=5):
    t=time.monotonic()
    while time.monotonic()-t<seconds:
        c.portal.call(c.app.state.engine.refresh,True)
        if cond(): return True
        time.sleep(0.03)
    return False

def test_after_a_wet_clean_the_mops_are_rinsed_twice_then_dried(c):
    e=c.app.state.engine; sim=e.p
    c.post("/api/mop-care",json={"profile":"max","key":"mopcare-test-4"},headers=H)
    assert c.post("/api/commands",json={"action":"start","args":{"mode":0},"key":"mopcare-start-2"},headers=H).json()["status"]=="acknowledged"
    sim.calls.clear()
    sim.state["area"]=sim.target            # cleaning finishes at the next read
    assert wait(c,lambda:(e.mopcare.status() or {}).get("status")=="done"), e.mopcare.status()
    assert sim.calls==["wash","wash","dry"], sim.calls
    assert e.mopcare.status()["done"]==2

def test_vacuum_only_clean_is_not_followed_by_a_rinse(c):
    e=c.app.state.engine; sim=e.p
    c.post("/api/mop-care",json={"profile":"max","key":"mopcare-test-5"},headers=H)
    c.post("/api/commands",json={"action":"start","args":{"mode":1},"key":"mopcare-start-3"},headers=H)
    sim.calls.clear(); sim.state["area"]=sim.target
    wait(c,lambda:False,seconds=0.5)
    assert e.mopcare.status() is None and sim.calls==[]

def test_manual_rinse_and_cancel(c):
    e=c.app.state.engine; sim=e.p
    r=c.post("/api/mop-care/rinse",json={"cycles":1},headers=H)
    assert r.status_code==200
    assert wait(c,lambda:(e.mopcare.status() or {}).get("status")=="done")
    assert sim.calls[:1]==["wash"]
    assert c.post("/api/mop-care/rinse",json={"cycles":11},headers=H).status_code==422   # v0.42: up to 10

def test_the_stations_own_drying_is_never_interrupted(c,monkeypatch):
    monkeypatch.setattr(mopcare.Rinser,"SETTLE",0.2)
    e=c.app.state.engine; sim=e.p
    sim.state["station"]="drying"; sim.busy_reads=-10**9      # stays drying
    c.post("/api/mop-care/rinse",json={"cycles":2},headers=H)
    assert wait(c,lambda:(e.mopcare.status() or {}).get("status")=="skipped")
    assert "wash" not in sim.calls
