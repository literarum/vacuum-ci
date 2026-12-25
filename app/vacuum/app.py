import asyncio, csv, hmac, io, json, logging, os, sqlite3, time, uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field, field_validator
from . import __version__
from . import quiet, roles, security, lan as lan_access
from . import health as uptime_health
from .eventcodes import code as event_code
from .providers import make_provider, ProviderError, stamp
from .mapstudio import router as map_studio_router, init as init_map_studio
from .workflows import WorkflowManager, WorkflowSpec, Launch
from .drive import DriveManager, router as drive_router
from .controls import CATALOG, IDLE_ONLY, validate_value, ControlRejected
from .mopcare import Rinser, router as mopcare_router
from .commands import Command, validate
from .station import Station, init as init_station, router as station_router, station_action, busy as station_busy, drying as station_drying, normalize as normalize_station
from .coverage import router as coverage_router, init as init_coverage, Recorder
from .missions import router as mission_router, init as init_missions, autopilot_locked as mission_autopilot
from .automation import router as automation_router, init as init_automation, tick as tick_rules

STATIC=Path(__file__).parent/"static"
log=logging.getLogger("vacuum")
# Bounded local collections; protects SQLite and UI from unbounded growth.
LIMITS={"schedules":100,"presets":100,"notes":2000}
SESSION_SECONDS=43200
SESSION_SECONDS_LAN=30*86400   # a phone signed in with the code from the computer (v0.34)
class Schedule(BaseModel):
    name: str=Field(min_length=1,max_length=80)
    at: str=Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    min_battery: int=Field(default=50,ge=0,le=100)
    enabled: bool=True
    timezone: str=Field(default="UTC",min_length=1,max_length=100)
    weekdays: list[int]=Field(default_factory=lambda:list(range(7)),min_length=1,max_length=7)
    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        try: ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError): raise ValueError("Unknown IANA timezone") from None
        return value
    @field_validator("weekdays", mode="before")
    @classmethod
    def valid_weekdays(cls, value):
        if not isinstance(value,list) or any(type(x) is not int or x not in range(7) for x in value) or len(set(value))!=len(value):
            raise ValueError("Weekdays must be unique integers 0–6")
        return sorted(value)
class ScheduleToggle(BaseModel):
    enabled: bool
class Login(BaseModel):
    token: str=Field(max_length=512)
class Note(BaseModel):
    text: str=Field(min_length=1,max_length=400)
class Preset(BaseModel):
    name: str=Field(min_length=1,max_length=80)
    rooms: list[str]=Field(default_factory=list,max_length=30)
    mode: int|None=Field(default=None,ge=0,le=3)
    revision: str|None=Field(default=None,max_length=160)
class Store:
    def __init__(self,path,provider=None):
        self.db=sqlite3.connect(path)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        -- WAL + NORMAL: no fsync on every telemetry row (one every 2-30 s); still crash-safe,
        -- at worst the last moments before a power cut are lost.
        PRAGMA synchronous=NORMAL;
        CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS commands (key TEXT PRIMARY KEY, at TEXT, action TEXT, args TEXT, status TEXT, detail TEXT);
        CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at TEXT, kind TEXT, data TEXT);
        CREATE TABLE IF NOT EXISTS telemetry (id INTEGER PRIMARY KEY, at TEXT, data TEXT);
        CREATE TABLE IF NOT EXISTS schedules (id TEXT PRIMARY KEY, name TEXT, at TEXT, min_battery INTEGER, enabled INTEGER, last_day TEXT);
        CREATE TABLE IF NOT EXISTS schedule_options (id TEXT PRIMARY KEY, timezone TEXT NOT NULL, weekdays TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, at TEXT, text TEXT);
        CREATE TABLE IF NOT EXISTS presets (id TEXT PRIMARY KEY, name TEXT, data TEXT);
        CREATE TABLE IF NOT EXISTS workflows (id TEXT PRIMARY KEY, name TEXT NOT NULL, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workflow_runs (
            id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, name TEXT NOT NULL,
            plan TEXT NOT NULL, step INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL,
            job TEXT, detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, deadline REAL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_workflow ON workflow_runs ((1))
            WHERE status IN ('queued','waiting');
        -- History screens sort by time on every refresh; avoid full-table sorts.
        CREATE INDEX IF NOT EXISTS commands_at ON commands(at);
        CREATE INDEX IF NOT EXISTS events_kind ON events(kind,id);
        CREATE INDEX IF NOT EXISTS workflow_runs_created ON workflow_runs(created_at);

        """)
        if provider:
            old=self.db.execute("SELECT value FROM metadata WHERE key='provider'").fetchone()
            if old and old[0]!=provider:
                self.db.close(); raise RuntimeError("Use separate databases for different providers")
            self.db.execute("INSERT OR IGNORE INTO metadata VALUES('provider',?)",(provider,))
        self.db.execute("UPDATE workflow_runs SET status='interrupted',detail='Server restarted; inspect robot before restarting',updated_at=? WHERE status IN ('queued','waiting')",(stamp(),))
        self.db.execute("UPDATE commands SET status='uncertain',detail='Interrupted before outcome was recorded' WHERE status='dispatching'")
        self.db.commit()
        init_map_studio(self.db)
        init_missions(self.db)
        init_coverage(self.db)
        init_automation(self.db)
        from .advanced_workflow import init as init_advanced
        init_advanced(self.db)
        init_station(self.db)
        from . import hooks, plans, recipes, timeline, visits
        plans.init(self.db); recipes.init(self.db); visits.init(self.db); hooks.init(self.db); timeline.init(self.db); self.db.commit()
        from .consumables import init as init_consumables
        init_consumables(self.db)
        uptime_health.init(self)
        from . import trace, trials
        trace.init(self.db); trials.init(self.db); self.db.commit()
    def write(self,sql,args=()):
        self.db.execute(sql,args); self.db.commit()
    def rows(self,sql,args=()):
        return [dict(r) for r in self.db.execute(sql,args)]
    def schedules(self):
        rows=self.rows("""SELECT s.*,COALESCE(o.timezone,'UTC') AS timezone,
            COALESCE(o.weekdays,'[0,1,2,3,4,5,6]') AS weekdays
            FROM schedules s LEFT JOIN schedule_options o ON s.id=o.id ORDER BY s.at,s.id""")
        for row in rows: row["weekdays"]=json.loads(row["weekdays"])
        return rows
    def event(self,kind,data):
        # v0.40: «внимание» alerts (and their «решено») stay in the journal but are not sent out during
        # quiet hours; «опасно» always goes out (dark-cockpit levels: a warning can wait till morning).
        muted=kind=="alert" and "warning" in (data.get("level"),data.get("was")) and quiet.active(self)
        if muted: data={**data,"muted":"тихие часы"}
        self.write("INSERT INTO events(at,kind,data) VALUES(?,?,?)",(stamp(),kind,json.dumps(data,ensure_ascii=False)))
        if muted: return
        from .webhook import sender
        from .notifications import channels
        for channel in channels.values():
            channel.forward(kind,data)
        sender.forward(kind,data)   # DEV-06: only when the person saved an address; never blocks
    def prune(self):
        with self.db:
            # Sign-in audit (#32): keep 90 days and at most 500 entries, so failed-password
            # bursts cannot push the cleaning history out of the shared events table.
            self.db.execute("DELETE FROM events WHERE kind='login' AND (at<? OR id NOT IN (SELECT id FROM events WHERE kind='login' ORDER BY id DESC LIMIT 500))",
                            (datetime.fromtimestamp(time.time()-90*86400,timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),))
            for table,limit in (("telemetry",30000),("events",10000)):
                self.db.execute(f"DELETE FROM {table} WHERE id <= (SELECT id FROM {table} ORDER BY id DESC LIMIT 1 OFFSET ?)",(limit,))
            # Finished run ledgers are history, not state; keep a bounded tail.
            self.db.execute("DELETE FROM workflow_runs WHERE status NOT IN ('queued','waiting') AND id NOT IN (SELECT id FROM workflow_runs ORDER BY created_at DESC LIMIT 500)")
            self.db.execute("DELETE FROM rule_runs WHERE id <= (SELECT id FROM rule_runs ORDER BY id DESC LIMIT 1 OFFSET 2000)")
            self.db.execute("DELETE FROM station_operations WHERE status NOT IN ('pending','active','uncertain') AND key NOT IN (SELECT key FROM station_operations ORDER BY started DESC LIMIT 1000)")
            self.db.execute("DELETE FROM missions WHERE status IN ('completed','cancelled') AND id NOT IN (SELECT id FROM missions ORDER BY created_at DESC LIMIT 200)")
            # Command keys are idempotency records; keep a long but bounded window.
            self.db.execute("DELETE FROM commands WHERE rowid <= (SELECT rowid FROM commands ORDER BY rowid DESC LIMIT 1 OFFSET 20000) AND status!='dispatching'")

# What a movement command must lead to (Home Assistant vacuum states).
STARTED=("cleaning","servicing")       # «servicing»: the robot washes its mops on the station first (jobs.py)
OUTCOME_EXPECT={"start":STARTED,"rooms":STARTED,"spot":STARTED,"zone":STARTED,"resume":STARTED,
                "pause":("paused",),"stop":("idle","docked"),"dock":("returning","docked"),"cancel_dock":("idle","paused")}

def rejection_reason(log):
    """Why a robot ignored a command, from Home Assistant's log (None if it says nothing)."""
    lines=[l for l in str(log or "").splitlines() if "was not successfully" in l or "was not successful" in l]
    if not lines: return None
    last=lines[-1]
    import re as _re
    name=_re.search(r'Command "([^"]+)"',last); code=_re.search(r"'code': (\d+)",last)
    cmd=name.group(1) if name else "?"
    if code and code.group(1)=="20003":
        return ("Робот отклонил команду «"+cmd+"»: его прошивка её не поддерживает (ECOVACS 20003 «rcp not support»). "
                "Vacuum обновляет команды встроенного Home Assistant для DEEBOT T30 при запуске — перезапустите Vacuum; "
                "если не поможет, отправьте отчёт из «Диагностики».")
    return "Робот отклонил команду «"+cmd+"»"+(" (код ECOVACS "+code.group(1)+")" if code else "")+". Подробности — в журнале Home Assistant."

class Engine:
    def __init__(self,provider,store):
        self.p=provider; self.db=store; self.lock=asyncio.Lock()
        from .trace import Trace
        self.trace=Trace(store); self.p.recorder=self.trace
        # Map reads may take a network round trip; they must never delay STOP/dock,
        # so they serialize on their own lock instead of the command lock.
        self.map_lock=asyncio.Lock()
        self.state={"status":"unknown","battery":None}; self.caps={}; self.map_data={"kind":"none","rooms":[]}
        self.workflows=WorkflowManager(self, Command); self.drive=DriveManager(self)
        self.station=Station(self); self.mopcare=Rinser(self); self.coverage=Recorder(self)
        from .alerts import Alerts
        from .anywhere import Here
        self.alerts=Alerts(self); self.here=Here(self)
        from .remote import Remote
        from .guard import Guard
        from .tuning import Follow
        self.remote=Remote(self); self.guard=Guard(self); self.follow=Follow(self)
        from .firmware import Firmware
        self.firmware=Firmware(self)
        from .explore import Explore
        self.explore=Explore(self)
        from .sensing import Sensing
        self.sensing=Sensing(self)
        from .chassis import Chassis
        self.chassis=Chassis(self)
        if hasattr(self.p,"controls"): self.p.controls.firmware=self.firmware
        # v0.54
        from .jobs import Jobs
        from .senses import Senses
        from .visits import Visits
        from .plans import Plans
        from .passport import Passport
        from .robotside import RobotSide
        self.jobs=Jobs(self); self.senses=Senses(self); self.visits=Visits(self); self.plans=Plans(self); self.passport=Passport(self); self.robotside=RobotSide(self)
        from .trials import Trials
        self.trials=Trials(self)
        self.refresh_hint=asyncio.Event(); self.ha_stream_connected=False; self.background=False
        # v0.36: "accepted" is not "done". After a movement command Vacuum watches the robot's
        # state; ha_log (set for the built-in Home Assistant) explains a silent rejection.
        self.ha_log=None; self.outcome_tasks=set(); self.ran_at=self.ran_mono=0; self.outcome_seconds=45; self.start_seconds=120
        if self.p.name=="simulator": self.ha_log=self.p.log_tail      # the simulated Home Assistant log (v0.43)
        # Timers start at -inf, not 0: time.monotonic() can be close to 0 right after
        # boot (autostart), and a 0 sentinel would then skip the first poll or serve
        # an empty cached map. last_good stays falsy (0) to mean "never observed".
        never=float("-inf")
        self.online=False; self.error=None; self.pending_start_until=0; self.last_poll=never; self.last_good=0; self.last_map=never; self.map_failed=False; self.last_save=never; self.last_caps=never
        self.waiting=None
        self._restore_pending()
    async def refresh(self,force=False):
        self.drive.active()
        now=time.monotonic()
        if not force and now-self.last_poll<2: return
        self.last_poll=now
        try:
            state=await self.p.read()
            if state.get("status") in ("unknown","unavailable",None): raise ProviderError("Device state unavailable")
            state=self.jobs.apply(state)           # v0.54: a wash or recharge in the middle is not the end
            if hasattr(self.p,"job_open"): self.p.job_open=self.jobs.open
            old=self.state.get("status"); self.trace.state(self.state,state)
            if not self.online: self.db.event("connection",{"status":"online"})
            self.state=state; self.online=True; self.error=None; self.last_good=time.monotonic()
            if now-self.last_caps>60 or not self.caps:
                try: self.caps=await self.p.capabilities(); self.last_caps=now
                except (ProviderError,ValueError,TypeError,KeyError,AttributeError): self.caps={}
            if state.get("status") not in ("idle","docked"): self.pending_start_until=0
            if state.get("status") in ("cleaning","servicing"): self.ran_at=time.time(); self.ran_mono=time.monotonic()     # a 1 m² clean can be over between two looks of a program
            if old!=state.get("status"):
                self.db.event("state",{"from":old,"to":state.get("status")}); self.visits.observe(old,state.get("status")); self.mopcare.observe(old,state.get("status")); self.follow.observe(old,state.get("status"))
            if now-self.last_save>=15 or old!=state.get("status"):
                self.db.write("INSERT INTO telemetry(at,data) VALUES(?,?)",(stamp(),json.dumps(state))); self.last_save=now; self.db.prune()
        except (ProviderError,ValueError,TypeError,KeyError,AttributeError):
            expected=getattr(self.p,"reload_until",0)>time.monotonic()      # Vacuum itself made Home Assistant reload the integration
            if self.online and expected: self.db.event("connection",{"status":"reloading","result":"Home Assistant перечитывает интеграцию ECOVACS после включения датчика — это несколько секунд"})
            elif self.online:
                self.db.event("connection",{"status":"offline"})
                if self.background: uptime_health.schedule_auto_check(self)
            self.online=False; self.error="Robot not connected" if self.p.name=="none" else "Provider unavailable or response invalid"
        self.station.observe()
        self.alerts.observe()
    async def refresh_map(self):
        try:
            self.map_data=await self.p.map(); self.last_map=time.monotonic(); self.map_failed=False
            if self.map_data.get("rooms") and self.caps and "rooms" not in self.caps: self.caps=await self.p.capabilities()    # the first map brings «комнаты» at once
            if getattr(self,"alerts",None): self.alerts.map_check(self.map_data)
            from .timeline import record
            record(self)
            return {**self.map_data,"stale":False}
        except (ProviderError,ValueError,TypeError,KeyError,AttributeError):
            self.map_failed=True; self.last_map=time.monotonic()
            return {**self.map_data,"stale":True,"error":"Map unavailable"}
    def busy_reason(self):
        """Why a clean cannot start, in the words of what is seen (v0.57), not «робот или станция заняты»."""
        s=self.state or {}; st=s.get("status")
        why={"cleaning":"робот уже убирает","returning":"робот едет на станцию — нажмите «Стоп», если уборка нужна сейчас","paused":"уборка на паузе — продолжите её или нажмите «Стоп»",
             "servicing":"робот на станции по ходу уборки — нажмите «Стоп», чтобы закончить её","moving":"роботом управляют с пульта","error":"робот сообщает о неполадке — причина в «Диагностике»"}.get(st)
        if not why and station_busy(s): why={"washing":"станция промывает мопы","emptying":"станция опустошает контейнер","selfCleaning":"станция чистит себя"}.get(normalize_station(s.get("station")),"станция занята")
        return "Сейчас не начать: "+(why or "робот не готов")+"."
    async def stop_drying(self):
        """The mops may dry for hours; a person who wants a clean now does not wait for that."""
        self.station.interrupted()
        try: await self.robotside.quiet_stop()
        except (ProviderError,HTTPException,OSError,ValueError,TypeError,KeyError): pass     # the robot's answer to the start decides
        self.db.event("station",{"action":"dry","status":"interrupted"})
    async def run(self,c):
        async with self.lock:
            return await self.run_locked(c)
    async def run_locked(self,c,owner=None,min_battery=None,required_status=None):
        validate(c)
        previous=self.db.rows("SELECT * FROM commands WHERE key=?",(c.key,))
        args=json.dumps(c.args,sort_keys=True)
        if previous:
            p=previous[0]
            if p["action"]!=c.action or p["args"]!=args: raise HTTPException(409,"Idempotency key reused with different payload")
            return p
        here=getattr(self,"here",None)
        if here and not c.key.startswith("here-") and here.active():
            # v0.41: the person's stop / «на станцию» wins over «Уборка с места»; another start waits for it.
            if c.action in ("stop","dock"): here.overridden(c.action)
            elif c.action in ("start","rooms","spot","zone"): raise HTTPException(409,"Идёт уборка с места — остановите её или дождитесь окончания")
        explore=getattr(self,"explore",None)
        if explore and not c.key.startswith("explore-") and explore.active():
            # v0.44: the person's stop / «на станцию» ends «Разведку»; another start waits for it.
            if c.action in ("stop","dock"): explore.overridden(c.action)
            elif c.action in ("start","rooms","spot","zone"): raise HTTPException(409,"Идёт разведка территории — остановите её или дождитесь окончания")
        trials=getattr(self,"trials",None)
        if trials and trials.active() and not c.key.startswith("trial-") and not trials.lending:
            # v0.57: the full check owns the robot; the person's stop / «на станцию» ends it.
            if c.action in ("stop","dock"): trials.overridden(c.action)
            elif c.action!="locate": raise HTTPException(409,"Идёт полная проверка робота — остановите её или дождитесь окончания")
        if self.station.blocks(c): raise HTTPException(409,"Station operation unresolved")
        if self.drive.active():
            if c.action in ("stop","dock"): self.drive.release()
            else: raise HTTPException(409,"Manual control owns the robot")
        active=self.workflows.active()
        if active and owner!=active["id"]:
            if c.action not in ("stop","dock","pause","resume"):
                raise HTTPException(409,"A cleaning workflow owns the robot")
            if c.action in ("stop","dock"):
                self.workflows.finish(active["id"],"cancelled","Manual stop or dock requested; physical state not confirmed")
        await self.refresh(force=True)
        if not self.online: raise HTTPException(503,"Robot state unavailable; command not sent")
        if min_battery is not None and (self.state.get("battery") or 0)<min_battery:
            raise HTTPException(409,"Battery below required minimum")
        if c.action not in self.caps: raise HTTPException(409,"Capability not supported by selected adapter")
        if "mode" in c.args and "mode" not in self.caps: raise HTTPException(409,"Work mode unavailable in this adapter")
        mode = c.args.get("value") if c.action == "mode" else c.args.get("mode")
        options = self.state.get("mode_options")
        if mode is not None and options is not None and mode not in options:
            raise HTTPException(409, "Робот не поддерживает выбранный режим. Выберите другой режим уборки.")
        status=self.state.get("status")
        self.station.guard(c)
        if required_status is not None and status not in required_status: raise HTTPException(409,"Required robot state changed before dispatch")
        if c.action in ("start","rooms","spot","zone"):
            if status not in ("idle","docked") or station_busy(self.state): raise HTTPException(409,self.busy_reason())
            if time.monotonic()<self.pending_start_until: raise HTTPException(409,"Previous start has not been reconciled")
            if c.action=="rooms":
                if self.p.name=="simulator":
                    m=await self.p.map()
                    if c.args.get("revision") and c.args["revision"]!=m["revision"]:
                        raise HTTPException(409,"Room list changed — reload the map")
                    if not set(c.args["rooms"])<= {r["id"] for r in m["rooms"]}: raise HTTPException(422,"Unknown room ID")
                if self.p.name=="home_assistant" and not c.args.get("revision"): raise HTTPException(422,"Current room list revision required")
        if c.action=="power" and self.p.name=="simulator" and c.args["value"] not in ("quiet","standard","strong","max"): raise HTTPException(422,"Invalid power")
        if c.action in ("start","rooms","spot","zone"): self.pending_start_until=time.monotonic()+self.start_seconds
        if c.action=="pause" and status!="cleaning": raise HTTPException(409,"Robot is not cleaning")
        if c.action=="resume" and status!="paused": raise HTTPException(409,"Robot is not paused")
        if c.action in ("empty","wash","dry"):
            if status!="docked": raise HTTPException(409,"Dock required")
            if station_drying(self.state) and c.action=="dry": raise HTTPException(409,"Мопы уже сохнут.")
            if self.state.get("station") is not None and station_busy(self.state): raise HTTPException(409,"Station busy")
        if c.action=="cancel_dock" and status!="returning": raise HTTPException(409,"Robot is not returning")
        if c.action=="extra":
            k=c.args["control"]; dock_only=k in CATALOG and CATALOG[k][3]   # DIRECT (v0.37) settings never need the dock
            if dock_only and status!="docked": raise HTTPException(409,"Dock required")
            if k in IDLE_ONLY and status not in ("idle","docked"): raise HTTPException(409,"Idle robot required")
            if dock_only and self.state.get("station") not in (None,"idle"): raise HTTPException(409,"Station busy")
            if self.p.name=="simulator":
                try: validate_value(self.p.controls.get(k),c.args.get("value"))
                except ProviderError: raise HTTPException(422,"Invalid control value") from None

        if c.action in ("start","rooms","spot","zone") and (station_drying(self.state) or (self.station.active() or {}).get("action")=="dry"): await self.stop_drying()
        if c.action in ("start","rooms","spot","zone"): self.jobs.begin()
        if c.action in ("stop","dock"): self.jobs.ending()
        operation=station_action(c)
        if operation: self.station.begin(c,operation)
        else: self.db.write("INSERT INTO commands VALUES(?,?,?,?,?,?)",(c.key,stamp(),c.action,args,"dispatching",""))
        try:
            if self.trace: self.trace.command(c,"sent")
            await self.p.execute(c.action,c.args)
            result="acknowledged"; detail="Provider accepted; physical result not proven"
            answer=getattr(self.p,"answer",None)
            if answer: detail="Робот принял команду (ответ 0)" if answer.get("code") in (0,30007) else "Команда отправлена, робот на неё не ответил"
            if c.action in ("rooms","start"): self.visits.begin(c.args.get("rooms") or [],whole=c.action=="start",passes={p["id"]:p.get("passes") or 1 for p in c.args["plan"]} if c.args.get("plan") else c.args.get("count") or 1)
            elif c.action in ("stop","dock"): self.visits.stop()
        except ControlRejected as exc:
            # v0.43: a refusal by the robot's firmware is said in its own words (firmware.py).
            if c.action in ("start","rooms","spot","zone"):
                self.pending_start_until=0; self.jobs.cancel()
            why=str(exc); result="rejected"; detail=why[:200] if any("а"<=ch<="я" for ch in why.lower()) else "Control validation failed before dispatch"
        except (ProviderError,OSError,ValueError,TypeError,KeyError,AttributeError):
            result="uncertain"; detail="Provider error; inspect state before retrying"
        self.db.write("UPDATE commands SET status=?,detail=? WHERE key=?",(result,detail,c.key))
        if c.action in OUTCOME_EXPECT and result!="rejected":
            self.interrupt_outcome("До подтверждения отправлена другая команда. Проверьте состояние робота.")
        if operation: self.station.result(c.key,result)
        self.db.event("command",{"action":c.action,"status":result})
        if self.trace: self.trace.command(c,result,detail,getattr(self.p,"answer",None))
        await self.refresh(force=True)
        row=self.db.rows("SELECT * FROM commands WHERE key=?",(c.key,))[0]
        if result=="acknowledged" and c.action in OUTCOME_EXPECT:
            self.watch_outcome(c.key,c.action,status)
        return row
    def _restore_pending(self):
        # A restart cannot prove a physical outcome. Never re-send a command here.
        self.db.write("""UPDATE commands SET status='uncertain', detail=?
            WHERE status='acknowledged' AND action IN
            ('start','rooms','spot','zone','stop','pause','resume','dock','cancel_dock')""",
            ("Проверка прервана перезапуском. Сверьте состояние робота.",))
        rows=self.db.rows("""SELECT at,status FROM commands
            WHERE action IN ('start','rooms','spot','zone') ORDER BY rowid DESC LIMIT 1""")
        if rows and rows[0]["status"] in ("uncertain","no_effect"):
            try:
                age=(datetime.now(timezone.utc)-datetime.fromisoformat(rows[0]["at"])).total_seconds()
            except (TypeError,ValueError):
                age=0
            self.pending_start_until=time.monotonic()+max(0,self.start_seconds-max(0,age))

    def _confirmed(self,action,before):
        current=self.state.get("status")
        # «Стоп» for a robot that already stood (a clean cancelled before its first command): nothing will
        # change, and standing is the result — unless a start is still unresolved and it may yet drive off.
        if action=="stop" and before in OUTCOME_EXPECT[action] and time.monotonic()>=self.pending_start_until: return self.online and current in OUTCOME_EXPECT[action]
        return self.online and current!=before and current in OUTCOME_EXPECT[action]

    def interrupt_outcome(self,detail):
        if self.waiting:
            self._outcome(*self.waiting,"uncertain",detail)

    def watch_outcome(self,key,action,before):
        self.waiting=(key,action)
        if self._confirmed(action,before):
            self._outcome(key,action,"verified","Robot state confirmed the command")
            return
        task=asyncio.create_task(self._verify_outcome(key,action,before))
        self.outcome_tasks.add(task)
        task.add_done_callback(self.outcome_tasks.discard)

    def _outcome(self,key,action,status,detail):
        if self.waiting!=(key,action):
            return
        self.waiting=None
        if action in ("rooms","spot","zone") and status in ("verified","no_effect"): self.firmware.outcome(status=="verified")
        self.db.write("UPDATE commands SET status=?,detail=? WHERE key=? AND status='acknowledged'",(status,detail,key))
        self.trace.outcome(key,action,status,detail)
        self.db.event("command",{"action":action,"status":status,**({"detail":detail} if detail else {})})

    async def _verify_outcome(self,key,action,before):
        end=time.monotonic()+self.outcome_seconds
        while self.waiting==(key,action) and time.monotonic()<end:
            await asyncio.sleep(min(1.5,max(0,end-time.monotonic())))
            async with self.lock:
                if self.waiting!=(key,action):
                    return
                await self.refresh(force=True)
                if self._confirmed(action,before):
                    self._outcome(key,action,"verified","Robot state confirmed the command")
                    return
        if self.waiting!=(key,action):
            return
        if not self.online:
            self._outcome(key,action,"uncertain","Потеряна связь с роботом. Убедитесь, что он в безопасности. Не повторяйте команду до восстановления связи.")
            return
        reason=None
        if self.ha_log:
            try: reason=rejection_reason(await asyncio.wait_for(self.ha_log(),timeout=5))
            except (ProviderError,OSError,ValueError,TypeError): reason=None
        if action in ("start","rooms","spot","zone") and self.state.get("status") in ("idle","docked") and getattr(self.p,"_bridge",None): self.pending_start_until=0     # the robot itself says it stands: nothing is on its way
        self._outcome(key,action,"no_effect",reason or
                      "За "+str(self.outcome_seconds)+" с робот не подтвердил действие. Проверьте его состояние и предупреждения в диагностике.")
    async def cycle(self):
        async with self.lock:
            await self.refresh(force=True)
            await self.workflows.tick_locked()
            await mission_autopilot(self)
            await self.here.tick_locked()
            await self.explore.tick_locked()
            await self.remote.tick_locked()
            await self.guard.tick_locked()
            await self.follow.tick_locked()
            await self.firmware.settle_locked()
            self.station.reminders()
        await self.trials.tick()
        self.trace.flush()
        # Outside the command lock: a slow getPos round trip must never delay STOP or dock.
        await self.coverage.tick()
        try: await self.sensing.tick()
        except Exception as exc: log.warning("sensing: %s",type(exc).__name__)
        try: self.chassis.tick()
        except Exception as exc: log.warning("chassis: %s",type(exc).__name__)
        await self.tick_schedules(datetime.now(timezone.utc))
        await tick_rules(self,datetime.now(timezone.utc))
        try: await self.plans.tick(datetime.now(timezone.utc))
        except (ProviderError,ValueError,TypeError,KeyError) as exc: log.warning("plans: %s",type(exc).__name__)
        await self.run_deferred(datetime.now(timezone.utc))
        uptime_health.record(self)
    def shielded(self,what=None):
        """The full check (trials.py) owns the robot: nothing starts by itself meanwhile, except what it lends."""
        return self.trials.active() and what not in self.trials.lent
    async def tick_schedules(self,now):
        # Evaluate local wall-clock time; the local date is the idempotency boundary.
        # A repeated DST hour runs once; nonexistent/missed minutes are not replayed.
        async with self.lock:
            for s in self.db.schedules():
                if not s["enabled"]: continue
                try: local=now.astimezone(ZoneInfo(s["timezone"]))
                except (ZoneInfoNotFoundError,ValueError): continue
                day=local.date().isoformat()
                if local.weekday() not in s["weekdays"] or local.strftime("%H:%M")!=s["at"] or s["last_day"]==day:
                    continue
                self.db.write("UPDATE schedules SET last_day=? WHERE id=?",(day,s["id"]))
                if self.drive.active():
                    self.db.event("schedule",{"name":s["name"],"result":"Пропущено: активно ручное управление"})
                    continue
                if self.workflows.active():
                    self.db.event("schedule",{"name":s["name"],"result":"Пропущено: выполняется программа уборки"})
                    continue
                if self.shielded("schedule:"+s["id"]):
                    self.db.event("schedule",{"name":s["name"],"result":"Пропущено: идёт полная проверка робота"})
                    continue
                # Same rule as automations: a half-done guided mission keeps ownership of the robot.
                q=quiet.settings(self.db)
                if quiet.inside(q,now):
                    if q.defer:
                        quiet.defer(self.db,s,now)
                        self.db.event("schedule",{"name":s["name"],"result":"Отложено: тихие часы, запуск после их окончания"})
                    else: self.db.event("schedule",{"name":s["name"],"result":"Пропущено: тихие часы"})
                    continue
                if self.db.rows("SELECT 1 FROM missions WHERE status='blocked' OR (status='ready' AND step>0) LIMIT 1"):
                    self.db.event("schedule",{"name":s["name"],"result":"Пропущено: есть незавершённая миссия"})
                    continue
                if self.online and self.state.get("status") in ("idle","docked") and (self.state.get("battery") or 0)>=s["min_battery"]:
                    try:
                        result=await self.run_locked(Command(action="start",key="schedule-"+s["id"]+"-"+day),min_battery=s["min_battery"])
                        self.db.event("schedule",{"name":s["name"],"result":result["status"]})
                    except HTTPException as exc: self.db.event("schedule",{"name":s["name"],"result":"Отклонено: "+str(exc.detail)})
                else: self.db.event("schedule",{"name":s["name"],"result":"Пропущено: робот занят, нет связи или недостаточный заряд"})
    async def run_deferred(self,now):
        """A schedule start skipped in quiet hours, run once they end (same checks as a schedule)."""
        async with self.lock:
            d=quiet.take_deferred(self.db,now)
            if not d: return
            schedule=next((s for s in self.db.schedules() if s["id"]==d.get("id") and s["enabled"]),None)
            if not schedule: return
            name=schedule["name"]; mb=schedule["min_battery"]
            if self.shielded() or self.drive.active() or self.workflows.active() or self.db.rows("SELECT 1 FROM missions WHERE status='blocked' OR (status='ready' AND step>0) LIMIT 1"):
                self.db.event("schedule",{"name":name,"result":"Отложенный запуск пропущен: робот занят другим заданием"}); return
            if not (self.online and self.state.get("status") in ("idle","docked") and (self.state.get("battery") or 0)>=mb):
                self.db.event("schedule",{"name":name,"result":"Отложенный запуск пропущен: робот занят, нет связи или недостаточный заряд"}); return
            try:
                result=await self.run_locked(Command(action="start",key="deferred-"+str(d.get("id"))+"-"+now.strftime("%Y%m%d%H%M")),min_battery=mb)
                self.db.event("schedule",{"name":name,"result":"После тихих часов: "+result["status"]})
            except HTTPException as exc: self.db.event("schedule",{"name":name,"result":"Отложенный запуск отклонён: "+str(exc.detail)})
    async def loop(self):
        failures=0
        while True:
            try:
                await self.cycle()
                failures=0
            except asyncio.CancelledError: raise
            except Exception:
                # One bad cycle (locked database, full disk, adapter bug) must not stop
                # polling, schedules and automations for the rest of the session.
                failures+=1; self.online=False; self.error="Internal polling error; see server log"
                log.exception("Background cycle failed (%d in a row)",failures)
                await asyncio.sleep(min(60,2**min(failures,6)))
                continue
            if self.p.name=="home_assistant":
                # Debounce event storms; max one poll every 2 seconds.
                try: await asyncio.wait_for(self.refresh_hint.wait(),timeout=30)
                except asyncio.TimeoutError:pass
                self.refresh_hint.clear()
                await asyncio.sleep(max(0,2-(time.monotonic()-self.last_poll)))
            else:
                await asyncio.sleep(2 if self.p.name=="simulator" else 30)

def plain_rooms(e):
    from .recipes import plain
    return plain(e)

def run_view(e):
    from .recipes import view
    return view(e)

def shell_path(path):
    """The interface itself (HTML, scripts, styles, icons): public, compressible, revalidated."""
    return path in ("/","/sw.js","/manifest.webmanifest") or path.startswith("/static/")

class ShellGZip:
    """gzip for the interface only (~550 KB of text becomes ~160 KB). API answers stay as they
    are: they can hold private data next to text a page sent (BREACH), and are small anyway."""
    def __init__(self,app):
        self.app=app; self.gzip=GZipMiddleware(app,minimum_size=1024)
    async def __call__(self,scope,receive,send):
        if scope["type"]=="http" and shell_path(scope["path"]): return await self.gzip(scope,receive,send)
        return await self.app(scope,receive,send)

def create_app(provider=None,db_path=None,token=None,background=True):
    # Mutable: the in-app setup can switch adapters and set a password without a restart.
    auth={"token":os.getenv("VACUUM_TOKEN","") if token is None else token}
    sessions={}
    class Runtime:
        """Owns the engine and its background tasks so a new connection can be applied live."""
        def __init__(self): self.e=None; self.tasks=[]; self.swap_lock=asyncio.Lock(); self.db_dir=None; self.override=None
        def path_for(self,name):
            # A restored copy (#49) replaces the database of its own connection type only.
            if self.override and self.override[0]==name: return self.override[1]
            if self.db_dir is None:
                return db_path or os.getenv("VACUUM_DB",f"vacuum-{name}.sqlite3")
            # Each adapter keeps its own database next to the first one (never mixed).
            return str(Path(self.db_dir)/f"vacuum-{name}.sqlite3")
        async def start(self,p):
            if p.name=="home_assistant" and len(auth["token"])<16: raise RuntimeError("Real adapters require VACUUM_TOKEN of at least 16 characters")
            path=self.path_for(p.name)
            store=Store(path,p.name)
            if self.db_dir is None: self.db_dir=str(Path(path).resolve().parent)
            e=Engine(p,store); e.background=background; app.state.engine=e; self.e=e; self.path=path
            local=getattr(app.state,"local_ha",None)
            if p.name=="home_assistant" and local is not None and getattr(local,"managed",False):
                e.ha_log=getattr(local,"log_tail",None)
            # Do not block web startup on cloud connection.
            self.tasks=[]
            if background:
                from .backup import auto_loop
                self.tasks+=[asyncio.create_task(e.loop()),asyncio.create_task(auto_loop(e))]
                if p.name=="home_assistant" and os.getenv("HA_EVENTS","1")=="1":
                    from .ha_events import monitor
                    self.tasks.append(asyncio.create_task(monitor(e)))
        async def stop(self):
            e=self.e
            if not e: return
            for t in self.tasks: t.cancel()
            for t in self.tasks:
                try: await t
                except asyncio.CancelledError: pass
            self.tasks=[]
            await e.trials.close()
            pending=list(e.outcome_tasks)
            for task in pending: task.cancel()
            if pending: await asyncio.gather(*pending,return_exceptions=True)
            e.interrupt_outcome("Проверка прервана. Сверьте состояние робота.")
            e.drive.release(); e.trace.flush()
            if hasattr(e.p,"close"): await e.p.close()
            e.db.db.close(); self.e=None
        async def swap(self,p):
            """Stop the current engine and start one for p; on failure restore the old adapter."""
            async with self.swap_lock:
                await self.stop()
                try: await self.start(p)
                except Exception:
                    # Never leave the server without an engine: fall back to "not connected".
                    from .providers import NotConnected
                    await self.start(NotConnected())
                    raise
    runtime=Runtime()
    @asynccontextmanager
    async def lifespan(app):
        app.state.runtime=runtime; app.state.auth=auth; app.state.sessions=sessions
        # Built-in Home Assistant starts with Vacuum, in the background, and stops with it.
        from .ha_local import LocalHA
        app.state.local_ha=getattr(app.state,"local_ha",None) or LocalHA()
        if app.state.local_ha.managed: app.state.local_ha.start_background()
        await runtime.start(provider or make_provider())
        if lan_access.enabled() and background: await lan_access.lan(app).start(app)
        binder=None
        if background:
            from .setup import auto_bind_loop
            binder=asyncio.create_task(auto_bind_loop(app))
        try: yield
        finally:
            if binder: binder.cancel()
            await lan_access.lan(app).stop()
            await runtime.stop()
            await app.state.local_ha.stop()
    # FastAPI ≥0.16x ships native OpenTelemetry. Vacuum exports nothing, and opentelemetry-api
    # 1.46 changed get_logger() to keyword-only arguments, which made every request fail
    # ("get_logger() takes 1 positional argument"). Off: no spans, metrics or logs leave the app.
    app=FastAPI(title="Vacuum",version=__version__,lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None,
                telemetry={"tracing":False,"metrics":False,"logs":False,"auto_configure":False})
    app.add_middleware(ShellGZip)
    @app.middleware("http")
    async def protect(req,call_next):
        host=req.url.hostname
        allowed={"localhost","127.0.0.1","::1","testserver"}|set(filter(None,os.getenv("VACUUM_ALLOWED_HOSTS","").split(",")))
        # Requests through the «other devices» listener (v0.34) are marked by it; a Docker or
        # reverse-proxy setup keeps its own rules (VACUUM_ALLOWED_HOSTS, VACUUM_TOKEN).
        via_lan=bool(req.scope.get("vacuum_lan"))
        if host not in allowed and not (via_lan and lan_access.host_ok(host)):
            return JSONResponse({"detail":"Host not allowed"},400)
        # /hook/<secret> (hooks.py) is called by other programs: the secret in the address is its guard.
        if req.method not in ("GET","HEAD","OPTIONS") and req.headers.get("x-vacuum-client")!="1" and not req.url.path.startswith("/hook/"):
            return JSONResponse({"detail":"Missing request guard"},403)
        renew=None
        # Another device in the network always needs a session (password or the code shown on
        # this computer), even while Vacuum has no password; this computer works as before.
        need=bool(auth["token"]) or via_lan
        if req.url.path.startswith("/api/") and req.url.path not in ("/api/auth","/api/login","/api/health","/api/pair","/api/setup/password/request","/api/setup/password/reset","/api/setup/ha-callback"):
            sid=req.cookies.get("vacuum_session","")
            if need and sessions.get(sid,0)<time.time():
                return JSONResponse({"detail":"Authentication required"},401)
            if need:
                security.touch(req.app.state,sid)
                req.state.role=security.role(req.app.state,sid)
                if not roles.allowed(req.state.role,req.method,req.url.path): return JSONResponse({"detail":roles.REFUSED},403)
            # Sliding expiry: active use extends the session instead of a hard cut-off after 12 h.
            length=SESSION_SECONDS_LAN if security._info(req.app.state).get(sid,{}).get("lan") else SESSION_SECONDS
            if need and sessions[sid]-time.time()<length/2:
                sessions[sid]=time.time()+length; renew=sid
        response=await call_next(req)
        if renew and renew in sessions: response.set_cookie("vacuum_session",renew,max_age=int(sessions[renew]-time.time()),httponly=True,samesite="strict",secure=req.url.scheme=="https")
        response.headers.update({"X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer","X-Frame-Options":"DENY","Content-Security-Policy":response.headers.get("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"),
                                 # The shell is public and versioned by its ETag: revalidate (304) instead of downloading it again.
                                 # Everything under /api/ may be private and is never stored.
                                 "Cache-Control":"no-cache" if shell_path(req.url.path) else "no-store"})
        return response
    def engine(req): return req.app.state.engine
    @app.get("/")
    async def index(): return FileResponse(STATIC/"index.html")
    @app.get("/sw.js")
    async def service_worker():
        # Served from the root so its scope covers the whole interface.
        return FileResponse(STATIC/"sw.js",media_type="text/javascript",headers={"Service-Worker-Allowed":"/"})
    @app.get("/api/health")
    async def health():
        instance=os.getenv("VACUUM_LAUNCH_INSTANCE")
        return {"ok":True, **({"instance":instance} if instance else {})}
    @app.get("/api/auth")
    async def auth_status(req:Request):
        via_lan=bool(req.scope.get("vacuum_lan")); need=bool(auth["token"]) or via_lan
        return {"required":need,"authenticated":not need or sessions.get(req.cookies.get("vacuum_session",""),0)>=time.time(),
                "remote":not lan_access.is_local(req),"pairing":via_lan,"password":bool(auth["token"]),
                **({"role":"home"} if security.role(req.app.state,req.cookies.get("vacuum_session",""))=="home" else {})}
    attempts={}; lockout=security.Lockout(); app.state.lockout=lockout
    @app.post("/api/login")
    async def login(body:Login,req:Request):
        ip=security.client_ip(req) or "unknown"; now=time.monotonic()
        lockout.check(ip)
        if now-attempts.get(ip,-100)<1: raise HTTPException(429,"Retry in a second")
        if len(attempts)>1000:
            for k in [k for k,v in attempts.items() if now-v>=1]: attempts.pop(k,None)
        attempts[ip]=now
        if not auth["token"] or not hmac.compare_digest(body.token.encode(),auth["token"].encode()):
            # Audit trail (SYS-01): at most one entry per address per second (rate limit above).
            if auth["token"]:
                engine(req).db.event("login",{"result":"Неверный пароль","address":ip[:64]})
                if lockout.fail(ip): engine(req).db.event("login",{"result":"Адрес заблокирован на 15 минут после 10 неверных паролей","address":ip[:64]})
            raise HTTPException(401,"Invalid token")
        lockout.ok(ip)
        engine(req).db.event("login",{"result":"Вход выполнен","address":ip[:64]})
        sid=security.new_session(req.app.state,req,SESSION_SECONDS)
        r=JSONResponse({"ok":True}); r.set_cookie("vacuum_session",sid,max_age=SESSION_SECONDS,httponly=True,samesite="strict",secure=req.url.scheme=="https"); return r
    @app.post("/api/logout")
    async def logout(req:Request):
        sid=req.cookies.get("vacuum_session","")
        if sid in sessions:
            security.end(req.app.state,sid); engine(req).db.event("login",{"result":"Выход"})
        r=JSONResponse({"ok":True}); r.delete_cookie("vacuum_session"); return r
    def local_ha_in_use():
        from .setup import is_local_ha
        return is_local_ha()
    def snapshot(e):
        active=e.workflows.active()
        wait=max(0,e.pending_start_until-time.monotonic())
        fresh=e.online and bool(e.last_good) and time.monotonic()-e.last_good<120
        return {"version":__version__,"provider":e.p.name,"local_ha":e.p.name=="home_assistant" and local_ha_in_use(),"online":fresh,"error":e.error,"state":e.state,"capabilities":e.caps,"stale":not fresh,"workflow_active":bool(active),"workflow_progress":e.workflows.public(active) if active else None,"workflow_failure":None if active else e.workflows.last_failure,"drive_active":e.drive.active(),
                "station_pending":e.station.pending(),
                "alerts":e.alerts.list(),
                "trials":e.trials.summary(),"here":e.here.summary(),"explore":e.explore.summary(),"sensing":e.sensing.summary(),"remote_offer":e.remote.public(),"guard":e.guard.public()["question"],
                "start_pending":wait>0,"start_wait_seconds":min(120,int(wait)+1) if wait else 0,
                "run":run_view(e),"cleaning_rooms":plain_rooms(e),"presence":e.senses.away(),
                "confirming_action":e.waiting[1] if e.waiting else None,
                "ha_stream_connected":e.ha_stream_connected,
                "quiet_hours_active":quiet.active(e.db),
                "offline_hint":uptime_health.offline_hint(e),
                "observation_age_seconds":max(0,round(time.monotonic()-e.last_good,1)) if e.last_good else None}
    @app.get("/api/device-info")
    async def device_info(req:Request):
        """DEV-02: what the robot is (model, ECOVACS device class, firmware) — only as reported."""
        e=engine(req)
        if not hasattr(e.p,"device_info"):
            return {"available":False,"reason":"Это подключение не сообщает модель и прошивку"}
        try: d=await e.p.device_info()
        except ProviderError: return {"available":False,"reason":"Home Assistant не ответил на запрос о модели робота"}
        from .ecovacs_t30c_patch import CLASSES
        return {"available":True,**d,"t30_family":d.get("model_id") in CLASSES}
    @app.post("/api/alerts/ack")
    async def ack_alert(req:Request):
        """v0.40: the person has seen a notice that has no physical cause to go away by itself
        (the map's rooms changed). Robot faults are never acknowledged away: they end with the cause."""
        try: key=(await req.json()).get("key")
        except (ValueError,AttributeError): key=None
        if key not in ("map:changed","here:failed"): raise HTTPException(422,"Это оповещение уйдёт само, когда причина исчезнет")
        engine(req).alerts.clear(key)
        return {"ok":True,"alerts":engine(req).alerts.list()}
    @app.get("/api/state")
    async def state(req:Request):
        e=engine(req)
        if not background:
            async with e.lock: await e.refresh()
        return snapshot(e)
    @app.get("/api/state/stream")
    async def state_stream(req:Request):
        # Local SSE uses the existing polling snapshot; no extra calls to the cloud.
        # Recheck authentication throughout the stream; cap connections and lifetime.
        if getattr(app.state,"stream_count",0)>=12:
            raise HTTPException(429,"Too many live connections")
        sid=req.cookies.get("vacuum_session",""); need=bool(auth["token"]) or bool(req.scope.get("vacuum_lan"))
        async def generate():
            if getattr(app.state,"stream_count",0)>=12: return
            app.state.stream_count=getattr(app.state,"stream_count",0)+1
            try:
                for i in range(60 if background else 1):
                    if ((auth["token"] or need) and sessions.get(sid,0)<time.time()) or await req.is_disconnected(): break
                    yield "event: state\ndata: "+json.dumps(snapshot(engine(req)),ensure_ascii=True,allow_nan=False)+"\n\n"
                    if background: await asyncio.sleep(2)
            finally: app.state.stream_count-=1
        return StreamingResponse(generate(),media_type="text/event-stream",headers={"X-Accel-Buffering":"no"})
    @app.post("/api/commands")
    async def command(c:Command,req:Request):
        roles.command(getattr(req.state,"role","full"),c.action)
        return await engine(req).run(c)
    @app.get("/api/commands/{key}")
    async def command_status(key:str,req:Request):
        rows=engine(req).db.rows("SELECT * FROM commands WHERE key=?",(key[:200],))
        if not rows: raise HTTPException(404,"Unknown command")
        return rows[0]
    @app.get("/api/controls")
    async def extended_controls(req:Request):
        e=engine(req)
        # read-only calls do not hold the command lock across HA network requests
        return await e.p.controls.list() if hasattr(e.p,"controls") else []
    @app.get("/api/map")
    async def map_data(req:Request):
        e=engine(req)
        async with e.map_lock:
            if time.monotonic()-e.last_map< (1 if e.p.name=="simulator" else 60): return {**e.map_data,"stale":not e.online or e.map_failed or not e.last_good or time.monotonic()-e.last_good>=120}
            result=await e.refresh_map()
            return {**result,"stale":bool(result.get("stale")) or not e.online or not e.last_good or time.monotonic()-e.last_good>=120}
    @app.get("/api/map/image")
    async def map_image(req:Request):
        p=engine(req).p
        if not hasattr(p,"map_image"): raise HTTPException(404,"Map image unavailable")
        try: data,ct=await p.map_image()
        except ProviderError: raise HTTPException(502,"Map image unavailable")
        # Prevent active SVG from executing if opened as a top-level document.
        return Response(data,media_type=ct,headers={"Content-Disposition":"inline","Content-Security-Policy":"sandbox; default-src 'none'"})
    @app.get("/api/map/overlay")
    async def map_overlay(req:Request):
        """v0.47: clickable rooms over the map picture. deebot-client draws the room polygons in the
        order of the robot's map data without ids; they are matched to the robot's rooms (sorted by
        id) by order only when both counts agree — the labels let the person see a mismatch."""
        from .explore import svg_rooms
        e=engine(req); m=e.map_data or {}; rooms=[r for r in m.get("rooms") or [] if not r.get("polygon")]
        if m.get("kind")!="image" or not hasattr(e.p,"map_image"): return {"available":False,"reason":"Карта не картинка робота"}
        try: data,ct=await e.p.map_image()
        except ProviderError: return {"available":False,"reason":"Изображение карты недоступно"}
        if ct!="image/svg+xml": return {"available":False,"reason":"Карта отдаётся картинкой без разметки"}
        vb,polys=svg_rooms(data)
        # The picture's frame alone places the robot on it (Pult «Положение и курс»): deebot-client draws
        # a point (x, y) mm at (x/50, −y/50) for an unrotated map.
        frame={"view_box":vb,"rotation":m.get("rotation") or 0} if vb else {}
        if not rooms: return {"available":False,"reason":"У робота нет списка комнат",**frame}
        if not vb or len(polys)!=len(rooms) or any(len(p)<3 for p in polys):
            return {"available":False,"reason":f"На картинке {len(polys)} комнат, у робота {len(rooms)}: выберите комнату кнопками под картой",**frame}
        return {"available":True,**frame,"revision":m.get("revision"),"matched_by":"order",
                "rooms":[{"id":r["id"],"name":r["name"],"polygon":p} for r,p in zip(rooms,polys)]}
    @app.get("/api/history")
    async def history(req:Request,kind:str=""):
        db=engine(req).db
        if kind and not kind.replace("_","").isalpha(): raise HTTPException(422,"Unknown event kind")
        events=db.rows("SELECT * FROM events WHERE kind=? ORDER BY id DESC LIMIT 200",(kind,)) if kind else db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 100")
        for ev in events: ev["code"]=event_code(ev["kind"],ev["data"])
        kinds={r["kind"]:r["n"] for r in db.rows("SELECT kind,COUNT(*) AS n FROM events GROUP BY kind")}
        return {"commands":db.rows("SELECT * FROM commands ORDER BY at DESC LIMIT 100"),"events":events,"kinds":kinds,"kind":kind or None,"telemetry":db.rows("SELECT * FROM telemetry ORDER BY id DESC LIMIT 300")}
    @app.get("/api/history.csv")
    async def csv_export(req:Request):
        f=io.StringIO(); w=csv.writer(f); w.writerow(["timestamp","status","battery","area_m2","seconds"])
        for r in engine(req).db.rows("SELECT * FROM telemetry ORDER BY id"):
            s=json.loads(r["data"]); w.writerow([r["at"],s.get("status") if s.get("status") in ("idle","docked","cleaning","paused","returning","mapping","servicing","error") else "other",s.get("battery"),s.get("area"),s.get("seconds")])
        name="vacuum-telemetry-"+datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")+".csv"
        return Response(f.getvalue(),media_type="text/csv",headers={"Content-Disposition":f"attachment; filename={name}"})
    @app.get("/api/schedules.ics")
    async def calendar_export(req:Request):
        from .calendar_export import render
        db=engine(req).db
        from .plans import calendar_rows
        rows,settings=db.schedules()+calendar_rows(engine(req)),quiet.settings(db)
        try:
            body=await asyncio.to_thread(render,rows,settings,datetime.now(timezone.utc))
        except ValueError:
            raise HTTPException(409,"Проверьте часовые пояса и время расписаний.") from None
        return Response(body,media_type="text/calendar",headers={
            "Content-Disposition":'attachment; filename="vacuum.ics"', "Cache-Control":"private, no-store"})

    @app.get("/api/schedules")
    async def schedules(req:Request):
        from .automation import upcoming, Rule
        rows=engine(req).db.schedules(); now=datetime.now(timezone.utc)
        for r in rows:
            # Next wall-clock slot for display only; the scheduler remains the source of truth.
            try:
                slot=upcoming(Rule(name=r["name"],at=r["at"],timezone=r["timezone"],weekdays=r["weekdays"]),now,r["last_day"],1) if r["enabled"] else []
                r["next_run"]=slot[0]["local"] if slot else None
            except ValueError: r["next_run"]=None
            r["quiet_blocked_days"]=quiet.blocked_runs(engine(req).db,r["at"],r["timezone"],r["weekdays"],now)
        return rows
    @app.post("/api/schedules")
    async def schedule(s:Schedule,req:Request):
        id=uuid.uuid4().hex
        e=engine(req)
        async with e.lock:
            if len(e.db.rows("SELECT id FROM schedules"))>=LIMITS["schedules"]: raise HTTPException(409,"Schedule limit reached")
            local=datetime.now(timezone.utc).astimezone(ZoneInfo(s.timezone))
            handled=local.date().isoformat() if s.enabled and s.at==local.strftime("%H:%M") else None
            with e.db.db:
                e.db.db.execute("INSERT INTO schedules VALUES(?,?,?,?,?,?)",(id,s.name,s.at,s.min_battery,int(s.enabled),handled))
                e.db.db.execute("INSERT INTO schedule_options VALUES(?,?,?)",(id,s.timezone,json.dumps(s.weekdays)))
        return {"id":id,"quiet_blocked_days":quiet.blocked_runs(e.db,s.at,s.timezone,s.weekdays)}
    @app.patch("/api/schedules/{id}")
    async def toggle_schedule(id:str,s:ScheduleToggle,req:Request):
        e=engine(req)
        async with e.lock:
            rows=e.db.schedules()
            row=next((r for r in rows if r["id"]==id),None)
            if not row: raise HTTPException(404,"Schedule not found")
            # Like automation rules: enabling inside the trigger minute must not start the robot at once.
            local=datetime.now(timezone.utc).astimezone(ZoneInfo(row["timezone"]))
            with e.db.db:
                # A database from an older release may retain a disabled task's request.
                if not row["enabled"] or not s.enabled:
                    quiet.cancel_deferred(e.db,id)
                if s.enabled and local.strftime("%H:%M")==row["at"]:
                    e.db.db.execute("UPDATE schedules SET enabled=1,last_day=? WHERE id=?",(local.date().isoformat(),id))
                else:
                    e.db.db.execute("UPDATE schedules SET enabled=? WHERE id=?",(int(s.enabled),id))
        return {"ok":True}
    @app.delete("/api/schedules/{id}")
    async def delete_schedule(id:str,req:Request):
        e=engine(req)
        async with e.lock:
            if not e.db.rows("SELECT id FROM schedules WHERE id=?",(id,)): raise HTTPException(404,"Schedule not found")
            with e.db.db:
                quiet.cancel_deferred(e.db,id)
                e.db.db.execute("DELETE FROM schedule_options WHERE id=?",(id,))
                e.db.db.execute("DELETE FROM schedules WHERE id=?",(id,))
        return {"ok":True}
    @app.get("/api/presets")
    async def presets(req:Request): return engine(req).db.rows("SELECT * FROM presets ORDER BY name")
    @app.post("/api/presets")
    async def preset(p:Preset,req:Request):
        db=engine(req).db
        if db.rows("SELECT COUNT(*) AS n FROM presets")[0]["n"]>=LIMITS["presets"]: raise HTTPException(409,"Preset limit reached")
        id=uuid.uuid4().hex; db.write("INSERT INTO presets VALUES(?,?,?)",(id,p.name,p.model_dump_json())); return {"id":id}
    @app.delete("/api/presets/{id}")
    async def delete_preset(id:str,req:Request):
        db=engine(req).db
        if not db.rows("SELECT id FROM presets WHERE id=?",(id,)): raise HTTPException(404,"Preset not found")
        db.write("DELETE FROM presets WHERE id=?",(id,)); return {"ok":True}
    @app.get("/api/workflows")
    async def workflows(req:Request):
        return engine(req).workflows.list()
    @app.post("/api/workflows")
    async def create_workflow(spec:WorkflowSpec,req:Request):
        return engine(req).workflows.create(spec)
    @app.delete("/api/workflows/{id}")
    async def delete_workflow(id:str,req:Request):
        e=engine(req)
        async with e.lock:
            return e.workflows.delete(id)
    @app.post("/api/workflows/{id}/start")
    async def launch_workflow(id:str,launch:Launch,req:Request):
        e=engine(req)
        async with e.lock:
            if e.drive.active(): raise HTTPException(409,"Manual control owns the robot")
            return await e.workflows.launch_locked(id,launch.key)
    @app.get("/api/workflow-runs")
    async def workflow_runs(req:Request):
        return engine(req).workflows.runs()
    @app.post("/api/workflow-runs/{id}/cancel")
    async def cancel_workflow(id:str,req:Request):
        e=engine(req)
        async with e.lock:
            return e.workflows.cancel(id)
    @app.get("/api/maintenance")
    async def notes(req:Request): return engine(req).db.rows("SELECT * FROM notes ORDER BY id DESC LIMIT 100")
    @app.post("/api/maintenance")
    async def note(n:Note,req:Request):
        db=engine(req).db
        if db.rows("SELECT COUNT(*) AS n FROM notes")[0]["n"]>=LIMITS["notes"]: raise HTTPException(409,"Note limit reached; delete old records")
        db.write("INSERT INTO notes(at,text) VALUES(?,?)",(stamp(),n.text)); return {"ok":True}
    @app.delete("/api/maintenance/{id}")
    async def delete_note(id:int,req:Request):
        db=engine(req).db
        if not db.rows("SELECT id FROM notes WHERE id=?",(id,)): raise HTTPException(404,"Note not found")
        db.write("DELETE FROM notes WHERE id=?",(id,)); return {"ok":True}
    from .backup import router as backup_router
    from .quiet import router as quiet_router
    from .check import router as check_router
    from .ha_login import router as ha_login_router
    from .updates import router as update_router
    from .metering import router as metering_router
    app.include_router(metering_router)
    app.include_router(update_router)
    from .webhook import router as webhook_router
    app.include_router(webhook_router)
    from .notifications import router as notifications_router
    app.include_router(notifications_router)
    app.include_router(station_router)
    from .robot_errors import router as systems_router
    app.include_router(systems_router)
    from .tuning import router as tuning_router
    from .firmware import router as firmware_router
    from .trials import router as trials_router
    app.include_router(trials_router)
    app.include_router(firmware_router)
    from .explore import router as explore_router
    app.include_router(explore_router)
    from .sensing import router as sensing_router
    app.include_router(sensing_router)
    from .chassis import router as chassis_router
    app.include_router(chassis_router)
    from .guard import router as guard_router
    app.include_router(tuning_router); app.include_router(guard_router)
    app.include_router(mopcare_router)
    app.include_router(backup_router)
    app.include_router(quiet_router)
    app.include_router(check_router)
    app.include_router(uptime_health.router)
    from .localops import router as localops_router
    app.include_router(localops_router)
    from .consumables import router as consumables_router
    app.include_router(consumables_router)
    app.include_router(security.router)
    app.include_router(lan_access.router)
    app.include_router(lan_access.pair_router)
    app.include_router(ha_login_router)
    app.include_router(automation_router)
    from .recipes import router as recipes_router
    from .plans import router as plans_router
    from .senses import router as senses_router
    from .passport import router as passport_router
    from .robotside import router as robotside_router
    from .hooks import router as hooks_router
    from .timeline import router as timeline_router
    for r in (hooks_router,timeline_router,recipes_router,plans_router,senses_router,passport_router,robotside_router): app.include_router(r)
    app.include_router(drive_router)
    app.include_router(mission_router)
    from .anywhere import router as here_router
    app.include_router(here_router)
    app.include_router(coverage_router)
    app.include_router(map_studio_router)
    from .spatial import router as spatial_router
    app.include_router(spatial_router)
    from .planning import router as planning_router
    app.include_router(planning_router)
    from .obstacles import router as obstacle_router
    app.include_router(obstacle_router)
    from .setup import router as setup_router
    app.include_router(setup_router)
    from .setup_auto import router as setup_auto_router
    app.include_router(setup_auto_router)
    from .ha_local import router as local_ha_router, system_router as quit_router
    app.include_router(local_ha_router)
    app.include_router(quit_router)
    from .insights import router as insights_router
    app.include_router(insights_router)
    from .device_tools import router as device_tools_router
    app.include_router(device_tools_router)
    from .advanced_workflow import router as advanced_router
    app.include_router(advanced_router)
    app.mount("/static",StaticFiles(directory=STATIC),name="static")
    return app
