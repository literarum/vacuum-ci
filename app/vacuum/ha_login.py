"""Sign in to Home Assistant in its own login window instead of copying a token by hand.

Standard HA auth flow (IndieAuth-style client id = this Vacuum origin):
  1. /api/setup/ha-login opens {HA}/auth/authorize with a one-time state;
  2. HA redirects back to /api/setup/ha-callback with an authorization code;
  3. the code is exchanged for a short-lived access token (/auth/token);
  4. that token asks HA over its WebSocket API for a long-lived token named "Vacuum"
     (the same call the HA profile page makes), which is kept server-side until the
     user applies the connection. Tokens never reach the browser.
Only from this computer (setup guard), state expires after 10 minutes, one use."""
import json, secrets, time
from urllib.parse import urlencode, urlsplit
import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from .ha_events import websocket_url, DirectConnect
from . import tlspin

router=APIRouter(prefix="/api/setup")
STATE_SECONDS=600

def _origin(req):
    return f"{req.url.scheme}://{req.url.netloc}"

def _clean_url(url):
    u=urlsplit((url or "").strip())
    try: u.port
    except ValueError: raise HTTPException(422,"Invalid Home Assistant address") from None
    if u.scheme not in ("http","https") or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise HTTPException(422,"Invalid Home Assistant address")
    return (url or "").strip().rstrip("/")

async def mint_long_lived(url,access,ssl_context=None,connector=DirectConnect):
    """Ask HA for a long-lived token named Vacuum; returns the token string."""
    ws_url=websocket_url(url)
    async with connector(ws_url,proxy=None,open_timeout=8,close_timeout=2,max_size=2**20,
                         **({"ssl":ssl_context} if ssl_context and ws_url.startswith("wss:") else {})) as ws:
        async def recv(): return json.loads(await ws.recv())
        if (await recv()).get("type")!="auth_required": raise ValueError("Unexpected HA handshake")
        await ws.send(json.dumps({"type":"auth","access_token":access}))
        if (await recv()).get("type")!="auth_ok": raise ValueError("HA rejected the sign-in")
        await ws.send(json.dumps({"id":1,"type":"auth/long_lived_access_token","client_name":"Vacuum "+time.strftime("%Y-%m-%d %H:%M:%S")+" "+secrets.token_hex(2),"lifespan":3650}))
        r=await recv()
        if r.get("id")!=1 or r.get("success") is not True or not isinstance(r.get("result"),str) or not 20<=len(r["result"])<=2000:
            raise ValueError("HA did not issue a token")
        return r["result"]

def pending(req):
    if not hasattr(req.app.state,"ha_login"): req.app.state.ha_login={}
    now=time.time()
    for k,v in list(req.app.state.ha_login.items()):
        if v["until"]<now: req.app.state.ha_login.pop(k,None)
    return req.app.state.ha_login

def token_for(req,url):
    """Long-lived token obtained by sign-in for this HA address, if any."""
    for v in pending(req).values():
        if v.get("token") and v["url"]==url: return v["token"]
    return ""

@router.get("/ha-login")
async def ha_login(url:str,req:Request,cert:str=""):
    from .setup import guard
    guard(req); url=_clean_url(url)
    if cert:
        try: tlspin.decode(cert)
        except ValueError: raise HTTPException(422,"Invalid certificate") from None
    state=secrets.token_urlsafe(24); origin=_origin(req)
    pending(req)[state]={"url":url,"until":time.time()+STATE_SECONDS,"token":None,"error":None,"cert":cert,"origin":origin}
    q=urlencode({"client_id":origin+"/","redirect_uri":origin+"/api/setup/ha-callback","state":state,"response_type":"code"})
    return RedirectResponse(url+"/auth/authorize?"+q,status_code=302)

PAGE="""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><title>Vacuum</title><link rel="stylesheet" href="/static/style.css"></head>
<body class="callback-page"><main class="panel"><h1>{title}</h1><p>{text}</p><p class="muted">Это окно можно закрыть и вернуться в Vacuum.</p></main><script src="/static/ha-callback.js"></script></body></html>"""

@router.get("/ha-callback")
async def ha_callback(req:Request,state:str="",code:str=""):
    from .setup import guard
    guard(req)
    entry=pending(req).get(state)
    if not entry or entry["token"] or not code or len(code)>512:
        return HTMLResponse(PAGE.format(title="Вход не выполнен",text="Ссылка устарела или уже использована. Начните вход из Vacuum ещё раз."),status_code=400)
    ctx=tlspin.context(entry["cert"]) if entry["cert"] else None
    transport=getattr(req.app.state,"setup_transport",None)   # tests only
    try:
        async with httpx.AsyncClient(base_url=entry["url"],timeout=10,follow_redirects=False,trust_env=False,verify=ctx or True,
                                     **({"transport":transport} if transport else {})) as c:
            r=await c.post("/auth/token",data={"grant_type":"authorization_code","code":code,"client_id":entry["origin"]+"/"})
        access=r.json().get("access_token") if r.status_code==200 else None
        if not isinstance(access,str) or not access: raise ValueError("No access token")
        connector=getattr(req.app.state,"ha_ws_connector",DirectConnect)
        entry["token"]=await mint_long_lived(entry["url"],access,ctx,connector)
        entry["until"]=time.time()+STATE_SECONDS
    except (httpx.HTTPError,ValueError,OSError,TimeoutError) as exc:
        entry["error"]=type(exc).__name__
        return HTMLResponse(PAGE.format(title="Вход не выполнен",text="Home Assistant не выдал доступ. Попробуйте ещё раз или вставьте токен вручную."),status_code=502)
    return HTMLResponse(PAGE.format(title="Вход выполнен",text="Vacuum получил доступ к Home Assistant. Вернитесь в окно Vacuum — поиск робота продолжится сам."))

@router.get("/ha-login/status")
async def ha_login_status(req:Request,url:str):
    from .setup import guard
    guard(req); url=_clean_url(url)
    entries=[v for v in pending(req).values() if v["url"]==url]
    return {"ready":any(v["token"] for v in entries),"failed":any(v["error"] for v in entries) and not any(v["token"] for v in entries)}
