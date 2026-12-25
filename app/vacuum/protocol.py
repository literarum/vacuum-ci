"""How Vacuum talks to a DEEBOT about cleaning (v0.54): one place for every clean_V2 payload.

ECOVACS firmwares differ in the content types they accept, and an unknown one is answered with
code 20011 «unknown type» (20003 «rcp not support» for an unknown command) while Home Assistant
reports success. So every kind of cleaning has an ordered list of forms; the first is sent, its
answer is read, and only an explicit refusal of the *form* lets Vacuum send the next one. Silence
never does: the robot may already be driving. What a robot accepted is remembered for it.

Evidence (none of it from a robot of Vacuum's own):
- rooms, freeClean "1,<room>;1,<room>": DEEBOT T30C Gen2, T50 family (home-assistant/core#165933),
  T90 family (DeebotUniverse/client.py#2008, #2027). spotArea is refused there with 20011.
- zones, freeClean "3,null,x1,y1,x2,y2" and mixed with rooms: T90 (client.py#2027).
- rooms with their own settings, nine fields "1,<room>,,<passes>,<suction>,<water>,<mode>,1,0":
  T90 (Osezno-byte/ecovacs-omni-ha; one room checked there on a robot).
- spotArea / customArea: older firmwares (ecovacs-deebot.js 950type/command.js).
"""

REFUSED_FORM = (20003, 20011)       # «this firmware does not know it» — nothing was started
SUCTION = {"quiet": 1000, "standard": 0, "strong": 1, "max": 2}
WATER = {1: 10, 2: 20, 3: 35, 4: 50}     # Vacuum's levels on the T30 scale 0–50
FORMS = {"rooms": ("freeClean", "spotArea"), "zone": ("freeClean", "customArea"), "matrix": ("freeClean9",), "mixed": ("freeClean",)}


def _legacy(kind, value, count):
    return {"act": "start", "content": {"type": kind, "value": value, "count": count, "donotClean": 0, "total": 0}, "mode": "", "router": "plan"}


def _free(value):
    return {"act": "start", "content": {"type": "freeClean", "value": value}}


def zone_item(rect):
    x1, y1, x2, y2 = (int(v) for v in rect)
    return f"3,null,{x1},{y1},{x2},{y2}"


def matrix_item(row):
    """One room with its own settings (nine fields)."""
    return ",".join(str(v) for v in (1, row["id"], "", row.get("passes") or 1, SUCTION[row.get("power") or "standard"],
                                     WATER[row.get("water") or 2], row.get("mode") or 0, 1, 0))


def payload(kind, form, rooms=(), zones=(), count=1, matrix=()):
    """clean_V2 parameters of one form, or None when this form cannot express the job."""
    if kind == "matrix": return _free(";".join(matrix_item(r) for r in matrix)) if matrix else None
    if form == "freeClean": return _free(";".join([zone_item(z) for z in zones] + [f"1,{r}" for r in rooms]))
    if kind == "rooms" and form == "spotArea": return _legacy(form, ",".join(rooms), count)
    if kind == "zone" and form == "customArea" and len(zones) == 1:
        return _legacy(form, ",".join(str(int(v)) for v in zones[0]), count)
    return None


def order(kind, learned=None):
    """Forms to try: the one this robot accepted first, then the rest in their usual order."""
    forms = FORMS[kind]
    if learned in forms: return (learned,) + tuple(f for f in forms if f != learned)
    return forms


# What the ECOVACS answer codes mean where it is known (deebot-client commands/json/charge.py and
# charge_state.py; the owner's T30C record for 20005). Any other code is shown as it is.
CODES = {20003: "его прошивка её не поддерживает", 20005: "у робота нет такой настройки или она пуста", 20011: "прошивка не знает такой вид уборки",
         3: "робот застрял или не готов", 5: "робот занят другой командой"}


def explain(code, command="clean_V2", msg=None):
    known = CODES.get(code)
    if known: return f"Робот отклонил команду «{command}»: {known} (ECOVACS {code})."
    return f"Робот отклонил команду «{command}» (код ECOVACS {code}" + (f", «{msg}»" if msg and msg not in ("ok", "fail") else "") + ")."
