"""Sign-in safety: client address behind a proxy, lockout, active sessions.

- #29 client address: X-Forwarded-For is trusted only when the direct peer is listed in
  VACUUM_TRUSTED_PROXIES (comma-separated IPs). Then the rightmost address that is not a
  trusted proxy is the client. Without that setting the header is ignored, so nobody can
  spoof an address (or "127.0.0.1" for the local-only setup) by sending it.
- #27 lockout: 10 wrong passwords from one address within 15 minutes block that address
  for 15 minutes; a correct password from another address still works.
- #28 sessions: every browser session has a short public id, when it was created and last
  used, from which address and browser; any of them, or all but this one, can be ended.
"""
import hashlib, os, secrets, time
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router=APIRouter(prefix="/api/sessions")
FAIL_LIMIT=10
FAIL_WINDOW=900
LOCK_SECONDS=900

def trusted_proxies():
    return {x.strip() for x in os.getenv("VACUUM_TRUSTED_PROXIES","").split(",") if x.strip()}

def client_ip(req):
    peer=req.client.host if req.client else ""
    trusted=trusted_proxies()
    if peer not in trusted: return peer
    chain=[x.strip() for x in req.headers.get("x-forwarded-for","").split(",") if x.strip()]
    for hop in reversed(chain):
        if hop not in trusted: return hop[:64]
    return peer

def public_id(sid): return hashlib.sha256(sid.encode()).hexdigest()[:12]

def _info(state):
    if not hasattr(state,"session_info"): state.session_info={}
    return state.session_info

def new_session(state,req,seconds):
    sid=secrets.token_urlsafe(32); now=time.time()
    for k,v in list(state.sessions.items()):
        if v<now: state.sessions.pop(k,None); _info(state).pop(k,None)
    state.sessions[sid]=now+seconds
    _info(state)[sid]={"created":now,"seen":now,"address":client_ip(req)[:64],"agent":(req.headers.get("user-agent") or "")[:160]}
    return sid

def role(state,sid):
    """What this session may do (roles.py); everything, unless the owner gave it less."""
    return _info(state).get(sid,{}).get("role","full")

def touch(state,sid):
    i=_info(state).get(sid)
    if i and time.time()-i["seen"]>30: i["seen"]=time.time()

def end(state,sid):
    state.sessions.pop(sid,None); _info(state).pop(sid,None)

class Lockout:
    def __init__(self): self.fails={}; self.locked={}
    def check(self,ip,now=None):
        now=time.monotonic() if now is None else now
        until=self.locked.get(ip)
        if until and until>now: raise HTTPException(429,"Too many failed attempts; try again in 15 minutes")
        if until: self.locked.pop(ip,None)
    def fail(self,ip,now=None):
        """Returns True when this failure locked the address."""
        now=time.monotonic() if now is None else now
        q=[t for t in self.fails.get(ip,[]) if now-t<FAIL_WINDOW]+[now]
        if len(self.fails)>5000: self.fails={k:v for k,v in self.fails.items() if v and now-v[-1]<FAIL_WINDOW}
        self.fails[ip]=q
        if len(q)>=FAIL_LIMIT:
            self.locked[ip]=now+LOCK_SECONDS; self.fails.pop(ip,None); return True
        return False
    def ok(self,ip): self.fails.pop(ip,None)

def browser(agent):
    a=agent or ""
    name=next((n for k,n in (("Edg/","Edge"),("OPR/","Opera"),("Firefox/","Firefox"),("Chrome/","Chrome"),("Safari/","Safari")) if k in a),"Браузер")
    os_name=next((n for k,n in (("Windows","Windows"),("Android","Android"),("iPhone","iPhone"),("iPad","iPad"),("Mac OS","macOS"),("Linux","Linux")) if k in a),"")
    return name+(" · "+os_name if os_name else "")

@router.get("")
async def list_sessions(req:Request):
    st=req.app.state; now=time.time(); mine=req.cookies.get("vacuum_session","")
    rows=[]
    for sid,exp in list(st.sessions.items()):
        if exp<now: continue
        i=_info(st).get(sid,{})
        rows.append({"id":public_id(sid),"current":sid==mine,"created":i.get("created"),"seen":i.get("seen"),
                     "address":i.get("address"),"browser":browser(i.get("agent")),"role":i.get("role","full"),"expires":exp})
    rows.sort(key=lambda r:(not r["current"],-(r["seen"] or 0)))
    # Devices signed in with the code of «На телефоне» (v0.34) count even without a password.
    network=any(_info(st).get(sid,{}).get("lan") for sid,exp in st.sessions.items() if exp>=now)
    return {"sessions":rows,"password":bool(st.auth["token"]),"network":network}

class Revoke(BaseModel):
    id: str|None=Field(default=None,max_length=32)
    others: bool=False

@router.post("/revoke")
async def revoke(body:Revoke,req:Request):
    st=req.app.state; mine=req.cookies.get("vacuum_session","")
    if body.others: targets=[s for s in st.sessions if s!=mine]
    elif body.id: targets=[s for s in st.sessions if public_id(s)==body.id]
    else: raise HTTPException(422,"Choose a session")
    if body.id and not targets: raise HTTPException(404,"Session not found")
    for s in targets: end(st,s)
    st.engine.db.event("login",{"result":"Завершены другие сеансы: "+str(len(targets)) if body.others else "Сеанс завершён"})
    return {"ended":len(targets),"current_ended":mine in targets}
