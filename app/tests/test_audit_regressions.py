"""Regression checks for cancelled timers and low-resolution Windows clocks."""
from datetime import datetime, timezone
import importlib
import pytest

H = {"X-Vacuum-Client":"1"}
NOW = datetime(2026,12,17,7,0,15,tzinfo=timezone.utc)

def create(c, name, at):
    r=c.post("/api/schedules",headers=H,json={"name":name,"at":at})
    assert r.status_code==200
    return "/api/schedules/"+r.json()["id"]

@pytest.mark.parametrize("operation",["delete","disable","reactivate","keep","unrelated"])
def test_cancel_pending_start(c,operation,monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            return NOW.replace(hour=6).astimezone(tz)
    monkeypatch.setattr(importlib.import_module("vacuum.app"),"datetime",Clock)
    e=c.app.state.engine
    c.get("/api/state")
    assert c.put("/api/quiet-hours",headers=H,json={"enabled":True,"defer":True}).is_success
    path=create(c,"Morning","07:00")
    c.portal.call(e.tick_schedules,NOW)
    assert c.portal.call(e.db.rows,"SELECT 1 FROM metadata WHERE key='quiet_deferred'")
    if operation=="delete":
        assert c.delete(path,headers=H).is_success
    if operation in ("disable","reactivate"):
        assert c.patch(path,headers=H,json={"enabled":False}).is_success
    if operation=="reactivate":
        assert c.patch(path,headers=H,json={"enabled":True}).is_success
    if operation=="unrelated":
        assert c.delete(create(c,"Other","15:00"),headers=H).is_success
    for minute in (1,2):
        c.portal.call(e.run_deferred,NOW.replace(hour=8,minute=minute))
    assert [x["action"] for x in c.get("/api/history").json()["commands"]]==(["start"] if operation in ("keep","unrelated") else [])

def test_new_schedule_waits_for_next_day(c,monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            return NOW.astimezone(tz)
    monkeypatch.setattr(importlib.import_module("vacuum.app"),"datetime",Clock)
    c.get("/api/state")
    e=c.app.state.engine
    create(c,"Morning","07:00")
    c.portal.call(e.tick_schedules,NOW)
    assert not c.get("/api/history").json()["commands"]
    c.portal.call(e.tick_schedules,NOW.replace(day=18))
    assert len(c.get("/api/history").json()["commands"])==1

def test_old_room_preview_rejected(c):
    c.get("/api/state")
    data={"key":"room-preview-1234","action":"rooms","args":{"rooms":["kitchen"],"mode":2,"revision":"old"}}
    response=c.post("/api/commands",headers=H,json=data)
    assert response.status_code==409
    assert c.get("/api/state").json()["state"]["status"]=="docked"


def test_newly_mapped_room_can_be_cleaned(c):
    c.get("/api/state")
    provider=c.app.state.engine.p
    def extend():
        provider.run_away="outside"
        provider._finish_away(0)
        provider.place("dock")
    c.portal.call(extend)
    m=c.get("/api/map").json()
    assert any(r["id"]=="annex" for r in m["rooms"])
    data={"key":"new-room-preview-001","action":"rooms","args":{"rooms":["annex"],"revision":m["revision"]}}
    assert c.post("/api/commands",headers=H,json=data).json()["status"]=="acknowledged"
    assert c.get("/api/state").json()["state"]["status"]=="cleaning"


def test_identical_clock_tracks(c,monkeypatch):
    e=c.app.state.engine
    monkeypatch.setattr("time.time_ns",lambda:1234)
    def record():
        for _ in range(2):
            e.coverage.open({"frame":"sim_mm"},0)
            e.coverage.run=None
        return e.db.rows("SELECT id FROM pose_runs")
    assert len(c.portal.call(record))==2

@pytest.mark.parametrize("operation",["missing","disabled","old_reactivated","bad_time","future"])
def test_stale_deferred_never_dispatches(c,operation):
    import json
    e=c.app.state.engine
    c.get("/api/state")
    key=create(c,"Old","02:10").split("/")[-1]
    if operation=="missing":
        key="missing"
    if operation in ("disabled","old_reactivated"):
        assert c.patch("/api/schedules/"+key,headers=H,json={"enabled":False}).is_success
    at={"future":NOW.replace(hour=10),"bad_time":NOW.replace(tzinfo=None)}.get(operation,NOW)
    c.portal.call(e.db.write,"INSERT OR REPLACE INTO metadata VALUES('quiet_deferred',?)",
                  (json.dumps({"id":key,"at":at.isoformat()}),))
    if operation=="old_reactivated":
        assert c.patch("/api/schedules/"+key,headers=H,json={"enabled":True}).is_success
    c.portal.call(e.run_deferred,NOW.replace(hour=8))
    assert not c.get("/api/history").json()["commands"]
    assert not c.portal.call(e.db.rows,"SELECT 1 FROM metadata WHERE key='quiet_deferred'")
