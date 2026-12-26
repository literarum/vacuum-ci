"""The robot's own error channel and the «Состояние систем» summary (v0.42).

Why this exists. Home Assistant's modern ECOVACS integration (deebot-client) does not put the
robot's error on the vacuum entity: only the legacy entity (sucks) has an `error` attribute
(homeassistant/components/ecovacs/vacuum.py, EcovacsLegacyVacuum). For a DEEBOT T30C the error
is a separate sensor, `sensor.<robot>_error` (sensor.py EcovacsErrorSensor: state = code,
attribute `description`), and that sensor is created **disabled** (entity_registry_enabled_default
=False). Without it Vacuum never heard «бак грязной воды полон», «колесо повисло» or «загрязнены
датчики» from a real robot.

What Vacuum does by itself, once:
1. finds the robot's error sensor: in the states when it is already on; otherwise in the entity
   registry (WebSocket `config/entity_registry/list`): platform ecovacs, translation_key "error",
   the same device as the robot;
2. if Home Assistant disabled it (disabled_by "integration"), switches it on
   (`config/entity_registry/update`, disabled_by null) — only while the robot is idle or docked,
   because Home Assistant reloads the integration about 30 s later. A sensor the person disabled
   by hand (disabled_by "user") is left alone and said so;
3. remembers it (HA_ERROR_ENTITY) and reads it with every state poll (providers.HomeAssistant.read).
"""
import asyncio
import json
import logging
import re
import time

from fastapi import APIRouter, Request

from .alerts import CODES, describe
from .ha_events import DirectConnect, websocket_url

log = logging.getLogger("vacuum.robot_errors")
router = APIRouter(prefix="/api/systems")
RETRY = 1800          # registry lookups at most every 30 minutes


async def ws_commands(p, commands, connector=DirectConnect):
    """Run Home Assistant WebSocket commands in order; returns their results (None if refused)."""
    url = websocket_url(p.http.base_url)
    token = p.http.headers["Authorization"].removeprefix("Bearer ")
    wire = logging.getLogger("vacuum.robot_errors.wire"); wire.setLevel(logging.WARNING)
    out = []
    async with connector(url, proxy=None, open_timeout=8, close_timeout=2, max_size=8 * 1024 ** 2, logger=wire,
                         **({"ssl": p.ssl_context} if getattr(p, "ssl_context", None) and url.startswith("wss:") else {})) as ws:
        async def receive():
            return json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
        msg = await receive()
        if not isinstance(msg, dict) or msg.get("type") != "auth_required": raise ValueError("Unexpected HA handshake")
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        msg = await receive()
        if not isinstance(msg, dict) or msg.get("type") != "auth_ok": raise ValueError("HA websocket auth rejected")
        for i, cmd in enumerate(commands, start=1):
            await ws.send(json.dumps({"id": i, **cmd}))
            while True:
                msg = await receive()
                if isinstance(msg, dict) and msg.get("id") == i and msg.get("type") == "result": break
            out.append(msg.get("result") if msg.get("success") else None)
    return out


async def switch_on(p, ent, connector=DirectConnect):
    """Enable an entity Home Assistant created disabled (`config/entity_registry/update`,
    disabled_by null). True when Home Assistant accepted it. Shared by the error sensor and
    sensing.py (v0.45); callers check first that the robot is idle and the person did not
    disable it by hand."""
    try: res = await ws_commands(p, [{"type": "config/entity_registry/update", "entity_id": ent, "disabled_by": None}], connector=connector)
    except Exception as exc:
        log.warning("entity not enabled: %s", type(exc).__name__); return False
    done = bool(res) and res[0] is not None
    if done: p.reload_until = time.monotonic() + RELOAD
    return done


RELOAD = 90      # Home Assistant reloads the whole integration ~30 s after an entity is switched on


def calm(e):
    """Nothing is running that this reload would cut off (v0.57: on 25.12.2026 it dropped the
    connection for four seconds in the middle of an exploration, and Vacuum said «робот не отвечает»)."""
    if (e.state or {}).get("status") not in ("idle", "docked"): return False
    return not any(x is not None and x.active() for x in (getattr(e, n, None) for n in ("explore", "here", "trials", "workflows", "drive", "station")))


def pick(entries, robot):
    """The robot's error sensor in the entity registry, or None (never a guess between two)."""
    if not isinstance(entries, list): return None
    rows = [e for e in entries if isinstance(e, dict) and isinstance(e.get("entity_id"), str)]
    device = next((e.get("device_id") for e in rows if e["entity_id"] == robot), None)
    hits = [e for e in rows if e.get("platform") == "ecovacs" and e["entity_id"].startswith("sensor.")
            and (e.get("translation_key") == "error" or e["entity_id"].endswith("_error"))
            and (device is None or e.get("device_id") == device)]
    return hits[0] if len(hits) == 1 else None


def from_states(states, robot):
    """An error sensor that is already on: sensor.<robot stem>_error, exactly one."""
    stem = robot.split(".", 1)[-1]
    ids = [x.get("entity_id") for x in states if isinstance(x, dict)] if isinstance(states, list) else []
    hits = [i for i in ids if isinstance(i, str) and re.fullmatch(r"sensor\.[a-z0-9_]+_error", i) and i.startswith("sensor." + stem)]
    return hits[0] if len(hits) == 1 else None


def remember(entity):
    from .setup import config_path, load_config, save_config
    import os
    saved = {}
    load_config(config_path(), saved); saved["HA_ERROR_ENTITY"] = entity; save_config(config_path(), saved)
    os.environ["HA_ERROR_ENTITY"] = entity


async def ensure(e, connector=DirectConnect, now=None):
    """Bind (and if needed switch on) the robot's error sensor. Returns a short status."""
    p = e.p; now = time.monotonic() if now is None else now
    if p.name != "home_assistant": return "not_home_assistant"
    st = getattr(e, "errors_channel", None) or {}
    if p.error_entity:
        e.errors_channel = {"status": "bound", "entity": p.error_entity}; return "bound"
    if st.get("status") == "user_disabled": return "user_disabled"
    if now - st.get("at", -1e9) < RETRY and st.get("status") != "enabling": return st.get("status", "unknown")
    try: states = await p._call("GET", "/api/states")
    except Exception: states = []
    ent = from_states(states, p.entity)
    if ent:
        p.error_entity = ent
        try: remember(ent)
        except (OSError, ValueError) as exc: log.warning("error sensor not saved: %s", exc)
        e.errors_channel = {"status": "bound", "entity": ent}
        e.db.event("setup", {"result": "Ошибки робота читаются из датчика Home Assistant " + ent})
        return "bound"
    if st.get("status") == "enabling":
        return "enabling"            # Home Assistant reloads the integration; the state appears soon
    try:
        res = await ws_commands(p, [{"type": "config/entity_registry/list"}], connector=connector)
    except Exception as exc:
        log.warning("entity registry unavailable: %s", type(exc).__name__)
        e.errors_channel = {"status": "no_registry", "at": now}; return "no_registry"
    entry = pick(res[0] if res else None, p.entity)
    if not entry:
        e.errors_channel = {"status": "not_found", "at": now}; return "not_found"
    ent = entry["entity_id"]
    if entry.get("disabled_by") == "user":
        e.errors_channel = {"status": "user_disabled", "entity": ent, "at": now}
        e.db.event("setup", {"result": "Датчик ошибок робота " + ent + " выключен вручную в Home Assistant: Vacuum его не включает. Без него оповещения о неполадках робота не приходят."})
        return "user_disabled"
    if entry.get("disabled_by"):
        if not calm(e):
            return "waiting_idle"         # Home Assistant reloads the integration: never mid-clean
        if not await switch_on(p, ent, connector):
            e.errors_channel = {"status": "not_allowed", "entity": ent, "at": now}
            e.db.event("setup", {"result": "Home Assistant не разрешил включить датчик ошибок робота " + ent + " (нужны права администратора). Включите его в Home Assistant: Настройки → Устройства → робот → датчик «Error»."})
            return "not_allowed"
        e.db.event("setup", {"result": "Включён датчик ошибок робота в Home Assistant: " + ent + ". Теперь Vacuum видит все неполадки робота и станции."})
    p.error_entity = ent
    try: remember(ent)
    except (OSError, ValueError) as exc: log.warning("error sensor not saved: %s", exc)
    e.errors_channel = {"status": "bound", "entity": ent}
    return "bound"


# --------------------------------------------------------------------- «Состояние систем»
# Every code of the ECOVACS table belongs to one part of the robot or the station.
SYSTEMS = (
    ("move", "Колёса и движение", ("102", "103", "105", "203", "204")),
    ("sensors", "Датчики и лидар", ("104", "111", "112", "116", "117", "202", "209")),
    ("brushes", "Щётки", ("106", "108", "109", "113", "601", "602")),
    ("dust", "Пылесборник и фильтр робота", ("107", "110", "114", "118", "119", "201")),
    ("mops", "Мопы и вода робота", ("120", "121", "125", "126", "128", "129", "1007", "1052")),
    ("clean_water", "Бак чистой воды", ("301", "303", "317", "322")),
    ("dirty_water", "Бак грязной воды", ("302", "304", "305", "318", "323")),
    ("dust_bag", "Мешок станции", ("311", "312", "316")),
    ("station", "Станция", ("306", "307", "308", "310", "314", "315", "319", "205", "206", "207")),
    ("battery", "Аккумулятор", ("101", "115")),
    ("position", "Положение и карта", ("1027", "1068", "1088", "410", "420")),
)


def channel(e):
    """How Vacuum hears the robot's errors here: (ok, text)."""
    p = e.p
    if p.name == "simulator": return True, "Тестовый симулятор"
    if p.name != "home_assistant": return False, "Робот не подключён"
    if getattr(p, "error_entity", ""): return True, "Датчик ошибок Home Assistant " + p.error_entity
    st = (getattr(e, "errors_channel", None) or {}).get("status")
    why = {"user_disabled": "датчик ошибок выключен вручную в Home Assistant",
           "not_allowed": "Home Assistant не дал прав включить датчик ошибок",
           "not_found": "у робота нет датчика ошибок в Home Assistant",
           "no_registry": "реестр Home Assistant недоступен",
           "waiting_idle": "датчик ошибок включится, когда робот закончит работу",
           "enabling": "датчик ошибок включается"}.get(st, "датчик ошибок ещё не найден")
    return False, "Ошибки робота пока не читаются: " + why


def systems(e):
    s = e.state or {}; d = describe(s.get("error"), s.get("error_text"))
    alerts = {a["key"]: a for a in e.alerts.list()} if hasattr(e, "alerts") else {}
    ok, how = channel(e)
    rows = []
    for key, label, codes in SYSTEMS:
        problem = d if d and d[0] in codes else None
        rows.append({"key": key, "label": label, "codes": list(codes),
                     "status": "problem" if problem else "ok" if ok and e.online else "unknown",
                     "level": problem[3] if problem else None, "title": problem[1] if problem else None,
                     "hint": problem[2] if problem else None,
                     "since": (alerts.get("error:" + problem[0]) or {}).get("since") if problem else None})
    watch = [a for k, a in alerts.items() if k.startswith("watch:")]
    return {"channel": {"ok": ok, "text": how}, "online": e.online, "systems": rows,
            "other": {"code": d[0], "title": d[1], "hint": d[2], "level": d[3]} if d and not any(d[0] in c for _, _, c in SYSTEMS) else None,
            "watchdog": watch, "known_codes": len(CODES)}


@router.get("")
async def read(req: Request):
    return systems(req.app.state.engine)
