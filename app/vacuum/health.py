"""Connection history, automatic check after a disconnect, redacted diagnostic report.

- #24 uptime: the polling loop adds the seconds since its previous tick to an hourly
  ledger as "online" or "offline". Time when Vacuum itself was not running is simply not
  in the ledger and is reported as "not observed", never as online.
- #26 auto check: when the connection drops, the layered check runs once in the background
  (at most every 10 minutes), its first problem is logged and shown in the banner.
- #25 report: one JSON file for a support request. Secrets and personal values (tokens,
  keys, robot name, addresses) are replaced before the file leaves the server.
"""
import asyncio, json, os, platform, re, sys, time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from fastapi import APIRouter, Request
from fastapi.responses import Response
from . import __version__
from .eventcodes import code as event_code

router=APIRouter(prefix="/api/system")
TICK_CAP=90          # a gap longer than this between ticks was not observed
AUTO_CHECK_EVERY=600
KEEP_DAYS=31

def init(db):
    db.write("CREATE TABLE IF NOT EXISTS uptime(hour TEXT PRIMARY KEY, online REAL NOT NULL DEFAULT 0, offline REAL NOT NULL DEFAULT 0)")

def _hour(dt): return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H")

def record(e,now=None,mono=None):
    """Called once per polling cycle."""
    mono=time.monotonic() if mono is None else mono; now=now or datetime.now(timezone.utc)
    last=e.__dict__.get("_uptime_tick"); e._uptime_tick=mono
    if last is None: return
    dt=mono-last
    if not 0<dt<=TICK_CAP: return
    col="online" if e.online else "offline"
    e.db.write(f"INSERT INTO uptime(hour,{col}) VALUES(?,?) ON CONFLICT(hour) DO UPDATE SET {col}={col}+excluded.{col}",(_hour(now),dt))
    if now.minute==0 and now.second<35:
        e.db.write("DELETE FROM uptime WHERE hour<?",(_hour(now-timedelta(days=KEEP_DAYS)),))

def summary(db,hours,now=None):
    now=now or datetime.now(timezone.utc)
    since=now-timedelta(hours=hours)
    r=db.rows("SELECT COALESCE(SUM(online),0) AS online,COALESCE(SUM(offline),0) AS offline FROM uptime WHERE hour>=?",(_hour(since),))[0]
    observed=r["online"]+r["offline"]
    stamp=since.strftime("%Y-%m-%dT%H:%M:%S")
    drops=db.rows("SELECT COUNT(*) AS n FROM events WHERE kind='connection' AND at>=? AND data LIKE '%\"offline\"%'",(stamp,))[0]["n"]
    return {"hours":hours,"observed_seconds":round(observed),"online_seconds":round(r["online"]),"offline_seconds":round(r["offline"]),
            "percent":round(100*r["online"]/observed,1) if observed>=60 else None,
            "coverage":round(min(1,observed/(hours*3600)),3),"disconnects":drops}

def outages(db,limit=10):
    rows=db.rows("SELECT at,data FROM events WHERE kind='connection' ORDER BY id DESC LIMIT 200")
    out=[]; end=None
    for r in rows:   # newest first
        d=json.loads(r["data"]) if r["data"] else {}
        if d.get("status")=="online": end=r["at"]
        elif d.get("status")=="offline":
            out.append({"from":r["at"],"to":end}); end=None
            if len(out)>=limit: break
    return out

@router.get("/uptime")
async def uptime(req:Request):
    db=req.app.state.engine.db
    return {"day":summary(db,24),"week":summary(db,24*7),"outages":outages(db)}

# ---- #26: automatic check when the connection drops ------------------------------------
def schedule_auto_check(e):
    last=e.__dict__.get("_auto_check_at",float("-inf"))
    if time.monotonic()-last<AUTO_CHECK_EVERY or e.p.name in ("none","simulator"): return None
    e._auto_check_at=time.monotonic()
    t=asyncio.ensure_future(auto_check(e)); e._auto_check_task=t   # keep a reference
    return t

async def auto_check(e):
    from .check import checked
    try: r=await checked(e)
    except Exception: return None   # diagnostics must never break polling
    first=next((x for x in r["layers"] if x["id"]==r["first_problem"]),None)
    hint={"at":r["at"],"ok":r["ok"],"title":first["title"] if first else None,"detail":first["detail"] if first else None,"advice":first.get("advice") if first else None}
    e.db.write("INSERT OR REPLACE INTO metadata VALUES('auto_check',?)",(json.dumps(hint,ensure_ascii=False),))
    e.db.event("connection",{"status":"diagnosed","result":("Автопроверка: шаг «"+first["title"]+"» — "+(first.get("advice") or first["detail"])) if first else "Автопроверка: все шаги в порядке"})
    return hint

def offline_hint(e):
    """The automatic check's finding while the connection is still down."""
    if e.online: return None
    rows=e.db.rows("SELECT value FROM metadata WHERE key='auto_check'")
    if not rows: return None
    try: h=json.loads(rows[0]["value"])
    except ValueError: return None
    return h if h.get("title") and not h.get("ok",True) else None

# ---- #25: redacted diagnostic report ----------------------------------------------------
SENSITIVE=re.compile(r"(TOKEN|_AK|KEY|NICK|PASSWORD|SECRET|URL|CERT|ENTITY|ENTITIES|AREAS|ROOM|MAP|DEVICE)",re.I)
MASK="‹скрыто›"

def secrets_in_env():
    vals=set()
    for k,v in os.environ.items():
        if not re.fullmatch(r"(?:VACUUM|ECOVACS|HA)_[A-Z0-9_]+",k) or not v or len(v)<3: continue
        if SENSITIVE.search(k):
            vals.add(v)
            if v.startswith("{"):            # JSON maps (HA_SENSOR_ENTITIES): each entity id on its own
                try: vals.update(x for x in json.loads(v).values() if isinstance(x,str) and len(x)>=3)
                except (ValueError,AttributeError): pass
            if k=="HA_URL":
                u=urlsplit(v)
                if u.hostname: vals.add(u.hostname)
                if u.netloc: vals.add(u.netloc)
    return sorted(vals,key=len,reverse=True)

def redact(text,values):
    for v in values: text=text.replace(v,MASK)
    # Addresses that slipped through (event history, error messages).
    text=re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b",lambda m:m.group(0) if m.group(0).startswith("127.") else "‹адрес›",text)
    return text

def settings_view():
    out={}
    for k in sorted(os.environ):
        if not re.fullmatch(r"(?:VACUUM|ECOVACS|HA)_[A-Z0-9_]+",k): continue
        v=os.environ[k]
        out[k]=("задано" if v else "пусто") if SENSITIVE.search(k) else v[:80]
    return out

async def local_ha_view(req):
    """The built-in Home Assistant: its state, the connection journal and the tail of its own log
    (all masked). Without them a report could not tell why signing in did not work. The journal
    and the log only for this computer, like the journal window."""
    m=getattr(req.app.state,"local_ha",None)
    if not m: return None
    out={"status":m.status()}
    from .setup import LOOPBACK
    from .security import client_ip
    if client_ip(req) in LOOPBACK:
        out["journal"]=m.entries()[-60:]
        try: out["log"]=(await m.log_tail(120)).splitlines() if os.getenv("VACUUM_HA_ENGINE") else []
        except Exception: out["log"]=[]
    return out

@router.get("/report")
async def report(req:Request):
    from .check import checked
    e=req.app.state.engine
    try: check=await checked(e)
    except Exception as exc: check={"error":type(exc).__name__}
    events=e.db.rows("SELECT at,kind,data FROM events WHERE kind IN ('connection','command','schedule','settings','setup','login','automation') ORDER BY id DESC LIMIT 80")
    for ev in events:
        try: ev["data"]=json.loads(ev["data"])
        except (TypeError,ValueError): pass
        ev["code"]=event_code(ev["kind"],ev["data"])
        if isinstance(ev["data"],dict): ev["data"].pop("address",None)
    body={"report":"Vacuum diagnostic report","created":datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
          "version":__version__,"python":sys.version.split()[0],"platform":platform.platform(terse=True),
          "provider":e.p.name,"online":e.online,"error":e.error,"capabilities":e.caps,
          "state":{k:e.state.get(k) for k in ("status","battery","station")},
          "check":check,"uptime":{"day":summary(e.db,24),"week":summary(e.db,24*7)},
          "settings":settings_view(),"recent_events":events,"home_assistant":await local_ha_view(req),
          "note":"Токены, ключи, имя робота, адреса и сущности заменены на «‹скрыто›». Перед отправкой файл можно открыть и проверить."}
    text=redact(json.dumps(body,ensure_ascii=False,indent=2),secrets_in_env())
    name="vacuum-report-"+datetime.now().strftime("%Y%m%d-%H%M")+".json"
    return Response(text,media_type="application/json",headers={"Content-Disposition":f'attachment; filename="{name}"'})
