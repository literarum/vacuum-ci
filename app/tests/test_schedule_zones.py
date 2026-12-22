import asyncio
import json
from datetime import datetime, timezone
from fastapi.testclient import TestClient
from vacuum.app import create_app, Engine, Store
from vacuum.providers import Simulator

H={"X-Vacuum-Client":"1"}

def test_schedule_zone_and_toggle(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        spec={"name":"Weekday","at":"08:30","timezone":"Europe/London","weekdays":[0,2,4]}
        url="/api/schedules"
        for invalid in [{"timezone":"Not/AZone"},{"weekdays":[]},{"weekdays":[True]},{"weekdays":[7]},{"weekdays":[1,1]}]:
            assert c.post(url,headers=H,json={**spec,**invalid}).status_code==422
        id=c.post(url,headers=H,json=spec).json()["id"]
        row=c.get(url).json()[0]
        assert row["timezone"]=="Europe/London" and row["weekdays"]==[0,2,4]
        assert c.patch(url+"/"+id,headers=H,json={"enabled":False}).status_code==200
        assert not c.get(url).json()[0]["enabled"]
        assert c.patch(url+"/"+id,headers=H,json={"enabled":True}).status_code==200
        assert c.get(url).json()[0]["enabled"]
        assert c.delete(url+"/"+id,headers=H).status_code==200
        assert not c.get(url).json()

def test_legacy_utc(tmp_path):
    db=Store(str(tmp_path/"db"),"simulator")
    db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("legacy","Old","09:30",50,1))
    assert db.schedules()[0]["timezone"]=="UTC" and db.schedules()[0]["weekdays"]==list(range(7))
    db.db.close()

def test_dst_repeated_hour_once(tmp_path):
    async def go():
        db=Store(str(tmp_path/"db"),"simulator");e=Engine(Simulator(),db)
        db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("dst","DST","01:30",20,1))
        db.write("INSERT INTO schedule_options VALUES(?,?,?)",("dst","Europe/London",json.dumps([6])))
        await e.refresh(force=True)
        # UK fall-back 2026-10-25: 01:30 local occurs at 00:30 and 01:30 UTC.
        await e.tick_schedules(datetime(2026,10,25,0,30,tzinfo=timezone.utc))
        await e.tick_schedules(datetime(2026,10,25,1,30,tzinfo=timezone.utc))
        assert len(db.rows("SELECT * FROM commands"))==1
        assert db.schedules()[0]["last_day"]=="2026-10-25"
        db.db.close()
    asyncio.run(go())

def test_dst_skipped_hour_and_weekday(tmp_path):
    async def go():
        db=Store(str(tmp_path/"db"),"simulator");e=Engine(Simulator(),db)
        db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("dst","DST","01:30",20,1))
        db.write("INSERT INTO schedule_options VALUES(?,?,?)",("dst","Europe/London",json.dumps([6])))
        await e.refresh(force=True)
        # Sunday spring-forward skips 01:30 local.
        for h in [0,1,2]:
            await e.tick_schedules(datetime(2026,3,29,h,30,tzinfo=timezone.utc))
        # Monday 01:30 local, wrong weekday.
        await e.tick_schedules(datetime(2026,3,30,0,30,tzinfo=timezone.utc))
        assert not db.rows("SELECT * FROM commands")
        assert db.schedules()[0]["last_day"] is None
        db.db.close()
    asyncio.run(go())

def test_disabled_schedule_no_command(tmp_path):
    async def go():
        db=Store(str(tmp_path/"db"),"simulator");e=Engine(Simulator(),db)
        db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("disabled","Disabled","09:30",20,0))
        await e.refresh(force=True);await e.tick_schedules(datetime(2026,11,28,9,30,tzinfo=timezone.utc))
        assert not db.rows("SELECT * FROM commands")
        db.db.close()
    asyncio.run(go())
