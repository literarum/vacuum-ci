"""In-app connection setup: find the robot, test the connection, apply it live.

Allowed only from this computer (loopback) so keys never travel over the network,
and disabled with VACUUM_SETUP=0 (e.g. Docker, where .env is managed outside).
The candidate connection is tested before anything is saved; secrets are never
returned to the browser. A password for the local server is generated when a real
adapter is configured and none exists, and the current browser is signed in.
"""
import asyncio, contextlib, hmac, json, os, re, secrets, sys, time
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from .config import load_config, save_config
from .security import client_ip, new_session
from .providers import ProviderError, HomeAssistant
from . import tlspin
from .ha_bindings import suggest as suggest_bindings, CONTROL_FIELDS
import logging
log=logging.getLogger("vacuum.setup")
from .station import SENSORS

ROOT=Path(__file__).resolve().parents[1]
LOOPBACK={"127.0.0.1","::1","localhost","testclient"}
# v0.27: a robot is connected only through Home Assistant — the one Vacuum runs itself for the
# ECOVACS account, or the person's own. The demo mode and the Open API key are gone.
FIELDS={"home_assistant":{"HA_URL":False,"HA_TOKEN":True,"HA_ENTITY":False,"HA_MAP_ENTITY":False,"HA_TLS_CERT":False}}
SECRETS={"HA_TOKEN"}
RETIRED_KEYS=("ECOVACS_AK","ECOVACS_NICK","ECOVACS_REGION","ECOVACS_BASE_URL")
# A different robot or HA server invalidates bindings made for the previous one.
HA_BINDINGS=("HA_CONTROLS","HA_STATION_ENTITY","HA_STATION_SENSORS","HA_BATTERY_ENTITY","HA_GEOMETRY_ENTITY",
             "HA_ROOM_AREAS","HA_ROOM_FRAME","HA_ROOM_REVISION")
SESSION_SECONDS=43200

class SetupBody(BaseModel):
    provider:Literal["home_assistant"]
    values:dict[str,str]=Field(default_factory=dict,max_length=10)

def config_path():
    return Path(os.getenv("VACUUM_CONFIG_FILE") or ROOT/".env")

def guard(req:Request):
    if os.getenv("VACUUM_SETUP","1")=="0": raise HTTPException(403,"Setup from the browser is disabled")
    # Behind a trusted reverse proxy the peer is the proxy itself (often 127.0.0.1); the real
    # client address decides, so setup is never opened to the network by a local proxy (#29).
    host=client_ip(req)
    # The «other devices» listener (v0.34) never reaches setup, whatever address a request has.
    if host not in LOOPBACK or req.scope.get("vacuum_lan"): raise HTTPException(403,"Setup is only available on this computer")

def clean(body:SetupBody,discovery=False,req=None):
    """Validated settings for the chosen adapter; empty secret = keep the saved one."""
    allowed=FIELDS[body.provider]; cfg={}
    for k,v in body.values.items():
        if k not in allowed: raise HTTPException(422,"Unknown setting")
        v=v.strip()
        if len(v)>(tlspin.MAX_B64 if k=="HA_TLS_CERT" else 512) or "\n" in v or "\r" in v: raise HTTPException(422,"Invalid setting value")
        if not v and k in SECRETS: v=os.getenv(k,"")
        cfg[k]=v
    for k in allowed:
        if k in SECRETS and not cfg.get(k): cfg[k]=os.getenv(k,"")
    if body.provider=="home_assistant" and cfg.get("HA_URL"):
        from .setup_auto import normalize_ha_url
        cfg["HA_URL"]=normalize_ha_url(cfg["HA_URL"])   # "homeassistant.local:8123/lovelace/0" → base address
    if body.provider=="home_assistant" and req is not None:
        # A token obtained by signing in to HA (kept server-side) wins over an older saved one.
        from .ha_login import token_for
        signed=token_for(req,cfg.get("HA_URL","").strip().rstrip("/"))
        if signed and not body.values.get("HA_TOKEN","").strip(): cfg["HA_TOKEN"]=signed
    if body.provider=="home_assistant":
        u=urlsplit(cfg.get("HA_URL",""))
        try: u.port
        except ValueError: raise HTTPException(422,"Invalid Home Assistant address") from None
        if u.scheme not in ("http","https") or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise HTTPException(422,"Invalid Home Assistant address")
        cfg["HA_URL"]=cfg["HA_URL"].rstrip("/")
        if not cfg.get("HA_TOKEN"): raise HTTPException(422,"Enter the Home Assistant token")
        entity=cfg.get("HA_ENTITY","")
        if (entity or not discovery) and not re.fullmatch(r"vacuum\.[a-z0-9_]+",entity): raise HTTPException(422,"Choose the robot")
        if cfg.get("HA_MAP_ENTITY") and not re.fullmatch(r"(image|camera)\.[a-z0-9_]+",cfg["HA_MAP_ENTITY"]): raise HTTPException(422,"Invalid map entity")
        if cfg.get("HA_TLS_CERT"):
            try: tlspin.decode(cfg["HA_TLS_CERT"])
            except ValueError: raise HTTPException(422,"Invalid certificate") from None
            if not cfg["HA_URL"].startswith("https://"): cfg["HA_TLS_CERT"]=""
    return cfg

def stale_bindings(cfg):
    return bool(os.getenv("HA_ENTITY")) and (os.getenv("HA_ENTITY")!=cfg.get("HA_ENTITY") or os.getenv("HA_URL","").rstrip("/")!=cfg.get("HA_URL"))

@contextlib.contextmanager
def overlay(values):
    """Providers read os.environ in their (synchronous) constructors; overlay briefly."""
    saved={k:os.environ.get(k) for k in values}
    try:
        for k,v in values.items(): os.environ[k]=v
        yield
    finally:
        for k,v in saved.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v

def build(req,provider,cfg,discovery=False):
    env=dict(cfg)
    if provider=="home_assistant":
        if discovery and not env.get("HA_ENTITY"): env["HA_ENTITY"]="vacuum.setup_probe"
        env.setdefault("HA_MAP_ENTITY","")
        if stale_bindings(cfg) or discovery:
            env.update({k:"{}" if k in ("HA_CONTROLS","HA_STATION_SENSORS","HA_ROOM_AREAS") else "" for k in HA_BINDINGS})
    try:
        with overlay(env):
            p=HomeAssistant()
    except (RuntimeError,ValueError): raise HTTPException(422,"Invalid connection settings") from None
    transport=getattr(req.app.state,"setup_transport",None)   # tests only
    if transport and hasattr(p,"http"):
        old=p.http; p.http=httpx.AsyncClient(base_url=old.base_url,headers=old.headers,transport=transport)
    return p

async def close(p):
    if hasattr(p,"close"):
        with contextlib.suppress(Exception): await p.close()

router=APIRouter(prefix="/api/setup")

@router.get("")
async def status(req:Request):
    try: guard(req); allowed=True; reason=None
    except HTTPException as e: allowed=False; reason=e.detail
    e=req.app.state.engine
    values={k:os.getenv(k,"") for p in FIELDS.values() for k in p if k not in SECRETS}
    return {"allowed":allowed,"reason":reason,"provider":e.p.name,"retired":getattr(e.p,"retired",None),"values":values,
            "secrets":{k:bool(os.getenv(k)) for k in SECRETS},"password_set":bool(req.app.state.auth["token"]),
            "local_ha":is_local_ha()}

def is_local_ha():
    """The saved Home Assistant is the one Vacuum runs itself ("Аккаунт ECOVACS")."""
    port=os.getenv("VACUUM_HA_PORT")
    return os.getenv("VACUUM_HA_MANAGED")=="1" and bool(port) and os.getenv("HA_URL","").rstrip("/")==f"http://127.0.0.1:{port}"

@router.post("/discover")
async def discover(body:SetupBody,req:Request):
    guard(req)
    cfg=clean(body,discovery=True,req=req)
    if cfg["HA_URL"].startswith("https://") and not cfg.get("HA_TLS_CERT"):
        cert=await asyncio.to_thread(tlspin.untrusted,cfg["HA_URL"])
        if cert:
            der=tlspin.decode(cert)
            return {"devices":[],"maps":[],"certificate":{"der":cert,"fingerprint":tlspin.fingerprint(der)}}
    from .setup_auto import resolve_ha, raise_ha
    status,url=await resolve_ha(req,cfg["HA_URL"],cfg["HA_TOKEN"],cfg.get("HA_TLS_CERT",""))
    if status!="ok": raise_ha(status)
    moved=url!=cfg["HA_URL"]; cfg["HA_URL"]=url
    p=build(req,body.provider,cfg,discovery=True)
    try:
        rows=await p._call("GET","/api/states")
        if not isinstance(rows,list): raise ProviderError("Invalid HA state list")
        devices=[]; maps=[]
        for x in rows:
            if not isinstance(x,dict) or not isinstance(x.get("entity_id"),str): continue
            ident=x["entity_id"]; a=x.get("attributes") if isinstance(x.get("attributes"),dict) else {}
            name=str(a.get("friendly_name") or ident)[:100]
            if re.fullmatch(r"vacuum\.[a-z0-9_]+",ident) and len(devices)<100:
                b=a.get("battery_level")
                devices.append({"id":ident,"name":name,"state":str(x.get("state",""))[:30],
                                "battery":b if isinstance(b,(int,float)) and not isinstance(b,bool) else None})
            elif re.fullmatch(r"(image|camera)\.[a-z0-9_]+",ident) and len(maps)<100:
                maps.append({"id":ident,"name":name})
        # Suggest maps that belong to a found robot (same object id prefix) first.
        stems=[d["id"].split(".",1)[1] for d in devices]
        maps.sort(key=lambda m:(not any(s in m["id"] for s in stems),m["id"]))
        return {"devices":devices,"maps":maps[:30],**({"url":url} if moved else {})}
    except ProviderError:
        raise HTTPException(502,"Could not reach the service; check the address") from None
    finally: await close(p)

async def probe(p):
    """Read state and rooms once; returns a summary or raises a user-facing error."""
    try: state=await p.read()
    except ProviderError as exc:
        if "unique robot nickname" in str(exc): raise HTTPException(409,"Robot name is not unique in the account; rename it in ECOVACS HOME") from None
        raise HTTPException(502,"Robot did not answer; check the settings and that the robot is online") from None
    if state.get("status") in ("unknown","unavailable",None): raise HTTPException(502,"Robot did not answer; check the settings and that the robot is online")
    try: m=await p.map(); rooms=len(m.get("rooms") or []); kind=m.get("kind")
    except (ProviderError,ValueError,TypeError,KeyError,AttributeError): rooms=None; kind=None
    return {"status":state.get("status"),"battery":state.get("battery"),"station":state.get("station"),"rooms":rooms,"map_kind":kind}

# The connection journal (built-in Home Assistant, v0.30) also records robot checks in Russian.
PROBE_TEXT={"Robot did not answer; check the settings and that the robot is online":"Робот не ответил: проверьте, что он включён и подключён к Wi-Fi.",
            "Robot name is not unique in the account; rename it in ECOVACS HOME":"В аккаунте несколько роботов с одним именем: переименуйте одного в ECOVACS HOME."}
def journal(req,level,text,hint=None):
    local=getattr(req.app.state,"local_ha",None)
    if local: local.note(level,text,hint=hint,source="setup")

async def checked(req,p):
    try: summary=await probe(p)
    except HTTPException as exc:
        journal(req,"error","Проверка связи с роботом не пройдена. "+PROBE_TEXT.get(str(exc.detail),str(exc.detail)),
                hint="Откройте ECOVACS HOME: если робот там тоже не на связи, перезапустите его и роутер.")
        raise
    journal(req,"ok","Робот на связи"+(f", заряд {round(summary['battery'])} %" if isinstance(summary.get("battery"),(int,float)) else ""))
    return summary

@router.post("/test")
async def test(body:SetupBody,req:Request):
    guard(req)
    p=build(req,body.provider,clean(body,req=req))
    try: return {"ok":True,"state":await checked(req,p)}
    finally: await close(p)

@router.post("/apply")
async def apply(body:SetupBody,req:Request):
    guard(req)
    rt=req.app.state.runtime; e=req.app.state.engine
    if e.workflows.active() or e.drive.active(): raise HTTPException(409,"Finish the running program or manual drive first")
    cfg=clean(body,req=req)
    p=build(req,body.provider,cfg)
    try: summary=await checked(req,p)
    except HTTPException: await close(p); raise
    path=config_path(); saved={}
    try: load_config(path,saved)
    except (OSError,ValueError): raise HTTPException(409,"The settings file is damaged; fix or remove .env") from None
    changed=saved.get("VACUUM_PROVIDER","none")!=body.provider
    if body.provider=="home_assistant" and stale_bindings(cfg):
        for k in HA_BINDINGS: saved.pop(k,None); os.environ.pop(k,None)
    saved.update(cfg); saved["VACUUM_PROVIDER"]=body.provider
    if changed: saved.pop("VACUUM_DB",None)
    # Leftovers of the retired Open API connection (its key is a secret) are removed.
    for k in RETIRED_KEYS: saved.pop(k,None); os.environ.pop(k,None)
    # The built-in Home Assistant runs with Vacuum only while it is the connection in use: another
    # choice turns its autostart off (its files stay, so switching back is quick).
    port=saved.get("VACUUM_HA_PORT","")
    uses_local=body.provider=="home_assistant" and bool(port) and cfg.get("HA_URL","").rstrip("/")==f"http://127.0.0.1:{port}"
    stop_local=saved.get("VACUUM_HA_MANAGED")=="1" and not uses_local
    if stop_local: saved["VACUUM_HA_MANAGED"]="0"
    auth=req.app.state.auth; password=None
    if len(auth["token"])<16:
        password=secrets.token_urlsafe(18)
        saved["VACUUM_TOKEN"]=password
    try: save_config(path,saved)
    except (OSError,ValueError):
        await close(p); raise HTTPException(500,"Could not save the settings file") from None
    os.environ.update({k:v for k,v in cfg.items()}); os.environ["VACUUM_PROVIDER"]=body.provider
    if changed: os.environ.pop("VACUUM_DB",None)
    if stop_local:
        os.environ["VACUUM_HA_MANAGED"]="0"
        local=getattr(req.app.state,"local_ha",None)
        if local: asyncio.get_running_loop().create_task(local.stop())
    if password: auth["token"]=password; os.environ["VACUUM_TOKEN"]=password
    try: await rt.swap(p)
    except Exception:
        raise HTTPException(500,"Connection saved but could not start; restart Vacuum") from None
    how="аккаунт ECOVACS" if uses_local else "Home Assistant"
    journal(req,"ok","Подключение сохранено: "+how)
    req.app.state.engine.db.event("setup",{"result":"Подключение сохранено: "+how+(" · создан пароль входа" if password else "")})
    response=JSONResponse({"ok":True,"provider":body.provider,"state":summary,"password":password,"config_file":path.name})
    if password:
        # Keep this browser signed in: the user should not have to retype a fresh password.
        sid=new_session(req.app.state,req,SESSION_SECONDS)
        response.set_cookie("vacuum_session",sid,max_age=SESSION_SECONDS,httponly=True,samesite="strict",secure=req.url.scheme=="https")
    return response


# ---- Home Assistant address (item: find HA on the local network) -------------------------

@router.post("/ha-probe")
async def ha_probe(req:Request):
    """Try the usual HA addresses; fixed list only (no user-controlled targets)."""
    guard(req)
    from .setup_auto import find_ha
    return {"url":await find_ha(req)}

# ---- Password reset with a code shown only on this computer -----------------------------------
RESET_SECONDS=600

def reset_file(): return config_path().parent/"vacuum-reset-code.txt"

def show_file(path):
    """Open a file in the system's default viewer (Notepad, TextEdit, the desktop's viewer)."""
    import subprocess
    with contextlib.suppress(OSError,AttributeError):
        if sys.platform=="win32": os.startfile(str(path))
        elif sys.platform=="darwin": subprocess.Popen(["open",str(path)])
        else: subprocess.Popen(["xdg-open",str(path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def write_reset_file(path, text):
    # Publish only after writing a private sibling. Never follow an existing link.
    temp=path.with_name(".reset-"+secrets.token_hex(16))
    if os.name=="nt":
        import win32api, win32con, win32file, win32security as sec
        token=sec.OpenProcessToken(win32api.GetCurrentProcess(),win32con.TOKEN_QUERY)
        sid=sec.ConvertSidToStringSid(sec.GetTokenInformation(token,sec.TokenUser)[0])
        attrs=sec.SECURITY_ATTRIBUTES()
        attrs.SECURITY_DESCRIPTOR=sec.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"D:P(A;;FA;;;{sid})",sec.SDDL_REVISION_1)
        handle=win32file.CreateFile(str(temp),win32con.GENERIC_WRITE,0,attrs,
                                    win32con.CREATE_NEW,win32con.FILE_ATTRIBUTE_NORMAL,None)
        try:
            try: win32file.WriteFile(handle,text.encode("utf-8"))
            finally: handle.Close()
            os.replace(temp,path)
        finally: temp.unlink(missing_ok=True)
    else:
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as h: h.write(text)
            os.replace(temp,path)
        finally: temp.unlink(missing_ok=True)

@router.post("/password/request")
async def password_request(req:Request):
    guard(req)
    auth=req.app.state.auth
    if not auth["token"]: raise HTTPException(409,"No password is set")
    saved={}
    with contextlib.suppress(OSError,ValueError): load_config(config_path(),saved)
    if saved.get("VACUUM_TOKEN")!=auth["token"]: raise HTTPException(409,"The password is set outside the settings file; change it there")
    code=f"{secrets.randbelow(10**6):06d}"
    req.app.state.reset={"code":code,"until":time.time()+RESET_SECONDS,"attempts":0}
    # Proof of access to this computer: the launcher console and a private file.
    print(f"\nVacuum: код сброса пароля {code} (действует 10 минут)\n",file=sys.stderr,flush=True)
    try:
        f=reset_file()
        write_reset_file(f,f"Код сброса пароля Vacuum: {code}\nДействует 10 минут.\n")
        where=f.name
        # Vacuum runs without a console window: show the code on this computer's screen.
        if os.getenv("VACUUM_OPEN_FILES","1")!="0": show_file(f)
    except OSError: where=None
    return {"ok":True,"file":where,"minutes":RESET_SECONDS//60}

class ResetBody(BaseModel):
    code:str=Field(min_length=6,max_length=6,pattern=r"^[0-9]{6}$")

@router.post("/password/reset")
async def password_reset(body:ResetBody,req:Request):
    guard(req)
    r=getattr(req.app.state,"reset",None)
    if not r or time.time()>r["until"] or r["attempts"]>=5:
        req.app.state.reset=None; raise HTTPException(409,"The code has expired; request a new one")
    r["attempts"]+=1
    if not hmac.compare_digest(body.code,r["code"]): raise HTTPException(422,"Wrong code")
    req.app.state.reset=None
    with contextlib.suppress(OSError): reset_file().unlink()
    password=secrets.token_urlsafe(18); saved={}
    try: load_config(config_path(),saved)
    except (OSError,ValueError): raise HTTPException(409,"The settings file is damaged; fix or remove .env") from None
    saved["VACUUM_TOKEN"]=password
    try: save_config(config_path(),saved)
    except (OSError,ValueError): raise HTTPException(500,"Could not save the settings file") from None
    req.app.state.auth["token"]=password; os.environ["VACUUM_TOKEN"]=password
    req.app.state.sessions.clear(); req.app.state.__dict__.get("session_info",{}).clear()   # every other browser must sign in with the new password
    req.app.state.engine.db.event("login",{"result":"Пароль сброшен кодом с этого компьютера"})
    response=JSONResponse({"ok":True,"password":password})
    sid=new_session(req.app.state,req,SESSION_SECONDS)
    response.set_cookie("vacuum_session",sid,max_age=SESSION_SECONDS,httponly=True,samesite="strict",secure=req.url.scheme=="https")
    return response

# ---- Home Assistant station bindings -------------------------------------------------------------
def current_bindings():
    def obj(k):
        try: v=json.loads(os.getenv(k,"{}")); return v if isinstance(v,dict) else {}
        except ValueError: return {}
    return {"controls":obj("HA_CONTROLS"),"sensors":obj("HA_STATION_SENSORS"),
            "station":os.getenv("HA_STATION_ENTITY",""),"battery":os.getenv("HA_BATTERY_ENTITY","")}

def _keys(name):
    try: v=json.loads(os.getenv(name,"[]")); return set(v) if isinstance(v,list) else set()
    except ValueError: return set()

def flat(b):
    """{"control:empty": "button.x", "sensor:dust_bag": ..., "station": ..., "battery": ...}"""
    out={"control:"+k:v for k,v in b["controls"].items()}
    out.update({"sensor:"+k:v for k,v in b["sensors"].items()})
    out["station"]=b.get("station",""); out["battery"]=b.get("battery","")
    return out

def unflat(f):
    b={"controls":{},"sensors":{},"station":f.get("station",""),"battery":f.get("battery","")}
    for k,v in f.items():
        if k.startswith("control:"): b["controls"][k[8:]]=v
        elif k.startswith("sensor:"): b["sensors"][k[7:]]=v
    return b

def apply_bindings(p,b):
    """Hand new bindings to the running Home Assistant adapter without a reconnect."""
    from .controls import HAControls
    p.controls=HAControls(p,{k:v for k,v in b["controls"].items() if v})
    p.station_sensors={k:v for k,v in b["sensors"].items() if v}
    p.station_entity=b["station"]; p.battery_entity=b["battery"]
    p._cached_state=None

def remember_bindings(b,auto,manual):
    controls={k:v for k,v in b["controls"].items() if v}; sensors={k:v for k,v in b["sensors"].items() if v}
    updates={"HA_CONTROLS":json.dumps(controls,separators=(",",":")),"HA_STATION_SENSORS":json.dumps(sensors,separators=(",",":")),
             "HA_STATION_ENTITY":b["station"],"HA_BATTERY_ENTITY":b["battery"],
             "HA_BINDINGS_AUTO":json.dumps(sorted(auto),separators=(",",":")),"HA_BINDINGS_MANUAL":json.dumps(sorted(manual),separators=(",",":"))}
    saved={}
    load_config(config_path(),saved); saved.update(updates); save_config(config_path(),saved)
    os.environ.update(updates)

async def auto_bind(engine):
    """v0.36.0: bind the station by itself. Fills only empty fields with unambiguous matches and
    never touches a field the person set by hand. Returns the fields it filled."""
    p=engine.p
    if p.name!="home_assistant" or engine.workflows.active() or engine.drive.active() or engine.station.active(): return []
    try: states=await p._call("GET","/api/states")
    except ProviderError: return []
    sug=flat(suggest_bindings(states,p.entity)); cur=flat(current_bindings())
    manual=_keys("HA_BINDINGS_MANUAL"); auto=_keys("HA_BINDINGS_AUTO")
    used=set(v for v in cur.values() if v)
    filled=[]
    for k,v in sug.items():
        if v and not cur.get(k) and k not in manual and v not in used:
            cur[k]=v; used.add(v); auto.add(k); filled.append(k)
    if not filled: return []
    b=unflat(cur)
    try: remember_bindings(b,auto,manual)
    except (OSError,ValueError) as exc:
        log.warning("auto-bind: settings not saved: %s",exc); return []
    apply_bindings(p,b)
    names=suggest_bindings([],p.entity)["labels"]
    engine.db.event("setup",{"result":"Станция настроена автоматически: "+", ".join(names.get(k,k) for k in filled)})
    return filled

async def auto_bind_loop(app,first=20,often=120,later=900):
    """Runs for the life of the server: Home Assistant creates the station entities a little
    after the robot connects (and again after the T30 fix restarts it)."""
    await asyncio.sleep(first); started=time.monotonic()
    while True:
        e=getattr(app.state,"engine",None)
        if e is not None:
            try: await auto_bind(e)
            except Exception as exc: log.warning("auto-bind failed: %s: %s",type(exc).__name__,exc)
            try:
                from .robot_errors import ensure
                await ensure(e)
            except Exception as exc: log.warning("error sensor: %s",type(exc).__name__)
            try: await e.sensing.bind()          # v0.45: Wi-Fi level and mop sensors
            except Exception as exc: log.warning("sensors: %s",type(exc).__name__)
        await asyncio.sleep(often if time.monotonic()-started<1800 else later)

@router.get("/ha-bindings")
async def ha_bindings(req:Request):
    guard(req)
    p=req.app.state.engine.p
    if p.name!="home_assistant": raise HTTPException(409,"Home Assistant is not connected")
    try: states=await p._call("GET","/api/states")
    except ProviderError: raise HTTPException(502,"Could not reach the service; check the address") from None
    return {"suggested":suggest_bindings(states,p.entity),"current":current_bindings(),
            "auto":sorted(_keys("HA_BINDINGS_AUTO")),"manual":sorted(_keys("HA_BINDINGS_MANUAL"))}

@router.get("/ha-bindings/summary")
async def ha_bindings_summary(req:Request):
    """What the dock page shows: how many station parts are bound and whether Vacuum did it."""
    cur=flat(current_bindings()); auto=_keys("HA_BINDINGS_AUTO"); manual=_keys("HA_BINDINGS_MANUAL")
    bound=[k for k,v in cur.items() if v]
    return {"bound":len(bound),"auto":len([k for k in bound if k in auto and k not in manual]),"manual":len([k for k in bound if k in manual]),
            "actions":[k[8:] for k in bound if k in ("control:empty","control:wash","control:dry","control:clean_base")],
            "battery":bool(cur.get("battery")),"station":bool(cur.get("station"))}

class BindingsBody(BaseModel):
    controls:dict[str,str]=Field(default_factory=dict,max_length=20)
    sensors:dict[str,str]=Field(default_factory=dict,max_length=20)
    station:str=Field(default="",max_length=120)
    battery:str=Field(default="",max_length=120)

@router.post("/ha-bindings")
async def save_bindings(body:BindingsBody,req:Request):
    guard(req)
    rt=req.app.state.runtime; e=req.app.state.engine
    if e.p.name!="home_assistant": raise HTTPException(409,"Home Assistant is not connected")
    if e.workflows.active() or e.drive.active() or e.station.active(): raise HTTPException(409,"Finish the running program or manual drive first")
    for k,v in body.controls.items():
        if k not in CONTROL_FIELDS or (v and not re.fullmatch(CONTROL_FIELDS[k][0]+r"\.[a-z0-9_]+",v)): raise HTTPException(422,"Invalid entity for a station control")
    for k,v in body.sensors.items():
        if k not in SENSORS or (v and not re.fullmatch(r"(sensor|binary_sensor)\.[a-z0-9_]+",v)): raise HTTPException(422,"Invalid entity for a station sensor")
    for v in (body.station,body.battery):
        if v and not re.fullmatch(r"sensor\.[a-z0-9_]+",v): raise HTTPException(422,"Invalid entity for a station sensor")
    controls={k:v for k,v in body.controls.items() if v}; sensors={k:v for k,v in body.sensors.items() if v}
    if len(set(controls.values()))!=len(controls) or len(set(sensors.values()))!=len(sensors): raise HTTPException(422,"The same entity is chosen twice")
    # What the person changed against what Vacuum bound or found is theirs from now on.
    before=flat(current_bindings())
    chosen=flat({"controls":body.controls,"sensors":body.sensors,"station":body.station,"battery":body.battery})
    manual=_keys("HA_BINDINGS_MANUAL")|{k for k,v in chosen.items() if (v or "")!=(before.get(k) or "")}
    auto=_keys("HA_BINDINGS_AUTO")-manual
    updates={"HA_CONTROLS":json.dumps(controls,separators=(",",":")),"HA_STATION_SENSORS":json.dumps(sensors,separators=(",",":")),
             "HA_STATION_ENTITY":body.station,"HA_BATTERY_ENTITY":body.battery,
             "HA_BINDINGS_AUTO":json.dumps(sorted(auto),separators=(",",":")),"HA_BINDINGS_MANUAL":json.dumps(sorted(manual),separators=(",",":"))}
    keep={k:os.getenv(k,"") for k in ("HA_URL","HA_TOKEN","HA_ENTITY","HA_MAP_ENTITY","HA_TLS_CERT","HA_GEOMETRY_ENTITY","HA_ROOM_FRAME","HA_ROOM_REVISION")}
    keep["HA_ROOM_AREAS"]=os.getenv("HA_ROOM_AREAS") or "{}"
    try:
        with overlay({**keep,**updates}): p=HomeAssistant()
    except (RuntimeError,ValueError): raise HTTPException(422,"Invalid connection settings") from None
    transport=getattr(req.app.state,"setup_transport",None)
    if transport: old=p.http; p.http=httpx.AsyncClient(base_url=old.base_url,headers=old.headers,transport=transport)
    try: await probe(p)
    except HTTPException: await close(p); raise
    saved={}
    try: load_config(config_path(),saved)
    except (OSError,ValueError): await close(p); raise HTTPException(409,"The settings file is damaged; fix or remove .env") from None
    saved.update(updates)
    try: save_config(config_path(),saved)
    except (OSError,ValueError): await close(p); raise HTTPException(500,"Could not save the settings file") from None
    os.environ.update(updates)
    try: await rt.swap(p)
    except Exception: raise HTTPException(500,"Connection saved but could not start; restart Vacuum") from None
    req.app.state.engine.db.event("setup",{"result":f"Привязки станции сохранены: команд {len(controls)}, датчиков {len(sensors)}"})
    return {"ok":True,"controls":len(controls),"sensors":len(sensors)}

# ---- #30: secrets in the OS keychain (optional) -----------------------------------------------
from .config import _keyring, secret_store, PLACEHOLDER, SECRET_KEYS

def _raw_config():
    raw={}
    path=config_path()
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            k,sep,v=line.strip().partition("=")
            if sep: raw[k.strip()]=v.strip().strip("\"'")
    return raw

@router.get("/secret-store")
async def get_secret_store(req:Request):
    guard(req)
    try: raw=_raw_config()
    except OSError: raw={}
    return {"store":secret_store(raw),"available":_keyring() is not None,"wanted":raw.get("VACUUM_SECRET_STORE")=="keyring"}

class StoreBody(BaseModel):
    keyring:bool

@router.post("/secret-store")
async def set_secret_store(body:StoreBody,req:Request):
    guard(req)
    if body.keyring and _keyring() is None: raise HTTPException(409,"The keyring package is not installed")
    saved={}
    try: load_config(config_path(),saved)
    except (OSError,ValueError): raise HTTPException(409,"The settings file is damaged; fix or remove .env") from None
    if any(k in saved and not saved[k] and _raw_config().get(k,"").startswith(PLACEHOLDER) for k in SECRET_KEYS):
        raise HTTPException(409,"The OS keychain is not available; secrets cannot be read")
    old_ns=saved.get("VACUUM_KEYRING_ID")
    if body.keyring: saved["VACUUM_SECRET_STORE"]="keyring"
    else: saved.pop("VACUUM_SECRET_STORE",None); saved.pop("VACUUM_KEYRING_ID",None)
    try: store=save_config(config_path(),saved)
    except (OSError,ValueError): raise HTTPException(500,"Could not save the settings file") from None
    if not body.keyring and old_ns and _keyring():
        for k in SECRET_KEYS:     # secrets are back in .env; do not leave copies behind
            with contextlib.suppress(Exception): _keyring().delete_password("vacuum-"+old_ns,k)
    if body.keyring and store!="keyring": raise HTTPException(502,"The OS keychain refused to store the secrets; they stay in the settings file")
    req.app.state.engine.db.event("settings",{"result":"Секреты хранятся в "+("хранилище паролей системы" if store=="keyring" else "файле настроек .env")})
    return {"store":store,"available":True,"wanted":body.keyring}
