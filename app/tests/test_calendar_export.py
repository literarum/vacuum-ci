from datetime import datetime, timezone
import re
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator

H={"X-Vacuum-Client":"1"}
URL="/api/schedules.ics"


def test_calendar_snapshot(c):
    assert c.get(URL).status_code==200
    assert "BEGIN:VEVENT" not in c.get(URL).text
    name="Уборка"*7+", кухня; зал\\пол\r\nATTENDEE:untrusted"
    for enabled in (True,False):
        res=c.post("/api/schedules",headers=H,json={
            "name":name if enabled else "DISABLED","enabled":enabled,"at":"02:00"})
        assert res.is_success
    assert c.put("/api/quiet-hours",headers=H,json={"enabled":True}).is_success
    before=c.get("/api/schedules").json()
    response=c.get(URL)
    assert response.headers["content-type"].startswith("text/calendar")
    assert "attachment" in response.headers["content-disposition"]
    assert "no-store" in response.headers["cache-control"]
    assert max(map(len,response.content.split(b"\r\n")))<=75
    text=response.text.replace("\r\n ","")
    assert "DISABLED" not in text and "\r\nATTENDEE:" not in text
    assert r"\, кухня\; зал\\пол\nATTENDEE:untrusted" in text
    assert "Тихие часы" in text
    ids=re.findall(r"UID:(.+)",text)
    assert len(set(ids))==len(ids)==28
    assert ids==re.findall(r"UID:(.+)",c.get(URL).text.replace("\r\n ",""))
    assert before==c.get("/api/schedules").json()


def test_calendar_requires_session(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="x"*20,background=False)) as client:
        assert client.get(URL).status_code==401


def test_timezone_transition(c):
    from vacuum.calendar_export import render
    from vacuum.quiet import Quiet
    row=dict(id="abc",enabled=True,name="Утро",at="02:30",timezone="Europe/Berlin",
             weekdays=[6],min_battery=40,last_day=None)
    march=render([row],Quiet(),datetime(2026,3,15,tzinfo=timezone.utc))
    assert "DTSTART:20260322T013000Z" in march
    assert "DTSTART:20260329" not in march
    assert "DTSTART:20260405T003000Z" in march
    october=render([row],Quiet(),datetime(2026,10,24,tzinfo=timezone.utc))
    assert october.count("DTSTART:20261025")==1 and "DTSTART:20261025T003000Z" in october
