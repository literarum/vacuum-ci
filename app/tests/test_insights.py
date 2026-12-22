"""SYS-04 sessions, ST-07 charging forecast, ST-08 station analytics (derived, labelled, no invention)."""
import json
from datetime import datetime, timedelta, timezone
from vacuum.insights import sessions, charging, station_stats

T0=datetime(2026,12,1,9,0,tzinfo=timezone.utc)
H={"X-Vacuum-Client":"1"}

def row(minutes,**state):
    return {"at":(T0+timedelta(minutes=minutes)).isoformat(),"data":json.dumps(state)}

def test_session_is_reconstructed_from_telemetry():
    rows=[row(0,status="docked",battery=100),row(1,status="cleaning",battery=99,area=0,seconds=0),
          row(10,status="cleaning",battery=93,area=8.5,seconds=540),row(20,status="returning",battery=88,area=14.2,seconds=1140),
          row(22,status="docked",battery=88)]
    r=sessions(rows,now=T0+timedelta(hours=1))
    s=r["sessions"][0]
    assert r["basis"]=="telemetry" and r["total"]==1
    assert s["id"]=="s-20261201T090100Z" and s["started"].endswith("+00:00")
    assert s["end_reason"]=="finished" and s["duration_seconds"]==21*60
    assert s["area_m2"]==14.2 and s["battery_used"]==11 and s["observations"]==3

def test_session_gap_is_not_invented_as_finished():
    rows=[row(0,status="cleaning",battery=90),row(5,status="cleaning",battery=88),row(120,status="docked",battery=60)]
    s=sessions(rows,now=T0+timedelta(hours=3))["sessions"]
    assert s[0]["end_reason"]=="gap" and s[0]["ended"] is None

def test_unknown_values_stay_unknown():
    s=sessions([row(0,status="cleaning"),row(1,status="idle")],now=T0)["sessions"][0]
    assert s["area_m2"] is None and s["battery_used"] is None and s["robot_seconds"] is None

def test_error_and_ongoing_sessions():
    r=sessions([row(0,status="cleaning",battery=80),row(3,status="error",battery=79),row(10,status="cleaning",battery=79)],now=T0+timedelta(minutes=12))
    assert [s["end_reason"] for s in r["sessions"]]==["ongoing","error"] and r["summary"]["errors"]==1

def test_charging_forecast_uses_measured_rate():
    rows=[row(0,status="docked",battery=40),row(10,status="docked",battery=45),row(20,status="docked",battery=50)]
    c=charging(rows,now=T0+timedelta(minutes=21))
    assert c["available"] and c["estimate"] and c["basis"]=="measured_rate"
    assert c["rate_per_hour"]==30 and c["minutes_to_full"]==100

def test_charging_forecast_refuses_without_data():
    assert charging([],now=T0)["available"] is False
    c=charging([row(0,status="docked",battery=50),row(1,status="docked",battery=50)],now=T0+timedelta(minutes=2))
    assert c["available"] is False and c["reason"]=="not_enough_charging_data"
    # A drop resets the run: the robot left the dock in between.
    c=charging([row(0,status="docked",battery=40),row(10,status="docked",battery=60),row(11,status="docked",battery=30),row(12,status="docked",battery=31)],now=T0+timedelta(minutes=13))
    assert c["available"] is False

def test_station_stats_counts_durations_and_flags():
    ops=[{"action":"wash","status":"ended","started":"2026-12-01T09:00:00+00:00","updated":"2026-12-01T09:05:00+00:00"},
         {"action":"wash","status":"uncertain","started":"2026-12-01T10:00:00+00:00","updated":"2026-12-01T10:02:00+00:00"},
         {"action":"wash","status":"rejected","started":"2026-12-01T11:00:00+00:00","updated":"2026-12-01T11:00:00+00:00"},
         {"action":"empty","status":"ended","started":"2026-12-01T08:00:00+00:00","updated":"2026-12-01T08:00:40+00:00"}]
    r=station_stats(ops)
    wash=next(a for a in r["actions"] if a["action"]=="wash")
    assert r["basis"]=="local_ledger" and r["total"]==4
    assert wash["total"]==3 and wash["median_seconds"]==300 and wash["repeated_uncertain"]
    empty=next(a for a in r["actions"] if a["action"]=="empty")
    assert empty["median_seconds"]==40 and not empty["repeated_uncertain"]

def test_insight_endpoints(c):
    for path in ("/api/analytics/sessions","/api/analytics/charging","/api/station/analytics"):
        r=c.get(path); assert r.status_code==200, path
    assert c.get("/api/analytics/charging").json()["estimate"] is True

def test_return_to_dock_alone_is_not_a_session():
    r=sessions([row(0,status="idle",battery=80),row(1,status="returning",battery=80),row(3,status="docked",battery=80)],now=T0+timedelta(minutes=5))
    assert r["total"]==0

def test_insight_endpoints_require_login(tmp_path):
    from fastapi.testclient import TestClient
    from vacuum.app import create_app
    from vacuum.providers import Simulator
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="a"*16,background=False)) as c:
        for path in ("/api/analytics/sessions","/api/analytics/charging","/api/station/analytics"):
            assert c.get(path).status_code==401, path
