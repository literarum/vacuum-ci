"""The tests of «Полная проверка» (trials.py runs them, trialreport.py tells about them).

Every test ends in checks. The first check of a test is the one that matters: is the function there
and does it work? A check is True only when something other than Vacuum itself says so — the robot's
answer code, its state, its position, a value read back, the person."""
import asyncio
import json
import math
import time
import uuid
from datetime import datetime, timedelta

from .controls import CATALOG, DIRECT
from .providers import ProviderError
from .station import normalize
from .trials import Absent, NoMotion, Test

REST = ("idle", "docked")
RUN = ("cleaning", "servicing")
at_rest = lambda s: s.get("status") in REST
running = lambda s: s.get("status") in RUN
number = lambda v: str(v).replace(".", ",")
took = lambda sec: "через " + number(sec) + " с"

# ----------------------------------------------------------------------------------- Связь и данные


async def link_state(c):
    times = []
    for _ in range(5):
        start = time.monotonic(); await c.look(); times.append(round((time.monotonic() - start) * 1000)); await c.nap(1)
    s = c.e.state or {}; c.fact("latency_ms", times)
    c.check("Состояние приходит", c.e.online and s.get("status") not in (None, "unknown", "unavailable"), "«" + str(s.get("status")) + "», чтение " + str(min(times)) + "–" + str(max(times)) + " мс")
    c.check("Заряд известен", s.get("battery") is not None, str(s.get("battery")) + " %")
    c.check("Ответ быстрее 3 секунд", max(times) < 3000, str(max(times)) + " мс")
    if s.get("error") not in (None, "", "0", "no_error", 0): c.check("Робот не сообщает о неполадке", str(s["error"]).startswith("0"), str(s.get("error_text") or s["error"]))


async def link_truth(c):
    """Home Assistant's word against the robot's own (the cause of «не подчиняется командам» on 25.12.2026)."""
    a = await c.ask("getWorkState"); b = await c.ask("getChargeState"); s = await c.look()
    if not a or a.get("code") is None: c.check("Робот отвечает на вопрос о своём состоянии", None, "у этого подключения ответа робота не видно"); return
    c.check("Робот отвечает на вопрос о своём состоянии", a["code"] == 0, "ответ получен" if a["code"] == 0 else "код " + str(a["code"]))
    d = a.get("data") if isinstance(a.get("data"), dict) else {}
    word = {"робот": (d.get("robotState") or {}).get("state"), "станция": (d.get("stationState") or {}).get("state"), "пауза": d.get("paused"), "заряжается": ((b or {}).get("data") or {}).get("isCharging") if isinstance((b or {}).get("data"), dict) else None}
    c.fact("robot_says", word); c.fact("vacuum_shows", s.get("status")); c.fact("home_assistant_shows", s.get("ha_status") or s.get("status"))
    from .truth import judge
    real = judge(s.get("status"), {"robot": word["робот"], "station": word["станция"], "paused": word["пауза"] == 1}, {1: True, 0: False}.get(word["заряжается"]))
    c.check("Vacuum показывает то же, что говорит робот", None if real is None else real == s.get("status") or s.get("status") == "servicing" or (c.e.drive.simulated()), "робот: " + str(real or "не определено") + ", Vacuum: " + str(s.get("status")))
    if s.get("ha_status"): c.check("Home Assistant показывает то же", False, "Home Assistant застрял на «" + str(s["ha_status"]) + "», Vacuum поправил по ответу робота")


async def link_bridge(c):
    p = c.e.p
    if not hasattr(p, "bridge"): c.skip("Мост есть только у подключения через Home Assistant")
    on = await p.bridge(); new = on and await p.acts()
    c.check("Мост к роботу работает", bool(on), "ответы робота читаются" if on else "Vacuum не видит ответов робота: Home Assistant не встроенный или ещё не перезапущен")
    if on: c.check("Мост умеет передавать ответ на каждую команду", bool(new), "да" if new else "старый мост: перезапустите Vacuum вместе с Home Assistant, чтобы загрузился новый")
    c.check("События приходят сразу", bool(c.e.ha_stream_connected) if c.e.background else None, "поток событий " + ("подключён" if c.e.ha_stream_connected else "не подключён, состояние обновляется раз в 30 с"))


async def link_map(c):
    m = await c.e.refresh_map(); again = await c.e.refresh_map(); rooms = m.get("rooms") or []; names = [r.get("name") for r in rooms]
    c.check("Карта получена", not m.get("stale") and m.get("kind") not in (None, "none"), "вид «" + str(m.get("kind")) + "», комнат " + str(len(rooms)))
    c.check("Комнаты есть и названы", bool(rooms) and all(str(n or "").strip() for n in names), ", ".join(map(str, names)) or "комнат нет")
    c.check("Имена комнат не повторяются", len(set(names)) == len(names), str(len(names)) + " имён")
    c.check("Повторное чтение даёт ту же карту", m.get("revision") == again.get("revision"), "версия " + str(m.get("revision"))[:12])


async def link_picture(c):
    if not hasattr(c.e.p, "map_image"): c.skip("Это подключение не отдаёт картинку карты")
    content, mime = await c.e.p.map_image(); c.check("Картинка карты получена", bool(content), mime + ", " + number(round(len(content) / 1024, 1)) + " КБ")
    g, found, checked = await c.e.explore.look(); c.t.floor = g
    c.check("Картинка читается как карта", g.floor_m2() > 1, str(round(g.floor_m2(), 1)).replace(".", ",") + " м² пола, вид " + g.kind)
    c.check("На карте видна станция", bool(g.charger), "да" if g.charger else "станции на карте нет")
    c.fact("open_edges", len(found)); c.fact("cells", [g.w, g.h])


async def link_pose(c):
    for _ in range(3): await c.pose(); await c.nap(1)
    c.check("Робот сообщает положение", len(c.poses) == 3, str(len(c.poses)) + " ответа из 3" + (", x " + str(c.poses[-1]["x"]) + ", y " + str(c.poses[-1]["y"]) if c.poses else ""))
    if len(c.poses) > 1 and at_rest(c.e.state):
        far = max(math.dist((c.poses[0]["x"], c.poses[0]["y"]), (p["x"], p["y"])) for p in c.poses)
        c.check("Положение стоящего робота не скачет", far < 100, "разброс " + str(round(far)) + " мм")


async def link_device(c):
    if not hasattr(c.e.p, "device_info"): c.skip("Подключение не сообщает модель")
    d = await c.e.p.device_info(); c.fact("device", {k: v for k, v in d.items() if k != "name"})
    c.check("Модель и прошивка известны", bool(d.get("model") and d.get("sw_version")), str(d.get("model")) + ", прошивка " + str(d.get("sw_version")))


async def link_sensors(c):
    s = await c.e.p.sensors() if hasattr(c.e.p, "sensors") else {}
    c.fact("sensors", {k: v for k, v in s.items() if k != "ssid"})
    for k, name in (("rssi", "Уровень Wi-Fi"), ("mop_attached", "Мопы установлены")): c.check(name, (s.get(k) or {}).get("state") not in (None, "unknown", "unavailable") if k in s else None, (s.get(k) or {}).get("state") or "датчик не подключён")


async def link_logs(c):
    rows = await c.e.p.clean_logs() if hasattr(c.e.p, "clean_logs") else None
    if rows is None: c.skip("Журнал уборок ECOVACS у этого подключения недоступен")
    c.check("Журнал уборок робота читается", True, "записей: " + str(len(rows)))


async def link_layers(c):
    from .check import checked
    r = await checked(c.e); c.fact("layers", [{k: x.get(k) for k in ("id", "title", "status", "detail", "advice", "ms")} for x in r["layers"]])
    for x in r["layers"]: c.check(x["title"], {"ok": True, "fail": False}.get(x["status"]), x.get("detail") or "")

# --------------------------------------------------------------------------------- Ответы прошивки
GETTERS = {
    "getWorkState": "Чем занят робот и станция", "getChargeState": "Стоит ли на зарядке", "getBattery": "Заряд", "getError": "Код неполадки", "getCleanInfo": "Текущая уборка (старый вид)",
    "getCleanInfo_V2": "Текущая уборка", "getStationState": "Состояние станции", "getStats": "Площадь и время уборки", "getTotalStats": "Всего за всё время", "getLifeSpan": "Ресурс щёток, фильтра, мопов",
    "getNetInfo": "Сеть робота", "getOta": "Обновление прошивки", "getPos": "Положение", "getSpeed": "Мощность всасывания", "getWaterInfo": "Вода и оттирание", "getWorkMode": "Режим работы",
    "getCleanCount": "Проходы", "getWashInfo": "Мойка мопов на станции", "getDryingDuration": "Длительность сушки", "getAutoEmpty": "Автоочистка", "getCfState": "Моющее средство", "getMopExpandState": "Моп у плинтусов",
    "getCustomAreaMode": "Темп мытья", "getCarpertPressure": "Усиление на коврах", "getCarpetInfo": "Режим ковров", "getVolume": "Громкость", "getChildLock": "Детский замок", "getBreakPoint": "Продолжение после зарядки",
    "getAdvancedMode": "Расширенный режим", "getTrueDetect": "TrueDetect", "getBorderSwitch": "Обработка границ", "getBorderSpin": "Обработка краёв", "getCrossMapBorderWarning": "Предупреждение о границе карты",
    "getMoveupWarning": "Предупреждение о подъёме", "getSafeProtect": "Защитный режим", "getCleanPreference": "Настройки комнат", "getEfficiency": "Эффективность", "getSweepMode": "Только мытьё", "getCutDirection": "Направление проходов",
    "getVoiceAssistantState": "Голосовой помощник", "getMultiMapState": "Несколько карт", "getCachedMapInfo": "Карты в памяти робота", "getMajorMap": "Карта: опись", "getMapTrace": "След уборки", "getBlock": "Не беспокоить",
    "getChargeTime": "Зарядка по часам", "getAICleanItemState": "Умная уборка", "getRecognization": "Распознавание предметов", "getSwitchState": "Переключатели приложения ECOVACS", "getQuickCommand": "Сценарии ECOVACS",
    "getMapSet": "Комнаты (старый вид)", "getMapSet_V2": "Комнаты и зоны", "getMapInfo_V2": "Сведения о карте", "getSched_V2": "Расписания в роботе", "getUltrasonicState": "Датчик ковров", "getHumanoidFollow": "Следование за человеком",
}


async def firmware(c, command):
    params = {}
    if command in ("getMapSet", "getMapSet_V2", "getMapInfo_V2", "getMapTrace"):
        mid = getattr(c.t, "mid", None)
        if mid is None:
            a = await c.ask("getCachedMapInfo"); info = (a or {}).get("data") or {}; rows = info.get("info") if isinstance(info, dict) else None
            mid = c.t.mid = next((str(m.get("mid")) for m in rows or [] if isinstance(m, dict) and m.get("using") == 1), "")
        params = {"mid": mid, "type": "ar"} if command.startswith("getMapSet") else {"mid": mid} if command == "getMapInfo_V2" else {"traceStart": 0, "pointCount": 200}
    if command == "getQuickCommand": params = {"type": "1,2"}
    if command == "getLifeSpan": params = {"type": ["brush", "sideBrush", "heap", "unitCare", "roundMop"]}
    a = await c.ask(command, params); code = (a or {}).get("code"); c.fact("code", code); c.fact("answer", (a or {}).get("data")); c.fact("message", (a or {}).get("msg"))
    if code is None:
        if not c.e.firmware.can_read(): c.skip("Ответы робота у этого подключения не читаются")
        c.check("Робот ответил", None, "ответа нет — " + str((a or {}).get("msg") or "тишина")); return
    if code in (20003, 20011): raise Absent("Прошивка не знает этот запрос (ECOVACS " + str(code) + ")")
    if code == 20005: raise Absent("У робота это не настроено (ECOVACS 20005)")
    data = (a or {}).get("data"); text = json.dumps(data, ensure_ascii=False)
    c.check("Робот ответил", code == 0, "код " + str(code) + ", " + (text[:160] + ("…" if len(text) > 160 else "") if data is not None else "без данных") + ", " + str(c.commands[-1]["ms"]) + " мс")

# -------------------------------------------------------------------------------- Каждая настройка
HARD = {"active_map": "Переключение карты меняет, в каком доме робот себя считает: проверяется только чтение"}


def other(d, value):
    """A neighbouring value: enough to see the change, close enough not to surprise."""
    if d["kind"] == "switch": return not value
    if d["kind"] == "select":
        rest = [o for o in d["options"] if o != value]; at = d["options"].index(value) if value in d["options"] else 0
        return None if not rest else d["options"][at + 1] if at + 1 < len(d["options"]) else rest[-1]
    step = d.get("step") or 1; big = max(step, round((d["max"] - d["min"]) / 10 / step) * step)
    return value + big if value + big <= d["max"] else value - big if value - big >= d["min"] else None


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool): return a is b
    try: return abs(float(a) - float(b)) < 1e-6
    except (TypeError, ValueError): return str(a) == str(b)


def show(v): return "включено" if v is True else "выключено" if v is False else number(int(v)) if isinstance(v, float) and v == int(v) else number(v)


def said(how, v): return str(how) + " сообщает «" + show(v) + "»"


async def read_control(c, key):
    """(value, how it is known) — never what Vacuum itself has sent."""
    from .firmware import READ_BY
    p = c.e.p; mapping = getattr(p.controls, "mapping", {})
    if key in READ_BY and c.e.firmware.can_read():
        v = await c.e.firmware.read_value(key)
        if v is not None: return v, "робот"
    if key in mapping or p.name == "simulator" and key in CATALOG:
        try: d = p.controls.get(key); d = await d if hasattr(d, "__await__") else d
        except (ProviderError, KeyError): return None, None
        return d.get("value"), "Home Assistant" if p.name != "simulator" else "симулятор"
    return None, None


async def setting(c, key):
    ctl = c.e.p.controls; rows = {r["key"]: r for r in await ctl.list()}; d = rows.get(key)
    if not d or d.get("status") == "unavailable": c.skip("Настройка сейчас недоступна у этого подключения")
    before, how = await read_control(c, key); c.fact("before", before); c.fact("read_from", how)
    if key in HARD:
        c.check("Значение читается", before is not None, said(how, before) if before is not None else "робот его не сообщает"); c.step(HARD[key]); return
    if before is None:
        last = ctl.sent.get(key) if hasattr(ctl, "sent") else None
        if last is None: c.skip("Робот не сообщает текущее значение: изменить и честно вернуть нельзя. Поменяйте её один раз в «Пульте» — тогда проверка сможет повторить то же значение")
        r = await c.cmd("extra", {"control": key, "value": last}); c.check("Робот принял то же значение ещё раз", r["status"] in ("acknowledged", "verified"), r["detail"])
        c.check("Значение прочитано обратно", None, "робот не сообщает эту настройку"); return
    new = other(d, before)
    if new is None: c.skip("У настройки одно значение")
    c.t.remember("extra:" + key, before)
    for value, name in ((new, "Новое значение"), (before, "Прежнее значение")):
        c.step(name + ": " + show(value)); start = c.t.clock(); r = await c.cmd("extra", {"control": key, "value": value})
        if r["status"] == "rejected" and ("20003" in r["detail"] or "не поддерживает" in r["detail"]):
            c.t.forget("extra:" + key); raise Absent(r["detail"])
        c.check(name + " принято", r["status"] in ("acknowledged", "verified"), show(value) + ": " + r["detail"] if r["status"] not in ("acknowledged", "verified") else show(value))
        got = None
        for _ in range(8):
            await c.nap(1); got, how = await read_control(c, key)
            if got is not None and same(got, value): break
        c.check(name + " прочитано обратно", None if got is None else same(got, value), said(how, got) + " " + took(round((c.t.clock() - start) / c.t.pace, 1)) if got is not None and same(got, value) else "ожидали " + show(value) + ", " + (said(how, got) if got is not None else "ответа нет"))
    if c.checks[-1]["ok"]: c.t.forget("extra:" + key)
    c.checks.sort(key=lambda x: "прочитано" not in x["name"])          # what the robot keeps matters more than «принято»


async def everyday(c, action):
    """Мощность, вода, режим: through every value the robot offers, then back."""
    s = await c.look(); caps = c.e.caps or {}
    if action not in caps: c.skip("У этого подключения такой настройки нет")
    values = {"power": s.get("power_options") or ["quiet", "standard", "strong", "max"], "water": [1, 2, 3, 4], "mode": s.get("mode_options") or [0, 1, 2, 3]}[action]
    before = s.get(action); c.fact("before", before); c.fact("values", values)
    if before is None or before not in values:
        c.skip("Текущее значение неизвестно (" + str(before) + "): менять не стану, вернуть было бы нечего")
    c.t.remember(action, before); good = 0; order = [v for v in values if v != before] + [before]
    for v in order:
        c.step("Значение " + str(v)); r = await c.cmd(action, {"value": v})
        ok, sec = await c.until(lambda s: s.get(action) == v, 12)
        good += ok
        c.check("Значение " + str(v), ok if r["status"] in ("acknowledged", "verified") else False, ("подтверждено " + took(sec) if ok else r["detail"] if r["status"] not in ("acknowledged", "verified") else "робот сообщает " + str((c.e.state or {}).get(action))))
    if c.checks[-1]["ok"]: c.t.forget(action)
    c.fact("confirmed", str(good) + " из " + str(len(order)))
    c.checks.insert(0, {"name": "Все значения подтверждены", "ok": good == len(order), "detail": str(good) + " из " + str(len(order))})

# ------------------------------------------------------------------------------------ Голос робота


async def locate(c):
    r = await c.cmd("locate"); c.check("Робот принял команду", r["status"] in ("acknowledged", "verified"), r["detail"])
    a = r.get("answer") or {}
    if a: c.check("Ответ робота", a.get("code") == 0, "код " + str(a.get("code")))
    heard = await c.question("Робот подал голос?"); c.check("Вы слышали робота", heard, {True: "да", False: "нет", None: "вопрос остался без ответа"}[heard])

# -------------------------------------------------------------------------------- Уборка и движение


async def floor_square(c, side=1000):
    """A free square near the station, on the robot's own map; None without a readable map."""
    from .explore import MapFormat, clearance, reachable
    try: g, _, _ = await c.e.explore.look()
    except MapFormat as exc: c.skip("Карту не прочитать, а без неё не выбрать свободное место: " + str(exc))
    dist = clearance(g); reach = reachable(g, dist); at = g.charger or g.robot
    if not reach or not at: c.skip("На карте не видно ни станции, ни робота: безопасное место не выбрать")
    home = g.to_mm(*at)
    for free in (13, 10, 7):
        best = None
        for j in range(g.h):
            for i in range(g.w):
                k = j * g.w + i
                if reach[k] and dist[k] >= free:
                    x, y = g.cell_mm(i, j); far = math.dist((x, y), home)
                    if far >= 1300 and (best is None or far < best[0]): best = (far, x, y)
        if best:
            half = side // 2; rect = [round(best[1]) - half, round(best[2]) - half, round(best[1]) + half, round(best[2]) + half]
            c.fact("place", {"rect": rect, "from_station_mm": round(best[0])}); return rect
    c.skip("Рядом со станцией нет свободного квадрата 1 × 1 м")


def inside(rect, p, slack=350): return rect[0] - slack <= p["x"] <= rect[2] + slack and rect[1] - slack <= p["y"] <= rect[3] + slack


async def begin(c, action, args, what, limit=240):
    """Start something and see it really begin. Ends the test when it does not."""
    c.step(what); r = await c.cmd(action, args)
    if r["status"] not in ("acknowledged", "verified"):
        c.check("Робот начал: " + what, False, r["detail"]); return False
    ok, sec = await c.until(running, limit); c.check("Робот начал: " + what, ok, "начал " + took(sec) if ok else "за " + str(round(sec)) + " с не начал, состояние «" + str((c.e.state or {}).get("status")) + "»")
    if (c.e.state or {}).get("status") == "error": raise NoMotion("Робот сообщил о неполадке: " + str(c.e.state.get("error_text") or c.e.state.get("error")))
    return ok


async def halt(c, name="Робот остановился по «Стоп»", limit=60):
    r = await c.cmd("stop"); ok, sec = await c.until(at_rest, limit)
    c.check(name, ok, "остановился " + took(sec) if ok else r["detail"] + "; состояние «" + str((c.e.state or {}).get("status")) + "»"); return ok


async def go_home(c, limit=420):
    if (c.e.state or {}).get("status") == "docked": return True
    r = await c.cmd("dock"); left, first = await c.until(lambda s: s.get("status") in ("returning", "docked"), 40)
    c.check("Поехал на станцию", left, took(first) if left else r["detail"])
    ok, sec = await c.until(lambda s: s.get("status") == "docked", limit, every=3); c.check("Встал на станцию", ok, took(round(first + sec)) if ok else "за " + str(limit // 60) + " мин не доехал"); return ok


async def stands(c, seconds=6):
    """Two positions a few seconds apart: a robot that says «стою» must stand."""
    a = await c.pose(); await c.nap(seconds); b = await c.pose()
    if not a or not b: return None
    c.fact("rolled_mm", round(math.dist((a["x"], a["y"]), (b["x"], b["y"])))); return math.dist((a["x"], a["y"]), (b["x"], b["y"])) < 80


async def reaches(c, rect, seconds=150):
    """Does the robot come into the square? None when it gives no position."""
    end = c.t.clock() + seconds * c.t.pace; seen = False
    while c.t.clock() < end:
        s = await c.look(); p = await c.pose(); seen = seen or bool(p)
        if p and inside(rect, p): return True
        if not running(s) and c.ago() > 5: break
        await c.nap(3)
    return False if seen else None


async def motion_prepare(c):
    """Dry and quiet: the trips are about obeying, not about washing the floor."""
    s = await c.look(); caps = c.e.caps or {}; from_mode = None
    if "mode" in caps:
        from_mode = s.get("mode")
        if from_mode is None: from_mode = {"both": 0, "vacuum": 1, "mop": 2, "vacuum_then_mop": 3}.get(await c.e.firmware.read_value("work_mode"))
        if from_mode is not None and from_mode != 1:
            c.t.remember("mode", from_mode); r = await c.cmd("mode", {"value": 1}); c.check("Режим «только пылесос»", r["status"] in ("acknowledged", "verified"), r["detail"])
        else: c.check("Режим «только пылесос»", True if from_mode == 1 else None, "уже включён" if from_mode == 1 else "робот не сообщает режим — оставлен как есть")
    if "power" in caps and s.get("power"):
        from .autotune import pick_power
        quiet = pick_power("quiet", s.get("power_options") or ["quiet"])
        if quiet != s["power"]: c.t.remember("power", s["power"]); r = await c.cmd("power", {"value": quiet}); c.check("Тихая мощность", r["status"] in ("acknowledged", "verified"), r["detail"])
        else: c.check("Тихая мощность", True, "уже включена")


async def motion_zone(c):
    if "zone" not in (c.e.caps or {}): c.skip("Уборки зоны у этого подключения нет")
    rect = await floor_square(c)
    if not await begin(c, "zone", {"rect": rect, "count": 1}, "уборка зоны 1 × 1 м"): return
    got = await reaches(c, rect); c.check("Робот приехал именно в эту зону", got, {True: "положение внутри квадрата", False: "в квадрате его не видели", None: "робот не сообщил положение"}[got])


async def motion_pause(c):
    s = await c.look()
    if not running(s) and not await begin(c, "zone", {"rect": await floor_square(c), "count": 2}, "уборка зоны"): return
    ok, _ = await c.until(lambda s: s.get("status") == "cleaning", 120)
    if not ok: c.skip("Робот уже закончил зону или занят на станции: паузу поставить не на чем")
    r = await c.cmd("pause"); ok, sec = await c.until(lambda s: s.get("status") == "paused", 45); c.check("Пауза", ok, took(sec) if ok else r["detail"])
    c.checks.sort(key=lambda x: x["name"] != "Пауза")
    if ok: still = await stands(c); c.check("На паузе робот стоит", still, "сдвиг " + str(c.facts.get("rolled_mm")) + " мм" if still is not None else "робот не сообщил положение")


async def motion_resume(c):
    s = await c.look()
    if s.get("status") != "paused": c.skip("Робот не на паузе — продолжать нечего")
    r = await c.cmd("resume"); ok, sec = await c.until(lambda s: s.get("status") in RUN, 60); c.check("Уборка продолжилась", ok, took(sec) if ok else r["detail"])


async def motion_stop(c):
    s = await c.look()
    if not running(s) and not await begin(c, "zone", {"rect": await floor_square(c), "count": 2}, "уборка зоны"): return
    if await halt(c):
        still = await stands(c); c.check("После «Стоп» робот стоит", still, "сдвиг " + str(c.facts.get("rolled_mm")) + " мм" if still is not None else "робот не сообщил положение")
        await c.nap(20); s = await c.look(); c.check("Через 20 с состояние то же", at_rest(s), "«" + str(s.get("status")) + "»" + (" (Home Assistant: «" + s["ha_status"] + "»)" if s.get("ha_status") else ""))
    c.checks.sort(key=lambda x: not x["name"].startswith("Робот остановился"))


async def motion_again(c):
    """The first complaint of the owner: after «Стоп» nothing could be started."""
    rect = await floor_square(c)
    if await begin(c, "zone", {"rect": rect, "count": 1}, "новая уборка сразу после «Стоп»"): await halt(c)


async def motion_cancel_dock(c):
    s = await c.look()
    if s.get("status") == "docked" and (not await begin(c, "zone", {"rect": await floor_square(c), "count": 1}, "уборка зоны") or await reaches(c, c.facts["place"]["rect"], 90) is False or not await halt(c)): return
    went = c.ago(); r = await c.cmd("dock"); ok, sec = await c.until(lambda s: s.get("status") in ("returning", "docked"), 40)
    if not ok: c.check("Возврат начался", False, r["detail"]); return
    if (c.e.state or {}).get("status") == "docked": c.skip("Робот доехал до станции раньше, чем возврат удалось отменить")
    # The cancel comes first and at once: from a square next to the station the way home takes seconds.
    late = "Робот доехал до станции раньше, чем возврат удалось отменить"
    r = await c.cmd("cancel_dock"); ok, sec = await c.until(lambda s: s.get("status") in ("idle", "docked"), 45)
    if any(x["status"] == "docked" and x["t"] >= went for x in c.states): c.skip(late)
    c.check("Возврат отменён", ok, took(sec) if ok else r["detail"] + "; состояние «" + str((c.e.state or {}).get("status")) + "»")
    await c.nap(15); s = await c.look(); c.check("Состояние не застряло на «возвращается»", s.get("status") == "idle", "«" + str(s.get("status")) + "»" + (" (Home Assistant: «" + s["ha_status"] + "»)" if s.get("ha_status") else ""))
    if s.get("status") != "idle": return
    await c.cmd("dock"); left, _ = await c.until(lambda s: s.get("status") in ("returning", "docked"), 40)
    again = await c.cmd("zone", {"rect": await floor_square(c), "count": 1})
    if again["status"] == "refused": c.check("Запуск во время возврата объяснён словами", "станци" in again["detail"], again["detail"])
    else: await halt(c)               # it was home already, and a start from the station is right


async def motion_dock(c):
    s = await c.look()
    if s.get("status") == "docked": c.skip("Робот уже на станции")
    await go_home(c)
    a = await c.ask("getChargeState"); d = (a or {}).get("data")
    if isinstance(d, dict) and "isCharging" in d: c.check("Робот заряжается", d["isCharging"] == 1, "да" if d["isCharging"] == 1 else "нет")


def smallest(c):
    from .sensing import rooms_mm
    rooms = (c.e.map_data or {}).get("rooms") or []; shapes = {rid: poly for rid, _, poly in rooms_mm(c.e)[0]}
    area = lambda p: abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(p, p[1:] + p[:1]))) / 2e6
    rows = [r for r in rooms if r.get("cleanable", True)]
    return min(rows, key=lambda r: area(shapes[str(r["id"])]) if str(r["id"]) in shapes else 1e6) if rows else None, shapes


async def motion_room(c):
    m = await c.e.refresh_map()
    if "rooms" not in (c.e.caps or {}): c.skip("Уборки по комнатам у этого подключения нет")
    room, shapes = smallest(c)
    if not room: c.skip("На карте нет комнат")
    c.fact("room", room["id"])
    if not await begin(c, "rooms", {"rooms": [str(room["id"])], "revision": m.get("revision")}, "комната «" + str(room.get("name")) + "»"): return
    poly = shapes.get(str(room["id"])); got = None
    if poly:
        from .sensing import _inside
        end = c.t.clock() + 180 * c.t.pace; got = False if c.poses else None
        while c.t.clock() < end and running(await c.look()):
            p = await c.pose(); got = got or (False if p else None)
            if p and _inside((p["x"], p["y"]), poly): got = True; break
            await c.nap(3)
    if got is None: got = await c.question("Робот поехал убирать комнату «" + str(room.get("name")) + "»?")
    c.check("Робот приехал в эту комнату", got, {True: "да", False: "нет", None: "контура комнаты или положения нет — не доказать"}[got]); await halt(c)


async def motion_spot(c):
    if "spot" not in (c.e.caps or {}): c.skip("Уборки пятна у этого подключения нет")
    here = await c.pose()
    if (c.e.state or {}).get("status") == "docked": c.step("Робот на станции: пятно вокруг неё")
    if not await begin(c, "spot", {}, "пятно вокруг робота"): return
    await c.nap(15); p = await c.pose()
    c.check("Робот остаётся рядом", None if not here or not p else math.dist((here["x"], here["y"]), (p["x"], p["y"])) < 1800, "" if not here or not p else str(round(math.dist((here["x"], here["y"]), (p["x"], p["y"])))) + " мм от начала"); await halt(c)


async def motion_start(c):
    if not await begin(c, "start", {}, "уборка всего дома"): return
    await c.nap(20); s = await c.look(); c.check("Через 20 с робот всё ещё убирает", running(s), "«" + str(s.get("status")) + "»"); await halt(c)


async def motion_home(c): await motion_dock(c)

# ------------------------------------------------------------------------------------ Серии команд


async def series_settings(c):
    s = await c.look(); values = s.get("power_options") or ["quiet", "standard", "strong", "max"]; before = s.get("power")
    if "power" not in (c.e.caps or {}) or before not in values or len(values) < 2: c.skip("Мощность у этого подключения не меняется")
    c.t.remember("power", before); wave = (values * 4)[:9] + [before]; rows = [await c.cmd("power", {"value": v}) for v in wave]
    good = sum(r["status"] in ("acknowledged", "verified") for r in rows)
    c.check("Все 10 команд подряд приняты", good == len(rows), str(good) + " из " + str(len(rows)) + ", в среднем " + str(round(sum(r["ms"] for r in rows) / len(rows))) + " мс")
    ok, sec = await c.until(lambda s: s.get("power") == before, 15); c.check("Осталось последнее значение", ok, str(before) + ", " + took(sec))
    if ok: c.t.forget("power")


async def series_once(c):
    """The same press delivered twice (a lost answer, a double click) must act once."""
    s = await c.look(); before = s.get("power")
    if "power" not in (c.e.caps or {}) or not before: c.skip("Проверять не на чем: мощность не меняется")
    key = "trial-once-" + uuid.uuid4().hex[:12]; a = await c.cmd("power", {"value": before}, key=key); n = len(c.e.trace.rows(since=c.began)); b = await c.cmd("power", {"value": before}, key=key)
    c.check("Повтор с тем же ключом не ушёл роботу второй раз", a["detail"] == b["detail"] and not [r for r in c.e.trace.rows(since=c.began)[n:] if r["kind"] == "command" and r["status"] == "sent"], a["status"] + " → " + b["status"])


async def series_race(c):
    """Two starts at the same moment: one of them must win, the robot must get one."""
    rect = await floor_square(c); a, b = await asyncio.gather(c.cmd("zone", {"rect": rect, "count": 1}), c.cmd("zone", {"rect": rect, "count": 1}))
    won = sum(r["status"] in ("acknowledged", "verified") for r in (a, b)); lost = next((r for r in (a, b) if r["status"] == "refused"), None)
    c.check("Из двух одновременных запусков прошёл один", won == 1, "принято " + str(won)); c.check("Второй получил понятный отказ", bool(lost), lost["detail"] if lost else "")
    await c.until(running, 240)


async def series_pause(c):
    if not running(await c.look()) and not await begin(c, "zone", {"rect": await floor_square(c, 1200), "count": 4}, "уборка зоны"): return
    good = 0; waits = []
    for i in range(3):
        ok, _ = await c.until(lambda s: s.get("status") == "cleaning", 90)
        if not ok: break
        await c.cmd("pause"); a, t1 = await c.until(lambda s: s.get("status") == "paused", 40)
        if not a: break
        await c.cmd("resume"); b, t2 = await c.until(running, 60); waits.append([t1, t2])
        if not b: break
        good += 1
    c.fact("seconds", waits); c.check("Пауза и продолжение три раза подряд", good == 3, str(good) + " из 3" + (", дольше всего " + str(max(max(w) for w in waits)).replace(".", ",") + " с" if waits else ""))
    c.checks.sort(key=lambda x: not x["name"].startswith("Пауза и"))


async def series_stop(c):
    if not running(await c.look()) and not await begin(c, "zone", {"rect": await floor_square(c), "count": 2}, "уборка зоны"): return
    a = await c.cmd("stop"); b = await c.cmd("stop"); ok, sec = await c.until(at_rest, 60)
    c.check("Двойной «Стоп» останавливает", ok, took(sec)); c.check("Второй «Стоп» не считается ошибкой", b["status"] in ("acknowledged", "verified", "refused"), a["status"] + ", " + b["status"] + (": " + b["detail"] if b["status"] == "refused" else ""))
    c.checks.sort(key=lambda x: not x["name"].startswith("Двойной"))


async def series_chain(c):
    """start → stop → start → stop → dock with no pause between a result and the next command."""
    rect = await floor_square(c); done = 0; plan = [("zone", {"rect": rect, "count": 1}, running, 240), ("stop", {}, at_rest, 60), ("zone", {"rect": rect, "count": 1}, running, 240), ("stop", {}, at_rest, 60), ("dock", {}, lambda s: s.get("status") in ("returning", "docked"), 60)]
    for i, (action, args, want, limit) in enumerate(plan):
        r = await c.cmd(action, args); ok, sec = await c.until(want, limit); c.check("Шаг " + str(i + 1) + ": " + {"zone": "запуск", "stop": "стоп", "dock": "на станцию"}[action], ok and r["status"] != "refused", took(sec) if ok and r["status"] != "refused" else r["detail"])
        if not ok or r["status"] == "refused": break
        done += 1
    c.checks.insert(0, {"name": "Вся цепочка из 5 команд выполнена", "ok": done == 5, "detail": str(done) + " из 5"})
    await c.until(lambda s: s.get("status") == "docked", 420, every=3)

# ------------------------------------------------------------------------------- Ручное управление


async def drive(c, direction, name):
    from fastapi import HTTPException
    from .drive import Pulse
    d = c.e.drive
    if not d.supported(): c.skip("Ручного управления у этого подключения нет")
    if (c.e.state or {}).get("status") == "docked" and direction != "forward": c.skip("Робот стоит на станции: поворачивать и пятиться здесь нельзя")
    a = await c.pose(); seq = 0
    try:
        async with c.e.lock: lease = (await d.arm())["lease"]
    except HTTPException as exc: c.check("Управление включилось", False, str(exc.detail)); return
    c.step(name); end = c.t.clock() + 2.4 * max(c.t.pace, 0.2)
    try:
        while c.t.clock() < end:
            seq += 1
            async with c.e.lock: await d.pulse(Pulse(lease=lease, seq=seq, direction=direction, speed=60, duration_ms=400))
            await asyncio.sleep(0.2)
    except HTTPException as exc: c.check("Команды движения приняты", False, str(exc.detail)); return
    finally: d.release()
    await c.nap(2.5); b = await c.pose(); c.commands.append({"t": c.ago(), "action": "move " + direction, "args": {"pulses": seq}, "status": "sent", "detail": d.error or "", "answer": None, "ms": None})
    if d.error: c.check("Робот слушается пульта", False, d.error); return
    if not a or not b: c.check("Робот слушается пульта", await c.question("Робот сделал: " + name.lower() + "?"), "положение робота неизвестно"); return
    moved = math.dist((a["x"], a["y"]), (b["x"], b["y"])); turned = None
    if isinstance(a.get("a") or a.get("heading"), (int, float)) or isinstance(b.get("a"), (int, float)): turned = abs(((b.get("a") or 0) - (a.get("a") or 0) + 180) % 360 - 180)
    c.fact("moved_mm", round(moved)); c.fact("turned_deg", None if turned is None else round(turned))
    if direction in ("forward", "backward"): c.check("Робот проехал", moved > 60, str(round(moved)) + " мм")
    else: c.check("Робот повернулся", None if turned is None else turned > 8, "угол неизвестен" if turned is None else str(round(turned)) + "°")
    c.check("После отпускания робот стоит", await stands(c, 3), "сдвиг " + str(c.facts.get("rolled_mm")) + " мм")


async def drive_raw(c):
    """What the firmware itself says to a move command (it is sent as «stop»: nothing moves)."""
    a = await c.ask("move", {"act": "stop"}); code = (a or {}).get("code")
    if code is None: c.check("Прошивка знает команду движения", None, "ответа не видно"); return
    if code == 20003: raise Absent("Прошивка не принимает команду движения через облако (ECOVACS 20003)")
    c.check("Прошивка знает команду движения", code == 0, "код " + str(code))

# ----------------------------------------------------------------------- Уборки, планы и расписания


async def follow(c, find, name, finish=False, limit=300):
    """A job Vacuum runs by itself: did the robot begin, and (when asked) did the job end well?"""
    ok, sec = await c.until(running, limit); c.check("Робот начал: " + name, ok, took(sec) if ok else str((find() or {}).get("detail") or (c.e.state or {}).get("status")))
    if not ok or not finish: return ok
    ok, sec = await c.until(lambda s: (find() or {}).get("status") not in ("queued", "waiting"), 900, every=3); row = find() or {}
    c.check("Уборка дошла до конца", row.get("status") == "completed", str(row.get("status")) + ", " + str(row.get("detail") or "") + ", " + took(round(sec))); return ok


def runs(c, id): return lambda: next(iter(c.e.db.rows("SELECT status,detail FROM workflow_runs WHERE id=?", (id,))), None)


async def tidy(c, id):
    row = runs(c, id)()
    if row and row["status"] in ("queued", "waiting"): await c.call("POST", "/api/workflow-runs/" + id + "/cancel")
    if running(await c.look()) or (c.e.state or {}).get("status") == "paused": await c.cmd("stop"); await c.until(at_rest, 60)


async def work_recipe(c):
    rect = await floor_square(c); c.t.lending = True; id = "trialrecipe" + uuid.uuid4().hex[:10]
    r = await c.call("POST", "/api/recipes", {"name": "Проверка Vacuum", "zones": [{"name": "Проверка", "rect": rect}], "how": {"passes": 1}})
    rid = r.json()["id"] if r is not None and r.status_code == 200 else None
    c.check("Уборка сохранена", bool(rid), c.requests[-1]["problem"] or "")
    if not rid: return
    try:
        r = await c.call("POST", "/api/recipes/" + rid + "/start", {"key": id})
        if r is None or r.status_code != 200: c.check("Уборка запущена", False, c.requests[-1]["problem"]); return
        await follow(c, runs(c, id), "сохранённая уборка", finish=True)
    finally:
        await tidy(c, id); await c.call("DELETE", "/api/recipes/" + rid)
    c.checks.sort(key=lambda x: x["name"] != "Уборка дошла до конца")


async def work_program(c):
    await c.e.refresh_map(); room, _ = smallest(c); c.t.lending = True; id = "trialprogram" + uuid.uuid4().hex[:10]
    if not room: c.skip("Программа убирает комнаты, а комнат на карте нет")
    r = await c.call("POST", "/api/workflows", {"name": "Проверка Vacuum", "steps": [{"rooms": [str(room["id"])], "mode": 1, "passes": 1}]})
    wid = r.json().get("id") if r is not None and r.status_code == 200 else None
    if not wid: c.check("Программа сохранена", False, c.requests[-1]["problem"]); return
    try:
        r = await c.call("POST", "/api/workflows/" + wid + "/start", {"key": id})
        if r is None or r.status_code != 200: c.check("Программа запущена", False, c.requests[-1]["problem"]); return
        await follow(c, runs(c, id), "программа"); await c.nap(5); r = await c.call("POST", "/api/workflow-runs/" + id + "/cancel"); c.check("Программа отменяется", r is not None and r.status_code == 200, c.requests[-1]["problem"] or "")
    finally: await tidy(c, id); await c.call("DELETE", "/api/workflows/" + wid)


async def work_schedule(c):
    """A schedule for the next minute must fire by itself."""
    from . import quiet
    if not c.e.background and c.t.pace == 1: c.skip("Планировщик в этом запуске Vacuum выключен")
    if quiet.active(c.e.db): c.skip("Тихие часы: расписания сейчас не срабатывают по вашей настройке")
    at = (datetime.now().astimezone() + timedelta(seconds=LEAD)).strftime("%H:%M"); zone = _zone(c)
    if zone == "UTC": from datetime import timezone; at = (datetime.now(timezone.utc) + timedelta(seconds=LEAD)).strftime("%H:%M")
    r = await c.call("POST", "/api/schedules", {"name": "Проверка Vacuum", "at": at, "min_battery": 20, "enabled": False, "timezone": zone}); sid = next((x["id"] for x in c.e.db.schedules() if x["name"] == "Проверка Vacuum"), None)
    if not sid: c.check("Расписание сохранено", False, c.requests[-1]["problem"] if r is not None else "нет ответа"); return
    c.t.lent = {"schedule:" + sid}; c.t.lending = True
    try:
        await c.call("PATCH", "/api/schedules/" + sid, {"enabled": True}); c.step("Жду " + at); ok, sec = await c.until(running, 300); why = c.e.db.rows("SELECT data FROM events WHERE kind='schedule' ORDER BY id DESC LIMIT 1")
        c.check("Расписание само запустило уборку", ok, took(sec) if ok else (str(json.loads(why[0]["data"]).get("result")) if why else "не сработало"))
    finally: await c.call("DELETE", "/api/schedules/" + sid)
    if ok: await halt(c)


def _zone(c):
    import os
    rows = c.e.db.schedules(); name = next((r["timezone"] for r in rows if r["timezone"] != "UTC"), None) or os.getenv("TZ") or getattr(datetime.now().astimezone().tzinfo, "key", None)
    if not name:
        from . import quiet
        name = quiet.settings(c.e.db).timezone
    try:
        from zoneinfo import ZoneInfo
        now = datetime.now().astimezone(); return name if datetime.now(ZoneInfo(name)).utcoffset() == now.utcoffset() else "UTC"
    except Exception: return "UTC"

# ----------------------------------------------------------------------------------------- Станция
STATION = {"empty": ("Станция опустошила контейнер?", ("emptying", "goEmptying")), "wash": ("Станция промыла мопы?", ("washing", "goWashing", "dewatering", "spinDrying", "drying")), "dry": ("Сушка мопов включилась?", ("drying", "goDrying", "spinDrying"))}


async def station_word(c):
    """The station's state by its sensor or by the robot's own answer."""
    s = (c.e.state or {}).get("station")
    if s: return normalize(s)
    a = await c.ask("getWorkState"); d = (a or {}).get("data"); return normalize((d.get("stationState") or {}).get("state")) if isinstance(d, dict) else None


async def station(c, action):
    caps = c.e.caps or {}
    if action not in caps: c.skip("Этой операции у подключения нет")
    if (c.e.state or {}).get("status") != "docked" and not await go_home(c): return
    c.checks.clear(); await c.until(lambda s: not c.e.station.occupied(), 300, every=3)
    await c.look()
    if action == "dry" and await station_word(c) in ("drying", "spinDrying"):
        c.step("Мопы уже сохнут: останавливаю, чтобы включить самому"); await c.call("POST", "/api/robot/station/stop"); await c.nap(5); await c.look()
    r = await c.cmd(action)
    if r["status"] == "refused" or r["status"] == "rejected": c.check("Станция приняла команду", False, r["detail"]); return
    question, want = STATION[action]; seen = None; start = c.t.clock()
    while c.t.clock() - start < 60 * c.t.pace:
        await c.look(); seen = await station_word(c)
        if seen in want: break
        await c.nap(2)
    began = seen in want; c.check("Станция начала", True if began else None if seen in (None, "unknown") else False, "«" + str(seen) + "» " + took(round((c.t.clock() - start) / c.t.pace, 1)) if began else "станция сообщает «" + str(seen) + "»")
    if not began or c.t.run["beside"]:
        said = await c.question(question); c.check("Вы видели это сами", said, {True: "да", False: "нет", None: "без ответа"}[said])
        if said and not began: c.checks[0]["ok"] = True
    if action == "dry" or not began: return
    end = c.t.clock() + 420 * c.t.pace
    while c.t.clock() < end:
        await c.look(); now = await station_word(c)
        if now == "idle" or (action == "wash" and now in ("drying", "spinDrying")): c.check("Станция закончила", True, took(round((c.t.clock() - start) / c.t.pace))); return
        await c.nap(4)
    c.check("Станция закончила", False, "за 7 минут не закончила")


async def station_stop(c):
    await c.look(); now = await station_word(c)
    if now not in ("drying", "spinDrying", "washing"):
        if "dry" not in (c.e.caps or {}): c.skip("Станция сейчас ничего не делает")
        await c.cmd("dry"); await c.nap(8); await c.look(); now = await station_word(c)
        if now not in ("drying", "spinDrying"): c.skip("Сушка не началась — останавливать нечего")
    r = await c.call("POST", "/api/robot/station/stop"); c.check("Команда принята", r is not None and r.status_code == 200, c.requests[-1]["problem"] or "")
    start = c.t.clock()
    while c.t.clock() - start < 60 * c.t.pace:
        await c.look(); now = await station_word(c)
        if now == "idle": break
        await c.nap(2)
    c.checks.insert(0, {"name": "Станция остановилась", "ok": now == "idle" if now not in (None, "unknown") else None, "detail": "«" + str(now) + "» " + took(round((c.t.clock() - start) / c.t.pace, 1))})


async def station_interrupt(c):
    """Mops dry for hours; a clean must not wait for that (until v0.56 it was refused)."""
    if "dry" not in (c.e.caps or {}): c.skip("Сушки у подключения нет")
    rect = await floor_square(c); r = await c.cmd("dry"); await c.nap(8); await c.look()
    if await station_word(c) not in ("drying", "spinDrying"): c.skip("Сушка не началась: " + r["detail"])
    await begin(c, "zone", {"rect": rect, "count": 1}, "уборка во время сушки мопов"); await halt(c); await go_home(c)

# ------------------------------------------------------------------------------- Функции приложения
LEAD = 70        # seconds from now to the minute a test schedule is set for
# Reads that must not be made by a check, and why.
NOT_READ = {"/api/state/stream": "бесконечный поток", "/api/setup/ha-callback": "страница входа в чужой Home Assistant", "/api/setup/ha-login": "открывает вход в Home Assistant", "/api/setup/ha-login/status": "нужен адрес чужого Home Assistant", "/api/system/backup": "выгружает всю базу",
            "/api/trials/archive": "сам архив", "/api/setup/local-ha/login": "показывает пароль встроенного Home Assistant", "/api/history.csv": "та же история, что и /api/history"}
# Writes no check may make, and why; everything else that writes is called by a test below or by a command.
NOT_WRITTEN = {"/api/system/restore": "заменяет всю базу", "/api/update/install": "обновляет приложение", "/api/update/rollback": "откатывает приложение", "/api/setup/apply": "меняет подключение", "/api/login": "нужен ваш пароль",
               "/api/logout": "завершил бы ваш вход", "/api/sessions/revoke": "отключил бы ваши устройства", "/api/setup/local-ha/quit": "выключил бы Vacuum", "/api/setup/password/reset": "меняет пароль", "/api/setup/password/request": "создаёт код сброса пароля",
               "/api/explore/start": "разведка меняет карту и длится часами", "/api/robot/floors": "переключает карту робота", "/api/lan": "открывает доступ из сети", "/api/chassis/care/{part}": "отмечает обслуживание, которого не было",
               "/api/station/maintenance/{task}": "отмечает обслуживание, которого не было", "/api/firmware/scenario": "запускает ваш сценарий ECOVACS"}


def routes(app):
    def walk(rs):
        for r in rs:
            inner = getattr(r, "original_router", None)
            if inner is not None: yield from walk(inner.routes)
            elif getattr(r, "methods", None): yield from ((m, r.path) for m in r.methods if m != "HEAD")
    return sorted({(m, p) for m, p in walk(app.routes) if p.startswith("/api/")}, key=lambda x: (x[1], x[0]))


async def app_get(c, path):
    r = await c.call("GET", path, want=(200, 204)); row = c.requests[-1]; ok = r is not None and row["wanted"]
    if r is not None and r.status_code in (400, 404, 409, 422, 503) and any("а" <= ch <= "я" for ch in str(row["problem"]).lower()): c.skip("Vacuum отвечает: " + str(row["problem"]))
    c.check("Раздел отвечает", ok, str(row["status"]) + ", " + str(row["ms"]) + " мс, " + str(row["bytes"]) + " Б" + (", " + str(row["problem"]) if row["problem"] else ""))
    if ok: c.check("Быстрее 5 секунд", row["ms"] < 5000, str(row["ms"]) + " мс")


NAME = "Проверка Vacuum"


async def roundtrip(c, base, body, change=None, id_of=None, drop=None, method="PUT"):
    """Create, find in the list, change, delete, see it gone."""
    r = await c.call("POST", base, body)
    if r is None or r.status_code != 200: c.check("Создаётся", False, c.requests[-1]["problem"]); return None
    made = r.json() if r.content else {}; id = made.get("id") if isinstance(made, dict) else None
    listed = await c.call("GET", base); rows = listed.json() if listed is not None and listed.status_code == 200 else []
    if isinstance(rows, dict): rows = next((v for v in rows.values() if isinstance(v, list)), [])
    text = json.dumps(rows, ensure_ascii=False); found = NAME in text
    if id is None and id_of: id = id_of(rows)
    c.check("Создаётся и видно в списке", found, "" if found else "в списке нет")
    if change is not None and id:
        row = next((x for x in rows if isinstance(x, dict) and x.get("id") == id), {})
        await c.call(method, base + "/" + str(id), change(row) if callable(change) else change); c.check("Изменяется", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")
    if id:
        await c.call("DELETE", base + "/" + str(id)); gone = await c.call("GET", base); c.check("Удаляется", c.requests[-2]["wanted"] and NAME not in gone.text, c.requests[-2]["problem"] or "")
    elif drop: await drop(rows)
    return id


async def app_recipe(c): await roundtrip(c, "/api/recipes", {"name": NAME, "whole": True}, {"name": NAME, "whole": True, "how": {"passes": 2}})


async def app_recipe_preview(c):
    r = await c.call("POST", "/api/recipes/preview", {"name": NAME, "whole": True, "then": ["wash", "dry"]}); d = r.json() if r is not None and r.status_code == 200 else {}
    c.check("Предпросмотр уборки", len(d.get("steps") or []) == 3 and d.get("dispatch") is False, str(len(d.get("steps") or [])) + " шага, роботу ничего не послано")


async def app_plan(c):
    body = {"name": NAME, "when": {"kind": "time", "at": "03:33"}, "action": "notify", "enabled": False}; await roundtrip(c, "/api/plans", body, {**body, "when": {"kind": "time", "at": "03:34"}})


async def app_schedule(c):
    body = {"name": NAME, "at": "03:33", "enabled": False}; await roundtrip(c, "/api/schedules", body, {"enabled": False}, method="PATCH")


async def app_preset(c): await roundtrip(c, "/api/presets", {"name": NAME, "rooms": [], "mode": 1})
async def app_workflow(c):
    room, _ = smallest(c)
    if not room: c.skip("Программа собирается из комнат, а комнат на карте нет")
    await roundtrip(c, "/api/workflows", {"name": NAME, "steps": [{"rooms": [str(room["id"])], "mode": 1, "passes": 1}]})


async def app_program(c):
    room, _ = smallest(c)
    if not room: c.skip("Программа собирается из комнат, а комнат на карте нет")
    body = {"name": NAME, "blocks": [{"kind": "clean", "rooms": [str(room["id"])], "mode": 1, "passes": 1}, {"kind": "wait", "seconds": 5}, {"kind": "station", "action": "empty"}]}
    await c.call("POST", "/api/automation/programs/preview", body); c.check("Программа с условиями проверяется", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")
    await roundtrip(c, "/api/automation/programs", body)


async def app_rule(c):
    body = {"name": NAME, "at": "03:33", "enabled": False}; await c.call("POST", "/api/automation/preview", body); c.check("Правило проверяется вхолостую", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")
    await roundtrip(c, "/api/automation/rules", body, lambda row: {"rule": {**body, "at": "03:34"}, "revision": row.get("revision")})


async def app_note(c):
    async def drop(rows):
        id = next((x["id"] for x in rows if x.get("text") == NAME), None); await c.call("DELETE", "/api/maintenance/" + str(id)); c.check("Удаляется", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")
    await roundtrip(c, "/api/maintenance", {"text": NAME}, id_of=lambda rows: None, drop=drop)


async def app_hook(c):
    r = await c.call("POST", "/api/hooks", {"name": NAME, "action": "stop"}); id = r.json().get("id") if r is not None and r.status_code == 200 else None
    c.check("Внешний адрес создаётся", bool(id), c.requests[-1]["problem"] or "")
    if id:
        await c.call("PUT", "/api/hooks/" + id, {"enabled": False}); c.check("Выключается", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")
        await c.call("DELETE", "/api/hooks/" + id); c.check("Удаляется", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")


async def app_mission(c):
    r = await c.call("POST", "/api/missions/draft", {"text": "Сухая уборка и мытьё кухни"}); c.check("Черновик миссии по словам", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")
    r = await c.call("POST", "/api/missions/preview", {"name": NAME, "scope": "all", "passes": 1, "strategy": "dry"}); c.check("Миссия раскладывается на этапы", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")
    r = await c.call("POST", "/api/missions", {"name": NAME, "scope": "all", "passes": 1, "strategy": "dry"}); id = r.json().get("id") if r is not None and r.status_code == 200 else None
    c.check("Миссия создаётся", bool(id), c.requests[-1]["problem"] or "")
    if id:
        await c.call("GET", "/api/missions/" + id); c.check("Миссия открывается", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")
        await c.call("POST", "/api/missions/" + id + "/cancel"); c.check("Миссия отменяется", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")


async def app_plan_map(c):
    square = [{"id": "r1", "name": "Комната", "kind": "room", "points": [[0, 0], [4, 0], [4, 3], [0, 3]]}]; body = {"name": NAME, "meters_per_unit": 1, "features": square}
    r = await c.call("POST", "/api/map-studio/measure", body); c.check("Площадь считается", r is not None and r.status_code == 200 and "12" in r.text, c.requests[-1]["problem"] or "4 × 3 м = 12 м²")
    r = await c.call("POST", "/api/map-studio/plans", body); id = r.json().get("id") if r is not None and r.status_code == 200 else None; c.check("План сохраняется", bool(id), c.requests[-1]["problem"] or "")
    if id:
        await c.call("GET", "/api/map-studio/plans/" + id); c.check("План открывается", c.requests[-1]["wanted"], "")
        await c.call("GET", "/api/map-studio/plans/" + id + "/versions"); c.check("Версии плана читаются", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")
        await c.call("DELETE", "/api/map-studio/plans/" + id); c.check("План удаляется", c.requests[-1]["wanted"], c.requests[-1]["problem"] or "")


async def app_same(c, path):
    """Settings pages: save exactly what is already there; it must be accepted and stay equal."""
    r = await c.call("GET", path); d = r.json() if r is not None and r.status_code == 200 else None
    if d is None: c.check("Настройки читаются", False, c.requests[-1]["problem"]); return
    if path == "/api/quiet-hours": body = {k: d[k] for k in ("enabled", "windows", "timezone", "defer") if k in d}
    else: body = {"settings": d["settings"], "apply": False, "key": "trial-" + uuid.uuid4().hex[:12]}
    await c.call("PUT", path, body); c.check("Сохраняются без изменений", c.requests[-1]["wanted"], c.requests[-1]["problem"] or ""); again = (await c.call("GET", path)).json(); same_ = all(again.get(k) == body[k] for k in body if k in d)
    c.check("Ничего не изменилось", same_, "")


async def app_guard(c):
    """What must be refused is refused, and says why in plain words."""
    await c.call("POST", "/api/commands", {"action": "power", "args": {"value": 5}}, want=(422,)); c.check("Неверная команда отклоняется", c.requests[-1]["wanted"], str(c.requests[-1]["status"]))
    await c.call("GET", "/api/recipes/нет-такой", want=(404, 405)); c.check("Несуществующее не находится", c.requests[-1]["wanted"], str(c.requests[-1]["status"]))


async def app_speed(c):
    """The page asks for the state constantly: is it quick under load?"""
    start = time.monotonic(); rs = await asyncio.gather(*(c.call("GET", "/api/state") for _ in range(20))); ms = round((time.monotonic() - start) * 1000)
    c.check("20 одновременных запросов состояния", all(r is not None and r.status_code == 200 for r in rs) and ms < 4000, "все за " + str(ms) + " мс")

APP = (("app.recipe", "Уборки: создать, изменить, удалить", app_recipe), ("app.preview", "Предпросмотр уборки без запуска", app_recipe_preview), ("app.plan", "Планы: создать, изменить, удалить", app_plan),
       ("app.schedule", "Расписания: создать, выключить, удалить", app_schedule), ("app.preset", "Наборы комнат", app_preset), ("app.workflow", "Программы уборки", app_workflow), ("app.program", "Программы с условиями", app_program),
       ("app.rule", "Правила автоматизации", app_rule), ("app.mission", "Миссии: черновик, этапы, отмена", app_mission), ("app.note", "Заметки обслуживания", app_note), ("app.hook", "Внешние адреса", app_hook),
       ("app.studio", "План квартиры: измерить, сохранить, удалить", app_plan_map), ("app.guard", "Отказ в том, чего нельзя", app_guard), ("app.speed", "Скорость под нагрузкой", app_speed))

# ---------------------------------------------------------------------------------------- the list


async def catalog(t):
    """Every test that makes sense for this robot and this connection, in the order of a run."""
    e = t.e; out = []; add = lambda *a, **k: out.append(Test(*a, **k))
    if e.p.name == "none": return []
    for id, title, what, fn, sec in (
            ("link.state", "Состояние робота", "Пять чтений подряд", link_state, 8), ("link.truth", "Правда ли то, что на экране", "Сверяет Vacuum и Home Assistant с ответом самого робота", link_truth, 4),
            ("link.bridge", "Мост и события", "Видит ли Vacuum ответы робота и приходят ли события сразу", link_bridge, 2), ("link.map", "Карта и комнаты", "Два чтения карты, имена комнат", link_map, 5),
            ("link.picture", "Картинка карты", "Пол, станция и стены на картинке робота", link_picture, 5), ("link.pose", "Положение робота", "Три чтения подряд", link_pose, 8),
            ("link.device", "Модель и прошивка", "Что робот сообщает о себе", link_device, 2), ("link.sensors", "Датчики", "Wi-Fi и мопы", link_sensors, 2), ("link.logs", "Журнал уборок ECOVACS", "Записи самого робота", link_logs, 3),
            ("link.layers", "Проверка связи по шагам", "Каждый шаг от Vacuum до робота", link_layers, 10)):
        add(id, "link", title, what, fn, sec)
    from .controls import HAControls
    direct = isinstance(getattr(e.p, "controls", None), HAControls) or e.p.name == "simulator"
    if direct:
        for g, label in GETTERS.items(): add("fw." + g, "firmware", label, g, firmware, 2, args=(g,))
    for action, title in (("power", "Мощность всасывания"), ("water", "Подача воды"), ("mode", "Режим уборки")):
        if action in (e.caps or {}): add("set." + action, "settings", title, "Все значения по очереди", everyday, 25, args=(action,), limit=240)
    keys = getattr(t, "keys", None); fresh = keys and time.monotonic() - keys[0] < 60
    if not fresh:
        try: rows = await e.p.controls.list() if hasattr(e.p, "controls") and "extra" in (e.caps or {}) else []
        except Exception: rows = []
        keys = t.keys = (time.monotonic(), [(r["key"], r["label"], r.get("kind")) for r in rows if r.get("kind") != "button" and (r["key"] in CATALOG or r["key"] in DIRECT)])
    for key, label, kind in keys[1]:
        if kind: add("set." + key, "settings", label, "Изменить, прочитать обратно, вернуть", setting, 8, args=(key,), limit=180)
    if "locate" in (e.caps or {}): add("say.locate", "feedback", "Поиск робота", "Робот подаст голос", locate, 12, limit=180)
    for id, title, fn in APP: add(id, "app", title, "Создаётся с именем «" + NAME + "» и сразу удаляется" if "удалить" in title or id in ("app.preset", "app.workflow", "app.program", "app.rule", "app.note", "app.hook") else "Без запуска робота", fn, 1)
    for path, title in (("/api/quiet-hours", "Тихие часы сохраняются"), ("/api/tuning", "Тонкая настройка сохраняется")): add("app" + path.replace("/api/", "."), "app", title, "Записывает то же самое, что уже сохранено", app_same, 1, args=(path,))
    for path in getattr(t, "gets", None) or []: add("get" + path, "app", "Чтение " + path, "Отвечает ли этот раздел и за сколько", app_get, 1, args=(path,))
    for id, title, what, fn, sec in (
            ("move.prepare", "Подготовка", "Только пылесос и тихая мощность, чтобы не тратить воду", motion_prepare, 5), ("move.zone", "Уборка зоны", "Квадрат 1 × 1 м рядом со станцией", motion_zone, 80), ("move.pause", "Пауза", "Поставить на паузу и проверить, что робот стоит", motion_pause, 20),
            ("move.resume", "Продолжить", "Продолжить после паузы", motion_resume, 10), ("move.stop", "Стоп", "Остановить, проверить положение и состояние через 20 секунд", motion_stop, 40), ("move.again", "Новая уборка сразу после «Стоп»", "Раньше Vacuum её не принимал", motion_again, 40),
            ("move.cancel", "Отмена возврата", "Отправить на станцию и передумать", motion_cancel_dock, 50), ("move.room", "Уборка комнаты", "Самая маленькая комната", motion_room, 90), ("move.spot", "Пятно", "Вокруг места, где робот стоит", motion_spot, 50),
            ("move.start", "Весь дом", "Начать и остановить через 20 секунд", motion_start, 60), ("move.dock", "На станцию", "Доехать, встать и зарядиться", motion_dock, 90)):
        add(id, "motion", title, what, fn, sec, True, limit=1100, goes_on=id in ("move.pause", "move.resume", "move.stop"))
    for id, title, what, fn, sec, moves in (
            ("many.settings", "10 настроек подряд", "Мощность меняется десять раз без пауз", series_settings, 15, False), ("many.once", "Повтор одной и той же команды", "Двойное нажатие не должно сработать дважды", series_once, 4, False),
            ("many.race", "Два запуска одновременно", "Пройти должен один", series_race, 40, True), ("many.pause", "Пауза и продолжение три раза", "Без остановок между командами", series_pause, 60, True), ("many.stop", "Двойной «Стоп»", "Два нажатия подряд", series_stop, 15, True),
            ("many.chain", "Запуск, стоп, запуск, стоп, на станцию", "Пять команд цепочкой", series_chain, 150, True)):
        add(id, "series", title, what, fn, sec, moves, limit=1300, goes_on=id in ("many.pause", "many.stop"))
    if e.drive.supported():
        add("hand.raw", "drive", "Знает ли прошивка ручное движение", "Команда «move stop», робот не едет", drive_raw, 2)
        for d, title in (("forward", "Вперёд"), ("left", "Поворот влево"), ("right", "Поворот вправо"), ("backward", "Назад")): add("hand." + d, "drive", title, "2,4 секунды, затем измерение", drive, 10, True, args=(d, title), limit=180)
        add("hand.home", "drive", "Вернуться на станцию", "После ручного управления", motion_home, 60, True, limit=600)
    for id, title, what, fn, sec in (("work.recipe", "Сохранённая уборка до конца", "Зона 1 × 1 м от запуска до завершения", work_recipe, 180), ("work.program", "Программа уборки", "Запустить и отменить", work_program, 60), ("work.schedule", "Расписание", "Поставить на ближайшую минуту и дождаться", work_schedule, 110), ("work.home", "Вернуться на станцию", "После запусков", motion_home, 60)):
        add(id, "work", title, what, fn, sec, True, limit=1500)
    for a, title, sec in (("empty", "Опустошение контейнера", 40), ("wash", "Промывка мопов", 180), ("dry", "Сушка мопов", 20)):
        if a in (e.caps or {}): add("dock." + a, "station", title, "Станция начинает и заканчивает", station, sec, True, args=(a,), limit=900)
    if "dry" in (e.caps or {}):
        add("dock.stop", "station", "Остановить сушку", "Команда остановки станции", station_stop, 20, True, limit=300); add("dock.interrupt", "station", "Уборка прерывает сушку", "Запуск, когда мопы ещё сохнут", station_interrupt, 120, True, limit=900)
    return out


def app_reads(app): return [p for m, p in routes(app) if m == "GET" and "{" not in p and p not in NOT_READ and not p.startswith("/api/trials")]
