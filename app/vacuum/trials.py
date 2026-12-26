"""«Полная проверка» (v0.57): every function of Vacuum is really carried out on the robot and judged.

The tests themselves are in trial_tests.py, the report and the archive in trialreport.py. Here is
what carries them out:
- a run is one background task; the robot belongs to it (Engine.run_locked, like exploration), and the
  person's «Стоп» or «На станцию» always wins and ends it;
- commands go the ordinary way, with the ordinary guards — a check that bypassed them would prove
  nothing about the buttons;
- nothing is called «работает» on the strength of a sent command. A verdict comes from checks: the
  robot's answer, its own state, its position, a value read back, or the person's word;
- a setting is changed only when its present value is known. The old values are stored before the
  change and put back at the end — also after a crash of Vacuum;
- movement needs the person's explicit consent, a charge, no quiet hours and nobody else's job."""
import asyncio
import json
import logging
import re
import time
import uuid
import zlib
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .commands import Command
from .providers import ProviderError, stamp

log = logging.getLogger("vacuum.trials")
router = APIRouter(prefix="/api/trials")
KEEP = 10
MOTION_BATTERY = 35
LOW_BATTERY = 18
VERDICTS = {"passed": "Работает", "partial": "Работает не полностью", "failed": "Не работает", "unproven": "Не доказано",
            "absent": "Робот не умеет", "skipped": "Не проверялось"}
GROUPS = (
    ("link", "Связь и данные", "Состояние, карта, положение, датчики: приходят ли они, свежие ли и сходятся ли с тем, что говорит сам робот.", False),
    ("firmware", "Ответы прошивки", "Все известные запросы к роботу: что его прошивка знает, что ответила и за сколько.", False),
    ("settings", "Каждая настройка", "Меняет настройку, читает её обратно у робота и возвращает прежнее значение.", False),
    ("feedback", "Голос робота", "Робот подаёт голос, вы подтверждаете, что слышали.", False),
    ("app", "Функции приложения", "Все страницы и данные, создание, запуск вхолостую и удаление уборок, планов, программ, правил и заметок.", False),
    ("motion", "Уборка и движение", "Зона, пауза, продолжение, «Стоп», отмена возврата, комната, пятно, весь дом, возврат на станцию.", True),
    ("series", "Серии команд", "Много команд подряд и одновременно: что дошло, что потерялось, что выполнено дважды.", True),
    ("drive", "Ручное управление", "Вперёд, назад и повороты, измеренные по положению робота.", True),
    ("work", "Уборки, планы и расписания", "Сохранённая уборка, программа и расписание запускаются по-настоящему.", True),
    ("station", "Станция", "Опустошение, промывка, сушка и её остановка. Тратит воду и шумит.", True),
)
PROFILES = {
    "still": ("Без движения", ("link", "firmware", "settings", "feedback", "app")),
    "motion": ("Только движение", ("motion", "series", "drive")),
    "full": ("Всё", tuple(g[0] for g in GROUPS)),
}


def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS trial_runs(id TEXT PRIMARY KEY, started TEXT NOT NULL, finished TEXT, status TEXT NOT NULL, data TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS trial_files(run TEXT NOT NULL, name TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY(run,name))")


WORDS = {}
SAID = {"Provider accepted; physical result not proven": "команда отправлена, ответа робота не видно", "Provider result unknown; inspect before retrying": "Home Assistant не ответил: дошла ли команда, неизвестно"}


def russian(text):
    """The words the page itself uses for the server's short English answers (static/i18n.js)."""
    if not WORDS:
        WORDS.update(re.findall(r'"([A-Z][^"\n]+)" *: *"([^"\n]+)"', (Path(__file__).parent / "static" / "i18n.js").read_text(encoding="utf-8"))); WORDS.update(SAID)
    return WORDS.get(text, text)


STATES = {"docked": "на станции", "idle": "стоит", "cleaning": "убирает", "returning": "возвращается", "paused": "на паузе", "servicing": "на станции по ходу уборки", "moving": "едет", "error": "ошибка", "washing": "моет мопы", "drying": "сушит мопы", "emptying": "опустошает", "image": "картинка", "geometry": "контуры", "vector": "контуры"}


def plain(text):
    """States are shown to the person in words; the raw values stay in the facts of the test."""
    return re.sub(r"«([a-z]+)»|(?<=: )([a-z]+)\b", lambda m: ("«" + STATES[m[1]] + "»" if m[1] in STATES else m[0]) if m[1] else STATES.get(m[2], m[0]), text)


class Halt(Exception):
    """The whole run ends (the person, a lost connection)."""


class Skip(Exception):
    """This test does not apply or cannot be done now; the reason is its result."""


class Absent(Exception):
    """The robot itself says it has no such function."""


class NoMotion(Exception):
    """The robot may not move any further in this run."""


class Test:
    def __init__(self, id, group, title, what, fn, seconds=5, moves=False, limit=None, args=(), goes_on=False):
        self.id, self.group, self.title, self.what, self.fn, self.seconds, self.moves, self.args = id, group, title, what, fn, seconds, moves, args
        self.limit = limit or max(60, seconds * 4)
        self.goes_on = goes_on                    # begins where the test before it left the robot


class Ctx:
    """What one test may do, and everything it did."""

    def __init__(self, trials, test):
        self.t = trials; self.e = trials.e; self.test = test; self.began = time.time(); self.mono = trials.clock()
        self.checks = []; self.commands = []; self.states = []; self.poses = []; self.steps = []; self.facts = {}; self.requests = []
        self.see()

    # ---- the record ----
    def ago(self): return round((self.t.clock() - self.mono), 1)

    def step(self, text): self.steps.append({"t": self.ago(), "text": text}); self.t.now["step"] = text

    def fact(self, key, value): self.facts[key] = value

    def check(self, name, ok, detail=""):
        """ok: True proved, False disproved, None neither."""
        self.checks.append({"name": name, "ok": ok, "detail": plain(str(detail))[:400]}); return ok

    def see(self):
        s = self.e.state or {}
        row = {k: s.get(k) for k in ("status", "ha_status", "station", "battery", "error")}
        if not self.states or {k: v for k, v in self.states[-1].items() if k != "t"} != row: self.states.append({"t": self.ago(), **row})
        return s

    # ---- doing ----
    async def nap(self, seconds):
        end = self.t.clock() + seconds * self.t.pace
        while True:
            self.t.watch()
            left = end - self.t.clock()
            if left <= 0: return
            await asyncio.sleep(min(0.5, left))

    async def look(self):
        async with self.e.lock: await self.e.refresh(force=True)
        self.t.watch(); return self.see()

    async def until(self, what, seconds, every=1.5):
        """Wait for the robot's state to satisfy `what`; (did it, after how many seconds)."""
        start = self.t.clock(); end = start + seconds * self.t.pace
        while True:
            s = await self.look()
            if what(s): return True, round((self.t.clock() - start) / self.t.pace, 1)
            if self.t.clock() >= end: return False, round((self.t.clock() - start) / self.t.pace, 1)
            await asyncio.sleep(every * self.t.pace)

    async def cmd(self, action, args=None, key=None):
        """One ordinary command. Returns {status, detail, ms, answer}; a refusal by Vacuum has the
        status «refused» and its words."""
        self.t.watch(); self.t.count += 1
        c = Command(action=action, args=args or {}, key=key or "trial-" + self.t.run["id"][:12] + "-" + str(self.t.count))
        row = {"t": self.ago(), "action": action, "args": args or {}, "key": c.key}; start = time.monotonic()
        try:
            out = await self.e.run(c); row.update(status=out["status"], detail=out["detail"], answer=getattr(self.e.p, "answer", None))
        except HTTPException as exc: row.update(status="refused", detail=str(exc.detail), answer=None)
        row["detail"] = russian(row["detail"])
        row["ms"] = round((time.monotonic() - start) * 1000); self.commands.append(row); self.see(); return row

    async def ask(self, command, params=None):
        """A question straight to the robot; None when this connection cannot ask."""
        self.t.watch(); start = time.monotonic()
        try: a = await asyncio.wait_for(self.e.firmware.ask(command, params or {}), 20)
        except (ProviderError, asyncio.TimeoutError) as exc: a = {"code": None, "msg": type(exc).__name__, "data": None}
        self.commands.append({"t": self.ago(), "action": command, "args": params or {}, "status": "asked", "detail": "", "answer": a, "ms": round((time.monotonic() - start) * 1000)})
        return a

    async def pose(self):
        try: p = await asyncio.wait_for(self.e.p.pose(), 12) if hasattr(self.e.p, "pose") else self.e.drive.sim_pose() if self.e.drive.simulated() else None
        except (ProviderError, asyncio.TimeoutError): p = None
        if p and not p.get("invalid") and isinstance(p.get("x"), (int, float)):
            row = {"t": self.ago(), "x": p["x"], "y": p["y"], "a": p.get("a", p.get("heading"))}; self.poses.append(row); return row
        return None

    async def call(self, method, path, body=None, want=(200,)):
        """One request to Vacuum's own API, exactly as the page makes it. Bodies are never stored:
        some hold keys and addresses."""
        r, row = await self.t.http(method, path, body); row["t"] = self.ago(); row["wanted"] = r is not None and r.status_code in want
        self.requests.append(row); return r

    async def question(self, text):
        """The person's word where nothing can be measured: True, False or None (nobody answered)."""
        if not self.t.run["beside"]: return None
        self.t.question = {"id": uuid.uuid4().hex[:8], "text": text, "test": self.test.title}; self.t.reply = None
        end = self.t.clock() + 90 * max(self.t.pace, 0.02)
        try:
            while self.t.reply is None and self.t.clock() < end: self.t.watch(); await asyncio.sleep(0.2 * self.t.pace)
            return {"yes": True, "no": False}.get(self.t.reply)
        finally: self.t.question = None

    def skip(self, why): raise Skip(why)

    # ---- the result ----
    def result(self, verdict=None, note=""):
        if verdict is None:
            oks = [c["ok"] for c in self.checks]
            if not oks: verdict = "unproven"
            elif all(o is True for o in oks): verdict = "passed"
            elif all(o is False for o in oks): verdict = "failed"
            elif False in oks: verdict = "failed" if oks[0] is False else "partial"
            else: verdict = "partial" if True in oks and oks[0] is not None and sum(o is None for o in oks) > sum(o is True for o in oks) else "unproven" if oks[0] is None else "passed" if True in oks else "unproven"
        if not note:
            bad = [c for c in self.checks if c["ok"] is False] or [c for c in self.checks if c["ok"] is None]
            note = "; ".join(c["name"] + (": " + c["detail"] if c["detail"] else "") for c in bad[:3]) if verdict != "passed" else (self.checks[0]["detail"] or self.checks[0]["name"]) if self.checks else ""
        return {"id": self.test.id, "group": self.test.group, "title": self.test.title, "what": self.test.what, "verdict": verdict, "note": note[:600],
                "began": self.began, "ended": time.time(), "seconds": round(time.time() - self.began, 1), "checks": self.checks, "commands": self.commands[:400],
                "states": self.states[:400], "poses": self.poses[:600], "steps": self.steps[:200], "facts": self.facts, "requests": self.requests[:400]}


class Trials:
    def __init__(self, e):
        self.e = e; self.db = e.db; self.app = None; self.task = None; self.run = None; self.lending = False; self.lent = set()
        self.clock = time.monotonic; self.pace = 1.0; self.count = 0; self.now = {}; self.question = None; self.reply = None
        self.halt = None; self.person = None; self.offline_at = None; self.no_motion = None; self.session = None; self.queue = []; self.gets = []; self.mid = None; self.floor = None; self.keys = None
        rows = self.db.rows("SELECT id,data FROM trial_runs WHERE status='running'")
        self.pending = None
        for r in rows:         # Vacuum was closed in the middle: the settings are still to be put back
            d = json.loads(r["data"]); d["status"] = "interrupted"; d["ended_by"] = "Vacuum был закрыт во время проверки"
            if d.get("memory"): self.pending = d
            self._write(d)

    # ---- state for everybody else ----
    def active(self): return self.run is not None and self.run["status"] == "running"

    def owns(self): return self.active() and not self.lending

    def overridden(self, action):
        self.person = action; self.halt = "Остановлено вами: " + ("робот отправлен на станцию" if action == "dock" else "нажат «Стоп»")

    def summary(self):
        if not self.active(): return None
        r = self.run
        return {"id": r["id"], "active": True, "done": len(r["tests"]), "total": r["planned"], "title": self.now.get("title", ""), "group": self.now.get("group"), "step": self.now.get("step", ""),
                "moves": self.now.get("moves", False), "question": self.question, "seconds": round(time.time() - r["began"]), "left": max(0, round(sum(t.seconds for t in self.queue) - (self.clock() - self.now.get("at", self.clock())))),
                "stopping": bool(self.halt)}

    def watch(self):
        if self.halt: raise Halt(self.halt)
        if self.e.online: self.offline_at = None; return
        if self.offline_at is None: self.offline_at = self.clock()
        elif self.clock() - self.offline_at > 180 * self.pace: raise Halt("Связь с роботом потеряна больше чем на 3 минуты")

    # ---- storage ----
    def _write(self, r):
        self.db.write("INSERT OR REPLACE INTO trial_runs VALUES(?,?,?,?,?)", (r["id"], r["started"], r.get("finished"), r["status"], json.dumps(r, ensure_ascii=False, default=str)))

    def keep(self, name, content):
        if isinstance(content, str): content = content.encode()
        elif not isinstance(content, bytes): content = json.dumps(content, ensure_ascii=False, indent=1, default=str).encode()
        self.db.write("INSERT OR REPLACE INTO trial_files VALUES(?,?,?)", (self.run["id"], name, zlib.compress(content[:8_000_000], 6)))

    def files(self, id): return {r["name"]: zlib.decompress(r["data"]) for r in self.db.rows("SELECT name,data FROM trial_files WHERE run=?", (id,))}

    def load(self, id):
        if self.run and self.run["id"] == id: return self.run
        rows = self.db.rows("SELECT data FROM trial_runs WHERE id=?", (id,))
        if not rows: raise HTTPException(404, "Проверка не найдена")
        return json.loads(rows[0]["data"])

    def listing(self):
        out = []
        for r in self.db.rows("SELECT data FROM trial_runs ORDER BY started DESC LIMIT ?", (KEEP,)):
            d = json.loads(r["data"]); out.append({k: d.get(k) for k in ("id", "started", "finished", "status", "profile", "ended_by", "planned")} | {"counts": counts(d["tests"]), "done": len(d["tests"])})
        return out

    def bind(self, app):
        """The application the check calls: its sections are listed once."""
        from .trial_tests import app_reads
        if self.app is not app: self.app = app; self.gets = app_reads(app)

    # ---- the application's own API, called like the page calls it ----
    async def http(self, method, path, body=None):
        import httpx
        row = {"method": method, "path": path.split("?")[0], "status": None, "ms": None, "bytes": None, "problem": None}
        if self.app is None: row["problem"] = "Приложение недоступно"; return None, row
        if self.session is None:
            self.session = "trial-" + uuid.uuid4().hex; self.app.state.sessions[self.session] = time.time() + 6 * 3600
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 50000)), base_url="http://localhost", timeout=60,
                                         headers={"x-vacuum-client": "1"}, cookies={"vacuum_session": self.session}) as c:
                r = await asyncio.wait_for(c.request(method, path, **({"json": body} if body is not None else {})), 60)
        except Exception as exc:
            row["problem"] = type(exc).__name__; r = None
        row["ms"] = round((time.monotonic() - start) * 1000)
        if r is not None:
            row.update(status=r.status_code, bytes=len(r.content), type=r.headers.get("content-type", "").split(";")[0])
            if r.status_code >= 400:
                try: d = r.json().get("detail"); row["problem"] = d if isinstance(d, str) else json.dumps(d, ensure_ascii=False)[:300]
                except (ValueError, AttributeError): row["problem"] = "HTTP " + str(r.status_code)
        return r, row

    # ---- start and stop ----
    def blocked(self, moves):
        """Why the check cannot begin now, in plain words."""
        e = self.e; s = e.state or {}
        if self.active(): return "проверка уже идёт"
        if not e.online: return "нет связи с роботом"
        if e.drive.active(): return "роботом управляют с пульта"
        if e.workflows.active(): return "идёт уборка или программа"
        if e.here.active(): return "идёт уборка с места"
        if e.explore.active(): return "идёт разведка территории"
        if e.follow.state: return "идёт доуборка"
        if e.db.rows("SELECT 1 FROM missions WHERE status='blocked' OR status='running' OR (status='ready' AND step>0) LIMIT 1"): return "есть незаконченная миссия — завершите или отмените её в «Миссиях»"
        if s.get("status") not in ("idle", "docked"): return e.busy_reason().split(": ", 1)[-1].rstrip(".")
        if moves:
            if e.station.occupied(): return "станция ещё занята"
            if (s.get("battery") or 0) < MOTION_BATTERY: return "заряд " + str(round(s.get("battery") or 0)) + " %, для поездок нужно хотя бы " + str(MOTION_BATTERY) + " %"
            from . import quiet
            if quiet.active(e.db): return "сейчас тихие часы — выключите их в «Планах» или проверяйте без движения"
        return None

    async def start(self, body, app):
        from .trial_tests import catalog
        self.bind(app)
        async with self.e.lock: await self.e.refresh(force=True)
        tests = [t for t in await catalog(self) if t.group in body.groups and (not body.only or t.id in body.only)]
        moves = any(t.moves for t in tests)
        if not tests: raise HTTPException(422, "Выберите, что проверять")
        if moves and not body.consent: raise HTTPException(409, "Для поездок нужно ваше согласие: подтвердите, что пол свободен")
        why = self.blocked(moves)
        if why: raise HTTPException(409, "Проверка не начата: " + why + ".")
        self.halt = None; self.person = None; self.offline_at = None; self.no_motion = None; self.count = 0; self.question = None; self.queue = list(tests)
        self.run = {"id": uuid.uuid4().hex, "started": stamp(), "began": time.time(), "finished": None, "status": "running", "groups": list(body.groups), "profile": body.profile,
                    "beside": body.beside, "consent": body.consent, "planned": len(tests), "tests": [], "memory": {}, "ended_by": None, "version": _version(),
                    "plan": [{"id": t.id, "group": t.group, "title": t.title} for t in tests]}
        self._write(self.run)
        self.e.db.event("trials", {"result": "Полная проверка началась: " + str(len(tests)) + " проверок"})
        self.task = asyncio.create_task(self._go(tests)); return self.summary()

    def cancel(self):
        if not self.active(): raise HTTPException(409, "Проверка не идёт")
        self.halt = "Остановлено вами"

    async def close(self):
        """Vacuum is closing: the run is marked interrupted, its settings return at the next start."""
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _go(self, tests):
        r = self.run; e = self.e
        try:
            await self._snapshot("before")
            for i, test in enumerate(tests):
                if self.halt: break
                r["tests"].append(await self._one(test)); self.queue = tests[i + 1:]; self._write(r)
            if not self.halt: r["ended_by"] = None
        except asyncio.CancelledError: raise                       # the row stays «running»: __init__ picks it up
        except Exception:
            log.exception("trials"); self.halt = "Внутренняя ошибка проверки — подробности в журнале приложения"
        done = {t["id"] for t in r["tests"]}
        for test in tests:
            if test.id not in done:
                c = Ctx(self, test); r["tests"].append(c.result("skipped", self.halt or "Проверка закончилась раньше"))
        self.lending = False; self.lent = set(); self.question = None
        r["ended_by"] = self.halt
        self.now = {"title": "Возвращаю настройки и робота", "step": "", "at": self.clock()}; self.queue = []
        self.halt = None
        try:
            await self._home(); await self._restore(r); await self._snapshot("after")
        except asyncio.CancelledError: raise
        except Exception as exc: log.exception("trials end"); r["tail"] = "Завершение прервано: " + type(exc).__name__
        from .trialreport import findings
        self.e.trace.flush(); r["finished"] = stamp(); r["finished_at"] = time.time(); r["status"] = "stopped" if r["ended_by"] else "done"
        try: r["findings"] = findings(self, r)
        except Exception: log.exception("findings"); r["findings"] = []
        if self.app is not None and self.session: self.app.state.sessions.pop(self.session, None)
        self.session = None; self._write(r)
        keep = [x["id"] for x in self.db.rows("SELECT id FROM trial_runs ORDER BY started DESC LIMIT ?", (KEEP,))]
        for table, col in (("trial_runs", "id"), ("trial_files", "run")): self.db.write(f"DELETE FROM {table} WHERE {col} NOT IN ({','.join('?' * len(keep))})", keep)
        n = counts(r["tests"]); e.db.event("trials", {"result": "Полная проверка закончена: работает " + str(n["passed"]) + ", не работает " + str(n["failed"]) + ", частично " + str(n["partial"])})
        self.run = None; self.now = {}

    async def _one(self, test):
        self.now = {"title": test.title, "group": test.group, "moves": test.moves, "step": "", "at": self.clock()}
        c = Ctx(self, test)
        if test.moves and self.no_motion: return c.result("skipped", self.no_motion)
        try:
            if test.moves: await self._ready(c)
            await asyncio.wait_for(test.fn(c, *test.args), max(20, test.limit * self.pace))
            return c.result()
        except Skip as exc: return c.result("skipped", str(exc))
        except Absent as exc: return c.result("absent", str(exc))
        except NoMotion as exc: self.no_motion = str(exc); return c.result("failed" if c.checks else "skipped", str(exc))
        except Halt as exc:
            self.halt = str(exc); return c.result("skipped", str(exc))
        except asyncio.TimeoutError:
            c.check("Проверка уложилась в отведённое время", False, "дольше " + str(round(test.limit / 60, 1)) + " мин"); return c.result("failed")
        except Exception as exc:
            log.exception("trial %s", test.id); c.check("Проверка выполнилась", False, type(exc).__name__ + ": " + str(exc)[:200]); return c.result("failed")
        finally: self.lending = False; self.lent = set()

    async def _ready(self, c):
        """The robot stands, is charged and has no fault before every test that moves it."""
        s = await c.look()
        if s.get("status") == "error": raise NoMotion("Робот сообщил о неполадке (" + str(s.get("error_text") or s.get("error")) + ") — поездки прекращены")
        if (s.get("battery") or 0) < LOW_BATTERY: raise NoMotion("Заряд " + str(s.get("battery")) + " % — поездки прекращены")
        if c.test.goes_on: return
        if s.get("status") not in ("idle", "docked"):
            await c.cmd("stop"); await c.until(lambda s: s.get("status") in ("idle", "docked"), 60)
        ok, _ = await c.until(lambda s: s.get("status") in ("idle", "docked") and not self.e.station.occupied() and time.monotonic() >= self.e.pending_start_until, 240, every=3)
        if not ok: c.skip("Робот не освободился за 4 минуты: " + self.e.busy_reason().split(": ", 1)[-1])

    # ---- settings are borrowed ----
    def remember(self, name, value):
        """Before the first change of a setting: what to put back. Written to disk at once."""
        if value is None or name in self.run["memory"]: return
        self.run["memory"][name] = value; self._write(self.run)

    def forget(self, name):
        if self.run and self.run["memory"].pop(name, None) is not None: self._write(self.run)

    async def _restore(self, r):
        rows = []
        for i, (name, value) in enumerate(list(r.get("memory", {}).items())):
            c = Command(action="extra", args={"control": name[6:], "value": value}, key=f"trial-{r['id'][:12]}-back-{i}") if name.startswith("extra:") else Command(action=name, args={"value": value}, key=f"trial-{r['id'][:12]}-back-{i}")
            try: out = await self.e.run(c); ok = out["status"] in ("acknowledged", "verified"); detail = out["detail"]
            except HTTPException as exc: ok = False; detail = str(exc.detail)
            rows.append({"setting": name, "value": value, "ok": ok, "detail": russian(detail)})
            if ok: r["memory"].pop(name)
        if rows: r["restored"] = rows
        self._write(r)

    async def tick(self):
        """After a crash: put the borrowed settings back as soon as the robot is reachable and rests."""
        r = self.pending
        if not r or self.active() or not self.e.online or (self.e.state or {}).get("status") not in ("idle", "docked"): return
        self.pending = None; await self._restore(r)
        bad = [x["setting"] for x in r.get("restored", []) if not x["ok"]]
        self.e.db.event("trials", {"result": "Настройки, изменённые прерванной проверкой, возвращены" if not bad else "Не удалось вернуть после прерванной проверки: " + ", ".join(bad)})

    async def _home(self):
        """The robot ends the run on its station — unless the person took over or it never moved."""
        r = self.run; e = self.e; c = Ctx(self, Test("home", "motion", "Возврат на станцию", "", None))
        await c.look(); st = (e.state or {}).get("status")
        if self.person or st in ("docked", "error", "unknown") or not any(t["commands"] for t in r["tests"] if t["group"] in ("motion", "series", "drive", "work")): return
        if st in ("cleaning", "paused"): await c.cmd("stop"); await c.until(lambda s: s.get("status") in ("idle", "docked"), 45)
        if (e.state or {}).get("status") != "returning" and (e.state or {}).get("status") != "docked": await c.cmd("dock")
        ok, sec = await c.until(lambda s: s.get("status") == "docked", 420, every=3)
        r["home"] = {"ok": ok, "seconds": sec}

    async def _snapshot(self, when):
        """Everything readable, before and after: the state, the map, the settings, the robot's entities."""
        e = self.e; out = {"at": stamp(), "state": e.state, "capabilities": e.caps}
        try:
            ctl = getattr(e.p, "controls", None)
            out["controls"] = await ctl.list() if ctl is not None and hasattr(ctl, "list") else []
        except Exception as exc: out["controls"] = type(exc).__name__
        if hasattr(e.p, "_call"):
            try:
                stem = e.p.entity.split(".", 1)[1]; rows = await e.p._call("GET", "/api/states")
                out["entities"] = [x for x in rows if isinstance(x, dict) and stem in str(x.get("entity_id"))]
            except Exception as exc: out["entities"] = type(exc).__name__
        self.keep(when + "/state.json", out)
        try:
            m = await e.refresh_map(); self.keep(when + "/map.json", m)
            if hasattr(e.p, "map_image"):
                content, mime = await e.p.map_image(); self.keep(when + "/map." + {"image/svg+xml": "svg", "image/png": "png", "image/jpeg": "jpg"}.get(mime, "bin"), content)
        except Exception as exc: self.keep(when + "/map-problem.txt", type(exc).__name__ + ": " + str(exc)[:200])


def counts(tests):
    out = {k: 0 for k in VERDICTS}
    for t in tests: out[t["verdict"]] += 1
    return out


def _version():
    from . import __version__
    return __version__


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    groups: list[Literal["link", "firmware", "settings", "feedback", "app", "motion", "series", "drive", "work", "station"]] = Field(min_length=1, max_length=10)
    only: list[str] = Field(default_factory=list, max_length=400)
    profile: Literal["still", "motion", "full", "own", "again"] = "own"
    consent: bool = False         # «пол свободен, робот может ехать»
    beside: bool = False          # «я рядом и отвечу на вопросы»


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=4, max_length=20)
    result: Literal["yes", "no", "unsure"]


def of(req): return req.app.state.engine.trials


@router.get("")
async def index(req: Request):
    from .trial_tests import catalog
    t = of(req); t.bind(req.app); tests = await catalog(t)
    groups = [{"id": g, "title": title, "what": what, "moves": moves, "count": sum(x.group == g for x in tests), "seconds": sum(x.seconds for x in tests if x.group == g),
               "tests": [{"id": x.id, "title": x.title, "what": x.what} for x in tests if x.group == g]} for g, title, what, moves in GROUPS]
    return {"groups": [g for g in groups if g["count"]], "profiles": {k: {"title": v[0], "groups": list(v[1])} for k, v in PROFILES.items()}, "verdicts": VERDICTS,
            "active": t.summary(), "blocked": {"still": t.blocked(False), "moves": t.blocked(True)}, "runs": t.listing(), "need_battery": MOTION_BATTERY}


@router.post("/start")
async def start(body: Start, req: Request): return await of(req).start(body, req.app)


@router.post("/cancel")
async def cancel(req: Request): of(req).cancel(); return {"ok": True}


@router.post("/answer")
async def answer(body: Answer, req: Request):
    t = of(req)
    if not t.question or t.question["id"] != body.id: raise HTTPException(409, "На этот вопрос уже не нужно отвечать")
    t.reply = body.result; return {"ok": True}


@router.get("/runs/{id}")
async def one(id: str, req: Request, brief: bool = False):
    r = of(req).load(id)
    if brief: return {"id": r["id"], "status": r["status"], "counts": counts(r["tests"]), "tests": [{k: t[k] for k in ("id", "group", "title", "verdict", "note", "seconds")} for t in r["tests"]]}
    return {**{k: v for k, v in r.items() if k not in ("plan", "tests")}, "counts": counts(r["tests"]), "tests": [{k: v for k, v in t.items() if k not in ("poses", "requests", "states")} | {"states": t["states"][:40], "requests": [x for x in t["requests"] if x["problem"] or not x.get("wanted", True)][:20], "commands": t["commands"][:60]} for t in r["tests"]]}


@router.delete("/runs/{id}")
async def delete(id: str, req: Request):
    t = of(req)
    if t.run and t.run["id"] == id: raise HTTPException(409, "Эта проверка ещё идёт")
    t.load(id); t.db.write("DELETE FROM trial_runs WHERE id=?", (id,)); t.db.write("DELETE FROM trial_files WHERE run=?", (id,)); return {"ok": True}


def _zip(req, id):
    from .trialreport import archive
    return archive(req, of(req), id)


@router.get("/archive")
async def archive_now(req: Request):
    """Everything Vacuum knows right now, without a check."""
    return await _zip(req, None)


@router.get("/runs/{id}/archive")
async def archive_run(id: str, req: Request): return await _zip(req, id)


@router.get("/runs/{id}/report")
async def report_run(id: str, req: Request):
    from .trialreport import html, private, mask
    t = of(req); r = t.load(id)
    return Response(mask(html(t, r), await private(req, t)), media_type="text/html; charset=utf-8",
                    headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:", "Content-Disposition": 'inline; filename="vacuum-check.html"'})
