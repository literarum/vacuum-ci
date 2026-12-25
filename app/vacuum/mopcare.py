"""Floor washing quality and mop rinsing (v0.31).

A profile sets, in one step, everything this connection can actually set for wet cleaning:
water flow, number of passes, scrubbing intensity, how often the mops are rinsed during the
clean, the intensity of that rinse and hot-water rinsing. Settings the robot or the connection
does not expose are reported as "not available", never pretended.

After a wet clean the profile can add extra mop rinses at the station (1-10 more "wash" cycles since v0.42,
then drying), so the mops do not go back dirty after an intensive clean. Each rinse is an ordinary
station command: the same guards as a button press (docked, station idle, nothing else owns the
robot). Anything the person starts in the meantime cancels the remaining rinses.

What this cannot do: pressure and spin speed of the mops are not exposed by ECOVACS or Home
Assistant, so "more aggressive" means more water, more passes, deep scrub mode, more frequent
and more intensive rinsing where the robot supports them."""
import asyncio, json, logging, time
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from .commands import Command
from .providers import ProviderError

log=logging.getLogger("vacuum.mopcare")
router=APIRouter(prefix="/api/mop-care")

# level per setting: 0 ordinary, 1 thorough, 2 maximum
PROFILES={
    "standard":{"label":"Обычное","text":"Подходит для ежедневной уборки.",
                "water":2,"clean_count":1,"scrub_mode":0,"wash_interval":15,"mop_wash_mode":0,"hot_water_wash":False,"rinse_after":0},
    "thorough":{"label":"Тщательное","text":"Больше воды, два прохода, глубокое оттирание и частая промывка мопов.",
                "water":3,"clean_count":2,"scrub_mode":1,"wash_interval":10,"mop_wash_mode":1,"hot_water_wash":True,"rinse_after":1},
    "max":{"label":"Максимальное","text":"Для сильных загрязнений: максимум воды и оттирания, самая частая и интенсивная промывка, после уборки ещё две промывки мопов.",
           "water":4,"clean_count":2,"scrub_mode":2,"wash_interval":5,"mop_wash_mode":2,"hot_water_wash":True,"rinse_after":2},
}
SETTINGS=(("water","Подача воды"),("clean_count","Проходов мытья"),("scrub_mode","Интенсивность мытья пола"),
          ("wash_interval","Промывка мопов во время уборки"),("mop_wash_mode","Интенсивность промывки мопов"),
          ("hot_water_wash","Промывка горячей водой"),("rinse_after","Дополнительная промывка после уборки"))
# Words that rank select options from gentle to strong (Home Assistant options differ by model).
STRONG=("ultra","max","deep","intensive","strong","heavy","high","enhanced","plus")
GENTLE=("quick","eco","light","low","quiet","standard","normal","default","medium")

def rank(option):
    o=option.lower()
    for i,w in enumerate(STRONG):
        if w in o: return 100-i
    for i,w in enumerate(GENTLE):
        if w in o: return 10+i
    return 50

def pick_option(options,level):
    """level 0: the gentlest "standard"-like option; 2: the strongest; 1: one below the strongest."""
    ordered=sorted(options,key=rank)
    if not ordered: return None
    if level==0:
        std=[o for o in options if any(w in o.lower() for w in ("standard","normal","default"))]
        return std[0] if std else ordered[0]
    if level==2 or len(ordered)<3: return ordered[-1]
    return ordered[-2]

def water_number(d,level):
    """Water level 1-4 on a numeric scale. A scale that starts at 0 (ECOVACS T30 customAmount 0-50:
    0 means dry) maps level 1 to a quarter of it, never to 0: «low water» must still be wet."""
    lo,hi=d["min"],d["max"]
    share=level/4 if lo<=0 else (level-1)/3
    return pick_number(d,lo+(hi-lo)*share)

def pick_number(d,value):
    lo,hi,step=d.get("min",value),d.get("max",value),d.get("step",1) or 1
    v=min(hi,max(lo,value)); v=lo+round((v-lo)/step)*step
    return int(v) if float(v).is_integer() else v

class Tuning(BaseModel):
    """One level, set by the person (v0.39). Values beyond what the robot accepts are clamped to its range."""
    model_config={"extra":"forbid"}
    water:int=Field(ge=1,le=4,strict=True)
    clean_count:int=Field(ge=1,le=10,strict=True)
    scrub_mode:int=Field(ge=0,le=2,strict=True)
    wash_interval:int=Field(ge=1,le=60,strict=True)       # v0.47: 1–60 minutes
    mop_wash_mode:int=Field(ge=0,le=2,strict=True)
    hot_water_wash:bool
    rinse_after:int=Field(ge=0,le=10,strict=True)    # v0.42: up to 10 extra rinses

def custom(db):
    rows=db.rows("SELECT value FROM metadata WHERE key='mop_profiles'")
    try: data=json.loads(rows[0]["value"]) if rows else {}
    except ValueError: data={}
    out={}
    for k,v in (data if isinstance(data,dict) else {}).items():
        if k in PROFILES:
            try: out[k]=Tuning.model_validate(v).model_dump()
            except ValueError: continue
    return out

def profiles(db):
    """The three levels with the person's own values on top of the defaults."""
    own=custom(db)
    return {k:{**v,**own.get(k,{}),"custom":k in own} for k,v in PROFILES.items()}

def settings(db):
    rows=db.rows("SELECT value FROM metadata WHERE key='mop_care'")
    try: data=json.loads(rows[0]["value"]) if rows else {}
    except ValueError: data={}
    profile=data.get("profile") if data.get("profile") in PROFILES else None
    rinse=data.get("rinse_after") if type(data.get("rinse_after")) is int and 0<=data.get("rinse_after")<=10 else 0
    return {"profile":profile,"rinse_after":rinse}

def save(db,profile,rinse):
    db.write("INSERT OR REPLACE INTO metadata VALUES('mop_care',?)",(json.dumps({"profile":profile,"rinse_after":rinse}),))

async def controls(e):
    if not hasattr(e.p,"controls"): return {}
    try: return {c["key"]:c for c in await e.p.controls.list() if c.get("status") in ("declared","simulated","command")}
    except (ProviderError,ValueError,TypeError,KeyError,AttributeError): return {}

def plan(profile,ctl,caps,table=None):
    """What a profile would set here: (setting, label, command or None, shown value)."""
    p=(table or PROFILES)[profile]; out=[]
    for key,label in SETTINGS:
        level=p[key]
        if key=="water":
            names={1:"низкая",2:"средняя",3:"высокая",4:"максимальная"}
            if "water" in caps: out.append((key,label,Command(action="water",args={"value":level}),names[level])); continue
            d=ctl.get("water_flow")
            if d and d.get("kind")=="select":
                ordered=sorted(d["options"],key=rank); opt=ordered[round((level-1)/3*(len(ordered)-1))]
                out.append((key,label,Command(action="extra",args={"control":"water_flow","value":opt}),opt)); continue
            if d and d.get("kind")=="number":
                v=water_number(d,level)
                out.append((key,label,Command(action="extra",args={"control":"water_flow","value":v}),str(v))); continue
            out.append((key,label,None,None)); continue
        if key=="rinse_after":
            out.append((key,label,None,("нет" if not level else str(level)+(" раз" if level in (1,5,6,7,8,9,10) else " раза"))+(" + сушка" if level else ""))); continue
        d=ctl.get(key)
        if not d: out.append((key,label,None,None)); continue
        if d["kind"]=="switch": value=bool(level); shown="включена" if value else "выключена"
        elif key=="wash_interval" and d["kind"]=="select":
            # v0.47: 1–60 minutes (or after each room); the nearest the control offers to the profile's minutes.
            mins=[o for o in d["options"] if o.isdigit()]
            if not mins: out.append((key,label,None,None)); continue
            value=min(mins,key=lambda o:abs(int(o)-level)); shown=value+" мин"
        elif d["kind"]=="select": value=pick_option(d["options"],level); shown=value
        elif key in ("clean_count","wash_interval"):
            value=pick_number(d,level); shown=str(value)+(" мин" if key=="wash_interval" else "")
        else:   # an intensity exposed as a number: the same share of its range
            value=pick_number(d,d["min"]+(d["max"]-d["min"])*level/2); shown=str(value)
        out.append((key,label,Command(action="extra",args={"control":key,"value":value}),shown))
    return out

@router.get("")
async def read(req:Request):
    e=req.app.state.engine
    ctl=await controls(e); caps=e.caps or {}
    s=settings(e.db); table=profiles(e.db)
    return {**s,"rinsing":e.mopcare.status() if hasattr(e,"mopcare") else None,
            "profiles":[{"id":k,"label":v["label"],"text":v["text"],"custom":v["custom"],
                         "values":{f:v[f] for f in Tuning.model_fields},
                         "items":[{"key":key,"label":label,"value":shown,"available":cmd is not None or key=="rinse_after" and "wash" in caps}
                                  for key,label,cmd,shown in plan(k,ctl,caps,table)]} for k,v in table.items()]}

@router.put("/profiles/{profile}")
async def tune(profile:Literal["standard","thorough","max"],body:Tuning,req:Request):
    """Change what one level means. Applied the next time the level is chosen (or now, if it is the current one)."""
    e=req.app.state.engine; own=custom(e.db); own[profile]=body.model_dump()
    e.db.write("INSERT OR REPLACE INTO metadata VALUES('mop_profiles',?)",(json.dumps(own),))
    e.db.event("settings",{"name":"Качество мытья","result":"Уровень «"+PROFILES[profile]["label"]+"» изменён"})
    return await read(req)

@router.delete("/profiles/{profile}")
async def reset(profile:Literal["standard","thorough","max"],req:Request):
    e=req.app.state.engine; own=custom(e.db); own.pop(profile,None)
    e.db.write("INSERT OR REPLACE INTO metadata VALUES('mop_profiles',?)",(json.dumps(own),))
    return await read(req)

class Apply(BaseModel):
    profile:Literal["standard","thorough","max"]
    key:str=Field(min_length=8,max_length=60,pattern=r"^[A-Za-z0-9_-]+$")

@router.post("")
async def apply(body:Apply,req:Request):
    """Send every setting this connection supports; report each one honestly."""
    e=req.app.state.engine
    await e.refresh(force=True)
    if e.state.get("status") not in ("idle","docked","paused"):
        raise HTTPException(409,"Robot must be idle or docked to change cleaning settings")
    ctl=await controls(e); caps=e.caps or {}; table=profiles(e.db)
    results=[]
    for i,(key,label,cmd,shown) in enumerate(plan(body.profile,ctl,caps,table)):
        if key=="rinse_after":
            ok="wash" in caps
            results.append({"key":key,"label":label,"value":shown,"status":"saved" if ok else "unavailable"}); continue
        if cmd is None:
            results.append({"key":key,"label":label,"value":None,"status":"unavailable"}); continue
        cmd.key=f"{body.key}-{i}"
        try:
            st=(await e.run(cmd))["status"]
            results.append({"key":key,"label":label,"value":shown,"status":"applied" if st=="acknowledged" else st})
        except HTTPException as exc:
            results.append({"key":key,"label":label,"value":shown,"status":"rejected","detail":str(exc.detail)})
    rinse=table[body.profile]["rinse_after"] if "wash" in caps else 0
    save(e.db,body.profile,rinse)
    e.db.event("settings",{"name":"Качество мытья","result":table[body.profile]["label"]})
    return {"profile":body.profile,"rinse_after":rinse,"results":results}

class Rinse(BaseModel):
    cycles:int=Field(ge=1,le=10,strict=True)

@router.post("/rinse")
async def rinse_now(body:Rinse,req:Request):
    """Rinse the mops now (the robot must be on the station)."""
    e=req.app.state.engine
    if "wash" not in (e.caps or {}): raise HTTPException(409,"Mop washing is not available in this connection")
    if e.state.get("status")!="docked": raise HTTPException(409,"Dock and confirmed idle station required")
    e.mopcare.schedule(body.cycles,reason="manual",wait_first=False)
    return e.mopcare.status()

@router.delete("/rinse")
async def rinse_cancel(req:Request):
    e=req.app.state.engine; e.mopcare.cancel("Отменено вручную")
    return e.mopcare.status()

class Rinser:
    """Extra mop rinses after a wet clean, one station command at a time."""
    POLL=5; SETTLE=1800       # wait up to 30 min for the robot's own after-clean wash/dry to finish
    def __init__(self,e):
        self.e=e; self.task=None; self.state=None
    def status(self):
        return dict(self.state) if self.state else None
    def observe(self,old,new):
        """Called on every robot status change."""
        if old in ("cleaning","returning","servicing") and new=="docked":
            s=settings(self.e.db)
            if s["rinse_after"] and self.e.state.get("mode")!=1 and "wash" in (self.e.caps or {}):
                self.schedule(s["rinse_after"],reason="after_clean")
        elif new=="cleaning" and self.task and not self.task.done():
            self.cancel("Робот снова начал уборку")
    def schedule(self,cycles,reason,wait_first=True):
        if self.task and not self.task.done(): return
        self.state={"cycles":cycles,"done":0,"status":"waiting" if wait_first else "running","reason":reason,"detail":None}
        self.task=asyncio.create_task(self.run(cycles,wait_first))
    def cancel(self,why):
        if self.task and not self.task.done():
            self.task.cancel(); self.state.update(status="cancelled",detail=why)
            self.e.db.event("mopcare",{"name":"Промывка мопов","result":why})
    async def idle_station(self,deadline):
        """Docked, station idle, no station operation and nothing else owns the robot.
        Returns True, False (timed out) or "drying" (timed out while the station dries)."""
        while time.monotonic()<deadline:
            await self.e.refresh(force=True)
            st=self.e.state
            if st.get("status") in ("cleaning","servicing"): raise asyncio.CancelledError
            if (st.get("status")=="docked" and st.get("station") in (None,"idle") and not self.e.station.active()
                    and not self.e.workflows.active() and not self.e.drive.active()): return True
            await asyncio.sleep(self.POLL)
        return "drying" if str(self.e.state.get("station","")).lower() in ("drying","spindrying") else False
    async def run(self,cycles,wait_first):
        e=self.e
        try:
            if wait_first:
                await asyncio.sleep(self.POLL*2)          # the robot starts its own wash after docking
            for i in range(cycles):
                ready=await self.idle_station(time.monotonic()+self.SETTLE)
                if ready=="drying":
                    # Never interrupt the station's own drying: wet mops left in a closed dock smell.
                    self.state.update(status="skipped",detail="Станция уже сушит мопы, дополнительная промывка не запущена, чтобы не прерывать сушку")
                    e.db.event("mopcare",{"name":"Промывка мопов","result":"Пропущена: станция сушит мопы"}); break
                if ready is not True:
                    self.state.update(status="failed",detail="Станция не освободилась за 30 минут"); break
                self.state.update(status="running")
                r=await e.run(Command(action="wash"))
                if r["status"]!="acknowledged":
                    self.state.update(status="failed",detail="Станция не приняла команду промывки"); break
                self.state["done"]=i+1
                e.db.event("mopcare",{"name":"Промывка мопов","result":f"Дополнительная промывка {i+1} из {cycles}"})
                await asyncio.sleep(self.POLL)
            else:
                if "dry" in (e.caps or {}) and await self.idle_station(time.monotonic()+self.SETTLE):
                    await e.run(Command(action="dry"))
                    e.db.event("mopcare",{"name":"Промывка мопов","result":"Промывка завершена, мопы сушатся"})
                self.state.update(status="done")
        except asyncio.CancelledError:
            if self.state and self.state["status"] not in ("cancelled",): self.state.update(status="cancelled",detail="Робот снова начал уборку")
        except HTTPException as exc:
            self.state.update(status="failed",detail=str(exc.detail))
            e.db.event("mopcare",{"name":"Промывка мопов","result":"Не выполнена: станция занята или робот не на станции"})
        except Exception:
            log.exception("mop rinse failed"); self.state.update(status="failed",detail="Ошибка при промывке")
