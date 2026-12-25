"""Dock operation ledger and maintenance. Observations are not proof of success."""
import asyncio
import json
import re
import time
from datetime import datetime, timezone, timedelta
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from .providers import ProviderError, stamp

ACTIONS={"empty":"emptying","wash":"washing","dry":"drying","clean_base":"selfCleaning"}
ALIASES={"emptying_dustbin":"emptying","washing_mop":"washing","drying_mop":"drying"}
KNOWN={"idle","emptying","washing","drying","selfCleaning","dewatering","goCharging","goEmptying","goWashing","goDrying","goSelfCleaning","spinDrying"}
SENSORS={"clean_water":"Чистая вода","dirty_water":"Грязная вода","dust_bag":"Мешок","tray":"Поддон","detergent":"Моющее средство","charging":"Зарядка","temperature":"Температура","mop_life":"Ресурс мопов","bag_life":"Ресурс мешка"}
TASKS={"refill":("Проверить и при необходимости наполнить бак чистой воды",1),"drain":("Проверить и опорожнить бак грязной воды",1),"clean_water":("Очистить бак чистой воды",90),"dirty_water":("Очистить бак грязной воды",30),"tray":("Проверить и очистить поддон",7),"dust_bag":("Проверить мешок и отсек",30),"contacts":("Очистить контакты сухой тканью",30),"detergent":("Проверить блок моющего средства (если имеется)",30),"mops":("Проверить мопы",7)}
# Local reminder defaults, not vendor-certified service intervals.
def normalize(value):
    if not isinstance(value,str): return "unknown"
    value=ALIASES.get(value,value)
    return value if value in KNOWN else "unknown"

def busy(state):
    """Is the station doing something a new clean has to wait for? Drying is not such a thing (v0.57):
    it goes on for two to four hours after every mopping, and all that time Vacuum refused to clean.
    A start now asks the station to stop drying and goes on (Engine.run_locked)."""
    s=state.get("station") if isinstance(state,dict) else state
    return s is not None and normalize(s) not in ("idle","drying","spinDrying")

def drying(state): return normalize((state or {}).get("station")) in ("drying","spinDrying")

def station_action(c):
    return c.args.get("control") if c.action=="extra" and c.args.get("control") in ACTIONS else c.action if c.action in ACTIONS else None

def parse_sensors(raw):
    try: data=json.loads(raw)
    except (ValueError,TypeError): raise RuntimeError("Invalid HA_STATION_SENSORS") from None
    if not isinstance(data,dict) or any(k not in SENSORS or not isinstance(v,str) or not re.fullmatch(r"(sensor|binary_sensor)\.[a-z0-9_]+",v) for k,v in data.items()) or len(set(data.values()))!=len(data):
        raise RuntimeError("Invalid HA_STATION_SENSORS mapping")
    return data

def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS station_operations(
        key TEXT PRIMARY KEY, action TEXT NOT NULL, status TEXT NOT NULL,
        started TEXT NOT NULL, updated TEXT NOT NULL, detail TEXT NOT NULL
    );
    CREATE UNIQUE INDEX IF NOT EXISTS station_one_active ON station_operations((1))
        WHERE status IN ('pending','active','uncertain');
    CREATE INDEX IF NOT EXISTS station_operations_started ON station_operations(started);
    CREATE TABLE IF NOT EXISTS station_maintenance(
        task TEXT PRIMARY KEY, interval_days INTEGER NOT NULL, last_done TEXT
    );
    CREATE TABLE IF NOT EXISTS station_maintenance_log(
        id INTEGER PRIMARY KEY, at TEXT NOT NULL, task TEXT NOT NULL, note TEXT NOT NULL
    );
    """)
    db.execute("UPDATE station_operations SET status='uncertain',updated=?,detail='Server restarted; inspect station' WHERE status IN ('pending','active')",(stamp(),))
    db.commit()

class Station:
    def __init__(self,e):
        self.e=e; self.db=e.db; self.started=0; self.next_reminder_check=0; self.calm_since=None
    def blind(self):
        """v0.48: the connection has no station sensor at all (T30C through Home Assistant): the
        station's state is never known, so «idle» cannot be required — only «robot docked»."""
        return hasattr(self.e.p,"station_entity") and not self.e.p.station_entity
    def active(self):
        rows=self.db.rows("SELECT * FROM station_operations WHERE status IN ('pending','active','uncertain')")
        return rows[0] if rows else None
    def begin(self,c,action):
        now=stamp(); before=self.active()
        if before and before["action"]=="dry" and action!="dry": self.change(before,"ended","Сушку прервала другая операция станции")
        # Persist before sending; command and reservation commit together.
        with self.db.db:
            self.db.db.execute("INSERT INTO commands VALUES(?,?,?,?,?,?)",(c.key,now,c.action,json.dumps(c.args,sort_keys=True),"dispatching",""))
            self.db.db.execute("INSERT INTO station_operations VALUES(?,?,?,?,?,?)",(c.key,action,"pending",now,now,"Waiting for station telemetry"))
        self.started=time.monotonic()
    def change(self,r,status,detail):
        if r["status"]==status and r["detail"]==detail: return
        self.db.write("UPDATE station_operations SET status=?,updated=?,detail=? WHERE key=?",(status,stamp(),detail,r["key"]))
        self.db.event("station",{"action":r["action"],"status":status})
    def result(self,key,status):
        r=self.active()
        if not r or r["key"]!=key: return
        if status=="rejected": self.change(r,"rejected","Not sent")
        elif status!="acknowledged": self.change(r,"uncertain","Provider result unknown; inspect before retrying")
    def observe(self):
        r=self.active()
        if not r: return
        if r["status"]=="uncertain": return self.settle(r)
        if not self.e.online:
            self.change(r,"uncertain","Connection lost; inspect before retrying")
            return
        if self.blind() and self.e.state.get("station") is None and r["status"]=="pending":
            # v0.48: a station that reports no state at all (T30C: deebot-client has no station event
            # for it) — the robot took the command; how it went is not observable.
            self.change(r,"ended","Станция не сообщает своё состояние: робот принял команду, ход операции не виден")
            return
        s=normalize(self.e.state.get("station"))
        if self.e.state.get("status")=="error" or s=="unknown":
            self.change(r,"uncertain","Station state unknown or robot error")
            return
        if time.monotonic()-self.started> (6*3600 if r["status"]=="active" else 120):
            self.change(r,"uncertain","Observation deadline exceeded; not retried")
            return
        if s==ACTIONS[r["action"]] or (r["action"]=="dry" and s=="spinDrying"):
            self.change(r,"active","Matching station activity observed; outcome not proven")
        elif s=="idle" and r["status"]=="active":
            self.change(r,"ended","Station returned to idle; success not independently verified")
        elif s in ("drying","spinDrying") and r["status"]=="active":
            self.change(r,"ended","Промывка закончилась, станция сушит мопы")      # the station dries by itself after a wash
        elif s!="idle":
            self.change(r,"uncertain","Unexpected station activity; inspect before retrying")
    SETTLE=30
    def settle(self,r):
        """v0.57: an operation nobody can vouch for used to lock every command until a person pressed
        «Проверил». The station itself answers that: seen idle (or drying after a wash) with the robot
        resting for half a minute, it is over — how it went is still not claimed."""
        s=normalize(self.e.state.get("station")); now=time.monotonic()
        calm=self.e.online and self.e.state.get("status") in ("idle","docked") and (s=="idle" or (s in ("drying","spinDrying") and r["action"]!="dry"))
        if not calm: self.calm_since=None; return
        if self.calm_since is None: self.calm_since=now
        elif now-self.calm_since>=self.SETTLE:
            self.calm_since=None; self.change(r,"ended","Станция снова свободна; удалась ли операция, она не сообщила")
    def blocks(self,c):
        """Only what the robot or the station would have to do itself waits for the station; a setting,
        the voice and «Стоп» never do, and a clean may interrupt the drying."""
        if c.action in ("stop","locate","power","water","mode") or (c.action=="extra" and not station_action(c)): return False
        r=self.active()
        if not r: return False
        return not (r["action"]=="dry" and r["status"]=="active" and c.action in ("start","rooms","spot","zone","wash","empty"))
    def occupied(self):
        """Must a new clean wait for the station? The one rule for every way to start (v0.57)."""
        r=self.active()
        return busy(self.e.state or {}) or bool(r and not (r["action"]=="dry" and r["status"]=="active"))

    def pending(self):
        """An operation Vacuum itself started and that others must wait for; drying is interrupted instead."""
        r=self.active(); return bool(r and not (r["action"]=="dry" and r["status"]=="active"))
    def interrupted(self):
        """A new clean stopped the drying Vacuum had started."""
        r=self.active()
        if r and r["action"]=="dry": self.change(r,"ended","Сушку прервала новая уборка")
    def guard(self,c):
        if c.action=="stop":
            r=self.active()
            if r and r["status"]!="uncertain": self.change(r,"uncertain","Robot stop requested; station outcome unknown")
            return # Robot stop is not a station stop.
        if self.blocks(c): raise HTTPException(409,"Station operation unresolved")
        if c.action=="dock" and normalize(self.e.state.get("station")) in KNOWN-{"idle","goCharging"}:
            raise HTTPException(409,"Station busy")
        if station_action(c):
            # v0.57: washing or emptying may be asked for while the mops dry — the robot's answer decides.
            free=normalize(self.e.state.get("station")) in ("idle","drying","spinDrying") or (self.blind() and self.e.state.get("station") is None)
            if self.e.state.get("status")!="docked" or not free:
                raise HTTPException(409,"Dock and confirmed idle station required")
            if self.e.pending_start_until>time.monotonic():
                raise HTTPException(409,"Previous start has not been reconciled")
    def reminders(self):
        now=time.monotonic()
        if now<self.next_reminder_check:return
        self.next_reminder_check=now+60
        for t in self.tasks():
            if not t["overdue"]:continue
            key="station_reminder:"+t["task"]; due=t["due_at"]
            rows=self.db.rows("SELECT value FROM metadata WHERE key=?",(key,))
            if rows and rows[0]["value"]==due:continue
            # Atomic dedupe and event; no physical command.
            with self.db.db:
                self.db.db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)",(key,due))
                self.db.db.execute("INSERT INTO events(at,kind,data) VALUES(?,?,?)",(stamp(),"station_maintenance",json.dumps({"name":t["label"],"result":"Наступил срок проверки"},ensure_ascii=False)))
    def tasks(self):
        rows={r["task"]:r for r in self.db.rows("SELECT * FROM station_maintenance")}
        now=datetime.now(timezone.utc)
        out=[]
        for key,(label,days) in TASKS.items():
            r=rows.get(key,{})
            interval=r.get("interval_days",days); done=r.get("last_done")
            due=datetime.fromisoformat(done)+timedelta(days=interval) if done else None
            out.append({"task":key,"label":label,"interval_days":interval,"last_done":done,
                        "due_at":due.isoformat() if due else None,"overdue":due<=now if due else None})
        return out

async def diagnostics(p):
    out=[]
    if p.name=="home_assistant" and hasattr(p,"station_sensors"):
        sem=asyncio.Semaphore(4)
        async def one(key,entity):
            row={"key":key,"label":SENSORS[key],"value":None,"unit":None,"source":"Home Assistant","available":False}
            async with sem:
                try:
                    d=await p._call("GET","/api/states/"+entity)
                    if not isinstance(d,dict) or d.get("entity_id")!=entity: return row
                    v=d.get("state"); a=d.get("attributes",{})
                    if isinstance(v,str) and v not in ("unknown","unavailable","") and len(v)<=120:
                        unit=a.get("unit_of_measurement") if isinstance(a,dict) else None
                        row.update(value=v,unit=unit[:24] if isinstance(unit,str) else None,available=True)
                except ProviderError: pass
            return row
        out.extend(await asyncio.gather(*(one(k,v) for k,v in p.station_sensors.items())))
    return out

router=APIRouter(prefix="/api/station")
@router.get("")
async def overview(req:Request):
    e=req.app.state.engine
    # No cloud requests here; snapshot is the engine observation.
    return {"provider":e.p.name,"online":e.online and time.monotonic()-e.last_good<120,
            "robot_status":e.state.get("status"),"state":normalize(e.state.get("station")),
            "raw_state":e.state.get("station_raw",e.state.get("station")),"battery":e.state.get("battery"),
            "active":e.station.active(),"history":e.db.rows("SELECT * FROM station_operations ORDER BY started DESC LIMIT 50"),
            "maintenance":e.station.tasks(),"maintenance_log":e.db.rows("SELECT * FROM station_maintenance_log ORDER BY id DESC LIMIT 30")}
@router.get("/diagnostics")
async def read_diagnostics(req:Request):
    return await diagnostics(req.app.state.engine.p)

class Confirm(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    key:str=Field(min_length=8,max_length=80)
    inspected:Literal[True]
@router.post("/reconcile")
async def reconcile(body:Confirm,req:Request):
    e=req.app.state.engine
    async with e.lock:
        await e.refresh(force=True)
        r=e.station.active()
        if not r or r["key"]!=body.key or r["status"]!="uncertain":
            raise HTTPException(409,"Uncertain station operation required")
        if not e.online or normalize(e.state.get("station"))!="idle" or e.state.get("status") not in ("idle","docked"):
            raise HTTPException(409,"Station and robot must be idle before reconciliation")
        e.station.change(r,"reviewed","User inspected station; no claim of successful completion")
        return {"ok":True}

class Maintenance(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    interval_days:int=Field(ge=1,le=365)
    done:bool=False
    note:str=Field(default="",max_length=400)
@router.post("/maintenance/{task}")
async def maintenance(task:str,body:Maintenance,req:Request):
    if task not in TASKS: raise HTTPException(404,"Unknown station maintenance task")
    e=req.app.state.engine
    async with e.lock:
        row=e.db.rows("SELECT last_done FROM station_maintenance WHERE task=?",(task,))
        done=stamp() if body.done else row[0]["last_done"] if row else None
        with e.db.db:
            e.db.db.execute("INSERT OR REPLACE INTO station_maintenance VALUES(?,?,?)",(task,body.interval_days,done))
            if body.done:e.db.db.execute("INSERT INTO station_maintenance_log(at,task,note) VALUES(?,?,?)",(done,task,body.note))
    return {"ok":True}
