"""«Запуск извне» (v0.56, ТЗ DEV-06 and MIS-09): an address that does exactly one thing.

iOS Shortcuts, an NFC tag, a Home Assistant automation or Node-RED sends POST /hook/<secret> and one
action chosen beforehand happens: a saved clean starts, the robot pauses, stops or goes home, or
«Все ушли» / «Мы дома» is set. There is no way to send another command through it.

Safety
- the secret is shown once and only its SHA-256 is stored; it opens this one action, not Vacuum;
- POST only: a link preview or a prefetch (GET) never moves the robot;
- the same guards as the buttons (the robot is busy, low charge, changed map, manual control);
- wrong addresses lock the sender out for 15 minutes, separately from the sign-in;
- one call in three seconds per address; every call is in the journal;
- addresses are made and removed only on this computer; from other devices they work through «Другие
  устройства», under its rules for the Host header;
- a database restored from a copy has them switched off."""
import hashlib
import secrets
import time
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import lan, recipes, security
from .commands import Command
from .providers import ProviderError

router = APIRouter()
LIMIT = 30; EVERY = 3
DONE = {"clean": "Запущено", "pause": "Команда паузы отправлена", "resume": "Команда продолжить отправлена", "stop": "Команда остановки отправлена",
        "dock": "Робот отправлен на станцию", "away": "Отмечено: все ушли", "home": "Отмечено: дома кто-то есть"}
# What the engine says in English is shown by the page in Russian; here nobody translates it.
WORDS = {"Robot or station is not idle": "робот или станция заняты", "Another task owns the robot": "робот занят другим заданием", "Battery below required minimum": "заряд ниже нужного",
         "Robot state unavailable; command not sent": "нет связи с роботом", "Another workflow is active": "другая уборка уже идёт", "Recipe not found": "эта уборка удалена",
         "Robot is not cleaning": "робот сейчас не убирает", "Robot is not paused": "робот не на паузе", "Manual control owns the robot": "робот под ручным управлением",
         "Station operation unresolved": "станция занята", "Robot offline": "нет связи с роботом"}


class Hook(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    action: Literal["clean", "pause", "resume", "stop", "dock", "away", "home"]
    recipe: str = Field(default=recipes.WHOLE, pattern=r"^(whole|[a-f0-9]{32})$")


class Toggle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS hooks(id TEXT PRIMARY KEY, name TEXT NOT NULL, action TEXT NOT NULL, recipe TEXT NOT NULL, hash TEXT NOT NULL UNIQUE,
        created REAL NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, last_at REAL, last_ok INTEGER, last_text TEXT)""")


def digest(secret): return hashlib.sha256(secret.encode()).hexdigest()


def using(db, recipe): return [r["name"] for r in db.rows("SELECT name FROM hooks WHERE action='clean' AND recipe=?", (recipe,))]


def engine(req): return req.app.state.engine


def bases(req):
    """Where the address can be reached: the home network when it is on, otherwise this computer only."""
    l = lan.lan(req.app)
    if lan.enabled() and l.running: return [f"http://{a}:{l.port}" for a in lan.addresses()], True
    return [f"{req.url.scheme}://{req.url.netloc}"], False


def public(req):
    e = engine(req); urls, network = bases(req); names = {r["id"]: r["name"] for r in e.db.rows("SELECT id,name FROM recipes")} | {recipes.WHOLE: "Весь дом"}
    rows = [{**{k: r[k] for k in ("id", "name", "action", "recipe", "created", "last_at", "last_text")}, "enabled": bool(r["enabled"]), "last_ok": None if r["last_ok"] is None else bool(r["last_ok"]),
             "what": names.get(r["recipe"], "уборка удалена") if r["action"] == "clean" else None} for r in e.db.rows("SELECT * FROM hooks ORDER BY created")]
    return {"hooks": rows, "network": network, "bases": urls}


@router.get("/api/hooks")
async def index(req: Request): lan.local_only(req); return public(req)


@router.post("/api/hooks")
async def create(h: Hook, req: Request):
    lan.local_only(req); e = engine(req)
    if h.action == "clean": recipes.get(e, h.recipe)
    if e.db.rows("SELECT COUNT(*) AS n FROM hooks")[0]["n"] >= LIMIT: raise HTTPException(409, "Адресов уже 30: удалите ненужные")
    secret = secrets.token_urlsafe(24); id = uuid.uuid4().hex
    e.db.write("INSERT INTO hooks(id,name,action,recipe,hash,created) VALUES(?,?,?,?,?,?)", (id, h.name, h.action, h.recipe if h.action == "clean" else recipes.WHOLE, digest(secret), time.time()))
    e.db.event("hook", {"name": h.name, "result": "Адрес создан"}); urls, network = bases(req)
    return {"id": id, "url": (urls or [""])[0] + "/hook/" + secret, "network": network}


@router.put("/api/hooks/{id}")
async def toggle(id: str, b: Toggle, req: Request):
    lan.local_only(req); e = engine(req)
    if not e.db.rows("SELECT 1 FROM hooks WHERE id=?", (id,)): raise HTTPException(404, "Адрес не найден")
    e.db.write("UPDATE hooks SET enabled=? WHERE id=?", (int(b.enabled), id)); return public(req)


@router.delete("/api/hooks/{id}")
async def delete(id: str, req: Request):
    lan.local_only(req); e = engine(req); row = e.db.rows("SELECT name FROM hooks WHERE id=?", (id,))
    if not row: raise HTTPException(404, "Адрес не найден")
    e.db.write("DELETE FROM hooks WHERE id=?", (id,)); e.db.event("hook", {"name": row[0]["name"], "result": "Адрес удалён"}); return public(req)


async def act(e, h):
    key = "hook-" + uuid.uuid4().hex[:20]
    if h["action"] in ("away", "home"):
        if e.senses.settings().people: return False, "Кто дома, Vacuum узнаёт от Home Assistant, поэтому отметка не изменена"
        e.senses.mark(h["action"] == "away"); return True, DONE[h["action"]]
    try:
        async with e.lock:
            if h["action"] == "clean":
                run = await recipes.launch_locked(e, h["recipe"], key, source="hook"); return True, DONE["clean"] + ": " + run["name"]
            row = await e.run_locked(Command(action=h["action"], key=key))
    except HTTPException as exc: return False, "Не выполнено: " + WORDS.get(str(exc.detail), str(exc.detail))
    except (ProviderError, OSError, ValueError, TypeError, KeyError): return False, "Не выполнено: внутренняя ошибка"
    if row["status"] in ("acknowledged", "verified"): return True, DONE[h["action"]]
    return False, "Робот не принял команду" if row["status"] == "rejected" else "Неизвестно, дошла ли команда: проверьте робота"


@router.post("/hook/{secret}")
async def call(secret: str, req: Request):
    st = req.app.state; e = st.engine; ip = security.client_ip(req) or "unknown"
    if not hasattr(st, "hook_lockout"): st.hook_lockout = security.Lockout(); st.hook_last = {}
    st.hook_lockout.check(ip)
    rows = e.db.rows("SELECT * FROM hooks WHERE hash=?", (digest(secret[:200]),))
    if not rows:
        if st.hook_lockout.fail(ip): e.db.event("hook", {"result": "Отправитель заблокирован на 15 минут после 10 неверных адресов", "address": ip[:64]})
        raise HTTPException(404, "Такого адреса нет")
    st.hook_lockout.ok(ip); h = rows[0]; now = time.monotonic()
    if not h["enabled"]: return JSONResponse({"ok": False, "text": "Этот адрес выключен в Vacuum"}, 403)
    # «Стоп» is never made to wait.
    if h["action"] != "stop" and now - st.hook_last.get(h["id"], -EVERY) < EVERY: return JSONResponse({"ok": False, "text": "Слишком часто: повторите через несколько секунд"}, 429)
    st.hook_last[h["id"]] = now
    ok, text = await act(e, h)
    e.db.write("UPDATE hooks SET last_at=?,last_ok=?,last_text=? WHERE id=?", (time.time(), int(ok), text[:300], h["id"]))
    e.db.event("hook", {"name": h["name"], "result": text[:300]})
    return JSONResponse({"ok": ok, "text": text}, 200 if ok else 409)
