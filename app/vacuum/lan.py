"""Vacuum on other devices in the same network (v0.34): a phone, a tablet, another computer.

Off by default: Vacuum listens on 127.0.0.1 only. «Другие устройства» turns on a second listener
on all of this computer's addresses (its own port, 8001 if free) and shows the address, a QR code
and a 6-digit code. The code (or the QR code, which carries it) signs a device in for 30 days;
nothing has to be typed on the computer and no password has to be made up.

Safety
- Every request from another device needs a session, also while Vacuum itself has no password
  (on this computer nothing changes). Codes live 10 minutes; 10 wrong codes burn the current one,
  and the usual lockout (10 failures, 15 minutes) applies per address.
- Connection setup, the journal, the password reset and «Завершить работу и выйти» stay on this computer.
- Host header: an IP address of a private network, or this computer's own name, so a web page
  elsewhere cannot reach Vacuum through DNS rebinding.
- Plain http inside the home network (like a router's page); devices and sessions are listed in
  «Где выполнен вход», where any of them can be signed out."""
import asyncio, contextlib, hmac, ipaddress, logging, os, secrets, socket, sys, time
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from . import qr, security

log=logging.getLogger("vacuum.lan")
router=APIRouter(prefix="/api/lan")
pair_router=APIRouter()
PORTS=range(8001,8010)
CODE_SECONDS=600
CODE_TRIES=10
LOOPBACK={"127.0.0.1","::1","localhost","testclient"}

def enabled(): return os.getenv("VACUUM_LAN")=="1"
def is_local(req): return security.client_ip(req) in LOOPBACK and not req.scope.get("vacuum_lan")

def addresses():
    """This computer's addresses in private networks, the most likely one first."""
    found=[]
    with contextlib.suppress(OSError):
        # No packet is sent: connect() on UDP only picks the interface of the default route.
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1",9)); found.append(s.getsockname()[0])
    with contextlib.suppress(OSError):
        for info in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET):
            found.append(info[4][0])
    out=[]
    for a in found:
        with contextlib.suppress(ValueError):
            ip=ipaddress.ip_address(a)
            if ip.is_private and not ip.is_loopback and not ip.is_link_local and a not in out: out.append(a)
    return out

def host_ok(host):
    """Host header for a request from the network: an IP literal of a private network, or this
    computer's own name. A domain name of someone else's site is refused (DNS rebinding)."""
    if not host: return False
    with contextlib.suppress(ValueError):
        ip=ipaddress.ip_address(host.strip("[]"))
        return ip.is_private or ip.is_loopback
    name=socket.gethostname().lower()
    return host.lower().rstrip(".") in (name,name+".local")

class Lan:
    def __init__(self):
        self.server=None; self.task=None; self.port=None; self.error=None
        self.code=None; self.code_until=0; self.tries=0; self.role="full"

    # ---- listener --------------------------------------------------------------------------
    def bind(self):
        saved=int(os.getenv("VACUUM_LAN_PORT") or 0)
        for port in ([saved] if saved else [])+list(PORTS)+[0]:
            sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            try:
                if os.name!="nt": sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                sock.bind((os.getenv("VACUUM_LAN_BIND","0.0.0.0"),port)); sock.listen(128); return sock
            except OSError: sock.close()
        raise OSError("no free port")

    async def start(self,app):
        if self.task and not self.task.done(): return True
        import uvicorn
        from .ha_local import save
        try: sock=self.bind()
        except OSError as exc:
            self.error="Не удалось открыть порт для других устройств: "+str(exc)[:120]; return False
        self.port=sock.getsockname()[1]; self.error=None
        if os.getenv("VACUUM_LAN_PORT")!=str(self.port): save({"VACUUM_LAN_PORT":str(self.port)})
        # Same application, no second lifespan; proxy headers are never trusted from the network.
        async def tagged(scope,receive,send):   # app.py: a request from another device
            if scope["type"] in ("http","websocket"): scope=dict(scope,vacuum_lan=True)
            await app(scope,receive,send)
        config=uvicorn.Config(tagged,lifespan="off",log_level="warning",access_log=False,proxy_headers=False,timeout_graceful_shutdown=5)
        self.server=uvicorn.Server(config)
        serve=getattr(self.server,"_serve",None) or self.server.serve   # _serve: no signal handlers of its own
        async def run():
            try: await serve(sockets=[sock])
            except Exception as exc:
                self.error="Вход с других устройств остановился: "+type(exc).__name__; log.warning("LAN listener: %s",exc)
            finally: sock.close()
        self.task=asyncio.create_task(run())
        for _ in range(50):
            if self.server.started or self.task.done(): break
            await asyncio.sleep(0.05)
        log.info("Vacuum on the local network: port %s",self.port)
        return not self.task.done()

    async def stop(self):
        if self.server: self.server.should_exit=True
        if self.task:
            with contextlib.suppress(Exception): await asyncio.wait_for(self.task,10)
        self.server=None; self.task=None

    @property
    def running(self): return bool(self.task and not self.task.done() and self.server and self.server.started)

    # ---- pairing code ----------------------------------------------------------------------
    def new_code(self):
        self.code=f"{secrets.randbelow(10**6):06d}"; self.code_until=time.time()+CODE_SECONDS; self.tries=0
        return self.code
    def current_code(self):
        if not self.code or time.time()>self.code_until: self.new_code()
        return self.code
    def check(self,code):
        if not self.code or time.time()>self.code_until or self.tries>=CODE_TRIES: return False
        if hmac.compare_digest(code,self.code): return True
        self.tries+=1
        if self.tries>=CODE_TRIES: self.code=None      # a new one is shown on the computer
        return False

    def view(self):
        out={"enabled":enabled(),"running":self.running,"port":self.port,"error":self.error,"hostname":socket.gethostname(),"platform":sys.platform,"role":self.role}
        if enabled() and self.running:
            code=self.current_code(); urls=[f"http://{a}:{self.port}/" for a in addresses()]
            out.update({"urls":urls,"code":code,"code_until":self.code_until})
            if urls:
                matrix=qr.encode(urls[0]+"#pair="+code)
                out["qr"]={"size":len(matrix)+8,"path":qr.svg_path(matrix)}
        return out

def lan(app):
    if not getattr(app.state,"lan",None): app.state.lan=Lan()
    return app.state.lan

def local_only(req):
    if not is_local(req): raise HTTPException(403,"Only on the computer where Vacuum runs")

@router.get("")
async def lan_status(req:Request):
    if not is_local(req):
        return {"remote":True,"enabled":enabled()}
    return lan(req.app).view()

class Toggle(BaseModel):
    enabled:bool

@router.post("")
async def lan_toggle(body:Toggle,req:Request):
    local_only(req)
    from .ha_local import save
    l=lan(req.app)
    save({"VACUUM_LAN":"1" if body.enabled else "0"})
    if body.enabled:
        ok=await l.start(req.app); l.role="full"; l.new_code()
        req.app.state.engine.db.event("login",{"result":"Вход с других устройств включён" if ok else "Вход с других устройств не включился"})
    else:
        await l.stop(); l.code=None
        # Devices signed in over the network lose their sessions with it.
        st=req.app.state
        for sid in [s for s,i in security._info(st).items() if i.get("lan")]: security.end(st,sid)
        req.app.state.engine.db.event("login",{"result":"Вход с других устройств выключен"})
    return l.view()

class CodeBody(BaseModel):
    role:Literal["full","home"]|None=None

@router.post("/code")
async def lan_code(req:Request,body:CodeBody|None=None):
    """A new code; with a role it also decides what the devices that use it may do (roles.py)."""
    local_only(req)
    l=lan(req.app)
    if not enabled(): raise HTTPException(409,"Turn on access from other devices first")
    if body and body.role: l.role=body.role
    l.new_code(); return l.view()

class PairBody(BaseModel):
    code:str=Field(min_length=6,max_length=6,pattern=r"^[0-9]{6}$")

@pair_router.post("/api/pair")
async def pair(body:PairBody,req:Request):
    """A device in the network signs in with the code shown on the computer."""
    if not req.scope.get("vacuum_lan") or not enabled(): raise HTTPException(403,"Access from other devices is off")
    st=req.app.state; ip=security.client_ip(req) or "unknown"
    st.lockout.check(ip)
    if not lan(req.app).check(body.code):
        st.engine.db.event("login",{"result":"Неверный код другого устройства","address":ip[:64]})
        if st.lockout.fail(ip): st.engine.db.event("login",{"result":"Адрес заблокирован на 15 минут после 10 неверных кодов","address":ip[:64]})
        raise HTTPException(401,"Wrong or expired code")
    st.lockout.ok(ip)
    from .app import SESSION_SECONDS_LAN
    sid=security.new_session(st,req,SESSION_SECONDS_LAN); security._info(st)[sid].update(lan=True,role=lan(req.app).role)
    st.engine.db.event("login",{"result":"Вход с другого устройства по коду","address":ip[:64]})
    r=JSONResponse({"ok":True})
    r.set_cookie("vacuum_session",sid,max_age=SESSION_SECONDS_LAN,httponly=True,samesite="strict",secure=req.url.scheme=="https")
    return r
