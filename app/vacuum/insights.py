"""Derived analytics computed only from what Vacuum actually observed.

Nothing here is a sensor reading: sessions are reconstructed from saved telemetry
snapshots, the charging forecast is an extrapolation of the measured charging rate,
and station statistics summarise the local operation ledger. Every result carries
its basis so the UI can label it; unknown values stay ``None`` instead of 0.
"""
import json, time
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Request

ACTIVE={"cleaning","paused","returning","mapping","servicing"}
STARTS={"cleaning","mapping"}   # a plain "return to dock" from idle is not a cleaning session
ENDED={"idle","docked","error"}
GAP_SECONDS=30*60          # no observation for this long = session boundary we cannot see across
MAX_SESSIONS=50

def _t(text):
    try:
        t=datetime.fromisoformat(text)
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError,ValueError): return None

def _num(v):
    return v if isinstance(v,(int,float)) and not isinstance(v,bool) else None

def _samples(rows):
    out=[]
    for r in rows:
        at=_t(r.get("at"))
        try: s=json.loads(r.get("data") or "{}")
        except ValueError: continue
        if at and isinstance(s,dict): out.append((at,s))
    out.sort(key=lambda x:x[0])
    return out

def sessions(rows,now=None):
    """Group consecutive active telemetry into cleaning sessions (oldest data first in, newest first out)."""
    now=now or datetime.now(timezone.utc)
    result=[]; cur=None; prev=None
    def close(end_at,reason):
        nonlocal cur
        if not cur: return
        b0,b1=cur["battery_start"],cur["battery_end"]
        cur.update(ended=end_at.isoformat() if end_at else None,end_reason=reason,
                   duration_seconds=round(((end_at or cur["_last"])-cur["_start"]).total_seconds()),
                   battery_used=round(b0-b1,1) if b0 is not None and b1 is not None and b0>=b1 else None)
        cur.pop("_start"); cur.pop("_last")
        result.append(cur); cur=None
    for at,s in _samples(rows):
        status=s.get("status")
        if cur and prev and (at-prev).total_seconds()>GAP_SECONDS:
            close(None,"gap")      # we did not see the end; do not invent it
        if status in ACTIVE and (cur or status in STARTS):
            if not cur:
                cur={"id":"s-"+at.strftime("%Y%m%dT%H%M%SZ"),"started":at.isoformat(),"_start":at,"_last":at,
                     "observations":0,"area_m2":None,"robot_seconds":None,"battery_start":_num(s.get("battery")),
                     "battery_end":None,"statuses":[]}
            cur["observations"]+=1; cur["_last"]=at
            a=_num(s.get("area")); sec=_num(s.get("seconds")); b=_num(s.get("battery"))
            if a is not None: cur["area_m2"]=max(cur["area_m2"] or 0,a)
            if sec is not None: cur["robot_seconds"]=max(cur["robot_seconds"] or 0,sec)
            if b is not None:
                cur["battery_end"]=b
                if cur["battery_start"] is None: cur["battery_start"]=b
            if status not in cur["statuses"]: cur["statuses"].append(status)
        elif status in ENDED and cur:
            b=_num(s.get("battery"))
            if b is not None and cur["battery_end"] is None: cur["battery_end"]=b
            close(at,"error" if status=="error" else "finished")
        prev=at
    if cur:
        stale=(now-cur["_last"]).total_seconds()>GAP_SECONDS
        close(None,"gap" if stale else "ongoing")
    result.reverse()
    return {"basis":"telemetry","gap_seconds":GAP_SECONDS,"sessions":result[:MAX_SESSIONS],"total":len(result),
            "summary":{"finished":sum(r["end_reason"]=="finished" for r in result),
                       "errors":sum(r["end_reason"]=="error" for r in result),
                       "area_m2":round(sum(r["area_m2"] or 0 for r in result),1) if any(r["area_m2"] is not None for r in result) else None}}

def charging(rows,now=None,window_seconds=3600,history=None):
    """Extrapolate the measured charging rate. Returns no estimate without two rising samples."""
    now=now or datetime.now(timezone.utc)
    pts=[(at,_num(s.get("battery"))) for at,s in _samples(rows) if s.get("status") in ("docked","charging")]
    pts=[(at,b) for at,b in pts if b is not None and (now-at).total_seconds()<=window_seconds]
    # Use only the latest uninterrupted rising run (a drop means the robot left or a reset).
    run=[]
    for p in pts:
        if run and p[1]<run[-1][1]: run=[]
        run.append(p)
    base={"basis":"measured_rate","estimate":True}
    if not pts: return {**base,"available":False,"reason":"no_docked_samples"}
    battery=pts[-1][1]
    if battery>=100: return {**base,"available":True,"battery":battery,"rate_per_hour":None,"full_at":None,"minutes_to_full":0}
    if len(run)<2 or (run[-1][0]-run[0][0]).total_seconds()<300 or run[-1][1]<=run[0][1]:
        return {**base,"available":False,"battery":battery,"reason":"not_enough_charging_data"}
    hours=(run[-1][0]-run[0][0]).total_seconds()/3600
    rate=(run[-1][1]-run[0][1])/hours
    curve=charge_curve(history) if history else {}
    # Integrate decile by decile: measured rate of that decile (past charging of this robot)
    # where known, otherwise the current measured rate. Batteries slow down near full, so a
    # purely linear forecast is flagged as optimistic above 80%.
    minutes=0.; level=battery; used=0
    while level<100:
        decile=min(9,int(level//10)); top=min(100,(decile+1)*10); r=curve.get(decile)
        if r: used+=1
        minutes+=(top-level)/(r or rate)*60; level=top
    minutes=round(minutes)
    full=run[-1][0].timestamp()+minutes*60
    return {**base,"available":True,"battery":battery,"rate_per_hour":round(rate,1),"minutes_to_full":minutes,
            "full_at":datetime.fromtimestamp(full,timezone.utc).isoformat(),"samples":len(run),
            "curve_deciles":used,"basis":"measured_curve" if used else "measured_rate",
            "optimistic":not any(d in curve for d in (8,9)) and battery<90}

def charge_curve(rows,min_seconds=600):
    """Charging rate (%/h) per battery decile from past docked observations of this robot."""
    acc={}; prev=None
    for at,st in _samples(rows):
        b=_num(st.get("battery")); docked=st.get("status") in ("docked","charging")
        if prev and docked and b is not None and prev[1] is not None:
            dt=(at-prev[0]).total_seconds()
            if 0<dt<=600 and b>=prev[1]:
                d=min(9,int(prev[1]//10)); a=acc.setdefault(d,[0.,0.]); a[0]+=dt; a[1]+=b-prev[1]
        prev=(at,b) if docked else None
    return {d:g/(t/3600) for d,(t,g) in acc.items() if t>=min_seconds and g>0}

MIN_HISTORY=3

def eta(rows,now=None):
    """Remaining time of the ongoing cleaning, estimated from this home's finished sessions.

    Area method: the current cleaning rate (area/elapsed) against the median area of past
    finished sessions. Duration method: median past duration minus elapsed. Always an
    estimate; no answer without at least MIN_HISTORY finished sessions."""
    now=now or datetime.now(timezone.utc)
    data=sessions(rows,now)["sessions"]
    base={"basis":"past_sessions","estimate":True}
    live=next((x for x in data if x["end_reason"]=="ongoing"),None)
    if not live: return {**base,"available":False,"reason":"not_cleaning"}
    done=[x for x in data if x["end_reason"]=="finished" and x["duration_seconds"]>=120]
    if len(done)<MIN_HISTORY: return {**base,"available":False,"reason":"not_enough_history","finished_sessions":len(done),"needed":MIN_HISTORY}
    def median(v): v=sorted(v); return v[len(v)//2] if v else None
    elapsed=max(0,(now-_t(live["started"])).total_seconds())
    areas=median([x["area_m2"] for x in done if x["area_m2"]])
    area=live["area_m2"] or 0
    if areas and area>0 and elapsed>=180:
        method="area"; remaining=(areas-area)/(area/elapsed)
    else:
        method="duration"; remaining=median([x["duration_seconds"] for x in done])-elapsed
    out={**base,"available":True,"method":method,"sessions_used":len(done),"elapsed_seconds":round(elapsed)}
    if remaining<=0: return {**out,"minutes_left":None,"finish_at":None,"longer_than_usual":True}
    return {**out,"minutes_left":max(1,round(remaining/60)),"finish_at":datetime.fromtimestamp(now.timestamp()+remaining,timezone.utc).isoformat(),"longer_than_usual":False}

def _median(v):
    v=sorted(v); return v[len(v)//2] if v else None

def estimate(rows,commands,rooms=(),now=None):
    """Expected duration of a cleaning before it starts, from this home's finished sessions.

    Each finished session is linked to the start command sent up to 3 minutes before it
    (whole house, or a set of rooms). Same selection seen before -> its median duration.
    Otherwise, when every selected room was once cleaned alone, the single-room medians are
    added up (labelled as such). No history -> no estimate."""
    data=[x for x in sessions(rows,now)["sessions"] if x["end_reason"]=="finished" and x["duration_seconds"]>=60]
    cmds=[]
    for c in commands:
        t=_t(c.get("at"))
        if not t or c.get("action") not in ("start","rooms") or c.get("status") not in ("acknowledged","completed","verified"): continue
        try: args=json.loads(c.get("args") or "{}")
        except ValueError: args={}
        key="all" if c["action"]=="start" else tuple(sorted(str(r) for r in args.get("rooms") or []))
        cmds.append((t,key))
    by={}
    for x in data:
        start=_t(x["started"])
        linked=[k for t,k in cmds if timedelta(0)<=start-t<=timedelta(minutes=3)]
        if linked: by.setdefault(linked[-1],[]).append(x["duration_seconds"])
    want=tuple(sorted(str(r) for r in rooms)) or "all"
    base={"basis":"past_sessions","estimate":True,"rooms":list(rooms)}
    if want in by and len(by[want])>=1:
        return {**base,"available":True,"method":"same_selection","minutes":max(1,round(_median(by[want])/60)),"sessions_used":len(by[want])}
    if want!="all" and all((r,) in by for r in want):
        total=sum(_median(by[(r,)]) for r in want)
        return {**base,"available":True,"method":"sum_of_rooms","minutes":max(1,round(total/60)),"sessions_used":sum(len(by[(r,)]) for r in want)}
    return {**base,"available":False,"reason":"no_history_for_selection"}

def cached(db,key,fn,ttl=20):
    """Recompute only when new telemetry arrived or `ttl` seconds passed (many tabs poll this)."""
    cache=db.__dict__.setdefault("_insight_cache",{})
    mx=db.rows("SELECT MAX(id) AS m FROM telemetry")[0]["m"]
    hit=cache.get(key)
    if hit and hit[0]==mx and time.monotonic()-hit[1]<ttl: return hit[2]
    value=fn(); cache[key]=(mx,time.monotonic(),value); return value

def station_stats(ops):
    """Counts and durations per station action from the local ledger; flags are observations, not diagnoses."""
    by={}
    for o in sorted(ops,key=lambda o:o.get("started") or ""):
        a=by.setdefault(o["action"],{"action":o["action"],"total":0,"ended":0,"uncertain":0,"rejected":0,
                                       "durations":[],"last":None,"recent":[]})
        a["total"]+=1; st=o.get("status")
        if st in ("ended","uncertain","rejected"): a[st]+=1
        if st=="ended":
            t0,t1=_t(o.get("started")),_t(o.get("updated"))
            if t0 and t1 and t1>=t0: a["durations"].append((t1-t0).total_seconds())
        a["last"]=o.get("started"); a["recent"].append(st)
    out=[]
    for a in by.values():
        d=sorted(a.pop("durations")); recent=a.pop("recent")[-5:]
        a["median_seconds"]=round(d[len(d)//2]) if d else None
        a["max_seconds"]=round(d[-1]) if d else None
        # Two or more of the last five attempts not confirmed: worth inspecting, not a fault diagnosis.
        a["repeated_uncertain"]=sum(s in ("uncertain","rejected") for s in recent)>=2
        out.append(a)
    out.sort(key=lambda a:-a["total"])
    return {"basis":"local_ledger","actions":out,"total":sum(a["total"] for a in out)}

router=APIRouter()

@router.get("/api/analytics/sessions")
async def read_sessions(req:Request):
    db=req.app.state.engine.db
    return cached(db,"sessions",lambda:sessions(db.rows("SELECT at,data FROM telemetry ORDER BY id DESC LIMIT 30000")))

@router.get("/api/analytics/charging")
async def read_charging(req:Request):
    db=req.app.state.engine.db
    return cached(db,"charging",lambda:charging(db.rows("SELECT at,data FROM telemetry ORDER BY id DESC LIMIT 400"),
                  history=db.rows("SELECT at,data FROM telemetry WHERE data LIKE '%docked%' OR data LIKE '%charging%' ORDER BY id DESC LIMIT 20000")),ttl=30)

@router.get("/api/analytics/eta")
async def read_eta(req:Request):
    db=req.app.state.engine.db
    return cached(db,"eta",lambda:eta(db.rows("SELECT at,data FROM telemetry ORDER BY id DESC LIMIT 30000")))

@router.get("/api/analytics/estimate")
async def read_estimate(req:Request,rooms:str=""):
    db=req.app.state.engine.db
    ids=tuple(sorted({r for r in rooms.split(",") if r}))[:100]
    if any(len(r)>80 for r in ids): ids=()
    return cached(db,"estimate:"+",".join(ids),lambda:estimate(db.rows("SELECT at,data FROM telemetry ORDER BY id DESC LIMIT 30000"),
        db.rows("SELECT at,action,args,status FROM commands WHERE action IN ('start','rooms') ORDER BY at DESC LIMIT 2000"),ids),ttl=60)

@router.get("/api/station/analytics")
async def read_station_stats(req:Request):
    db=req.app.state.engine.db
    return station_stats(db.rows("SELECT action,status,started,updated FROM station_operations ORDER BY started DESC LIMIT 1000"))
