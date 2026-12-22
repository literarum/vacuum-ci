"""Quiet hours (ST-07): local windows in which Vacuum itself starts nothing automatically.

This is a Vacuum-side guard, not a station/firmware "do not disturb":
- schedules and automation rules that would start a cleaning inside a window are skipped
  and logged; "notify" rules are muted too;
- optionally a skipped schedule start is deferred and runs once the window ends (same day,
  same safety checks);
- anything started by a person (commands, programs, missions) is never blocked or interrupted.
Several windows, each with its own weekdays; a window crossing midnight belongs to the day it
starts on. start == end means the whole day."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

router=APIRouter(prefix="/api/quiet-hours")
HHMM=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"
ALL=list(range(7))

class Window(BaseModel):
    model_config=ConfigDict(extra="forbid")
    start:str=Field(default="22:00",pattern=HHMM)
    end:str=Field(default="08:00",pattern=HHMM)
    weekdays:list[int]=Field(default_factory=lambda:list(ALL),min_length=1,max_length=7)
    @field_validator("weekdays")
    @classmethod
    def days(cls,v):
        if any(type(d) is not int or not 0<=d<=6 for d in v): raise ValueError("Weekdays must be 0..6")
        return sorted(set(v))

class Quiet(BaseModel):
    model_config=ConfigDict(extra="forbid")
    enabled:bool=False
    windows:list[Window]=Field(default_factory=lambda:[Window()],max_length=8)
    timezone:str=Field(default="UTC",min_length=1,max_length=100)
    defer:bool=False
    # Legacy single window (v0.19): accepted on input, mirrored on output.
    start:str|None=Field(default=None,pattern=HHMM)
    end:str|None=Field(default=None,pattern=HHMM)
    @field_validator("timezone")
    @classmethod
    def zone(cls,v):
        try: ZoneInfo(v)
        except (ValueError,ZoneInfoNotFoundError): raise ValueError("Unknown timezone") from None
        return v
    @model_validator(mode="after")
    def legacy(self):
        if self.start and self.end and "windows" not in self.model_fields_set:
            self.windows=[Window(start=self.start,end=self.end)]
        if self.enabled and not self.windows: raise ValueError("Add at least one quiet window")
        self.start=self.windows[0].start if self.windows else None
        self.end=self.windows[0].end if self.windows else None
        return self

def settings(db):
    rows=db.rows("SELECT value FROM metadata WHERE key='quiet_hours'")
    try: return Quiet.model_validate(json.loads(rows[0]["value"])) if rows else Quiet()
    except (ValueError,TypeError): return Quiet()   # damaged value: fail open to "off", never crash ticks

def _in_window(w,local):
    t=local.strftime("%H:%M"); day=local.weekday(); prev=(day-1)%7
    if w.start==w.end: return day in w.weekdays
    if w.start<w.end: return day in w.weekdays and w.start<=t<w.end
    return (day in w.weekdays and t>=w.start) or (prev in w.weekdays and t<w.end)

def window_at(q:Quiet,now:datetime):
    if not q.enabled: return None
    local=now.astimezone(ZoneInfo(q.timezone))
    return next((w for w in q.windows if _in_window(w,local)),None)

def inside(q:Quiet,now:datetime):
    return window_at(q,now) is not None

def ends_at(q:Quiet,now:datetime):
    """When automatic starts are allowed again (minute resolution, at most 8 days ahead)."""
    t=now.replace(second=0,microsecond=0)
    for _ in range(8*24*60):
        if not inside(q,t): return t
        t+=timedelta(minutes=1)
    return None

def active(db,now=None):
    return inside(settings(db),now or datetime.now(timezone.utc))

def blocked_runs(db,at,tz,weekdays,now=None,days=7):
    """How many of the next `days` days a schedule at local `at` would fall into quiet hours."""
    q=settings(db)
    if not q.enabled: return 0
    now=now or datetime.now(timezone.utc)
    try: zone=ZoneInfo(tz)
    except (ValueError,ZoneInfoNotFoundError): return 0
    h,m=map(int,at.split(":")); count=0
    for i in range(days):
        d=(now.astimezone(zone)+timedelta(days=i)).date()
        if d.weekday() not in weekdays: continue
        moment=datetime(d.year,d.month,d.day,h,m,tzinfo=zone)
        if inside(q,moment): count+=1
    return count

def public(q:Quiet,now=None):
    now=now or datetime.now(timezone.utc)
    on=inside(q,now); end=ends_at(q,now) if on else None
    return {**q.model_dump(),"active":on,"until":end.astimezone(ZoneInfo(q.timezone)).strftime("%H:%M") if end else None}

@router.get("")
async def get_quiet(req:Request):
    return public(settings(req.app.state.engine.db))

@router.put("")
async def put_quiet(q:Quiet,req:Request):
    e=req.app.state.engine
    e.db.write("INSERT OR REPLACE INTO metadata VALUES('quiet_hours',?)",(q.model_dump_json(exclude={"start","end"}),))
    text=", ".join(w.start+"–"+w.end for w in q.windows)
    e.db.event("settings",{"result":("Тихие часы включены: "+text+(" · запуск после окончания" if q.defer else "")) if q.enabled else "Тихие часы выключены"})
    if not q.enabled or not q.defer: e.db.write("DELETE FROM metadata WHERE key='quiet_deferred'")
    return public(q)

# ---- deferred schedule start ---------------------------------------------------------------
DEFER_HOURS=12

def defer(db,schedule,now):
    """Remember one skipped schedule start; a newer one replaces the older one."""
    db.write("INSERT OR REPLACE INTO metadata VALUES('quiet_deferred',?)",(json.dumps({
        "id":schedule["id"],"name":schedule["name"],"min_battery":schedule["min_battery"],"at":now.isoformat()}),))

def cancel_deferred(db,schedule_id):
    """Called inside the schedule edit transaction. Leave unrelated starts intact."""
    row=db.db.execute("SELECT value FROM metadata WHERE key='quiet_deferred'").fetchone()
    if not row: return
    try: pending=json.loads(row[0])
    except (ValueError,TypeError): pending=None
    if not isinstance(pending,dict) or pending.get("id")==schedule_id:
        db.db.execute("DELETE FROM metadata WHERE key='quiet_deferred'")

def take_deferred(db,now):
    rows=db.rows("SELECT value FROM metadata WHERE key='quiet_deferred'")
    if not rows: return None
    try:
        d=json.loads(rows[0]["value"])
        t=datetime.fromisoformat(d["at"])
        age=(now-t).total_seconds()
    except (ValueError,TypeError,KeyError):
        db.write("DELETE FROM metadata WHERE key='quiet_deferred'")
        return None
    if age<0:
        db.write("DELETE FROM metadata WHERE key='quiet_deferred'")
        db.event("schedule",{"result":"Отложенный запуск отменён: проверьте часы компьютера"})
        return None
    if age>DEFER_HOURS*3600:
        db.write("DELETE FROM metadata WHERE key='quiet_deferred'")
        db.event("schedule",{"name":d.get("name",""),"result":"Отложенный запуск отменён: тихие часы длились дольше 12 часов"})
        return None
    if active(db,now): return None
    db.write("DELETE FROM metadata WHERE key='quiet_deferred'")
    return d
