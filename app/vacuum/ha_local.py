"""Built-in Home Assistant: Vacuum installs, starts and stops its own Home Assistant in the
background, so a person only types the ECOVACS account they already use in the ECOVACS HOME app.

Why: the ECOVACS Open API needs a separate Access Key that is often rejected; Home Assistant's
ECOVACS integration signs in with the ordinary account (e-mail + password) instead.

    engine   where                          how
    -------  -----------------------------  -------------------------------------------------
    python   macOS, Linux                   uv downloads Python 3.14 and installs Home Assistant
                                            into .vacuum-runtime/homeassistant/venv; Vacuum runs
                                            `hass` as a child process bound to 127.0.0.1
    wsl      Windows (v0.28, no Docker)     Vacuum's own WSL 2 distribution "VacuumHA" made from
                                            the Ubuntu base image (checked by SHA-256); inside it
                                            the same uv install; `hass` runs hidden, Windows
                                            reaches it at 127.0.0.1 (WSL localhost forwarding)
    docker   Windows with Docker already    container vacuum-home-assistant, port published on
             running, or Docker Desktop     127.0.0.1 only, /config in a Docker volume (v0.32).
             installed (last resort)        A stopped Docker Desktop is started by Vacuum itself
                                            in the background (`docker desktop start`, no
                                            window) and stopped again on exit

Windows order: Docker that is already running (fast), then WSL (nothing to keep open), then
Docker Desktop started in the background. Without WSL and Docker the wizard offers one button
that enables WSL (Windows asks for permission once and then for a restart).

Progress: every install step reports a percentage (`progress` in the status) from real
milestones (bytes downloaded, uv "Resolved/Prepared/Installed", Docker layers) and, between
them, a slow estimate that never reaches the next milestone by itself.

Lifecycle: VACUUM_HA_MANAGED=1 in .env makes Vacuum start Home Assistant on every launch and stop
it on exit. A crashed Home Assistant is restarted (3 times, with a pause), then reported.

Provisioning (no Home Assistant screens for the person):
  1. onboarding: owner "vacuum" with a random password (kept in .env as HA_LOCAL_PASSWORD, never
     shown unless asked on this computer), the remaining onboarding steps are completed;
  2. a long-lived token "Vacuum" is minted over the WebSocket API;
  3. the ECOVACS integration is added through the config-flow API with the e-mail, password and
     country. The password goes straight to Home Assistant; Vacuum does not store it;
  4. robot (vacuum.*) and map (image.*) entities of that integration are listed.
Verified against Home Assistant 2026.12.0 (pinned below): onboarding, token, config-flow steps and
its error reply. A real ECOVACS sign-in could not be tested here (no access to the ECOVACS cloud)."""
import asyncio, base64, collections, contextlib, hashlib, json, logging, math, os, re, secrets, shutil, socket, subprocess, sys, tarfile, time, zipfile, zlib
from urllib.parse import quote, unquote
from pathlib import Path
import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

log=logging.getLogger("vacuum.ha_local")
if os.name=="nt": os.environ.setdefault("WSL_UTF8","1")   # wsl.exe answers in UTF-8, not UTF-16
# 2026.12: deebot-client 18.7 answers ECOVACS' "Please update to the latest version" (1013)
# with device verification (a code by e-mail); 2026.2.3 could not sign in at all. Needs Python 3.14.
HA_VERSION="2026.12.0"
PYTHON="3.14"
VERSION_MARK="vacuum-ha-version"    # inside the venv: which Home Assistant Vacuum installed there
IMAGE="ghcr.io/home-assistant/home-assistant:"+HA_VERSION
CONTAINER="vacuum-home-assistant"
VOLUME="vacuum-home-assistant-config"
USER="vacuum"
CLIENT_ID="http://127.0.0.1/"          # loopback client ids are accepted by HA without a fetch
START_SECONDS=900                       # first start installs the frontend; slow disks need time
ROOT=Path(__file__).resolve().parents[1]
DISTRO="VacuumHA"
WSL_HOME="/opt/vacuum-ha"
ROOTFS_URL="https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/ubuntu-base-24.04.5-base-amd64.tar.gz"
ROOTFS_SHA256="e77b6f10c2590cef872b33ee9f635a0e3fd1f57fb074c0e52b5c7f56147a0c86"
# Home Assistant 2026.2.3 pinned lru-dict 1.3.0, which has no ready-made build for Python 3.13+
# and needs a C compiler (none on a fresh Windows/WSL or a Mac without Xcode tools). 2026.12 pins
# 1.4.1 itself; the override stays so an older pin can never bring the compiler back.
OVERRIDES="lru-dict==1.4.1\n"
UV_LINUX_URL="https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-unknown-linux-gnu.tar.gz"
# v0.51: the same uv from PyPI (a wheel, checked by PyPI's SHA-256) when GitHub is slow or blocked.
UV_PYPI_JSON="https://pypi.org/pypi/uv/json"
# Python for Home Assistant: uv names the exact archive (python-build-standalone) and checks its
# SHA-256 against the list built into uv itself, wherever the file came from (checked with uv
# 0.11: a changed archive from a mirror stops with "Hash mismatch"). So Vacuum downloads it on its
# own (progress in MB, resume after a break, the next source when one is slow or blocked) and
# gives uv a local folder as UV_PYTHON_INSTALL_MIRROR. Sources after uv's own one (releases.astral.sh):
PYTHON_SOURCES=("https://github.com/astral-sh/python-build-standalone/releases/download/",
                # public mirror of python-build-standalone; not reachable from where this was written,
                # so not checked here. Safe either way: uv rejects any file whose SHA-256 differs.
                "https://registry.npmmirror.com/-/binary/python-build-standalone/")
# uv's own downloads (Home Assistant's ~500 MB of packages): uv waits 30 s for data by default,
# which a slow or busy line exceeds. More patience and more retries, for every uv Vacuum runs.
UV_ENV={"UV_HTTP_TIMEOUT":"300","UV_HTTP_RETRIES":"8","UV_HTTP_CONNECT_TIMEOUT":"30"}
for _k,_v in UV_ENV.items(): os.environ.setdefault(_k,_v)
# What Home Assistant sets up on its first start with Vacuum's configuration (bootstrap's
# DEFAULT_INTEGRATIONS 2026.2/2026.12 + http, onboarding and ecovacs). Their packages are installed with
# Home Assistant itself: otherwise HA downloads them silently while starting, and if one fails it
# drops into recovery mode on port 8123, where Vacuum (on its own port) never hears it.
FIRST_START=("homeassistant","persistent_notification","analytics","application_credentials","backup","frontend",
             "hardware","labs","logger","network","system_health","automation","person","scene","script","tag","zone",
             "counter","input_boolean","input_button","input_datetime","input_number","input_select","input_text",
             "schedule","timer","http","onboarding","ecovacs",
             # new in the 2026.12 defaults (checked: otherwise HA fetches them while it starts)
             "ffmpeg","infrared","radio_frequency","hassio")
# Run with the Home Assistant venv's Python: requirements of these integrations (manifests,
# following "dependencies") and the constraints file HA itself installs with.
REQS_SCRIPT='''import importlib.util, json, os, sys
root=list(importlib.util.find_spec("homeassistant").submodule_search_locations)[0]
todo=list(sys.argv[1:]); seen=set(); reqs=set()
while todo:
    d=todo.pop()
    if d in seen: continue
    seen.add(d)
    try:
        with open(os.path.join(root,"components",d,"manifest.json"),encoding="utf-8") as f: m=json.load(f)
    except OSError: continue
    reqs.update(m.get("requirements",[])); todo.extend(m.get("dependencies",[]))
print(json.dumps({"requirements":sorted(reqs),"constraints":os.path.join(root,"package_constraints.txt")}))
'''
# ---- connection journal ----------------------------------------------------------------------
# What happened while Home Assistant was installed and started and while the ECOVACS account was
# signed in, in plain words, so a person (or whoever helps them) can see where it stopped.
# Kept in .vacuum-runtime/homeassistant/journal.jsonl; never holds a password or a token.
JOURNAL_MAX=200
_BEARER=re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_JWT=re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_SECRET=re.compile(r"(?i)\b(password|passwd|token|access_token|refresh_token|secret|api_key|authorization)(\W{0,3}\s*[:=]\s*[\"']?)([^\s\"',;}]+)")
_EMAIL=re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
def mask(text):
    """Text that may be shown or copied: no tokens, passwords or full e-mail addresses."""
    text=_BEARER.sub("Bearer ***",str(text or "")); text=_JWT.sub("***",text)
    text=_SECRET.sub(lambda m:m.group(1)+m.group(2)+"***",text)
    return _EMAIL.sub(lambda m:m.group(1)+"***@"+m.group(2),text)
def plain(error):
    """An error without the trailing "Журнал: <path>" (the journal window shows the path)."""
    return re.split(r"\s*Журнал: ",str(error or ""),maxsplit=1)[0].strip()
HINTS=(
    (("аварийном",),"Чаще всего это недокачанные компоненты. Нажмите «Попробовать снова» — Vacuum докачает недостающее."),
    (("скачать","интернет","download","SHA-256","загрузить"),"Проверьте интернет на этом компьютере (и VPN или прокси, если они есть), затем нажмите «Попробовать снова»."),
    (("не передаёт его адрес",),"Перезапустите Docker Desktop: значок кита у часов → Restart (или перезагрузите компьютер), затем нажмите «Попробовать снова»."),
    (("остановился сам",),"Нажмите «Попробовать снова». Если повторится — «Скопировать отчёт»: в нём последние строки Home Assistant."),
    (("Docker",),"Откройте Docker Desktop один раз сами и дождитесь надписи «Engine running», затем нажмите «Попробовать снова»."),
    (("WSL","Подсистем"),"Проверьте, что Windows обновлён и в настройках компьютера (BIOS/UEFI) включена виртуализация, затем перезагрузите компьютер."),
    (("не отвечает по адресу","порт"),"Перезагрузите компьютер: обычно адрес занимает зависшая программа. Затем запустите Vacuum снова."),
    (("за 15 минут","завершился"),"Компьютер мог уснуть или быть сильно загружен. Нажмите «Попробовать снова»; если повторится — скопируйте отчёт."),
    (("Код не подошёл","Время ввода кода"),"Код приходит письмом от ECOVACS на e-mail аккаунта; берите код из самого последнего письма. Нет письма — проверьте «Спам» или нажмите «Прислать новый код»."),
    (("ECOVACS не принял",),"Проверьте e-mail, пароль и страну в приложении ECOVACS HOME: войдите там тем же аккаунтом."),
    (("облаком ECOVACS",),"Проверьте интернет; облако ECOVACS иногда недоступно несколько минут."),
)
def hint_for(text):
    t=str(text or "")
    for keys,hint in HINTS:
        if any(k.lower() in t.lower() for k in keys): return hint
    return "Нажмите «Попробовать снова». Если ошибка повторится, нажмите «Скопировать отчёт» и отправьте его тому, кто помогает с настройкой."

# Lines Vacuum follows in Home Assistant's own log while it starts (all at INFO or above).
LOGGER="logger:\n  default: warning\n  logs:\n    homeassistant.bootstrap: info\n    homeassistant.components.http: info\n    homeassistant.util.package: info\n"
STEPS={"check":"Проверяем компьютер","python":"Загружаем Python 3.14","install":"Устанавливаем Home Assistant",
       "deps":"Устанавливаем компоненты Home Assistant",
       "pull":"Загружаем Home Assistant","start":"Запускаем Home Assistant","running":"Home Assistant работает",
       "docker":"Запускаем Docker в фоне","linux":"Загружаем компоненты Linux","import":"Готовим среду Home Assistant",
       "stopped":"Home Assistant остановлен","error":"Не удалось запустить Home Assistant"}

def mb(n): return f"{n/1048576:.1f}".replace(".",",")+" МБ"
def rate(bps): return (f"{bps/1048576:.1f}".replace(".",",")+" МБ/с") if bps>=1048576 else f"{max(bps,0)/1024:.0f} КБ/с"

def wsl_text(out):
    """wsl.exe writes its own messages in UTF-16; commands inside a distribution write UTF-8."""
    return out.replace("\x00","")

def wsl_path(p):
    """C:\\Users\\me\\x -> /mnt/c/Users/me/x (WSL's default automount)."""
    p=str(Path(p).resolve()) if os.name=="nt" else str(p)
    m=re.match(r"^([A-Za-z]):[\\/](.*)$",p)
    return "/mnt/"+m.group(1).lower()+"/"+m.group(2).replace("\\","/") if m else p.replace("\\","/")

def config_file():
    return Path(os.getenv("VACUUM_CONFIG_FILE") or ROOT/".env")

def save(values):
    """Merge values into .env and the running process (secrets go to the keychain if chosen)."""
    from .config import load_config, save_config
    path=config_file(); cfg={}
    load_config(path,cfg); cfg.update(values); save_config(path,cfg)
    os.environ.update(values)

def start_signals(text):
    """What Home Assistant's log says about its start (see LOGGER)."""
    s={"installing":None,"failed":[],"recovery":False,"port_busy":False,"up":False}
    for line in text.splitlines():
        if "Attempting install of " in line: s["installing"]=line.split("Attempting install of ",1)[1].strip()
        elif "Unable to install package " in line:
            name=line.split("Unable to install package ",1)[1].split(":",1)[0].strip()
            if name not in s["failed"]: s["failed"].append(name)
        elif "Activating recovery mode" in line or "Starting in recovery mode" in line: s["recovery"]=True
        elif "Failed to create HTTP server at port" in line: s["port_busy"]=True
        elif "Now listening on port" in line or "Home Assistant initialized in" in line: s["up"]=True
    return s

def private_ipv4(text):
    import ipaddress
    for word in text.split():
        with contextlib.suppress(ValueError):
            ip=ipaddress.ip_address(word)
            if ip.version==4 and ip.is_private and not ip.is_loopback and not ip.is_link_local: return word
    return None

# Run inside the container: exit 0 when Home Assistant answers there (400 before onboarding too).
# One line, no newlines or double quotes: it travels through the Windows command line intact.
INSIDE_PROBE=("import http.client as h;c=h.HTTPConnection('127.0.0.1',8123,timeout=4);"
              "c.request('GET','/auth/providers');c.getresponse()")

def docker_image(inspect):
    parts=inspect.strip().split("|")
    try: return json.loads(parts[2]) if len(parts)>2 else None
    except ValueError: return None

def docker_layout_ok(inspect,port):
    """`docker container inspect` (PortBindings|Mounts|Image as JSON): published on 127.0.0.1:port,
    /config is our Docker volume and the image is today's Home Assistant."""
    try:
        parts=inspect.strip().split("|")
        ports,mounts=json.loads(parts[0]),json.loads(parts[1])
        if len(parts)>2 and json.loads(parts[2])!=IMAGE: return False
        bind=(ports or {}).get("8123/tcp") or []
        published=any(b.get("HostIp")=="127.0.0.1" and str(b.get("HostPort"))==str(port) for b in bind)
        volume=any(m.get("Type")=="volume" and m.get("Name")==VOLUME and m.get("Destination")=="/config" for m in mounts or [])
        return published and volume
    except (ValueError,AttributeError,TypeError): return False

def old_storage_complete(config):
    """An earlier Home Assistant left its owner and sign-in data (worth moving into the volume)."""
    st=Path(config)/".storage"
    return st.is_dir() and all((st/n).is_file() for n in ("onboarding","auth","auth_provider.homeassistant"))

async def _pipe(reader,writer):
    try:
        while data:=await reader.read(65536):
            writer.write(data); await writer.drain()
    except (ConnectionError,OSError): pass
    finally:
        with contextlib.suppress(Exception): writer.close()

def free_port(preferred=8123,avoid=()):
    for port in [preferred]+list(range(8124,8200)):
        if port in avoid: continue
        with socket.socket() as s:
            try: s.bind(("127.0.0.1",port)); return port
            except OSError: continue
    raise RuntimeError("Нет свободного порта для Home Assistant")

async def run(*args,timeout=60,cwd=None):
    """Run a command; returns (code, combined output). Never raises for a missing program."""
    try:
        p=await asyncio.create_subprocess_exec(*map(str,args),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT,cwd=cwd,
                                               **({"creationflags":subprocess.CREATE_NO_WINDOW} if os.name=="nt" else {}))
    except (OSError,ValueError) as exc: return 127,str(exc)
    try: out,_=await asyncio.wait_for(p.communicate(),timeout)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError): p.kill()
        return 124,"timeout"
    return p.returncode,out.decode(errors="replace")[-4000:]

async def stream(*args,on_line,timeout=60,cwd=None):
    """Like run(), but hands every output line to on_line while the command works (progress)."""
    try:
        p=await asyncio.create_subprocess_exec(*map(str,args),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT,cwd=cwd,
                                               **({"creationflags":subprocess.CREATE_NO_WINDOW} if os.name=="nt" else {}))
    except (OSError,ValueError) as exc: return 127,str(exc)
    tail=[]
    async def read():
        while True:
            raw=await p.stdout.readline()
            if not raw: break
            # uv and docker redraw with \r; every piece is a line for us
            for line in raw.decode(errors="replace").replace("\r","\n").split("\n"):
                if line.strip():
                    tail.append(line); del tail[:-60]
                    with contextlib.suppress(Exception): on_line(line)
        await p.wait()
    try: await asyncio.wait_for(read(),timeout)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError): p.kill()
        return 124,"timeout"
    return p.returncode,"\n".join(tail)[-4000:]
class LocalHA:
    """One per server. All public methods are safe to call repeatedly."""
    poll=2            # seconds between checks while Home Assistant starts
    probe_after=45    # Docker: look inside the container after this long without an answer
    probe_every=20
    def __init__(self,base=None,runner=run,platform=None,transport=None,streamer=None,download_transport=None):
        self.base=Path(base or os.getenv("VACUUM_HA_DIR") or ROOT/".vacuum-runtime"/"homeassistant")
        self.run=runner; self.platform=platform or sys.platform; self.transport=transport
        self.download_transport=download_transport
        if streamer: self.stream=streamer
        elif runner is run: self.stream=stream
        else:   # a test runner: same answers, lines handed over afterwards
            async def replay(*args,on_line,timeout=60,cwd=None):
                code,out=await runner(*args,timeout=timeout,cwd=cwd)
                for line in str(out).splitlines(): on_line(line)
                return code,out
            self.stream=replay
        self.progress=None; self._phase_at=None; self.docker_started=False
        self.wsl_ip=None; self.relay=None; self._log_pos=0; self._docker_since=None
        self.verification=None; self.local_token=None
        self.state="off"; self.step=None; self.error=None; self.detail=None; self.started_at=None
        self.proc=None; self.task=None; self.monitor=None; self.restarts=0; self.stopping=False
        self.journal=collections.deque(maxlen=JOURNAL_MAX); self._journal_loaded=False; self._noted=set()
        self.lock=asyncio.Lock()
        # The launcher loads .env into the environment; a server started another way (service,
        # tests) still needs its own Home Assistant settings, so read just those keys here.
        from .config import load_config
        cfg={}
        with contextlib.suppress(OSError,ValueError): load_config(config_file(),cfg)
        for k,v in cfg.items():
            if k.startswith(("VACUUM_HA_","HA_LOCAL_")): os.environ.setdefault(k,v)

    # ---- paths and settings ----------------------------------------------------------------
    @property
    def config_dir(self): return self.base/"config"
    @property
    def venv(self): return Path(os.getenv("VACUUM_HA_VENV") or self.base/"venv")
    def hass_bin(self): return self.venv/("Scripts/hass.exe" if self.platform=="win32" else "bin/hass")
    @property
    def managed(self): return os.getenv("VACUUM_HA_MANAGED")=="1"
    @property
    def port(self): return int(os.getenv("VACUUM_HA_PORT") or 0) or None
    @property
    def url(self): return f"http://127.0.0.1:{self.port}" if self.port else None
    def client(self,timeout=10,**kw):
        return httpx.AsyncClient(base_url=self.url,timeout=timeout,trust_env=False,**({"transport":self.transport} if self.transport else {}),**kw)

    # ---- which engine ----------------------------------------------------------------------
    async def engines(self):
        """What this computer can run, and why not, in plain words."""
        code,out=await self.run("docker","info","--format","{{.ServerVersion}}",timeout=8)
        win=self.platform=="win32"
        # Installed but stopped: Vacuum starts it itself in the background, nobody opens a window.
        docker={"available":code==0 or (code!=127 and win),"running":code==0,"reason":None if code==0 else "Docker не установлен." if code==127 else
                "Docker Desktop установлен, но не запущен: Vacuum запустит его сам в фоне." if win else
                "Docker установлен, но не запущен."}
        python={"available":not win,"reason":None if not win else "В Windows Home Assistant работает в WSL или Docker."}
        out={"python":python,"docker":docker}
        if win:
            wcode,_=await self.run("wsl.exe","--status",timeout=15)
            ok=wcode==0
            out["wsl"]={"available":ok,"installable":not ok,"reason":None if ok else
                        "Нужен компонент Windows «Подсистема Windows для Linux». Vacuum включит его сам: Windows один раз спросит разрешение и попросит перезагрузку."}
        return out

    async def choose(self):
        chosen=os.getenv("VACUUM_HA_ENGINE")
        e=await self.engines()
        if chosen in e and (e[chosen]["available"] or chosen=="python" and self.hass_bin().exists()): return chosen,e
        order=("python",) if "wsl" not in e else ()
        if e["docker"].get("running"): order+=("docker",)
        order+=tuple(x for x in ("wsl","docker") if x in e and x not in order)
        for name in order:
            if e[name]["available"]: return name,e
        return None,e

    def status(self):
        return {"managed":self.managed,"state":self.state,"step":self.step,"step_text":STEPS.get(self.step,""),
                "error":self.error,"detail":self.detail,"engine":os.getenv("VACUUM_HA_ENGINE"),"url":self.url if self.managed else None,
                "version":HA_VERSION,"onboarded":bool(os.getenv("HA_LOCAL_PASSWORD")),
                "since":self.started_at,"progress":self.progress_now(),
                "hint":hint_for(self.error) if self.state=="error" else None}

    def _set(self,state,step=None,error=None,detail=None):
        before=(self.state,self.step,self.detail)
        self.state=state; self.step=step or state; self.error=error; self.detail=detail
        if state=="error": self.note("error",plain(error) or STEPS["error"],hint=hint_for(error))
        elif state=="running":
            self.note("ok","Home Assistant работает: 127.0.0.1:"+str(self.port)+({"docker":" (Docker)","wsl":" (WSL)"}.get(os.getenv("VACUUM_HA_ENGINE"),"")))
        elif (state,self.step,detail)!=before:
            self.note("info",STEPS.get(self.step,state)+(": "+detail if detail else ""))
        if state=="running": self.progress=100; self._phase_at=None
        elif state in ("error","stopped","off"): self._phase_at=None
        log.info("Built-in Home Assistant: %s %s",state,error or "")

    # ---- journal -----------------------------------------------------------------------------
    @property
    def journal_file(self): return self.base/"journal.jsonl"
    def entries(self):
        if not self._journal_loaded:
            self._journal_loaded=True; old=[]
            with contextlib.suppress(OSError):
                for line in self.journal_file.read_text(encoding="utf-8").splitlines()[-JOURNAL_MAX:]:
                    with contextlib.suppress(ValueError):
                        e=json.loads(line)
                        if isinstance(e,dict) and isinstance(e.get("text"),str): old.append(e)
            self.journal=collections.deque(old+list(self.journal),maxlen=JOURNAL_MAX)
        return list(self.journal)
    def note(self,level,text,hint=None,source="ha",once=None):
        """One journal line. `once`: a key noted only once per Vacuum run (repeating signals)."""
        if once:
            if once in self._noted: return
            self._noted.add(once)
        self.entries()
        e={"t":round(time.time(),3),"level":level,"source":source,"text":mask(text)[:600]}
        if hint: e["hint"]=hint
        if self.journal and {k:v for k,v in self.journal[-1].items() if k!="t"}=={k:v for k,v in e.items() if k!="t"}: return
        self.journal.append(e)
        with contextlib.suppress(OSError):
            self.base.mkdir(parents=True,exist_ok=True)
            f=self.journal_file
            if f.exists() and f.stat().st_size>256_000:   # keep the file as short as the journal
                f.write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in self.journal),encoding="utf-8")
            else:
                with open(f,"a",encoding="utf-8") as out: out.write(json.dumps(e,ensure_ascii=False)+"\n")
    async def log_tail(self,lines=80):
        """The last lines of Home Assistant's own output, masked, for the journal window."""
        engine=os.getenv("VACUUM_HA_ENGINE")
        if engine=="docker":
            code,out=await self.run("docker","logs","--tail",str(lines),CONTAINER,timeout=10)
            text=out if code==0 else ""
        else:
            text=""
            with contextlib.suppress(OSError):
                with open(self.base/"home-assistant-process.log","rb") as f:
                    f.seek(0,2); size=f.tell(); f.seek(max(0,size-96_000)); text=f.read().decode(errors="replace")
        return mask("\n".join(text.splitlines()[-lines:]))
    def log_place(self):
        return "docker logs "+CONTAINER if os.getenv("VACUUM_HA_ENGINE")=="docker" else str(self.base/"home-assistant-process.log")

    # ---- progress ---------------------------------------------------------------------------
    def phase(self,lo,hi,expect):
        """A step between lo and hi percent that usually takes `expect` seconds."""
        self.progress=max(self.progress or 0,lo); self._phase_at=(lo,hi,time.monotonic(),max(1,expect))
    def mark(self,fraction):
        """A real milestone inside the current step (0..1)."""
        if self._phase_at:
            lo,hi,_,_=self._phase_at
            self.progress=max(self.progress or 0,min(hi,round(lo+(hi-lo)*fraction)))
    def progress_now(self):
        if self.state=="running": return 100
        if self.state in ("off","stopped") or self.progress is None: return None
        if not self._phase_at: return self.progress
        lo,hi,t0,expect=self._phase_at
        # Never claims the end of a step by time alone: at most 90 % of the way.
        guess=lo+(hi-lo)*0.9*(1-math.exp(-(time.monotonic()-t0)/expect))
        return int(max(self.progress or 0,guess))

    def uv_line(self,line):
        """uv pip install: Resolved -> Prepared -> Installed (plus big downloads in between)."""
        if line.startswith("Resolved"): self.mark(0.12)
        elif line.startswith("Downloading") or line.startswith(" Downloading"): self._downloads=getattr(self,"_downloads",0)+1; self.mark(min(0.8,0.12+0.03*self._downloads))
        elif line.startswith("Prepared"): self.mark(0.88)
        elif line.startswith("Installed"): self.mark(1)

    def docker_line(self,line):
        m=re.match(r"^([0-9a-f]{12}): (.*)$",line.strip())
        if not m: return
        layers=self.__dict__.setdefault("_layers",{})
        layers[m.group(1)]=m.group(2)
        done=sum(1 for v in layers.values() if v.startswith(("Pull complete","Already exists")))
        partial=sum(0.6 for v in layers.values() if v.startswith(("Download complete","Extracting","Verifying")))
        self.mark((done+partial)/max(len(layers),1))

    # ---- install ---------------------------------------------------------------------------
    def config_text(self,engine,hosts=("127.0.0.1",)):
        """Lean configuration: the frontend pulls in onboarding, config entries and the API;
        no discovery integrations that would install extra packages or scan the network.
        The logger lines let Vacuum follow the start (installs, port, recovery mode)."""
        if engine in ("python","wsl"):
            host=hosts[0] if len(hosts)==1 else "\n"+"".join("    - %s\n" % h for h in hosts).rstrip("\n")
            http="http:\n  server_host: %s\n  server_port: %d\n" % (host,self.port)
        else: http="http:\n  server_port: 8123\n"
        return ("# Created by Vacuum. Home Assistant listens only on this computer.\n"
                "homeassistant:\n  name: Vacuum\n"+http+"frontend:\n"+LOGGER+("vacuum_bridge:\n" if self.bridge_ready else ""))

    # v0.54: Vacuum's own component (vacuum/ha_bridge) that returns the robot's answers. It is named
    # in configuration.yaml only after its files are in place, so a failed copy never costs a start.
    BRIDGE=("__init__.py","manifest.json"); BRIDGE_DIR=Path(__file__).with_name("ha_bridge")
    bridge_ready=False

    def write_bridge(self,base=None):
        folder=(base or self.config_dir)/"custom_components"/"vacuum_bridge"; folder.mkdir(parents=True,exist_ok=True)
        for name in self.BRIDGE: (folder/name).write_text((self.BRIDGE_DIR/name).read_text(encoding="utf-8"),encoding="utf-8")
        return folder

    def write_config(self,engine):
        self.config_dir.mkdir(parents=True,exist_ok=True)
        try: self.write_bridge(); self.bridge_ready=True
        except OSError as exc: self.bridge_ready=False; log.warning("bridge not written: %s",exc)
        f=self.config_dir/"configuration.yaml"
        if not f.exists() or f.read_text(encoding="utf-8").startswith("# Created by Vacuum"):
            f.write_text(self.config_text(engine),encoding="utf-8")

    async def _uv(self):
        """The uv tool (installs Python and Home Assistant quickly); added to Vacuum's own env."""
        try:
            import uv; return uv.find_uv_bin()
        except Exception: pass
        found=shutil.which("uv")
        if found: return found
        code,out=await self.run(sys.executable,"-m","pip","install","--disable-pip-version-check","uv>=0.5,<1",timeout=600)
        if code: raise RuntimeError("Не удалось установить uv: "+out[-300:])
        import importlib; importlib.invalidate_caches()
        import uv; return uv.find_uv_bin()

    async def install_python(self):
        mark=self.venv/VERSION_MARK; own=self.base in self.venv.parents   # VACUUM_HA_VENV elsewhere: not ours to upgrade
        if self.hass_bin().exists() and (not own or mark.exists() and mark.read_text().strip()==HA_VERSION): return
        if self.hass_bin().exists(): self.note("info",f"Обновляем встроенный Home Assistant до {HA_VERSION}",once="upgrade-"+HA_VERSION)
        self._set("installing","python"); self.phase(3,15,90)
        uv=await self._uv()
        extra=await self.fetch_python(uv=uv)
        # An interrupted install leaves a venv without hass; uv 0.8+ then refuses to reuse it
        # ("A virtual environment already exists"). Only our own folder is ever removed.
        if self.venv.exists() and self.base in self.venv.parents: shutil.rmtree(self.venv,ignore_errors=True)
        env=[f"{k}={v}" for k,v in extra.items()]
        code,out=await self.run(*(["env",*env] if env else []),uv,"venv","--python",PYTHON,self.venv,timeout=900)
        if code: raise RuntimeError(f"Не удалось подготовить Python {PYTHON} для Home Assistant: "+out[-300:])
        self._set("installing","install",detail="Около 500 МБ, обычно 3–10 минут. Это делается один раз.")
        self.phase(15,70,240)
        overrides=self.write_overrides()
        code,out=await self.stream(uv,"pip","install","--override",overrides,"--python",self.venv_python(),"homeassistant=="+HA_VERSION,"tzdata",
                                   on_line=self.uv_line,timeout=3600)
        if code: raise RuntimeError("Не удалось установить Home Assistant: "+out[-300:])
        self.venv.mkdir(parents=True,exist_ok=True); (self.venv/VERSION_MARK).write_text(HA_VERSION,encoding="utf-8")

    def venv_python(self): return self.venv/("Scripts/python.exe" if self.platform=="win32" else "bin/python")

    async def install_first_start(self,engine):
        """Packages Home Assistant would otherwise fetch while starting (see FIRST_START), once per
        version. Also repairs an install made by Vacuum 0.26-0.28 on its next start."""
        mark=self.base/("first-start-"+HA_VERSION+".ok")
        if mark.exists(): return
        fresh=self.state=="installing"
        self._set("installing","deps",detail="Компоненты, которые Home Assistant иначе скачивал бы при запуске. Это делается один раз.")
        self.phase(max(self.progress or 0,70) if fresh else 5,82 if fresh else 80,90)
        self._downloads=0
        self.base.mkdir(parents=True,exist_ok=True)
        script=self.base/"first_start_requirements.py"; script.write_text(REQS_SCRIPT,encoding="utf-8")
        overrides=self.write_overrides()
        if engine=="wsl":
            py=WSL_HOME+"/venv/bin/python"
            code,out=await self.wsl(py,"-I",wsl_path(script),*FIRST_START,timeout=120)
        else:
            py=self.venv_python(); code,out=await self.run(py,"-I",script,*FIRST_START,timeout=120)
        try: found=json.loads(wsl_text(out).strip().splitlines()[-1]); reqs=found["requirements"]; constraints=found["constraints"]
        except (ValueError,IndexError,KeyError,TypeError): raise RuntimeError("Не удалось прочитать список компонентов Home Assistant: "+wsl_text(out)[-300:])
        if code: raise RuntimeError("Не удалось прочитать список компонентов Home Assistant: "+wsl_text(out)[-300:])
        if reqs:
            if engine=="wsl":
                code,out=await self.wsl("env",*[f"{k}={v}" for k,v in UV_ENV.items()],"uv","pip","install","--constraint",constraints,"--override",wsl_path(overrides),"--python",py,*reqs,
                                        timeout=1800,on_line=self.uv_line)
            else:
                code,out=await self.stream(await self._uv(),"pip","install","--constraint",constraints,"--override",overrides,"--python",py,*reqs,
                                           on_line=self.uv_line,timeout=1800)
            if code: raise RuntimeError("Не удалось установить компоненты Home Assistant: "+out[-300:])
        mark.write_text(" ".join(reqs),encoding="utf-8")

    async def install_docker(self):
        await self.docker_up()
        code,_=await self.run("docker","image","inspect",IMAGE,timeout=20)
        if code==0: return
        self._set("installing","pull",detail="Около 1,5 ГБ, обычно 3–10 минут. Это делается один раз.")
        self.phase(10,82,300); self._layers={}
        code,out=await self.stream("docker","pull",IMAGE,on_line=self.docker_line,timeout=3600)
        if code: raise RuntimeError("Docker не смог загрузить Home Assistant: "+out[-300:])

    def write_overrides(self):
        self.base.mkdir(parents=True,exist_ok=True)
        f=self.base/"overrides.txt"; f.write_text(OVERRIDES,encoding="utf-8"); return f

    async def docker_up(self,wait=240):
        """A Docker Desktop that is installed but not running is started here, in the background:
        `docker desktop start` (Docker Desktop 4.37+) opens no window; older versions get the app
        started hidden. The person never has to open Docker or keep it open."""
        code,_=await self.run("docker","info","--format","{{.ServerVersion}}",timeout=10)
        if code==0: return
        self._set("starting","docker",detail="Docker Desktop запускается в фоне, окно открывать не нужно. Обычно до минуты.")
        self.phase(2,10,60)
        code,_=await self.run("docker","desktop","start","--timeout","200",timeout=230)
        if code and self.platform=="win32":
            exe=Path(os.getenv("ProgramFiles") or "C:/Program Files")/"Docker"/"Docker"/"Docker Desktop.exe"
            if exe.exists():
                info=subprocess.STARTUPINFO(); info.dwFlags|=subprocess.STARTF_USESHOWWINDOW; info.wShowWindow=0   # SW_HIDE
                subprocess.Popen([str(exe)],startupinfo=info,creationflags=subprocess.CREATE_NO_WINDOW|subprocess.DETACHED_PROCESS)
        deadline=time.monotonic()+wait
        while time.monotonic()<deadline:
            code,_=await self.run("docker","info","--format","{{.ServerVersion}}",timeout=10)
            if code==0:
                self.docker_started=True; self.note("info","Docker Desktop запущен в фоне",once="docker-started"); return
            await asyncio.sleep(3)
        raise RuntimeError("Docker Desktop не запустился в фоне за 4 минуты. Если Docker Desktop запускается впервые, "
                           "он может ждать согласия с условиями — тогда Vacuum попробует WSL, если он доступен.")

    # ---- Windows without Docker: Vacuum's own WSL distribution ------------------------------
    async def wsl(self,*cmd,timeout=600,on_line=None):
        args=["wsl.exe","-d",DISTRO,"--user","root","--exec",*cmd]
        if on_line: return await self.stream(*args,on_line=on_line,timeout=timeout)
        return await self.run(*args,timeout=timeout)

    async def download(self,url,dest,sha256=None,share=1.0,tries=2,label=None):
        """Download with progress (part of the current step); verify the checksum if given.
        A break is resumed where it stopped (HTTP Range), also on the next launch (the .part file
        stays); a line that sends nothing for 60 s counts as a break. With `label`, the step's
        detail shows megabytes and speed, so a slow line looks slow, not stuck."""
        dest.parent.mkdir(parents=True,exist_ok=True)
        if dest.exists() and (not sha256 or hashlib.sha256(dest.read_bytes()).hexdigest()==sha256): return dest
        part=dest.with_suffix(dest.suffix+".part")
        kw={"transport":self.download_transport} if self.download_transport else {}
        timeout=httpx.Timeout(60,connect=20)
        last=None; idle=0
        # `tries` failures in a row without a single new byte end this source; a break after
        # progress resumes (up to 12 times): a slow line that moves is never given up on.
        for attempt in range(12):
            if idle>=tries: break
            have=part.stat().st_size if part.exists() else 0
            try:
                async with httpx.AsyncClient(timeout=timeout,follow_redirects=True,**kw) as c:
                    async with c.stream("GET",url,headers={"Range":f"bytes={have}-"} if have else {}) as r:
                        if r.status_code==416: have=0; part.unlink(missing_ok=True); raise httpx.HTTPError("range")
                        r.raise_for_status()
                        if r.status_code!=206: have=0          # the server starts over
                        total=int(r.headers.get("content-length") or 0)+have; got=have
                        t0=time.monotonic(); shown=0.0
                        with open(part,"ab" if have else "wb") as f:
                            async for chunk in r.aiter_bytes(1<<16):
                                f.write(chunk); got+=len(chunk)
                                if total: self.mark(share*got/total)
                                now=time.monotonic()
                                if label and now-shown>=0.5:
                                    shown=now; speed=(got-have)/max(now-t0,0.001)
                                    self.detail=label+": "+mb(got)+(" из "+mb(total) if total else "")+" · "+rate(speed)
                if total and got<total: raise httpx.HTTPError("обрыв на "+mb(got))
                if label: self.detail=label+": "+mb(got)+" загружено"
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (403,404,410): raise RuntimeError(f"Источник ответил {exc.response.status_code}") from exc
                last=exc
            except (httpx.HTTPError,OSError) as exc: last=exc
            now=part.stat().st_size if part.exists() else 0
            idle=0 if now>have else idle+1
            await asyncio.sleep(min(2**idle,8) if idle else 1)
        else:
            idle=tries
        if idle>=tries: raise RuntimeError("Не удалось скачать файл: "+(str(last)[:160] or type(last).__name__))
        if sha256:
            digest=hashlib.sha256(part.read_bytes()).hexdigest()
            if digest!=sha256:
                part.unlink(missing_ok=True); raise RuntimeError("Загруженный файл повреждён (не совпала контрольная сумма). Попробуйте ещё раз.")
        part.replace(dest); return dest

    async def download_any(self,sources,dest,sha256=None,share=1.0,label=None,check=None):
        """The first source that works. `check(dest)` may refuse a file (then it is deleted and the
        next source is tried). Every failure goes to the journal; the error names them all."""
        errors=[]
        for url in sources:
            try:
                f=await self.download(url,dest,sha256=sha256,share=share,label=label)
                if check and not await check(f): raise RuntimeError("файл не прошёл проверку подлинности")
                return f
            except RuntimeError as exc:
                host=re.sub(r"^https?://([^/]+).*$",r"\1",url)
                errors.append(f"{host}: {exc}"); self.note("info",f"{label or 'Загрузка'}: {host} не подошёл ({str(exc)[:80]}), пробуем другой источник",once="src:"+url)
                dest.unlink(missing_ok=True); dest.with_suffix(dest.suffix+".part").unlink(missing_ok=True)
        raise RuntimeError("Не удалось скачать "+(label or "файл").lower()+" ни из одного источника. "+"; ".join(errors)[-400:])

    async def uv_linux(self):
        """uv for Linux inside WSL: GitHub release, else the same build from PyPI (a wheel)."""
        target=self.base/"wsl"/"uv"
        if target.exists() and target.stat().st_size>1_000_000: return target
        try:
            archive=await self.download(UV_LINUX_URL,self.base/"wsl"/"uv.tar.gz",share=0.4,tries=2,label="Загружаем uv")
            with tarfile.open(archive) as t:
                member=next(m for m in t.getmembers() if m.name.endswith("/uv") and m.isfile())
                target.write_bytes(t.extractfile(member).read())
            return target
        except (RuntimeError,tarfile.TarError,StopIteration) as exc:
            self.note("info","GitHub не ответил, загружаем uv с PyPI",once="uv-pypi")
            first=exc
        kw={"transport":self.download_transport} if self.download_transport else {}
        try:
            async with httpx.AsyncClient(timeout=30,follow_redirects=True,**kw) as c:
                files=(await c.get(UV_PYPI_JSON)).raise_for_status().json()["urls"]
            wheel=next(f for f in files if f["filename"].endswith(".whl") and "manylinux" in f["filename"] and "x86_64" in f["filename"])
        except (httpx.HTTPError,ValueError,KeyError,StopIteration) as exc:
            raise RuntimeError(f"Не удалось загрузить uv: GitHub ({first}), PyPI ({exc or type(exc).__name__})") from exc
        whl=await self.download(wheel["url"],self.base/"wsl"/wheel["filename"],sha256=wheel["digests"]["sha256"],share=0.4,label="Загружаем uv")
        with zipfile.ZipFile(whl) as z:
            name=next(n for n in z.namelist() if n.endswith(".data/scripts/uv"))
            target.write_bytes(z.read(name))
        return target

    async def fetch_python(self,wsl=False,uv="uv"):
        """Python 3.14 for Home Assistant (see PYTHON_SOURCES). Returns the extra environment for
        `uv venv` (a local mirror), or {} when uv already has Python or cannot name the archive
        (then uv downloads it itself, with UV_ENV's patience)."""
        q=(lambda *a,**k:self.wsl(*a,**k)) if wsl else (lambda *a,**k:self.run(*a,**k))
        code,_=await q(uv,"python","find",PYTHON,timeout=60)
        if code==0: return {}
        code,out=await q(uv,"python","list",PYTHON,"--only-downloads","--output-format","json",timeout=120)
        try:
            # stdout and stderr come together: uv may print warnings around the JSON line
            items=json.loads(next(l for l in reversed(wsl_text(out).splitlines()) if l.strip().startswith("[")))
            url=next(i["url"] for i in items if i.get("implementation")=="cpython" and i.get("variant","default")=="default" and i.get("url"))
            tail=url.split("/releases/download/",1)[1]
        except (ValueError,TypeError,KeyError,IndexError,StopIteration):
            self.note("info","uv не назвал архив Python — он загрузит его сам",once="py-list"); return {}
        folder=self.base/"python-download"
        dest=folder.joinpath(*unquote(tail).split("/"))
        # percent-encoded: Windows user folders often have Cyrillic letters or spaces
        mirror=("file://"+quote(wsl_path(folder))) if wsl else folder.as_uri()
        own=os.getenv("VACUUM_PYTHON_MIRROR","").rstrip("/")
        sources=([own+"/"+tail] if own else [])+[url]+[m+tail for m in PYTHON_SOURCES]
        async def genuine(f):
            # uv installs it only if the SHA-256 matches its own list; a damaged or changed file is
            # refused (a broken archive even before the hash: "Invalid gzip header").
            self.detail="Python 3.14: проверяем подлинность"
            # a local file: retrying a refused one only wastes minutes (uv retries even extraction)
            c,o=await q("env","UV_PYTHON_INSTALL_MIRROR="+mirror,"UV_HTTP_RETRIES=0",uv,"python","install",PYTHON,timeout=600)
            if c: log.warning("uv refused %s: %s",f.name,wsl_text(o)[-300:])
            return c==0
        await self.download_any(sources,dest,share=1.0,label="Python 3.14",check=genuine)
        self.detail="Python 3.14 готов"
        return {"UV_PYTHON_INSTALL_MIRROR":mirror}

    async def install_wsl(self):
        code,out=await self.run("wsl.exe","--list","--quiet",timeout=30)
        have=DISTRO in wsl_text(out).split()
        if not have:
            self._set("installing","linux",detail="Около 30 МБ. Это делается один раз."); self.phase(2,10,30)
            rootfs=await self.download(ROOTFS_URL,self.base/"wsl"/"ubuntu-base.tar.gz",ROOTFS_SHA256)
            self._set("installing","import"); self.phase(10,13,20)
            code,out=await self.run("wsl.exe","--import",DISTRO,self.base/"wsl"/"disk",rootfs,"--version","2",timeout=600)
            if code: raise RuntimeError("Windows не создал среду для Home Assistant (WSL): "+wsl_text(out)[-300:])
        code,_=await self.wsl("test","-x",WSL_HOME+"/venv/bin/hass",timeout=60)
        vcode,ver=await self.wsl("cat",WSL_HOME+"/venv/"+VERSION_MARK,timeout=30)
        if code==0 and vcode==0 and wsl_text(ver).strip()==HA_VERSION: return
        if code==0: self.note("info",f"Обновляем встроенный Home Assistant до {HA_VERSION}",once="upgrade-"+HA_VERSION)
        self._set("installing","python"); self.phase(13,15,30)
        uv=await self.uv_linux()
        code,out=await self.wsl("install","-m","755",wsl_path(uv),"/usr/local/bin/uv",timeout=120)
        if code: raise RuntimeError("Не удалось подготовить среду Home Assistant: "+out[-300:])
        self.phase(15,22,120)
        # wsl.exe does not pass Windows variables into Linux: uv's patience goes in by `env`.
        patience=[f"{k}={v}" for k,v in UV_ENV.items()]
        extra=await self.fetch_python(wsl=True,uv="uv")
        await self.wsl("rm","-rf",WSL_HOME+"/venv",timeout=300)   # left by an interrupted install
        code,out=await self.wsl("env",*patience,*[f"{k}={v}" for k,v in extra.items()],"uv","venv","--python",PYTHON,WSL_HOME+"/venv",timeout=900)
        if code: raise RuntimeError(f"Не удалось подготовить Python {PYTHON} для Home Assistant: "+out[-300:])
        self._set("installing","install",detail="Около 500 МБ, обычно 3–10 минут. Это делается один раз.")
        self.phase(22,70,300)
        # tzdata: the Ubuntu base image has no time zone files
        code,out=await self.wsl("env",*patience,"uv","pip","install","--override",wsl_path(self.write_overrides()),"--python",WSL_HOME+"/venv/bin/python",
                                "homeassistant=="+HA_VERSION,"tzdata",timeout=3600,on_line=self.uv_line)
        if code: raise RuntimeError("Не удалось установить Home Assistant: "+out[-300:])
        await self.wsl("sh","-c",f"echo {HA_VERSION} > {WSL_HOME}/venv/{VERSION_MARK}",timeout=30)

    async def wsl_config(self):
        """Configuration inside the distribution. Windows normally reaches a WSL service at
        127.0.0.1 (localhost forwarding), but that forwarding is known to stop working (VPNs,
        sleep, settings). So, in WSL's usual NAT mode, Home Assistant also listens on the
        distribution's own address, which only this computer can reach; if 127.0.0.1 stays
        silent, Vacuum relays 127.0.0.1 to it (see relay_to_wsl). Not in mirrored mode: there
        that address is the computer's address in the home network."""
        code,out=await self.wsl("hostname","-I",timeout=30)
        ip=private_ipv4(wsl_text(out)) if code==0 else None
        mcode,mode=await self.wsl("wslinfo","--networking-mode",timeout=20)
        if mcode==0 and "mirrored" in wsl_text(mode).lower(): ip=None
        self.wsl_ip=ip
        src=self.base/"wsl-configuration.yaml"; self.base.mkdir(parents=True,exist_ok=True)
        try:
            folder=self.write_bridge(self.base)
            code,_=await self.wsl("sh","-c",f'mkdir -p {WSL_HOME}/config/custom_components && rm -rf {WSL_HOME}/config/custom_components/vacuum_bridge && '
                                  f'cp -r "{wsl_path(folder)}" {WSL_HOME}/config/custom_components/vacuum_bridge',timeout=60)
            self.bridge_ready=code==0
        except OSError as exc: self.bridge_ready=False; log.warning("bridge not written: %s",exc)
        src.write_text(self.config_text("wsl",("127.0.0.1",ip) if ip else ("127.0.0.1",)),encoding="utf-8")
        await self.wsl("sh","-c",f'mkdir -p {WSL_HOME}/config && f={WSL_HOME}/config/configuration.yaml && '
                       f'{{ [ ! -e "$f" ] || head -1 "$f" | grep -q "^# Created by Vacuum"; }} && '
                       f'cp "{wsl_path(src)}" "$f" || true',timeout=60)

    async def relay_to_wsl(self):
        """127.0.0.1:port -> the distribution's address, inside Vacuum (no window, no admin)."""
        if self.relay or not self.wsl_ip: return bool(self.relay)
        try:
            async with httpx.AsyncClient(base_url=f"http://{self.wsl_ip}:{self.port}",timeout=3,trust_env=False,
                                         **({"transport":self.transport} if self.transport else {})) as c:
                r=await c.get("/auth/providers")
            if r.status_code not in (200,400): return False
        except (httpx.HTTPError,OSError): return False
        async def handle(reader,writer):
            try: up_r,up_w=await asyncio.open_connection(self.wsl_ip,self.port)
            except OSError: writer.close(); return
            await asyncio.gather(_pipe(reader,up_w),_pipe(up_r,writer))
        try: self.relay=await asyncio.start_server(handle,"127.0.0.1",self.port)
        except OSError: return False
        log.info("Built-in Home Assistant: relaying 127.0.0.1:%s to WSL %s (localhost forwarding is not working)",self.port,self.wsl_ip)
        self.note("warn",f"Windows не передал адрес из WSL сам: Vacuum включил переадресацию 127.0.0.1:{self.port} → {self.wsl_ip}")
        return True

    async def start_log(self,engine):
        """Home Assistant's own output since it was started (bounded)."""
        if engine=="docker":
            code,out=await self.run("docker","logs","--since",str(self._docker_since or 0),"--tail","400",CONTAINER,timeout=20)
            return out if code==0 else ""
        with contextlib.suppress(OSError):
            with open(self.base/"home-assistant-process.log","rb") as f:
                f.seek(self._log_pos); return f.read()[-400_000:].decode(errors="replace")
        return ""

    def start_failure(self,sig,engine):
        log_hint=" Журнал: "+(str(self.base/"home-assistant-process.log") if engine!="docker" else "docker logs "+CONTAINER)
        if sig["failed"]:
            return ("Home Assistant не смог скачать свои компоненты ("+", ".join(sig["failed"][:4])+"). Проверьте интернет и нажмите «Попробовать снова»."+log_hint)
        return "Home Assistant запустился в аварийном режиме: не загрузился его интерфейс."+log_hint

    # ---- run -------------------------------------------------------------------------------
    async def responding(self):
        """True when something at our port answers like Home Assistant."""
        if not self.port: return False
        try:
            # /auth/providers is public; before onboarding it answers 400 onboarding_required
            # (checked on a real Home Assistant 2026.2.3).
            async with self.client(timeout=3) as c: r=await c.get("/auth/providers")
            data=r.json() if r.status_code in (200,400) else None
            # A fresh Home Assistant (2026.x) answers 400 "onboarding_required" until set up.
            if r.status_code==400: return isinstance(data,dict) and data.get("code")=="onboarding_required"
            return isinstance(data,(dict,list)) and "providers" in (data if isinstance(data,dict) else {"providers":data})
        except (httpx.HTTPError,OSError): return False

    async def ensure_running(self):
        """Install if needed, start, wait until it answers. Idempotent; one at a time."""
        async with self.lock:
            if self.state=="running" and await self.responding(): return True
            self.stopping=False
            try:
                self._set("starting","check")
                engine,e=await self.choose()
                if not engine:
                    reasons=" ".join(x["reason"] for x in e.values() if x["reason"])
                    raise RuntimeError(reasons or "На этом компьютере нельзя запустить Home Assistant.")
                values={"VACUUM_HA_MANAGED":"1","VACUUM_HA_ENGINE":engine}
                if not self.port: values["VACUUM_HA_PORT"]=str(free_port())
                save(values)
                self.write_config(engine)
                if await self.responding():           # left running by an earlier Vacuum
                    self._set("running"); self.started_at=time.time(); return True
                self.progress=0
                first=not os.getenv("HA_LOCAL_PASSWORD")
                if engine=="python": await self.install_python(); await self.install_first_start(engine)
                elif engine=="wsl": await self.install_wsl(); await self.install_first_start(engine); await self.wsl_config()
                else: await self.install_docker()
                self._set("starting","start",detail="Первый запуск дольше: Home Assistant готовит свои файлы." if first else None)
                self.phase(max(self.progress or 0,82) if first else 5,98,150 if first else 25)
                await self._spawn(engine)
                return await self._wait_until_up(engine)
            except Exception as exc:
                self._set("error",error=str(exc)[:500]); return False

    async def _wait_until_up(self,engine):
        """Wait for Home Assistant, following its log: it says when it installs something, when
        its port is taken (Vacuum picks another one) and when it falls into recovery mode (then
        it listens on 8123, not on Vacuum's port, so waiting longer would not help)."""
        started=time.monotonic(); deadline=started+START_SECONDS; up_at=None; moved=0; probed=started; inside=0
        while time.monotonic()<deadline:
            if await self.responding():
                self._set("running"); self.started_at=time.time(); self.restarts=0
                if engine in ("python","wsl") and not (self.monitor and not self.monitor.done()):
                    self.monitor=asyncio.create_task(self._watch())
                return True
            if engine=="docker" and time.monotonic()-started>=self.probe_after and time.monotonic()-probed>=self.probe_every:
                probed=time.monotonic()
                where,info=await self.docker_probe()
                if where=="stopped":
                    tail=mask(await self.start_log(engine))[-400:].strip()
                    raise RuntimeError(f"Home Assistant в Docker остановился сам (код {info or '?'}). "
                                       "Нажмите «Попробовать снова»."+(" Последние строки: "+tail if tail else ""))
                inside=inside+1 if where=="inside" else 0
                if inside>=2:
                    # Home Assistant runs, the published port does not reach it. A new port
                    # (and so a new container) usually helps; a second failure is reported.
                    if moved<2:
                        moved+=1; old=self.port
                        save({"VACUUM_HA_PORT":str(free_port(old+1 if old<8199 else 8124,avoid=(old,)))})
                        self.note("warn",f"Docker не передавал порт {old} — Home Assistant перенесён на порт {self.port}")
                        await self._spawn(engine); inside=0; up_at=None; started=probed=time.monotonic(); continue
                    raise RuntimeError(f"Home Assistant в Docker работает, но Docker не передаёт его адрес 127.0.0.1:{self.port} на этот компьютер. "
                                       "Перезапустите Docker Desktop (или компьютер) и нажмите «Попробовать снова».")
                if where=="starting" and not up_at:
                    self.detail="Home Assistant в Docker ещё запускается…"
            sig=start_signals(await self.start_log(engine))
            if engine in ("python","wsl") and self.proc and self.proc.returncode is not None:
                if sig["recovery"] or sig["failed"]: raise RuntimeError(self.start_failure(sig,engine))
                raise RuntimeError("Home Assistant завершился при запуске. Журнал: "+str(self.base/"home-assistant-process.log"))
            if sig["recovery"]: raise RuntimeError(self.start_failure(sig,engine))
            if sig["port_busy"] and engine in ("python","wsl") and moved<2:
                moved+=1; old=self.port
                await self._kill(engine)
                save({"VACUUM_HA_PORT":str(free_port(old+1 if old<8199 else 8124,avoid=(old,)))})
                log.info("Built-in Home Assistant: port %s is taken, moving to %s",old,self.port)
                self.note("warn",f"Порт {old} занят другой программой — Home Assistant перенесён на порт {self.port}")
                if engine=="wsl": await self.wsl_config()
                else: self.write_config(engine)
                await self._spawn(engine); up_at=None; continue
            if sig["installing"] and not sig["up"]:
                self.detail="Home Assistant докачивает компонент: "+sig["installing"][:80]
                self.note("info",self.detail,once="pkg:"+sig["installing"][:80])
            if sig["up"]:
                up_at=up_at or time.monotonic()
                if engine=="wsl" and not self.relay and await self.relay_to_wsl(): continue
                if time.monotonic()-up_at>90:
                    hint=(" Windows не передаёт адрес из WSL на этот компьютер." if engine=="wsl" else "")
                    raise RuntimeError(f"Home Assistant запустился, но не отвечает по адресу 127.0.0.1:{self.port}.{hint} "
                                       "Нажмите «Попробовать снова»; если не поможет — перезагрузите компьютер.")
            await asyncio.sleep(self.poll)
        raise RuntimeError("Home Assistant не ответил за 15 минут. Журнал: "+(str(self.base/"home-assistant-process.log") if engine!="docker" else "docker logs "+CONTAINER))

    async def _kill(self,engine):
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError): self.proc.kill()
            with contextlib.suppress(Exception): await asyncio.wait_for(self.proc.wait(),15)
        if engine=="wsl": await self.run("wsl.exe","--terminate",DISTRO,timeout=60)

    async def _spawn(self,engine):
        if engine in ("python","wsl"):
            self.base.mkdir(parents=True,exist_ok=True)
            with contextlib.suppress(OSError): self._log_pos=(self.base/"home-assistant-process.log").stat().st_size
            out=open(self.base/"home-assistant-process.log","ab")
            kw={"creationflags":subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP} if os.name=="nt" else {"start_new_session":True}
            cmd=[str(self.hass_bin()),"-c",str(self.config_dir)] if engine=="python" else \
                ["wsl.exe","-d",DISTRO,"--user","root","--exec",WSL_HOME+"/venv/bin/hass","-c",WSL_HOME+"/config"]
            self.proc=await asyncio.create_subprocess_exec(*cmd,stdout=out,stderr=out,**kw)
            out.close()
            (self.base/"hass.pid").write_text(str(self.proc.pid))
            return
        self._docker_since=int(time.time())-1
        await self.docker_container()
        running,_=await self.docker_state()
        if running=="true":
            # ensure_running found nothing answering at our port, yet the container runs (an
            # earlier Vacuum, a broken start). `docker start` would do nothing and log nothing:
            # Vacuum 0.31 then waited 15 minutes for a sign that could not come.
            self.note("info","Home Assistant в Docker работал, но не отвечал — перезапускаем его")
            code,out=await self.run("docker","restart","-t","30",CONTAINER,timeout=180)
        else:
            code,out=await self.run("docker","start",CONTAINER,timeout=120)
        if code: raise RuntimeError("Docker не запустил Home Assistant: "+out[-300:])

    async def docker_state(self):
        """("true"|"false"|"missing", exit code) of our container."""
        code,out=await self.run("docker","container","inspect","--format","{{.State.Running}} {{.State.ExitCode}}",CONTAINER,timeout=20)
        if code: return "missing",""
        running,_,exit_code=out.strip().partition(" ")
        return running,exit_code

    async def docker_probe(self):
        """Where a Home Assistant in Docker stands: "stopped", "inside" (it answers inside the
        container, so only the published port fails) or "starting"."""
        running,exit_code=await self.docker_state()
        if running!="true": return "stopped",exit_code
        code,_=await self.run("docker","exec",CONTAINER,"python3","-c",INSIDE_PROBE,timeout=20)
        return ("inside" if code==0 else "starting"),""

    async def docker_container(self):
        """Our container, publishing today's port and keeping /config in a Docker volume.

        Vacuum 0.26-0.31.1 mounted a Windows folder as /config. Docker Desktop's file sharing
        then made Home Assistant fail every write with "FileExistsError: /config/.storage", so
        nothing it set up was saved. A Docker volume lives inside Docker's own Linux disk. An old
        container (Windows folder, or a port Vacuum no longer uses: Home Assistant would never
        answer) is replaced; its sign-in data moves into the volume when it is complete."""
        code,out=await self.run("docker","container","inspect","--format",
                                "{{json .HostConfig.PortBindings}}|{{json .Mounts}}|{{json .Config.Image}}",CONTAINER,timeout=20)
        if code==0:
            if docker_layout_ok(out,self.port): return await self.docker_copy_config()
            old_image=docker_image(out)
            await self.run("docker","rm","-f",CONTAINER,timeout=120)
            if old_image and old_image!=IMAGE and old_image.startswith("ghcr.io/home-assistant/home-assistant:"):
                # An earlier Home Assistant of Vacuum's own (about 1.5 GB): its settings stay in the volume.
                await self.run("docker","image","rm",old_image,timeout=300)
                self.note("info",f"Встроенный Home Assistant обновлён до {HA_VERSION}",once="upgrade-"+HA_VERSION)
            self.note("info","Контейнер Home Assistant пересоздан: его настройки теперь хранятся внутри Docker",once="docker-volume")
        fresh=(await self.run("docker","volume","inspect",VOLUME,timeout=20))[0]!=0
        tz=os.getenv("TZ") or time.tzname[0]
        code,out=await self.run("docker","create","--name",CONTAINER,"--restart","no","-p",f"127.0.0.1:{self.port}:8123",
                                "-v",f"{VOLUME}:/config","-e",f"TZ={tz}",IMAGE,timeout=300)
        if code: raise RuntimeError("Docker не создал контейнер Home Assistant: "+out[-300:])
        if fresh and old_storage_complete(self.config_dir):
            code,out=await self.run("docker","cp",str(self.config_dir)+os.sep+".",CONTAINER+":/config",timeout=600)
            if code: log.warning("Built-in Home Assistant: old settings were not copied: %s",out[-300:])
        await self.docker_copy_config()

    async def docker_copy_config(self):
        # configuration.yaml names the bridge, so its files go first.
        code,out=await self.run("docker","cp",str(self.config_dir/"custom_components"),CONTAINER+":/config/",timeout=60)
        if code: raise RuntimeError("Docker не принял настройки Home Assistant: "+out[-300:])
        code,out=await self.run("docker","cp",str(self.config_dir/"configuration.yaml"),CONTAINER+":/config/configuration.yaml",timeout=60)
        if code: raise RuntimeError("Docker не принял настройки Home Assistant: "+out[-300:])

    async def _watch(self):
        """Restart a Home Assistant that stopped on its own (not when Vacuum stops it)."""
        while self.proc and not self.stopping:
            await self.proc.wait()
            if self.stopping: return
            self.restarts+=1
            if self.restarts>3:
                self._set("error",error="Home Assistant несколько раз завершился сам. Журнал: "+str(self.base/"home-assistant-process.log")); return
            self._set("starting","start",detail=f"Home Assistant остановился, перезапуск {self.restarts} из 3…")
            await asyncio.sleep(5*self.restarts)
            self.state="off"; self.monitor=None
            asyncio.create_task(self.ensure_running()); return

    async def stop(self):
        """Stop what Vacuum started (also called when Vacuum exits)."""
        self.stopping=True
        if self.task and not self.task.done(): self.task.cancel()
        if self.relay:
            self.relay.close(); self.relay=None
        engine=os.getenv("VACUUM_HA_ENGINE")
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError): self.proc.terminate()
            try: await asyncio.wait_for(self.proc.wait(),30)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError): self.proc.kill()
        elif engine=="python":
            # Started by an earlier Vacuum that did not exit cleanly.
            pid_file=self.base/"hass.pid"
            with contextlib.suppress(OSError,ValueError):
                pid=int(pid_file.read_text())
                cmd=Path(f"/proc/{pid}/cmdline")
                # Only a process that is really our hass (pid numbers are reused).
                if os.name!="nt" and (not cmd.exists() or b"hass" in cmd.read_bytes()): os.kill(pid,15)
        if engine=="wsl" and self.managed:
            await self.run("wsl.exe","--terminate",DISTRO,timeout=60)   # stops hass inside, keeps its files
        if engine=="docker" and self.managed:
            await self.run("docker","stop","-t","30",CONTAINER,timeout=60)
            if self.docker_started:   # Vacuum started Docker Desktop in the background: stop it again
                await self.run("docker","desktop","stop",timeout=120); self.docker_started=False
        with contextlib.suppress(OSError): (self.base/"hass.pid").unlink()
        self.proc=None
        if self.state!="off": self._set("stopped")

    def start_background(self):
        if not (self.task and not self.task.done()):
            self.task=asyncio.create_task(self.start_and_fix())
        return self.task

    # ---- provisioning ----------------------------------------------------------------------
    async def token(self):
        """A long-lived token for Vacuum: onboard a fresh Home Assistant or sign in to ours."""
        from .ha_login import mint_long_lived, DirectConnect
        async with self.client(timeout=30) as c:
            r=await c.get("/api/onboarding")
            steps=r.json() if r.status_code==200 and isinstance(r.json(),list) else []
            user_done=not steps or any(s.get("step")=="user" and s.get("done") for s in steps)
            if not user_done:
                password=secrets.token_urlsafe(18)
                r=await c.post("/api/onboarding/users",json={"client_id":CLIENT_ID,"name":"Vacuum","username":USER,"password":password,"language":"ru"})
                if r.status_code!=200: raise RuntimeError("Home Assistant не дал создать учётную запись ("+str(r.status_code)+")")
                save({"HA_LOCAL_USER":USER,"HA_LOCAL_PASSWORD":password})
                code=r.json()["auth_code"]
            else:
                code=await self.login_code(c) if os.getenv("HA_LOCAL_PASSWORD") else None
                if not code:
                    # The password in .env is gone or no longer matches: typically the Vacuum folder
                    # was replaced by a fresh download while Home Assistant (a Docker volume, WSL)
                    # kept its users. Home Assistant is Vacuum's own: set a new password and go on.
                    await self.reset_password()
                    code=await self.login_code(c)
                    if not code: raise RuntimeError("Home Assistant не принял новый пароль Vacuum")
            r=await c.post("/auth/token",data={"grant_type":"authorization_code","code":code,"client_id":CLIENT_ID})
            if r.status_code!=200: raise RuntimeError("Home Assistant не выдал токен")
            access=r.json()["access_token"]; h={"Authorization":"Bearer "+access}
            for step in ("core_config","analytics","integration"):
                if any(s.get("step")==step and not s.get("done") for s in steps):
                    await c.post("/api/onboarding/"+step,json={"client_id":CLIENT_ID,"redirect_uri":CLIENT_ID} if step=="integration" else {},headers=h)
        connector=getattr(self,"ws_connector",None) or DirectConnect
        return await mint_long_lived(self.url,access,connector=connector)

    async def login_code(self,c):
        """Sign in as Vacuum's user with the saved password: an auth code, or None if refused."""
        r=await c.post("/auth/login_flow",json={"client_id":CLIENT_ID,"handler":["homeassistant",None],"redirect_uri":CLIENT_ID})
        flow=r.json()
        r=await c.post("/auth/login_flow/"+flow["flow_id"],json={"client_id":CLIENT_ID,"username":os.getenv("HA_LOCAL_USER") or USER,
                                                                "password":os.getenv("HA_LOCAL_PASSWORD") or ""})
        res=r.json()
        return res.get("result") if res.get("type")=="create_entry" else None

    async def reset_password(self):
        """A new password for Vacuum's user in its own Home Assistant (Home Assistant's own
        `--script auth change_password`), then a restart: a running Home Assistant keeps its
        users in memory. Checked on Home Assistant 2026.12.0."""
        engine=os.getenv("VACUUM_HA_ENGINE")
        user=os.getenv("HA_LOCAL_USER") or USER; password=secrets.token_urlsafe(18)
        self.note("info","Пароль Vacuum для встроенного Home Assistant не найден (папка Vacuum заменена?) — задаём новый")
        tail=["--script","auth","-c"]
        if engine=="docker": code,out=await self.run("docker","exec",CONTAINER,"python3","-m","homeassistant",*tail,"/config","change_password",user,password,timeout=180)
        elif engine=="wsl": code,out=await self.wsl(WSL_HOME+"/venv/bin/python","-m","homeassistant",*tail,WSL_HOME+"/config","change_password",user,password,timeout=180)
        else: code,out=await self.run(str(self.venv_python()),"-m","homeassistant",*tail,str(self.config_dir),"change_password",user,password,timeout=180)
        out=wsl_text(out)
        if "User not found" in out:
            raise RuntimeError("Встроенный Home Assistant настроен не Vacuum: в нём нет пользователя «"+user+"». "
                               "Подключите его через «У меня уже есть Home Assistant».")
        if code or "Password changed" not in out: raise RuntimeError("Не удалось задать новый пароль Home Assistant: "+mask(out)[-300:])
        save({"HA_LOCAL_USER":user,"HA_LOCAL_PASSWORD":password})
        await self.restart()
        self.note("ok","Новый пароль задан, Home Assistant перезапущен")

    async def restart(self):
        """Restart a running Home Assistant and wait until it answers again."""
        engine=os.getenv("VACUUM_HA_ENGINE")
        async with self.lock:
            self._set("starting","start",detail="Перезапускаем Home Assistant…"); self.phase(5,98,25)
            if engine=="docker":
                self._docker_since=int(time.time())-1
                code,out=await self.run("docker","restart","-t","30",CONTAINER,timeout=180)
                if code: raise RuntimeError("Docker не перезапустил Home Assistant: "+out[-300:])
            else:
                if self.monitor and not self.monitor.done(): self.monitor.cancel()
                self.monitor=None
                await self.stop(); self.stopping=False   # also a Home Assistant left by an earlier Vacuum (hass.pid)
                for _ in range(30):
                    if not await self.responding(): break
                    await asyncio.sleep(1)
                if engine=="wsl": await self.wsl_config()
                await self._spawn(engine)
            try: await self._wait_until_up(engine)
            except Exception as exc:
                self._set("error",error=str(exc)[:500]); raise

    # Fixes for the ECOVACS integration of the built-in Home Assistant, each a standalone script
    # run by Home Assistant's own Python: (file, text when it changes something).
    ECOVACS_FIXES=(("ecovacs_login2_patch.py","ECOVACS изменил подтверждение входа — обновляем вход во встроенном Home Assistant (один раз)",
                    "Вход ECOVACS во встроенном Home Assistant обновлён","Исправление входа ECOVACS"),
                   ("ecovacs_t30c_patch.py","DEEBOT T30 отвечает только на новые команды (V2) — обновляем команды во встроенном Home Assistant (один раз)",
                    "Команды DEEBOT T30 во встроенном Home Assistant обновлены","Исправление команд DEEBOT T30"))

    async def _run_fix(self,engine,name):
        source=(Path(__file__).with_name(name)).read_text(encoding="utf-8")
        # Compressed: a Windows command line holds at most 32767 characters (docker exec / wsl.exe).
        packed=base64.b64encode(zlib.compress(source.encode(),9)).decode()
        tag="vacuum-"+name.replace("ecovacs_","").replace("_patch.py","")      # vacuum-login2, vacuum-t30c
        code="import base64,zlib;exec(compile(zlib.decompress(base64.b64decode('"+packed+"')).decode(),'"+tag+"','exec'))"
        if engine=="docker": rc,out=await self.run("docker","exec",CONTAINER,"python3","-c",code,timeout=120)
        elif engine=="wsl": rc,out=await self.wsl(WSL_HOME+"/venv/bin/python","-c",code,timeout=120)
        else: rc,out=await self.run(str(self.venv_python()),"-c",code,timeout=120)
        line=[l for l in wsl_text(out).splitlines() if l.startswith("{")][-1]
        return json.loads(line)

    async def ecovacs_fix(self):
        """Since ~26-28 Nov 2026 ECOVACS rejects the old confirmation of a new sign-in with
        "0003 Parameter error" (ecovacs_login2_patch.py), and DEEBOT T30 robots with firmware
        1.43 answer the commands of the old T20 profile with 20003 "rcp not support"
        (ecovacs_t30c_patch.py). Before every sign-in and after every start Vacuum makes sure its
        own Home Assistant has both fixes; after a change Home Assistant restarts once. Returns
        "applied" if anything changed, otherwise the status of the sign-in fix."""
        engine=os.getenv("VACUUM_HA_ENGINE")
        if not engine or not self.managed: return "not_managed"
        statuses=[]; changed=[]
        for name,before,after,title in self.ECOVACS_FIXES:
            try: result=await self._run_fix(engine,name)
            except Exception as exc:
                log.warning("%s not checked: %s",name,exc)
                self.note("warn","Не удалось проверить: "+title.lower()+" во встроенном Home Assistant",source="ecovacs")
                statuses.append("error"); continue
            status=str(result.get("status")); statuses.append(status)
            if status=="applied":
                self.note("info",before,source="ecovacs"); changed.append(after)
            elif status not in ("patched","upstream","absent"):
                log.warning("%s: %s",name,result)
                self.note("warn",title+" не подошло к этой версии Home Assistant ("+status[:80]+")",source="ecovacs")
        if changed:
            await self.restart()
            for text in changed: self.note("ok",text,source="ecovacs")
            return "applied"
        return statuses[0]

    async def start_and_fix(self):
        """Start Home Assistant; when it runs a robot added by Vacuum, keep the ECOVACS fixes."""
        ok=await self.ensure_running()
        if ok and os.getenv("HA_ENTITY") and os.getenv("VACUUM_PROVIDER")=="home_assistant":
            try: await self.ecovacs_fix()
            except Exception as exc: log.warning("ECOVACS fixes after start: %s",exc)
        return ok

    async def add_ecovacs(self,token,username,password,country):
        """Add (or find) the ECOVACS integration. Returns the config entry id, or raises
        NeedsCode when ECOVACS e-mailed a device-verification code (see verify_ecovacs).

        Home Assistant 2026.12 asks in steps: installation mode (cloud / self-hosted), then the
        account, then, when ECOVACS answers 1013 to a new device, the code from the e-mail. The
        steps are recognised by their fields, so older forms (account first) work too."""
        h={"Authorization":"Bearer "+token}
        async with self.client(timeout=90,headers=h) as c:
            # Right after a (re)start Home Assistant answers before its integration setup pages
            # are loaded ("404: Not Found" as plain text): wait for them, up to two minutes.
            for _ in range(60):
                r=await c.get("/api/config/config_entries/entry",params={"domain":"ecovacs"})
                if r.status_code!=404: break
                await asyncio.sleep(2)
            r.raise_for_status()
            entries=r.json()
            for e in entries if isinstance(entries,list) else []:
                if e.get("domain")=="ecovacs" and str(e.get("title","")).casefold()==username.casefold() and e.get("state")=="loaded":
                    return e["entry_id"]
            r=await c.post("/api/config/config_entries/flow",json={"handler":"ecovacs","show_advanced_options":False})
            res=r.json()
            if "mode" in flow_fields(res):
                res=(await c.post("/api/config/config_entries/flow/"+res["flow_id"],json={"mode":"cloud"})).json()
            if "username" not in flow_fields(res): raise RuntimeError("Интеграция ECOVACS в Home Assistant недоступна")
            res=(await c.post("/api/config/config_entries/flow/"+res["flow_id"],json={"username":username,"password":password,"country":country})).json()
        return self.flow_result(res,username)

    async def verify_ecovacs(self,token,code):
        """Send the e-mailed code to the flow that asked for it."""
        v=self.verification
        if not v or v["until"]<time.time(): raise EcovacsError("code_expired")
        h={"Authorization":"Bearer "+token}
        async with self.client(timeout=90,headers=h) as c:
            r=await c.post("/api/config/config_entries/flow/"+v["flow"],json={"verification_code":code})
        if r.status_code==404: self.verification=None; raise EcovacsError("code_expired")
        return self.flow_result(r.json(),v["username"])

    def flow_result(self,res,username):
        if res.get("type")=="create_entry":
            self.verification=None
            return res["result"]["entry_id"] if isinstance(res.get("result"),dict) else res.get("result")
        if res.get("type")=="abort" and res.get("reason")=="already_configured":
            self.verification=None; return None
        err=(res.get("errors") or {}).get("base") or res.get("reason") or "unknown"
        if res.get("type")=="form" and "verification_code" in flow_fields(res):
            self.verification={"flow":res["flow_id"],"username":username,"until":time.time()+1800}
            if not res.get("errors"): raise NeedsCode(username)
        raise EcovacsError(err)

    async def entities(self,token,wait=60):
        """Robots and maps of the ECOVACS integration (they appear a few seconds after sign-in)."""
        h={"Authorization":"Bearer "+token}; deadline=time.monotonic()+wait
        async with self.client(timeout=20,headers=h) as c:
            while True:
                st=(await c.get("/api/states")).json()
                robots=[{"id":x["entity_id"],"name":x.get("attributes",{}).get("friendly_name") or x["entity_id"],"state":x.get("state")}
                        for x in st if isinstance(x,dict) and str(x.get("entity_id","")).startswith("vacuum.")]
                maps=[x["entity_id"] for x in st if isinstance(x,dict) and str(x.get("entity_id","")).startswith("image.") and "map" in x["entity_id"]]
                if robots or time.monotonic()>deadline: return robots,maps
                await asyncio.sleep(3)

def flow_fields(res):
    """Field names of a Home Assistant config-flow form (empty for anything else)."""
    if not isinstance(res,dict) or res.get("type")!="form": return set()
    return {f.get("name") for f in res.get("data_schema") or [] if isinstance(f,dict)}

class NeedsCode(Exception):
    """ECOVACS sent a confirmation code by e-mail for this new device (its answer 1013)."""
    def __init__(self,username): self.username=username; super().__init__("code")

class EcovacsError(Exception):
    TEXT={"invalid_verification_code":"Код не подошёл. Проверьте последнее письмо от ECOVACS и введите код ещё раз.",
          "code_expired":"Время ввода кода истекло. Нажмите «Войти и найти робота» — ECOVACS пришлёт новый код.",
"invalid_auth":"ECOVACS не принял e-mail или пароль. Проверьте их в приложении ECOVACS HOME и страну аккаунта.",
          "cannot_connect":"Не удалось связаться с облаком ECOVACS. Проверьте интернет на этом компьютере и попробуйте снова.",
          "ecovacs_0003":"ECOVACS отклонил подтверждение входа (ошибка 0003 на стороне ECOVACS). Подождите 10 минут и нажмите «Войти и найти робота» снова; "
                         "если повторится — нажмите «Скопировать отчёт» и пришлите его.",
          "unknown":"ECOVACS ответил неожиданной ошибкой. Попробуйте ещё раз через минуту."}
    def __init__(self,code): self.code=code; super().__init__(self.TEXT.get(code,self.TEXT["unknown"]))

# ---- API ------------------------------------------------------------------------------------
router=APIRouter(prefix="/api/setup/local-ha")

def manager(req)->LocalHA:
    if not getattr(req.app.state,"local_ha",None): req.app.state.local_ha=LocalHA()
    return req.app.state.local_ha

@router.get("")
async def local_status(req:Request):
    from .setup import guard
    guard(req)
    m=manager(req)
    out=m.status()
    if req.query_params.get("engines"): out["engines"]=await m.engines()
    return out

@router.post("/enable-wsl")
async def local_enable_wsl(req:Request):
    """Windows without WSL and Docker: turn WSL on. Windows itself asks for permission (UAC);
    a restart is usually needed afterwards, then Vacuum continues by itself."""
    from .setup import guard
    guard(req)
    m=manager(req)
    if m.platform!="win32": raise HTTPException(409,"Only needed on Windows")
    code,out=await m.run("powershell.exe","-NoProfile","-NonInteractive","-Command",
                         "$p=Start-Process wsl.exe -ArgumentList '--install','--no-distribution' -Verb RunAs -Wait -PassThru -WindowStyle Hidden; exit $p.ExitCode",
                         timeout=1800)
    if code==0:
        wcode,_=await m.run("wsl.exe","--status",timeout=15)
        return {"ok":True,"restart":wcode!=0}
    if "canceled" in out.lower() or "отмен" in out.lower():
        raise HTTPException(409,{"code":"declined","message":"Разрешение не дано. Нажмите кнопку ещё раз и выберите «Да» в окне Windows."})
    raise HTTPException(502,{"code":"wsl_failed","message":"Windows не включил WSL. Проверьте, что виртуализация включена, и попробуйте ещё раз."})

@router.get("/journal")
async def local_journal(req:Request):
    """The connection journal and the tail of Home Assistant's log. Only on this computer."""
    from .setup import guard
    from . import __version__
    guard(req)
    m=manager(req)
    try: tail=await m.log_tail() if os.getenv("VACUUM_HA_ENGINE") else ""
    except Exception: tail=""   # Docker not answering: the journal is still useful
    return {"status":m.status(),"entries":m.entries(),"log":tail,"log_path":m.log_place() if os.getenv("VACUUM_HA_ENGINE") else None,
            "vacuum":__version__,"platform":m.platform}

@router.post("/start")
async def local_start(req:Request):
    from .setup import guard
    guard(req)
    m=manager(req); m.start_background()
    return m.status()

class EcovacsBody(BaseModel):
    username:str=Field(min_length=3,max_length=200)
    password:str=Field(min_length=1,max_length=200)
    country:str=Field(pattern=r"^[A-Z]{2}$")

@router.post("/ecovacs")
async def local_ecovacs(body:EcovacsBody,req:Request):
    """Sign in to ECOVACS through the built-in Home Assistant; returns the robots it found, or
    {"verification":...} when ECOVACS e-mailed a code (then POST /ecovacs/verify).
    The minted token is kept server-side for the following discover/apply calls."""
    from .setup import guard
    guard(req)
    m=manager(req)
    # Never wait here for an install or a first start (minutes): the wizard waits for "running"
    # first. A request held open that long would also keep Vacuum from shutting down.
    if m.state!="running" or not await m.responding():
        if m.state not in ("installing","starting"): m.start_background()
        raise HTTPException(503,{"code":"not_ready","message":"Home Assistant ещё запускается. Подождите немного."})
    m.note("info",f"Вход в аккаунт ECOVACS: {mask(body.username.strip())}, страна {body.country}",source="ecovacs")
    # Before the token: the fix may restart Home Assistant, and a token minted just before a
    # restart is sometimes not saved by it yet (401 afterwards).
    await m.ecovacs_fix()
    return await _sign_in(req,m,lambda token:m.add_ecovacs(token,body.username.strip(),body.password,body.country))

class CodeBody(BaseModel):
    code:str=Field(min_length=3,max_length=12,pattern=r"^[0-9A-Za-z]+$")

@router.post("/ecovacs/verify")
async def local_ecovacs_verify(body:CodeBody,req:Request):
    """The code ECOVACS e-mailed for this new device."""
    from .setup import guard
    guard(req)
    m=manager(req)
    if m.state!="running" or not await m.responding():
        raise HTTPException(503,{"code":"not_ready","message":"Home Assistant ещё запускается. Подождите немного."})
    m.note("info","Отправляем код подтверждения ECOVACS",source="ecovacs")
    return await _sign_in(req,m,lambda token:m.verify_ecovacs(token,body.code.strip()))

async def _token(m):
    """Vacuum's long-lived token for its own Home Assistant: reused while valid, so retries do
    not pile up tokens (and never collide on the token name)."""
    for t in (m.local_token,os.getenv("HA_TOKEN") if os.getenv("HA_URL","").rstrip("/")==m.url else None):
        if await _valid(m,t): return t
    m.local_token=await m.token(); return m.local_token

async def _sign_in(req,m,step):
    from .ha_login import pending
    try:
        token=await _token(m)
        await step(token)
        robots,maps=await m.entities(token)
    except NeedsCode as exc:
        m.note("info",f"ECOVACS отправил код подтверждения на {mask(exc.username)}",source="ecovacs",
               hint="Письмо обычно приходит за минуту. Проверьте папку «Спам».")
        return {"verification":True,"email":mask(exc.username)}
    except EcovacsError as exc:
        if exc.code=="unknown":
            # Name what ECOVACS actually answered (Home Assistant only says "unknown").
            try: tail=await m.log_tail()
            except Exception: tail=""
            if "failure code 0003" in tail[-6000:]: exc=EcovacsError("ecovacs_0003")
        m.note("error",str(exc),hint=hint_for(str(exc)),source="ecovacs")
        raise HTTPException(422,{"code":exc.code,"message":str(exc),"verification":bool(m.verification and exc.code=="invalid_verification_code")}) from None
    except Exception as exc:  # network, WebSocket or protocol trouble: a readable answer, not a 500
        log.warning("built-in Home Assistant sign-in failed: %s",type(exc).__name__)
        m.note("error","Встроенный Home Assistant не ответил как ожидалось при входе в ECOVACS"+(f": {str(exc)[:200]}" if str(exc) else ""),
               hint="Подождите минуту и нажмите «Войти и найти робота» ещё раз.",source="ecovacs")
        raise HTTPException(502,{"code":"ha_failed","message":"Встроенный Home Assistant не ответил как ожидалось. "
                                 "Попробуйте ещё раз через минуту."+(f" ({str(exc)[:200]})" if str(exc) else "")}) from None
    m.note("ok" if robots else "warn",f"Вход в ECOVACS выполнен, роботов найдено: {len(robots)}",source="ecovacs",
           hint=None if robots else "Проверьте, что робот добавлен в ECOVACS HOME этим же аккаунтом.")
    pending(req)["local-"+secrets.token_hex(4)]={"url":m.url,"token":token,"until":time.time()+1800}
    return {"url":m.url,"robots":robots,"maps":maps}

async def _valid(m,token):
    if not token: return False
    try:
        async with m.client(timeout=5,headers={"Authorization":"Bearer "+token}) as c: return (await c.get("/api/")).status_code==200
    except httpx.HTTPError: return False

@router.get("/login")
async def local_login(req:Request):
    """The built-in Home Assistant's own sign-in, for people who want to open its pages."""
    from .setup import guard
    guard(req)
    m=manager(req)
    return {"url":m.url,"username":os.getenv("HA_LOCAL_USER") or USER,"password":os.getenv("HA_LOCAL_PASSWORD") or None}

# ---- quitting a background Vacuum ----------------------------------------------------------
system_router=APIRouter(prefix="/api/system")

class QuitBody(BaseModel):
    force:bool=False

@system_router.post("/quit")
async def quit_vacuum(req:Request,body:QuitBody|None=None):
    """«Завершить работу и выйти» (v0.34.1). Vacuum runs without a console window, so the app itself
    stops everything: the network listener, the built-in Home Assistant (with Docker Desktop if
    Vacuum started it), then the server. The desktop window and the tray icon notice the server is
    gone and close themselves (native_window.py, tray.py). Only from this computer.

    A running program or manual drive is refused (409) unless force is set: then the program's
    remaining steps are cancelled and the drive stops; cleaning already sent to the robot continues
    on the robot."""
    from .setup import guard
    guard(req)
    st=req.app.state; e=st.engine; force=bool(body and body.force)
    run=e.workflows.active(); driving=e.drive.active()
    if (run or driving) and not force:
        raise HTTPException(409,"A program or manual drive is running: finish it or quit anyway")
    stopped=[]
    if run: e.workflows.finish(run["id"],"cancelled","Vacuum turned off"); stopped.append("program")
    if driving: e.drive.release(); stopped.append("drive")
    e.db.event("login",{"result":"Vacuum завершает работу по кнопке «Завершить работу и выйти»"})
    l=getattr(st,"lan",None)
    if l and l.running: await l.stop(); stopped.append("lan")
    m=getattr(st,"local_ha",None)
    if m and m.managed and (m.proc or m.state not in ("off","stopped")):
        try: await asyncio.wait_for(m.stop(),150); stopped.append("home_assistant")
        except Exception as exc: log.warning("quit: Home Assistant did not stop cleanly: %s",exc)
    server=getattr(st,"uvicorn_server",None)
    async def later():
        await asyncio.sleep(0.5)        # let this response reach the browser first
        if server is not None:
            server.should_exit=True     # launch.serve() makes sure the process really ends
        else:
            import signal; os.kill(os.getpid(),signal.SIGINT)
    asyncio.get_running_loop().create_task(later())
    return {"ok":True,"stopped":stopped,"home_assistant":"home_assistant" in stopped}
