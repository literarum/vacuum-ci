"""Automatic scenario detection for the connection wizard.

The wizard first asks the server what situation it is in, instead of asking the person:

  scenario       when                                            wizard does
  -------------  ----------------------------------------------  ---------------------------------
  blocked        not this computer / VACUUM_SETUP=0 / Docker     explains where to configure
  fresh          nothing configured, or a retired way (demo,     recommends a way: saved or found HA →
                 Open API key) found in the settings             HA, otherwise the ECOVACS account
                                                                 through the built-in HA (v0.26)
  connected      saved connection works                          offers change; "map" hint when no map
                                                                 source is chosen yet
  repair         saved connection broken                         opens the step that fixes the cause
                                                                 (token, address, robot, robot power,
                                                                 built-in Home Assistant)

Repair causes come from the layered check (check.py "reason") plus targeted probes:
a Home Assistant that moved to another address is looked for at the usual addresses, a robot
entity that disappeared is told apart from one that is only "unavailable", a rejected token
from an unreachable server. Everything here only reads; nothing is saved."""
import asyncio, os
from urllib.parse import urlsplit, urlunsplit
import httpx
from fastapi import APIRouter, HTTPException, Request
from . import tlspin

router=APIRouter(prefix="/api/setup")
HA_DEFAULT_PORT=8123

# ---- Home Assistant address -----------------------------------------------------------------
def normalize_ha_url(raw):
    """What people paste → the base address: add http://, drop /lovelace/… and the like."""
    v=(raw or "").strip()
    if not v: return ""
    if "://" not in v: v="http://"+v
    u=urlsplit(v)
    if u.scheme not in ("http","https"): return v.rstrip("/")
    return urlunsplit((u.scheme,u.netloc,"","","")).rstrip("/")

def url_variants(url):
    """The typed address first, then the HA default port if none was given."""
    out=[url]
    u=urlsplit(url)
    try: port=u.port
    except ValueError: return out
    if u.hostname and port is None and u.scheme=="http":
        out.append(urlunsplit((u.scheme,f"{u.hostname}:{HA_DEFAULT_PORT}" if ":" not in u.hostname else f"[{u.hostname}]:{HA_DEFAULT_PORT}","","","")))
    return out

def candidates(app_state):
    fixed=getattr(app_state,"ha_candidates",None)
    if fixed is not None: return list(fixed)
    extra=[normalize_ha_url(x) for x in os.getenv("VACUUM_HA_CANDIDATES","").split(",") if x.strip()]
    return extra+["http://homeassistant.local:8123","http://homeassistant:8123"]

def _client(req,cert="",timeout=4):
    transport=getattr(req.app.state,"setup_transport",None)   # tests only
    ctx=tlspin.context(cert) if cert else None
    return httpx.AsyncClient(timeout=timeout,follow_redirects=False,trust_env=False,verify=ctx or True,**({"transport":transport} if transport else {}))

async def ha_preflight(req,url,token,cert=""):
    """Classify one address: ok | unauthorized | not_ha | unreachable | certificate."""
    try:
        async with _client(req,cert) as c:
            r=await c.get(url+"/api/",headers={"Authorization":"Bearer "+token} if token else {})
    except httpx.ConnectError as exc:
        return "certificate" if "CERTIFICATE" in str(exc).upper() else "unreachable"
    except (httpx.HTTPError,OSError,ValueError): return "unreachable"
    if r.status_code in (401,403): return "unauthorized"
    if r.status_code==200:
        try: ok=isinstance(r.json(),dict) and "message" in r.json()
        except ValueError: ok=False
        return "ok" if ok else "not_ha"
    return "not_ha"

async def resolve_ha(req,url,token,cert=""):
    """Try the address as typed and with :8123; returns (status, working url)."""
    last="unreachable"
    for v in url_variants(url):
        st=await ha_preflight(req,v,token,cert)
        if st!="unreachable": return st,v
        last=st
    return last,url

HA_ERRORS={"unauthorized":(422,"Home Assistant rejected the token"),
           "not_ha":(502,"This address answers, but it is not Home Assistant"),
           "unreachable":(502,"Home Assistant is not reachable at this address"),
           "certificate":(502,"The Home Assistant certificate is not trusted")}

def raise_ha(status):
    code,msg=HA_ERRORS[status]; raise HTTPException(code,msg)

async def find_ha(req):
    """The first usual address where something answers like HA (200 or 401 on /api/)."""
    async def one(u):
        st=await ha_preflight(req,u,"")
        return u if st in ("ok","unauthorized") else None
    found=[u for u in await asyncio.gather(*(one(u) for u in candidates(req.app.state))) if u]
    return found[0] if found else None

# ---- scenario scan ----------------------------------------------------------------------------
FIX={"unreachable":"address","not_ha":"address","token_rejected":"token",
     "robot_missing":"robot","name_ambiguous":"robot","entity_missing":"robot","robot_offline":"robot_power",
     "robot_unavailable":"robot_power","no_map":"map"}

def finding(status,title,detail=""):
    return {"status":status,"title":title,"detail":detail}

@router.post("/scan")
async def scan(req:Request):
    from .setup import guard, FIELDS, SECRETS
    try: guard(req)
    except HTTPException as exc:
        docker=os.path.exists("/.dockerenv") or os.getenv("VACUUM_DOCKER")=="1"
        return {"scenario":"blocked","reason":exc.detail,"docker":docker,"findings":[],"recommended":None}
    e=req.app.state.engine; p=e.p
    values={k:os.getenv(k,"") for f in FIELDS.values() for k in f if k not in SECRETS}
    saved_token=bool(os.getenv("HA_TOKEN"))
    findings=[]; out={"provider":p.name,"values":values,"findings":findings,"problem":None,"recommended":None}
    if p.name=="home_assistant":
        from .check import checked
        r=await checked(e)
        bad=next((x for x in r["layers"] if x["id"]==r["first_problem"]),None)
        for x in r["layers"]:
            if x["status"]!="skip": findings.append(finding(x["status"],x["title"],x["detail"]))
        if r["ok"]:
            # Works. A missing map source is not a broken connection, only something to finish.
            out.update(scenario="connected",hint="map" if any(x.get("reason")=="no_map" for x in r["layers"]) else None)
            return out
        reason=(bad or {}).get("reason") or "robot_offline"
        if reason=="robot_offline":
            # Gone from HA (renamed/removed integration) or only offline in the integration?
            try:
                st=await p._call("GET","/api/states")
                ids={x.get("entity_id") for x in st if isinstance(x,dict)} if isinstance(st,list) else set()
                mine=next((x for x in st if isinstance(x,dict) and x.get("entity_id")==p.entity),None) if isinstance(st,list) else None
                if p.entity not in ids:
                    reason="entity_missing"
                    others=sorted(i for i in ids if isinstance(i,str) and i.startswith("vacuum."))[:5]
                    findings.append(finding("fail","Робот пропал из Home Assistant",f"Сущности {p.entity} больше нет"+(f"; есть: {', '.join(others)}" if others else "; пылесосов в Home Assistant нет")+"."))
                elif mine and mine.get("state")=="unavailable":
                    reason="robot_unavailable"
                    findings.append(finding("fail","Интеграция не видит робота","Home Assistant показывает робота как «недоступен»: робот выключен, вне Wi‑Fi или интеграция ECOVACS потеряла облако."))
            except Exception: pass
        from .setup import is_local_ha
        if p.name=="home_assistant" and is_local_ha() and reason in ("unreachable","not_ha","token_rejected"):
            # Our own Home Assistant: start it (again) instead of asking for an address or token.
            local=getattr(req.app.state,"local_ha",None)
            if local and local.state not in ("installing","starting"): local.start_background()
            out.update(scenario="repair",provider="home_assistant",problem={"reason":reason,"fix":"local_ha","title":"Встроенный Home Assistant",
                       "detail":(bad or {}).get("detail"),"advice":None},recommended={"provider":"account","values":{}})
            return out
        if p.name=="home_assistant" and reason in ("unreachable","not_ha"):
            moved=await find_ha(req)
            if moved and moved!=values.get("HA_URL","").rstrip("/"):
                findings.append(finding("ok","Home Assistant найден по другому адресу",moved))
                out["recommended"]={"provider":"home_assistant","values":{"HA_URL":moved}}
        out.update(scenario="repair",problem={"reason":reason,"fix":FIX.get(reason,"robot_power"),"title":(bad or {}).get("title"),
                                              "detail":(bad or {}).get("detail"),"advice":(bad or {}).get("advice")})
        out["recommended"]=out["recommended"] or {"provider":p.name,"values":{}}
        return out
    # Not connected yet: look around before asking anything.
    retired=getattr(p,"retired",None)
    if retired: findings.append(finding("warn",{"official":"Прежний способ — ключ ECOVACS Open API — больше не поддерживается","simulator":"Демо-режим больше не поддерживается"}[retired],
                                        "Войдите аккаунтом ECOVACS: это проще и работает с обычным e-mail и паролем."))
    ha=await find_ha(req)
    if ha: findings.append(finding("ok","В домашней сети найден Home Assistant",ha))
    else: findings.append(finding("skip","Home Assistant по обычным адресам не найден","homeassistant.local:8123, homeassistant:8123"))
    if saved_token and values.get("HA_URL"): findings.append(finding("ok","Найден сохранённый токен Home Assistant",values["HA_URL"]))
    if saved_token and values.get("HA_URL"):
        rec={"provider":"home_assistant","values":{"HA_URL":values["HA_URL"]},"why":"Есть сохранённые адрес и токен Home Assistant."}
    elif ha:
        rec={"provider":"home_assistant","values":{"HA_URL":ha},"why":"В сети есть Home Assistant: достаточно войти, токен Vacuum получит сам."}
    else:
        rec={"provider":"account","values":{},"why":"Войдите тем же e-mail и паролем, что в приложении ECOVACS HOME. Vacuum сам установит и запустит Home Assistant в фоне."}
    # The developer simulator counts as "nothing connected" here: people never see a demo.
    out.update(scenario="fresh",retired=retired,recommended=rec)
    return out
