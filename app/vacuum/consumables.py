"""Consumables (#48): remaining life of brushes, filter and mops from the connection itself.

- Home Assistant: the ECOVACS/DEEBOT integrations publish lifespan sensors per robot
  (for example sensor.<robot>_main_brush_lifespan or sensor.<robot>_lifespan_filter),
  usually in percent. Only sensors of the connected robot (same object id stem) are used.
- Simulator (developer test double only): invented values, labelled as such.
Manual notes in the maintenance log stay available everywhere.
"""
import re, time
from fastapi import APIRouter, Request
from .providers import ProviderError

router=APIRouter(prefix="/api/maintenance")
KINDS=(("side_brush","Боковые щётки",("side_brush",)),("main_brush","Основная щётка",("main_brush","brush")),
       ("filter","Фильтр",("filter",)),("mop","Мопы",("mop","round_mop","cloth")),("dust_bag","Мешок станции",("dust_bag","bag")),
       ("unit_care","Уход за роботом",("unit_care","care")),("sensors","Датчики",("sensor_clean","sensors")),
       ("cleaning_solution","Моющее средство",("cleaning_solution","detergent")))
LIFE=re.compile(r"life|lifespan|remaining")

def classify(entity):
    obj=entity.split(".",1)[1] if "." in entity else entity
    if not LIFE.search(obj): return None
    for key,_,words in KINDS:
        if any(w in obj for w in words): return key
    return None

def from_states(states,robot):
    stem=robot.split(".",1)[1] if "." in robot else robot
    items={}
    for x in states if isinstance(states,list) else []:
        if not isinstance(x,dict): continue
        ent=x.get("entity_id","")
        if not isinstance(ent,str) or not ent.startswith("sensor.") or (stem and stem not in ent): continue
        key=classify(ent)
        if not key or key in items: continue
        a=x.get("attributes") if isinstance(x.get("attributes"),dict) else {}
        unit=a.get("unit_of_measurement")
        try: value=float(x.get("state"))
        except (TypeError,ValueError): continue
        name=next(n for k,n,_ in KINDS if k==key)
        if unit=="%" and 0<=value<=100: items[key]={"key":key,"name":name,"percent":round(value),"remaining":None,"unit":"%","entity":ent}
        elif unit in ("h","min") and value>=0: items[key]={"key":key,"name":name,"percent":None,"remaining":round(value if unit=="h" else value/60,1),"unit":"h","entity":ent}
    order=[k for k,_,_ in KINDS]
    return sorted(items.values(),key=lambda i:order.index(i["key"]))

# Predictive maintenance (ТЗ ST-08), v0.36.1: Vacuum remembers the lifespan percent at most once an
# hour and fits a straight line through the readings since the last replacement. With at least three
# days of falling readings it estimates when the part reaches 10 %. It is an estimate from the robot's
# own sensor, labelled as such; without enough data nothing is invented.
EVERY=3600; MIN_SPAN=3*86400; REPLACED_JUMP=5

def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS consumable_readings (id INTEGER PRIMARY KEY, key TEXT NOT NULL, at REAL NOT NULL, percent REAL NOT NULL)")
    db.execute("CREATE INDEX IF NOT EXISTS consumable_readings_key ON consumable_readings(key,at)")
    db.commit()

def remember(db,items,now=None):
    now=time.time() if now is None else now
    for i in items:
        if i.get("percent") is None: continue
        last=db.execute("SELECT at,percent FROM consumable_readings WHERE key=? ORDER BY at DESC LIMIT 1",(i["key"],)).fetchone()
        if last and now-last[0]<EVERY and abs(last[1]-i["percent"])<1: continue
        if last and i["percent"]-last[1]>REPLACED_JUMP:            # replaced: the old curve no longer applies
            db.execute("DELETE FROM consumable_readings WHERE key=?",(i["key"],))
        db.execute("INSERT INTO consumable_readings(key,at,percent) VALUES(?,?,?)",(i["key"],now,float(i["percent"])))
    db.execute("DELETE FROM consumable_readings WHERE id NOT IN (SELECT id FROM consumable_readings ORDER BY id DESC LIMIT 5000)")
    db.commit()

def forecast(db,key,percent,now=None):
    now=time.time() if now is None else now
    pts=db.execute("SELECT at,percent FROM consumable_readings WHERE key=? ORDER BY at",(key,)).fetchall()
    if len(pts)<3 or pts[-1][0]-pts[0][0]<MIN_SPAN: return None
    n=len(pts); mx=sum(p[0] for p in pts)/n; my=sum(p[1] for p in pts)/n
    var=sum((p[0]-mx)**2 for p in pts)
    if not var: return None
    slope=sum((p[0]-mx)*(p[1]-my) for p in pts)/var*86400      # percent per day
    if slope>=-0.01: return None                              # not wearing measurably
    days=max(0.0,(percent-10)/-slope)
    return {"per_day":round(-slope,2),"days":round(days),"basis_days":round((pts[-1][0]-pts[0][0])/86400,1),"estimate":True}

def level(i):
    p=i.get("percent")
    return None if p is None else "replace" if p<=10 else "soon" if p<=25 else "ok"

@router.get("/consumables")
async def consumables(req:Request):
    p=req.app.state.engine.p
    if p.name=="home_assistant":
        try: states=await p._call("GET","/api/states")
        except (ProviderError,ValueError,TypeError): return {"available":False,"source":"home_assistant","items":[],"reason":"Home Assistant не ответил; попробуйте позже."}
        items=from_states(states,p.entity)
        db=req.app.state.engine.db.db
        remember(db,items)
        for i in items:
            i["level"]=level(i)
            if i.get("percent") is not None: i["forecast"]=forecast(db,i["key"],i["percent"])
        return {"available":bool(items),"source":"home_assistant","items":items,
                "reason":None if items else "В Home Assistant нет датчиков ресурса для этого робота (обычно sensor.…_lifespan_…). Включите их в интеграции ECOVACS."}
    if p.name=="simulator":
        items=[{"key":"main_brush","name":"Основная щётка","percent":64,"remaining":None,"unit":"%","entity":None},
               {"key":"side_brush","name":"Боковые щётки","percent":22,"remaining":None,"unit":"%","entity":None},
               {"key":"filter","name":"Фильтр","percent":8,"remaining":None,"unit":"%","entity":None}]
        for i in items: i["level"]=level(i)
        return {"available":True,"source":"simulator","items":items,"reason":"Тестовый симулятор: значения вымышлены."}
    return {"available":False,"source":p.name,"items":[],"reason":"Робот не подключён."}
