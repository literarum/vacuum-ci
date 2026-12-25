"""Robot trouble alerts (v0.39): «something is wrong with the robot», in plain Russian, on every page.

Sources (nothing is invented):
- the robot's own error (ECOVACS error code or the text Home Assistant passes on). Code meanings
  follow the ECOVACS error table used by ecovacs-deebot.js (lib/errorCodes.js) and deebot-client;
  a code not in the table is shown as the robot reported it;
- Vacuum's own watchdog (stuck 3 min in one place, position lost — coverage.py);
- state: battery low away from the station, robot offline for more than 5 minutes.

Each alert is a journal event `alert` (also sent to the notification address and, in the browser,
as a system notification) and stays on the banner until the cause disappears.
"""
import json, time

# code -> (short title, what to do, level). Checked against ecovacs-deebot.js library/errorCodes.json
# (05.12.2026): https://github.com/mrbungle64/ecovacs-deebot.js/blob/master/library/errorCodes.json
# «danger»: the robot cannot go on without a person; «warning»: it can, but something needs care.
CODES = {
    "101": ("Низкий заряд", "Поставьте робота на станцию.", "warning"),
    "102": ("Робот приподнят: колёса не касаются пола", "Поставьте робота на пол, проверьте, не застрял ли он на пороге или предмете.", "danger"),
    "103": ("Неисправность ведущего колеса", "Проверьте колёса: нет ли намотанных волос или застрявших предметов.", "danger"),
    "104": ("Загрязнены датчики перепада высоты", "Протрите датчики снизу робота сухой мягкой тканью.", "danger"),
    "105": ("Робот застрял", "Освободите робота и поставьте его на ровный пол.", "danger"),
    "106": ("Боковые щётки изношены", "Замените боковые щётки.", "warning"),
    "107": ("Фильтр контейнера изношен", "Замените фильтр контейнера для пыли.", "warning"),
    "108": ("Боковые щётки запутались", "Снимите и очистите боковые щётки.", "danger"),
    "109": ("Основная щётка запуталась", "Снимите и очистите основную щётку.", "danger"),
    "110": ("Нет контейнера для пыли", "Установите контейнер для пыли.", "danger"),
    "111": ("Бампер заблокирован", "Проверьте, не прижат ли бампер; освободите его.", "danger"),
    "112": ("Ошибка лидара (лазерного дальномера)", "Проверьте, не закрыт и не заблокирован ли лидар сверху; уберите предметы над ним.", "danger"),
    "113": ("Основная щётка изношена", "Замените основную щётку.", "warning"),
    "114": ("Контейнер для пыли заполнен", "Опустошите контейнер.", "warning"),
    "115": ("Ошибка аккумулятора", "Поставьте робота на станцию; если ошибка не уходит — обратитесь в поддержку ECOVACS.", "danger"),
    "116": ("Ошибка переднего датчика", "Протрите передние датчики и камеру.", "danger"),
    "117": ("Ошибка гироскопа", "Перезапустите робота.", "danger"),
    "118": ("Засорён фильтр", "Очистите или замените фильтр.", "warning"),
    "119": ("Неисправность вентилятора всасывания", "Проверьте контейнер и фильтр; перезапустите робота.", "danger"),
    "120": ("Проблема с баком для воды", "Проверьте бак для воды и его установку.", "warning"),
    "121": ("Заклинило держатель мопа", "Проверьте держатели мопов снизу робота.", "danger"),
    "125": ("Неисправность резервуара", "Проверьте резервуар робота.", "warning"),
    "126": ("Резервуар не установлен", "Установите резервуар.", "warning"),
    "128": ("Установлены не оба держателя мопов", "Установите оба держателя мопов.", "warning"),
    "129": ("Держатель мопа запутался", "Снимите и очистите мопы.", "danger"),
    "201": ("Не установлен воздушный фильтр", "Установите фильтр.", "danger"),
    "202": ("Ошибка ультразвукового датчика", "Протрите датчик снизу робота.", "warning"),
    "203": ("Неисправность переднего колеса", "Очистите переднее колесо от волос и мусора.", "danger"),
    "204": ("Колесо повисло", "Робот наехал на препятствие: колесо не касается пола. Поставьте робота на пол.", "danger"),
    "209": ("Неисправность датчика D-ToF", "Протрите датчик спереди робота; перезапустите робота.", "danger"),
    "301": ("Бак чистой воды пуст", "Долейте чистую воду в станцию.", "warning"),
    "302": ("Бак грязной воды полон", "Опорожните бак грязной воды.", "warning"),
    "303": ("Нет бака чистой воды", "Установите бак чистой воды в станцию.", "warning"),
    "304": ("Нет бака грязной воды", "Установите бак грязной воды в станцию.", "warning"),
    "305": ("Бак грязной воды полон", "Опорожните бак грязной воды.", "warning"),
    "306": ("Не установлен фильтр ванночки", "Установите фильтр ванночки для промывки мопов.", "warning"),
    "307": ("Неисправность станции", "Перезапустите станцию; если не помогло — обратитесь в поддержку ECOVACS.", "danger"),
    "308": ("Нет связи робота со станцией", "Поставьте робота на станцию заново.", "warning"),
    "310": ("Открыта крышка", "Закройте крышку станции.", "warning"),
    "311": ("Замените мешок для пыли", "Установите новый мешок в станцию.", "warning"),
    "312": ("Мешок для пыли полон", "Замените мешок в станции.", "warning"),
    "314": ("Не установлен модуль подачи воды", "Установите модуль подачи воды.", "warning"),
    "315": ("Не установлен модуль подачи воды", "Установите модуль подачи воды.", "warning"),
    "317": ("Не удаётся наполнить бак чистой воды", "Проверьте подключение воды к станции.", "warning"),
    "318": ("Бак грязной воды полон", "Опорожните бак грязной воды.", "warning"),
    "319": ("Заканчивается моющее средство", "Долейте моющее средство.", "warning"),
    "1007": ("Моп забит", "Промойте или замените моп.", "warning"),
    "1027": ("Робот не нашёл станцию", "Робот возвращается в точку старта. Проверьте, что перед станцией свободно.", "danger"),
    "1052": ("Пора заменить мопы", "Замените мопы.", "warning"),
    "1068": ("Робот не определил своё положение и возвращается", "Проверьте, не переставляли ли робота или станцию.", "warning"),
    "1088": ("Робот не определил своё положение", "Проверьте, не переставляли ли робота или станцию.", "warning"),
}
# v0.42: the texts deebot-client 18.7 (deebot_client/const.py ERROR_CODES) and the legacy ECOVACS
# entity (sucks) hand to Home Assistant, matched exactly first. Before v0.42 a few loose keywords
# decided, and «Dirty Water Tank is full» became «проблема с баком для воды», «Side Brushes have
# expired» became «щётки запутались», «Low battery, returning to charge» became «ошибка аккумулятора».
TEXTS = {
    "101": "BatteryLow: Low battery", "102": "HostHang: Robot is off the floor", "103": "WheelAbnormal: Driving Wheel malfunction",
    "104": "DownSensorAbnormal: Excess dust on the Anti-Drop Sensors", "105": "Stuck: Robot is stuck",
    "106": "SideBrushExhausted: Side Brushes have expired", "107": "DustCaseHeapExhausted: Dust case filter expired",
    "108": "SideAbnormal: Side Brushes are tangled", "109": "RollAbnormal: Main Brush is tangled", "110": "NoDustBox: Dust Bin Not installed",
    "111": "BumpAbnormal: Bump sensor stuck", "112": 'LDS: LDS "Laser Distance Sensor" malfunction', "113": "MainBrushExhausted: Main brush has expired",
    "114": "DustCaseFilled: Dust bin full", "115": "BatteryError:", "116": "ForwardLookingError:", "117": "GyroscopeError:", "118": "StrainerBlock:",
    "119": "FanError:", "120": "WaterBoxError:", "121": "PlateJammed:", "125": "Reservoir malfunction", "126": "Reservoir is not installed",
    "128": "Mopping Pad Plates are not both installed", "129": "Mopping Pad Plate is tangled", "201": "AirFilterUninstall:",
    "202": "UltrasonicComponentAbnormal", "203": "SmallWheelError", "204": "WheelHang", "205": "IonSterilizeExhausted",
    "206": "IonSterilizeAbnormal", "207": "IonSterilizeFault", "209": "D-ToF Sensor malfunction", "301": "FreshWaterBox empty",
    "302": "WasteWaterBox full", "303": "FreshWaterBox missing", "304": "WasteWaterBox missing", "305": "Dirty Water Tank is full",
    "306": "Cleaning Sink Filter is not installed", "307": "Auto-Clean Station malfunction", "308": "Communication Malfunction", "310": "Lid open",
    "311": "Replace the Dust Bag", "312": "Dust Bag Full", "314": "Water Supply Module or Silver Ion Sterilization module is not installed",
    "315": "Water Supply Module is not installed", "316": "Clean silk is full", "317": "Clean Water Tank refill malfunction",
    "318": "Dirty Water Tank is full", "319": "Cleaning solution is running low", "322": "Clean Water Tank is empty or not installed",
    "323": "Dirty Water Tank is full not installed", "601": "ERROR_ClosedAIVISideAbnormal", "602": "ClosedAIVIRollAbnormal", "1007": "Mop plugged",
    "1021": "Cleaning complete", "1024": "Low battery, returning to charge", "1027": "Unable de find the charging dock, returning to starting position",
    "1052": "Time to change the mop", "1053": "Task interrupted, returning to charge", "1061": "Resuming cleaning after position retrieved",
    "1062": "Unable de locate, starting new map", "1068": "Failed to find position, returning to charge", "1071": "Position updated",
    "1094": "AirDrying mop", "1088": "Failed to find position", "2036": "Obstacle detected", "4200": "Robot not reachable",
    "20003": "Task type not supported",
}
CODES.update({
    "205": ("Ресурс модуля стерилизации исчерпан", "Замените модуль ионной стерилизации.", "warning"),
    "206": ("Модуль стерилизации работает неправильно", "Проверьте установку модуля ионной стерилизации.", "warning"),
    "207": ("Неисправность модуля стерилизации", "Перезапустите станцию; если не помогло — обратитесь в поддержку ECOVACS.", "warning"),
    "316": ("Отсек для очищенного мусора полон", "Очистите отсек станции.", "warning"),
    "322": ("Бак чистой воды пуст или не установлен", "Долейте воду и проверьте, что бак встал на место.", "warning"),
    "323": ("Бак грязной воды полон или не установлен", "Опорожните бак и проверьте, что он встал на место.", "warning"),
    "410": ("Робот потерялся", "Поставьте его на станцию или запустите «Уточнить положение».", "warning"),
    "420": ("Робот за пределами карты", "Верните его в убираемую зону или запустите «Уточнить положение».", "warning"),
    "601": ("Боковая щётка запуталась", "Снимите и очистите боковую щётку.", "danger"),
    "602": ("Основная щётка запуталась", "Снимите и очистите основную щётку.", "danger"),
    "4200": ("Робот недоступен", "Проверьте, что робот включён и в сети Wi-Fi.", "warning"),
    "20003": ("Робот не поддерживает эту задачу", "Эта команда не подходит прошивке робота; Vacuum выберет другой способ, если он есть.", "warning"),
})
def _norm(t):
    return "".join(ch for ch in str(t).lower() if ch.isalnum())
_EXACT = {}
for _code, _text in TEXTS.items():
    _EXACT.setdefault(_norm(_text), _code)
    head, _, tail = _text.partition(":")
    if tail.strip(): _EXACT.setdefault(_norm(tail), _code)      # «Robot is stuck» without the «Stuck:» name
    if _ and head.strip(): _EXACT.setdefault(_norm(head), _code)  # «WheelAbnormal» alone
# Fallback for texts not in the table: most specific words first.
WORDS = (
    (("dirty water", "waste water", "wastewater", "sewage"), "302"), (("clean water", "fresh water", "freshwater"), "301"),
    (("dust bag",), "312"), (("off the floor", "lifted", "suspended"), "102"), (("wheel hang", "wheelhang"), "204"),
    (("small wheel", "front wheel"), "203"), (("low battery", "battery low"), "101"),
    (("side brush",), "108"), (("main brush", "roll brush", "rolling brush"), "109"),
    (("wheel",), "103"), (("cliff", "down sensor", "drop sensor"), "104"), (("stuck", "trapped"), "105"),
    (("lds", "lidar", "laser"), "112"), (("bump",), "111"), (("dust bin full", "dustbin full", "bin full"), "114"),
    (("dust bin", "dust box", "dustbin"), "110"), (("filter",), "118"), (("fan",), "119"), (("water box", "water tank", "reservoir"), "120"),
    (("battery",), "115"), (("gyro",), "117"),
)
EXPIRED = (("side brush", "106"), ("main brush", "113"), ("filter", "107"), ("mop", "1052"))
NO_ERROR = {"", "0", "100", "none", "no_error", "noerror", "ok", "unknown", "unavailable"}
# Reports, not faults (same table): cleaning complete, returning to charge, position updated, drying,
# obstacle detected (the robot goes around it by itself), new map started.
INFO = {"1021", "1024", "1053", "1061", "1062", "1071", "1094", "2036"}


def describe(error, text=None):
    """(code, title, hint, level) for the robot's error value, or None when there is no error."""
    if error is None: return None
    raw = str(error).strip()
    if raw.lower().replace(" ", "_") in NO_ERROR: return None
    digits = "".join(ch for ch in raw.split()[0] if ch.isdigit()) if raw else ""
    if digits in INFO: return None
    if digits in CODES: return (digits, *CODES[digits])
    exact = _EXACT.get(_norm(raw))
    if exact in INFO: return None
    if exact in CODES: return (exact, *CODES[exact])
    low = raw.lower()
    if any(w in low for w in ("expired", "exhausted", "time to change", "replace")):
        for word, code in EXPIRED:
            if word in low: return (code, *CODES[code])
    if "returning to charge" in low or "cleaning complete" in low or "position updated" in low: return None
    for words, code in WORDS:
        if any(w in low for w in words): return (code, *CODES[code])
    if text and digits:
        # A code outside the table: the robot's own words (Home Assistant's description), never dropped.
        by_text = describe(text)
        if by_text: return (digits, by_text[1], by_text[2], by_text[3])
        return (digits, "Робот сообщает о неполадке " + digits + ": " + str(text)[:80], "Посмотрите робота и приложение ECOVACS HOME.", "danger")
    return (digits or "other", "Робот сообщает об ошибке: " + raw[:80], "Посмотрите робота и приложение ECOVACS HOME.", "danger")


class Alerts:
    """Current problems; an event when one appears, another when it is gone."""

    def __init__(self, engine):
        self.e = engine; self.active = {}; self.offline_since = None

    def raise_(self, key, title, hint, level="danger", **extra):
        if key in self.active: return
        self.active[key] = {"key": key, "title": title, "hint": hint, "level": level, "since": time.time(), **extra}
        self.e.db.event("alert", {"kind": key, "level": level, "text": title + ". " + hint, **extra})

    def clear(self, key):
        a = self.active.pop(key, None)
        if a: self.e.db.event("alert", {"kind": key, "level": "resolved", "was": a["level"], "text": "Решено: " + a["title"].lower() + "."})

    def watchdog(self, kind, text):
        """Vacuum's own watchdog (coverage.Recorder) reports through here as well."""
        title = {"stuck": "Робот застрял", "relocalize": "Робот потерял своё положение"}.get(kind, "Предупреждение")
        self.raise_("watch:" + kind, title, text.split(": ", 1)[-1] if kind == "stuck" else text, level="warning")

    def observe(self):
        e = self.e; s = e.state or {}; now = time.time()
        if e.p.name in ("none",): return
        # connection
        if not e.online:
            self.offline_since = self.offline_since or now
            if now - self.offline_since > 300:
                self.raise_("offline", "Нет связи с роботом больше 5 минут", "Проверьте, что робот включён и в сети Wi-Fi, и что Home Assistant работает.", level="warning")
            return
        self.offline_since = None; self.clear("offline")
        # the robot's own error
        d = describe(s.get("error"), s.get("error_text"))
        key = "error:" + d[0] if d else None
        for k in [k for k in self.active if k.startswith("error:") and k != key]: self.clear(k)
        if d: self.raise_(key, d[1], d[2], level=d[3], code=str(s.get("error")))
        # battery low away from the dock
        b = s.get("battery")
        if b is not None and b <= 15 and s.get("status") not in ("docked", "returning", "servicing"):
            self.raise_("battery", "Заряд " + str(round(b)) + "%, робот не на станции", "Отправьте его на станцию или поставьте вручную.", level="warning")
        elif b is None or b > 20 or s.get("status") in ("docked", "servicing"):
            self.clear("battery")
        # watchdog alerts end when the robot works normally again
        if s.get("status") != "cleaning" or not getattr(e.coverage, "stuck_reported", False): self.clear("watch:stuck")
        if s.get("status") in ("docked", "idle"): self.clear("watch:relocalize")

    def map_check(self, m):
        """v0.40: the robot's rooms changed since last seen (firmware update, new map, merged rooms) —
        say so once, by name: missions, room cleaning and the plan's zones depend on them."""
        rooms = {str(r["id"]): str(r.get("name") or r["id"]) for r in (m or {}).get("rooms") or [] if isinstance(r, dict) and "id" in r}
        if not rooms: return
        db = self.e.db; now = {"frame": m.get("source_frame"), "rooms": rooms}
        rows = db.rows("SELECT value FROM metadata WHERE key='map_rooms'")
        try: old = json.loads(rows[0]["value"]) if rows else None
        except (ValueError, TypeError): old = None
        if old == now: return            # the usual case: no write on every map refresh
        db.write("INSERT OR REPLACE INTO metadata VALUES('map_rooms',?)", (json.dumps(now, ensure_ascii=False),))
        if not old or old.get("frame") != now["frame"] and old.get("frame") and now["frame"]:
            return   # first sight, or another map/adapter: nothing to compare with
        before = old.get("rooms") or {}
        if before == rooms: return
        added = [rooms[k] for k in rooms if k not in before]; gone = [before[k] for k in before if k not in rooms]
        renamed = [before[k] + " → " + rooms[k] for k in rooms if k in before and before[k] != rooms[k]]
        parts = (["появились: " + ", ".join(added)] if added else []) + (["исчезли: " + ", ".join(gone)] if gone else []) + (["переименованы: " + ", ".join(renamed)] if renamed else [])
        self.clear("map:changed")
        self.raise_("map:changed", "Комнаты на карте робота изменились",
                    (lambda t: t[:1].upper() + t[1:])("; ".join(parts)) + ". Проверьте комнаты в миссиях и расписаниях и зоны в Редакторе карты.", level="warning")

    def list(self):
        return sorted(self.active.values(), key=lambda a: (a["level"] != "danger", a["since"]))
