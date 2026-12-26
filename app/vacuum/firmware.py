"""«Скрытые возможности прошивки» (v0.43): the robot's own answer to every hidden command.

The problem. Settings the ECOVACS app has but Home Assistant has no entity for (TruEdge, mop wash
method, drying time, carpet fine cleaning...) are sent as raw ECOVACS JSON commands through
Home Assistant's vacuum.send_command (deebot-client CustomCommand, controls.DIRECT). Home
Assistant returns nothing to the caller, so until now Vacuum could only say «отправлено» — never
«принято», never the current value, and a firmware that does not know a command (20003 «rcp not
support») looked exactly like one that obeyed.

The way in (read in deebot-client 18.7, device.py / commands/json/custom.py / messages): the
answer of a CustomCommand is handed to Device._handle_message, which logs it at DEBUG level as

    ... DEBUG (...) [deebot_client.device] Try to handle message <command>: {... 'body': {'code': 0, 'data': {...}}}

So for the few seconds of one exchange Vacuum switches that one logger to DEBUG (Home Assistant's
logger.set_level — an admin service, which Vacuum's own Home Assistant allows), sends the command,
reads the answer from the log of its own Home Assistant and switches the logger back to WARNING.
Getter answers carry the setting's current value; setter answers carry the code: 0 accepted,
20003 not supported (and then that setting is never sent again and is shown as «не поддерживает»).

Only with Vacuum's own Home Assistant (its log is Vacuum's to read). With a person's own Home
Assistant everything still works as before — sent, without the robot's confirmation — and the
page says so. Nothing here moves the robot; scenario start (qcClean) is the one exception and
has the same guards as «Старт».
"""
import ast
import asyncio
import contextlib
import json
import re
import time
from collections import Counter

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

LOGGER = "deebot_client.device"
MARK = "Try to handle message "
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
router = APIRouter(prefix="/api/firmware")


def _find(obj, key, depth=0):
    if depth > 6: return None
    if isinstance(obj, dict):
        if key in obj: return obj[key]
        for v in obj.values():
            r = _find(v, key, depth + 1)
            if r is not None: return r
    elif isinstance(obj, list):
        for v in obj[:50]:
            r = _find(v, key, depth + 1)
            if r is not None: return r
    return None


def parse_answer(line, command):
    """{'code': int|None, 'msg': str, 'data': dict|list|None} from one log line, or None."""
    line = _ANSI.sub("", line)
    head = MARK + command + ": "
    i = line.find(head)
    if i < 0: return None
    try: payload = ast.literal_eval(line[i + len(head):].strip())
    except (ValueError, SyntaxError, MemoryError, RecursionError): return None
    body = _find(payload, "body")
    body = body if isinstance(body, dict) else payload if isinstance(payload, dict) else {}
    code = body.get("code")
    return {"code": code if isinstance(code, int) else None, "msg": str(body.get("msg") or "")[:80], "data": body.get("data")}


def failure_line(line, command):
    """deebot-client's own warning when the cloud refused or did not answer."""
    line = _ANSI.sub("", line)
    if 'Command "' + command + '" was not successfully' not in line: return None
    if "'errno': 500" in line or "No response" in line: return {"code": None, "msg": "no answer", "data": None}
    code = re.search(r"'code': (\d+)", line) or re.search(r"'errno': (\d+)", line)
    return {"code": int(code.group(1)) if code else -1, "msg": "refused", "data": None}


# ---- what the robot can tell about its hidden settings --------------------------------------------
def _water(d):
    out = {}
    if isinstance(d.get("customAmount"), int) and 0 <= d["customAmount"] <= 50: out["water_flow"] = d["customAmount"]
    if d.get("sweepType") in (1, 2): out["scrub_mode"] = {1: "standard", 2: "deep"}[d["sweepType"]]
    return out


def _wash(d):
    out = {}
    if d.get("mode") in (0, 1, 2, 3): out["mop_wash_mode"] = {0: "eco", 1: "standard", 2: "deep", 3: "max"}[d["mode"]]
    if d.get("wiseMode") == 1: out["wash_interval"] = "by_room"
    elif type(d.get("interval")) is int and 1 <= d["interval"] <= 60: out["wash_interval"] = str(d["interval"])
    if d.get("dryMop") in (0, 1): out["dry_mop"] = bool(d["dryMop"])
    return out


READS = (
    ("getMopExpandState", "Моп у плинтусов (TruEdge)", lambda d: {"mop_expand": bool(d["enable"])} if d.get("enable") in (0, 1) else {}),
    ("getWashInfo", "Мойка мопов на станции", _wash),
    ("getDryingDuration", "Сушка мопов", lambda d: {"drying_duration": str(d["duration"])} if d.get("duration") in (120, 180, 240) else {}),
    ("getAutoEmpty", "Автоочистка", lambda d: {"dust_power": {0: "quiet", 1: "standard"}[d["intensity"]]} if d.get("intensity") in (0, 1) else {}),
    ("getCfState", "Моющее средство", lambda d: {"cleaning_solution": bool(d["enable"])} if d.get("enable") in (0, 1) else {}),
    ("getWaterInfo", "Вода и оттирание", _water),
    ("getCustomAreaMode", "Темп мытья", lambda d: {"area_speed": {0: "standard", 1: "deep", 2: "quick"}[d["sweepMode"]]} if d.get("sweepMode") in (0, 1, 2) else {}),
    ("getWorkMode", "Режим работы", lambda d: {"work_mode": {0: "both", 1: "vacuum", 2: "mop", 3: "vacuum_then_mop"}[d["mode"]]} if d.get("mode") in (0, 1, 2, 3) else {}),
    ("getCleanCount", "Проходы уборки", lambda d: {"clean_count": d["count"]} if type(d.get("count")) is int and 1 <= d["count"] <= 10 else {}),
)
# which getter answers for which hidden setting (its value is read there)
READ_BY = {"water_flow": "getWaterInfo", "scrub_mode": "getWaterInfo", "mop_wash_mode": "getWashInfo", "wash_interval": "getWashInfo",
           "dry_mop": "getWashInfo", "drying_duration": "getDryingDuration", "dust_power": "getAutoEmpty", "mop_expand": "getMopExpandState",
           "cleaning_solution": "getCfState", "clean_count": "getCleanCount", "area_speed": "getCustomAreaMode", "work_mode": "getWorkMode"}
# Read-only discovery: commands captured from the ECOVACS app (DeebotUniverse/client.py#2027,
# ecovacs-deebot.js) whose settings payloads are not documented. Vacuum only asks whether this
# firmware knows them — nothing is changed; what they hold is shown when it is understood.
DISCOVER = (
    ("getAICleanItemState", "Умная уборка ИИ (частицы, питомцы)"),
    ("getBlock", "Не беспокоить"),
    ("getChargeTime", "Зарядка в выбранные часы"),
    ("getCarpetInfo", "Режим ковров T20 (обходить / включать)"),
    ("getRecognization", "Распознавание объектов (AIVI)"),
)
STATUS_TEXT = {"ok": "работает", "refused": "прошивка не поддерживает", "empty": "у робота это не настроено", "silent": "робот не ответил"}


def scenarios_of(data):
    """ECOVACS «Сценарии» (getQuickCommand): [{qcid, name}] wherever they are in the answer."""
    out, seen = [], set()
    def walk(x, depth=0):
        if depth > 6: return
        if isinstance(x, dict):
            q = x.get("qcid")
            if q is not None and str(q) not in seen and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", str(q)):
                seen.add(str(q)); out.append({"qcid": str(q), "name": str(x.get("name") or "Сценарий " + str(q))[:60]})
            for v in x.values(): walk(v, depth + 1)
        elif isinstance(x, list):
            for v in x[:100]: walk(v, depth + 1)
    walk(data)
    return out[:40]


class Firmware:
    WAIT = 6.0

    def __init__(self, e):
        self.last_form = None; self.e = e; self.note = None; self.busy = False; self.depth = 0; self.level_lock = asyncio.Lock(); self.settled = False
        self.state = self._load()

    # ---- memory ----
    def _load(self):
        rows = self.e.db.rows("SELECT value FROM metadata WHERE key='firmware'")
        try: data = json.loads(rows[0]["value"]) if rows else {}
        except ValueError: data = {}
        data = data if isinstance(data, dict) else {}
        return {"commands": data.get("commands") if isinstance(data.get("commands"), dict) else {},
                "values": data.get("values") if isinstance(data.get("values"), dict) else {},
                "scenarios": data.get("scenarios") if isinstance(data.get("scenarios"), list) else [],
                "dialects": data.get("dialects") if isinstance(data.get("dialects"), dict) else {},
                "checked_at": data.get("checked_at")}

    def _save(self):
        self.e.db.write("INSERT OR REPLACE INTO metadata VALUES('firmware',?)", (json.dumps(self.state, ensure_ascii=False),))

    # ---- which form of a cleaning command this robot accepts (protocol.py, v0.54) ----
    def dialect(self, kind): return (self.state["dialects"].get(kind) or {}).get("form")

    def learn(self, kind, form, ok):
        d = self.state["dialects"]; cur = d.get(kind) or {}
        if ok:
            if cur.get("form") == form and cur.get("ok"): return
            d[kind] = {"form": form, "ok": True, "at": time.time(), "refused": [f for f in cur.get("refused", []) if f != form]}
        else:
            refused = sorted(set(cur.get("refused", [])) | {form})
            d[kind] = {**cur, "refused": refused, "at": time.time()}
            if cur.get("form") == form: d[kind].update(form=None, ok=False)
        self._save()

    def outcome(self, happened):
        """The robot's behaviour after a form whose answer could not be read. Nothing is sent again
        by itself: only the next start of this kind begins with another form."""
        if not self.last_form: return
        from .protocol import FORMS
        kind, form = self.last_form; self.last_form = None
        if happened: return self.learn(kind, form, True)
        others = [f for f in FORMS[kind] if f != form]
        if others: self.state["dialects"][kind] = {"form": others[0], "ok": False, "at": time.time(), "refused": [], "guess": True}; self._save()

    # ---- the channel ----
    def can_read(self):
        if getattr(self.e.p, "_bridge", None): return True
        return bool(getattr(self.e, "ha_log", None)) and hasattr(self.e.p, "set_log_level") and hasattr(self.e.p, "raw")

    def refused(self, cid):
        return (self.state["commands"].get(cid) or {}).get("status") == "refused"

    def record(self, cid, answer, label=None):
        status = "silent" if not answer or answer.get("code") is None else "ok" if answer["code"] == 0 else "empty" if answer["code"] == 20005 else "refused"
        old = self.state["commands"].get(cid) or {}
        self.state["commands"][cid] = {"status": status, "code": answer.get("code") if answer else None, "at": time.time(), "label": label or old.get("label") or cid}
        self._save()
        if status == "refused":
            self.e.db.event("firmware", {"text": (label or cid) + ": прошивка не поддерживает (код " + str(answer.get("code")) + ")."})

    def bridged(self): return bool(getattr(self.e.p, "_bridge", None))

    async def _level(self, level):
        try:
            await self.e.p.set_log_level(LOGGER, level); return True
        except Exception as exc:                     # not an admin / no logger service: say it, never fail the caller
            self.note = "Не удалось включить чтение ответов робота: " + str(exc)[:120]
            return False

    async def _tail(self):
        try: return str(await self.e.ha_log(600) if _takes_lines(self.e.ha_log) else await self.e.ha_log())
        except Exception: return ""

    async def exchange(self, command, params, wait=None):
        """Send one command (logger already at DEBUG) and return the robot's answer or None. Lines
        are counted, not just compared: the same answer twice (same value, same second) is new."""
        if self.bridged(): return await self.e.p.ask(command, params)
        before = Counter(l for l in (await self._tail()).splitlines() if command in l)
        await self.e.p.raw(command, params)
        end = time.monotonic() + (self.WAIT if wait is None else wait)
        while True:
            now = Counter(l for l in (await self._tail()).splitlines() if command in l)
            fresh = [l for l in now if now[l] > before.get(l, 0)]
            for line in reversed(fresh):
                ans = parse_answer(line, command) or failure_line(line, command)
                if ans: return ans
            if time.monotonic() >= end: return None
            await asyncio.sleep(0.4)

    @contextlib.asynccontextmanager
    async def session(self):
        """DEBUG on once for a batch of exchanges (a whole «Тонкая настройка» apply), then off."""
        if self.bridged(): yield True; return
        # Two exchanges at once: the one that ends must not switch the log off under the one that
        # has just switched it on, so counting and switching are one step.
        async with self.level_lock:
            on = await self._level("debug") if self.depth == 0 and self.can_read() else True
            self.depth += 1
        try: yield on
        finally:
            async with self.level_lock:
                self.depth -= 1
                if self.depth == 0 and self.can_read() and on: await self._level("warning")

    async def ask(self, command, params):
        """One exchange; the logger is switched on just for it unless a session already did."""
        if not self.can_read():
            await self.e.p.raw(command, params); return None
        async with self.session() as on:
            if not on:
                await self.e.p.raw(command, params); return None
            return await self.exchange(command, params)

    async def settle_locked(self):
        """Once after start: DEBUG left on by an exchange cut short (Vacuum stopped in the middle)
        is switched back, so Home Assistant's log never keeps growing because of Vacuum."""
        if self.settled or self.depth or not self.can_read(): return
        if not getattr(self.e, "ha_log", None): self.settled = True; return
        self.settled = await self._level("warning")

    async def read_value(self, key):
        """The robot's present value of one hidden setting (None: it does not say). Asked before a
        temporary change, so that the change can be taken back (v0.57)."""
        command = READ_BY.get(key)
        if not command or not self.can_read() or self.refused(command): return None
        from .providers import ProviderError
        try: ans = await self.ask(command, {})
        except ProviderError: return None
        row = next(r for r in READS if r[0] == command); self.record(command, ans, row[1])
        if not ans or ans.get("code") != 0 or not isinstance(ans.get("data"), dict): return None
        try: values = row[2](ans["data"])
        except (KeyError, TypeError, ValueError): return None
        ctl = getattr(self.e.p, "controls", None)
        if ctl is not None and hasattr(ctl, "sent"): ctl.sent.update(values)
        return values.get(key)

    # ---- «Проверить робота» ----
    async def check_locked(self):
        if not self.can_read():
            raise HTTPException(409, "Ответы робота читаются только через встроенный Home Assistant Vacuum")
        if self.busy: raise HTTPException(409, "Проверка уже идёт")
        self.busy = True
        try:
            values = {}
            async with self.session() as on:
                if not on: raise HTTPException(502, self.note or "Чтение ответов недоступно")
                for command, label, parse in READS:
                    ans = await self.exchange(command, {})
                    self.record(command, ans, label)
                    if ans and ans.get("code") == 0 and isinstance(ans.get("data"), dict):
                        try: values.update(parse(ans["data"]))
                        except (KeyError, TypeError, ValueError): pass
                for command, label in DISCOVER:
                    ans = await self.exchange(command, {}, wait=3)
                    self.record(command, ans, label)
                ans = await self.exchange("getQuickCommand", {"type": "1,2"})
                self.record("getQuickCommand", ans, "Сценарии из приложения ECOVACS")
                if ans and ans.get("code") == 0: self.state["scenarios"] = scenarios_of(ans.get("data"))
            self.state["values"] = values; self.state["checked_at"] = time.time(); self._save()
            ctl = getattr(self.e.p, "controls", None)
            if ctl is not None and hasattr(ctl, "sent"): ctl.sent.update(values)
            ok = sum(1 for c, _, _ in READS if (self.state["commands"].get(c) or {}).get("status") == "ok")
            self.e.db.event("firmware", {"text": "Проверка прошивки: читается " + str(ok) + " из " + str(len(READS)) + ", сценариев: " + str(len(self.state["scenarios"])) + "."})
            return self.public()
        finally:
            self.busy = False

    async def start_scenario_locked(self, qcid):
        e = self.e
        if not any(s["qcid"] == qcid for s in self.state["scenarios"]): raise HTTPException(404, "Такого сценария нет — нажмите «Проверить робота»")
        await e.refresh(force=True)
        st = e.state or {}
        if st.get("status") not in ("idle", "docked") or e.station.occupied(): raise HTTPException(409, "Робот или станция заняты")
        if e.follow.busy() or e.follow.state: raise HTTPException(409, "Роботом сейчас управляет другая задача (пульт, миссия, программа, уборка с места или проход после уборки)")
        if time.monotonic() < getattr(e, "pending_start_until", 0): raise HTTPException(409, "Предыдущий запуск ещё не подтверждён")
        if isinstance(st.get("battery"), (int, float)) and st["battery"] < 20: raise HTTPException(409, "Заряд ниже 20 %")
        params = {"act": "start", "content": {"type": "qcClean", "value": qcid}}
        from .providers import ProviderError
        try:
            ans = await self.ask("clean_V2", params)
        except ProviderError as exc:
            raise HTTPException(502, "Команда не дошла через Home Assistant: " + str(exc)[:120]) from None
        if ans and ans.get("code") not in (0, None): raise HTTPException(409, "Робот отклонил сценарий (код ECOVACS " + str(ans["code"]) + ")")
        e.pending_start_until = time.monotonic() + e.start_seconds
        name = next(s["name"] for s in self.state["scenarios"] if s["qcid"] == qcid)
        e.db.event("firmware", {"text": "Запущен сценарий ECOVACS «" + name + "»."})
        await e.refresh(force=True)
        return {"started": name}

    def public(self):
        from .controls import DIRECT, command_id
        rows = []
        for command, label, _ in READS:
            c = self.state["commands"].get(command) or {}
            rows.append({"id": command, "label": label, "kind": "read", "status": c.get("status"), "code": c.get("code"), "at": c.get("at")})
        for command, label in DISCOVER:
            c = self.state["commands"].get(command) or {}
            rows.append({"id": command, "label": label, "kind": "discover", "status": c.get("status"), "code": c.get("code"), "at": c.get("at")})
        for key, (label, kind, meta, make) in DIRECT.items():
            sample = {"switch": True, "select": (meta.get("options") or [None])[0], "number": meta.get("min")}[kind]
            try: command, params = make(sample)
            except (KeyError, TypeError, ValueError): continue
            c = self.state["commands"].get(command_id(command, params)) or {}
            g = self.state["commands"].get(READ_BY.get(key, "")) or {}
            # a setting not yet changed is judged by its getter: a robot that reads it knows it,
            # one that refuses the getter (20003) does not have it either
            if not c.get("status") and g.get("status") in ("ok", "refused"): c = {**g, "via": "read"}
            rows.append({"id": key, "label": label, "kind": "set", "status": c.get("status"), "code": c.get("code"), "at": c.get("at"),
                         "via": c.get("via"), "readable": key in READ_BY})
        return {"can_read": self.can_read(), "checked_at": self.state.get("checked_at"), "busy": self.busy, "note": self.note,
                "rows": rows, "values": self.state.get("values") or {}, "scenarios": self.state.get("scenarios") or [],
                "status_text": STATUS_TEXT}


def _takes_lines(fn):
    import inspect
    try: return "lines" in inspect.signature(fn).parameters
    except (TypeError, ValueError): return False


@router.get("")
async def read(req: Request):
    return req.app.state.engine.firmware.public()


@router.post("/check")
async def check(req: Request):
    e = req.app.state.engine
    async with e.lock:
        return await e.firmware.check_locked()


class Scenario(BaseModel):
    model_config = {"extra": "forbid"}
    qcid: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")


@router.post("/scenario")
async def scenario(body: Scenario, req: Request):
    e = req.app.state.engine
    async with e.lock:
        return await e.firmware.start_scenario_locked(body.qcid)
