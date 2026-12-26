"""Bounded, deterministic local rules and actionable notifications."""
import json
import hashlib
import uuid
import time
from datetime import datetime, timezone, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from .commands import Command
from .providers import stamp
from . import quiet

router=APIRouter(prefix="/api/automation")

class Rule(BaseModel):
    model_config=ConfigDict(extra="forbid")
    name:str=Field(min_length=1,max_length=80)
    at:str=Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    timezone:str=Field(default="UTC",max_length=100)
    weekdays:list[int]=Field(default_factory=lambda:list(range(7)),min_length=1,max_length=7)
    min_battery:int=Field(default=50,ge=0,le=100,strict=True)
    condition:Literal["idle_or_docked","docked","idle"]="idle_or_docked"
    action:Literal["start","notify"]="notify"
    enabled:bool=False
    @field_validator("timezone")
    @classmethod
    def zone(cls,v):
        try: ZoneInfo(v)
        except (ValueError,ZoneInfoNotFoundError): raise ValueError("Unknown timezone") from None
        return v
    @field_validator("weekdays",mode="before")
    @classmethod
    def days(cls,v):
        if not isinstance(v,list) or any(type(x) is not int or x not in range(7) for x in v) or len(set(v))!=len(v): raise ValueError("Invalid weekdays")
        return sorted(v)

class Toggle(BaseModel):
    enabled:bool

def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS local_rules(id TEXT PRIMARY KEY, spec TEXT NOT NULL, last_day TEXT);
    CREATE TABLE IF NOT EXISTS rule_runs(id INTEGER PRIMARY KEY, rule_id TEXT NOT NULL, day TEXT NOT NULL, at TEXT NOT NULL, result TEXT NOT NULL, UNIQUE(rule_id,day));
    """)

def revision(spec):
    return hashlib.sha256(spec.encode()).hexdigest()

def rules(store):
    rows=[{"id":r["id"],**json.loads(r["spec"]),"last_day":r["last_day"],"revision":revision(r["spec"])} for r in store.rows("SELECT * FROM local_rules")]
    # Stable, readable order (time of day, then name), not random UUID order.
    return sorted(rows,key=lambda r:(r["at"],r["name"].casefold(),r["id"]))

def upcoming(r, now, last_day=None, limit=7):
    """Upcoming wall-clock slots, not promises of execution. First fold only."""
    zone=ZoneInfo(r.timezone)
    day=now.astimezone(zone).date()
    hours,minutes=map(int,r.at.split(":"))
    result=[]
    for offset in range(56): # at least seven weekly slots, allowing DST gaps
        d=day+timedelta(days=offset)
        if d.weekday() not in r.weekdays or d.isoformat()==last_day: continue
        local=datetime(d.year,d.month,d.day,hours,minutes,tzinfo=zone,fold=0)
        utc=local.astimezone(timezone.utc)
        if utc.astimezone(zone).replace(tzinfo=None)!=local.replace(tzinfo=None): continue
        if utc<=now: continue
        result.append({"local":local.isoformat(),"utc":utc.isoformat()})
        if len(result)>=limit: break
    return result

class RuleEdit(BaseModel):
    model_config=ConfigDict(extra="forbid")
    rule:Rule
    revision:str=Field(pattern=r"^[a-f0-9]{64}$")


def statuses(r):
    return {"idle_or_docked":("idle","docked"),"idle":("idle",),"docked":("docked",)}[r.condition]

def blockers(e,r,now=None):
    result=[]
    if not e.online or time.monotonic()-e.last_good>=120: result.append("Нет свежих данных робота")
    allowed=statuses(r)
    if e.state.get("status") not in allowed: result.append("Не подходит состояние")
    battery=e.state.get("battery")
    if battery is None or battery<r.min_battery: result.append("Недостаточный или неизвестный заряд")
    if r.action=="start":
        if e.caps.get("start") not in ("declared","verified","simulated"): result.append("Запуск недоступен")
        if e.drive.active() or e.workflows.active() or (getattr(e,"explore",None) and e.explore.active()) or (getattr(e,"trials",None) and e.trials.active()): result.append("Активно другое задание")
        if e.station.occupied(): result.append("Станция занята или операция не разрешена")
        if time.monotonic()<e.pending_start_until: result.append("Ожидается предыдущий запуск")
        if quiet.active(e.db,now): result.append("Тихие часы — автоматический запуск отложен до их окончания")
        unfinished=e.db.rows("SELECT spec FROM missions WHERE status='blocked' OR (status='ready' AND step>0) ORDER BY updated_at DESC LIMIT 1")
        if unfinished:
            name=json.loads(unfinished[0]["spec"]).get("name","")
            result.append(f"Незавершённая миссия «{name}» — завершите или отмените её в разделе «Миссии»")
    return result

async def tick(e,now):
    async with e.lock:
        for row in rules(e.db):
            try:
                r=Rule.model_validate({k:v for k,v in row.items() if k not in ("id","last_day","revision")})
                local=now.astimezone(ZoneInfo(r.timezone))
            except (ValueError,ZoneInfoNotFoundError):
                # One damaged rule (e.g. a zone missing from tzdata) must not block the others.
                continue
            day=local.date().isoformat()
            if not r.enabled or local.weekday() not in r.weekdays or local.strftime("%H:%M")!=r.at or row["last_day"]==day: continue
            # Claim before dispatch; a crash never replays a possibly executed command.
            with e.db.db:
                cur=e.db.db.execute("INSERT OR IGNORE INTO rule_runs(rule_id,day,at,result) VALUES(?,?,?,?)",(row["id"],day,stamp(),"uncertain"))
                if not cur.rowcount: continue
                e.db.db.execute("UPDATE local_rules SET last_day=? WHERE id=?",(day,row["id"]))
            reason=blockers(e,r,now)
            if reason: result="Пропущено: "+"; ".join(reason)
            elif r.action=="notify" and quiet.active(e.db,now): result="Пропущено: тихие часы (уведомление приглушено)"
            elif r.action=="notify": result="Условия выполнены"
            else:
                try:
                    response=await e.run_locked(Command(action="start",key="rule-"+row["id"]+"-"+day),min_battery=r.min_battery,required_status=statuses(r))
                    result=response["status"]
                except HTTPException as exc: result="Отклонено: "+str(exc.detail)
            e.db.write("UPDATE rule_runs SET result=? WHERE rule_id=? AND day=?",(result,row["id"],day))
            e.db.event("automation",{"name":r.name,"result":result})

@router.get("/rules")
async def list_rules(req:Request):
    e=req.app.state.engine
    return {"rules":rules(e.db),"runs":e.db.rows("SELECT * FROM rule_runs ORDER BY id DESC LIMIT 100")}

@router.post("/rules")
async def add_rule(r:Rule,req:Request):
    e=req.app.state.engine
    if r.enabled: raise HTTPException(422,"Save disabled, then explicitly enable")
    async with e.lock:
        if len(rules(e.db))>=100: raise HTTPException(409,"Rule limit reached")
        id=uuid.uuid4().hex
        e.db.write("INSERT INTO local_rules VALUES(?,?,NULL)",(id,r.model_dump_json()))
    return {"id":id}

@router.post("/preview")
async def preview(r:Rule,req:Request):
    e=req.app.state.engine
    return {"blockers":blockers(e,r),"action":r.action,"dispatch":False,"upcoming":upcoming(r,datetime.now(timezone.utc))}

@router.put("/rules/{id}")
async def edit_rule(id:str,b:RuleEdit,req:Request):
    e=req.app.state.engine
    if b.rule.enabled: raise HTTPException(422,"Edited rules must be saved disabled")
    async with e.lock:
        row=e.db.rows("SELECT spec FROM local_rules WHERE id=?",(id,))
        if not row: raise HTTPException(404,"Rule not found")
        if revision(row[0]["spec"])!=b.revision:
            raise HTTPException(409,"Rule changed; reopen before editing")
        # Preserve last_day and prior run ledger to avoid replay after editing.
        e.db.write("UPDATE local_rules SET spec=? WHERE id=?",(b.rule.model_dump_json(),id))
        return {"ok":True}

@router.post("/rules/{id}/duplicate")
async def duplicate_rule(id:str,req:Request):
    e=req.app.state.engine
    async with e.lock:
        row=e.db.rows("SELECT spec FROM local_rules WHERE id=?",(id,))
        if not row: raise HTTPException(404,"Rule not found")
        if len(rules(e.db))>=100: raise HTTPException(409,"Rule limit reached")
        r=Rule.model_validate_json(row[0]["spec"])
        r.name=r.name[:72]+" (копия)"
        r.enabled=False
        new_id=uuid.uuid4().hex
        e.db.write("INSERT INTO local_rules VALUES(?,?,NULL)",(new_id,r.model_dump_json()))
        return {"id":new_id}

@router.patch("/rules/{id}")
async def toggle(id:str,b:Toggle,req:Request):
    e=req.app.state.engine
    async with e.lock:
        row=e.db.rows("SELECT spec FROM local_rules WHERE id=?",(id,))
        if not row: raise HTTPException(404,"Rule not found")
        r=Rule.model_validate_json(row[0]["spec"])
        r.enabled=b.enabled
        # Enabling in the trigger minute does not immediately start a robot.
        local=datetime.now(timezone.utc).astimezone(ZoneInfo(r.timezone))
        if b.enabled and local.strftime("%H:%M")==r.at:
            e.db.write("UPDATE local_rules SET spec=?,last_day=? WHERE id=?",(r.model_dump_json(),local.date().isoformat(),id))
        else: e.db.write("UPDATE local_rules SET spec=? WHERE id=?",(r.model_dump_json(),id))
        return {"ok":True}

@router.delete("/rules/{id}")
async def remove(id:str,req:Request):
    e=req.app.state.engine
    async with e.lock:
        if not e.db.rows("SELECT id FROM local_rules WHERE id=?",(id,)): raise HTTPException(404,"Rule not found")
        e.db.write("DELETE FROM local_rules WHERE id=?",(id,))
    return {"ok":True}

@router.get("/advice")
async def advice(req:Request):
    e=req.app.state.engine
    fresh=e.online and time.monotonic()-e.last_good<120
    items=[]
    if not fresh: items.append({"title":"Проверьте подключение","detail":"Нет свежего состояния. Управление не рекомендуется.","page":"settings"})
    else:
        s=e.state
        if s.get("battery") is not None and s["battery"]<30: items.append({"title":"Низкий заряд","detail":"Проверьте возможность возвращения на станцию.","page":"dock"})
        if s.get("status")=="error": items.append({"title":"Ошибка робота","detail":"Проверьте устройство и журнал диагностики.","page":"diagnostics"})
        if s.get("status") in ("idle","docked"): items.append({"title":"Выберите задачу","detail":"Можно подготовить миссию или выбрать комнаты.","page":"missions"})
    if e.station.pending():items.append({"title":"Проверьте станцию","detail":"Операция обслуживания ещё не разрешена.","page":"dock"})
    if any(t["overdue"] for t in e.station.tasks()):items.append({"title":"Обслуживание станции","detail":"Наступил срок ручной проверки. Откройте список ухода.","page":"dock"})
    if not e.db.rows("SELECT 1 FROM map_plans LIMIT 1"): items.append({"title":"Создайте план","detail":"Снимок карты и калибровка откроют пространственные измерения.","page":"mapstudio"})
    return {"items":items}

@router.get("/notifications")
async def notifications(req:Request):
    e=req.app.state.engine
    rows=e.db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 100")
    return [{"id":r["id"],"at":r["at"],"kind":r["kind"],"data":json.loads(r["data"])} for r in rows]
