"""«Датчики и лидар» (v0.45): everything the robot measures that Vacuum did not use yet.

What a DEEBOT T30C hands to Home Assistant, and what Vacuum now does with it:

1. **The lidar map, all its layers.** deebot-client draws the robot's map as an indexed PNG of
   50 mm pixels with a fixed palette (src/map/background_image.rs): floor, wall, *carpet*,
   not scanned, *possible obstacle* and six room colours. Exploration (explore.py) needs only
   floor / wall / unknown; here the other layers are counted: carpets (where, how big, in which
   room), possible obstacles (furniture legs, boxes the lidar saw inside the floor) and the
   rooms the robot itself coloured.
2. **What changed since the last look (lidar change detection).** After every clean the map is
   compared with the previous snapshot in the robot's own coordinates: something new stands
   where the floor was free, something that stood there is gone (a door opened, furniture
   moved), the map grew, a carpet appeared or was taken away. Small one-pixel jitter of walls is
   ignored (a change must be at least 15 × 15 cm).
3. **A Wi-Fi coverage map.** Home Assistant's ECOVACS integration has `sensor.<robot>_wi_fi_rssi`
   (translation_key network_rssi), created **disabled** (entity_registry_enabled_default=False).
   Vacuum switches it on the same way as the error sensor (robot_errors.switch_on: only while the
   robot is idle; never one the person disabled by hand), then pairs each reading taken during a
   clean with the robot's position the coverage recorder stores (coverage.py) — no extra
   position requests. The result is a map of signal strength and the weak spots of the home.
4. **Mops on or off** (binary_sensor.<robot>_mop_attached, water_mop_attached): a clean that
   starts without mops only vacuums; Vacuum says so once instead of letting the person discover
   a dry floor.
5. **An inventory of every robot sensor** in Home Assistant: on or off, its value, and which
   Vacuum function uses it.

Nothing here sends a robot command. The only change outside Vacuum is enabling the RSSI sensor
in Home Assistant (logged as an event; a sensor disabled by the person stays off).
"""
import asyncio
import base64
import json
import logging
import math
import statistics
import time
import zlib
from collections import deque

from fastapi import APIRouter, HTTPException, Request

from .explore import CELL_MM, FLOOR, OBSTACLE, UNKNOWN, WALL, MapFormat, read_svg
from .ha_events import DirectConnect
from .providers import ProviderError, stamp
from .robot_errors import RETRY, switch_on, ws_commands

log = logging.getLogger("vacuum.sensing")
router = APIRouter(prefix="/api/sensing")

# Home Assistant ECOVACS keys (homeassistant/components/ecovacs/sensor.py, binary_sensor.py).
CONTROL_KEYS = {"clean_count", "carpet_auto_fan_boost", "border_switch", "border_spin", "continuous_cleaning", "clean_preference",
                "true_detect", "move_up_warning", "cross_map_border_warning", "safe_protect", "work_mode"}   # v0.48: work_mode (select)
ROLES = {"network_rssi": "rssi", "network_ssid": "ssid", "water_mop_attached": "mop_attached"}
ENABLE = {"network_rssi"}             # switched on by Vacuum when the integration left it off
# Fallback without the entity registry: entity ids Home Assistant derives from the English names.
SUFFIX = {"rssi": ("sensor", "_wi_fi_rssi"), "ssid": ("sensor", "_wi_fi_ssid"), "mop_attached": ("binary_sensor", "_mop_attached")}
USES = {"error": "Оповещения о неполадках робота", "network_rssi": "Карта Wi-Fi", "network_ssid": "Карта Wi-Fi (имя сети)",
        "water_mop_attached": "Проверка мопов перед уборкой", "station_state": "Док-станция", "map": "Карта, разведка, слои лидара",
        "battery": "Заряд", "stats_area": "Отчёты об уборке", "stats_time": "Отчёты об уборке"}

READ_CLEANING = 15                    # s between sensor reads while cleaning (one Wi-Fi sample each)
READ_IDLE = 300
POSE_FRESH = 20                       # a stored position this old or newer pairs with a reading
WIFI_CELL_MM = 500
WIFI_DAYS = 60
WEAK_DBM = -75
SNAP_AFTER = 60                       # s after a clean ends: the map has arrived
SNAP_EVERY = 900
MIN_CHANGE = 9                        # cells (225 cm²) and at least 3 × 3 cells: no wall jitter
MIN_GROWN = 200                       # cells = 0.5 m²
MIN_CARPET = 100                      # cells = 0.25 m²
MIN_THING = 4                         # cells = 100 cm²
SEGMENT = 400                         # cells = 1 m²: a room colour region that counts


def quality(dbm):
    """Signal strength in words (the usual Wi-Fi scale)."""
    if dbm is None: return None
    return "отличный" if dbm >= -60 else "хороший" if dbm >= -70 else "слабый" if dbm >= -80 else "плохой"


def _n(v):
    return str(v).replace(".", ",")


# ------------------------------------------------------------------------------------ the lidar
def clusters(mask, w, h, minimum, solid=False):
    """8-connected regions of a set of cell indices: [(cells, i0, j0, i1, j1)], biggest first.
    `solid` keeps only regions at least 3 cells wide and tall (not a shifted wall line)."""
    left = set(mask); out = []
    while left:
        start = left.pop(); q = deque([start]); part = [start]
        while q:
            c = q.popleft(); i, j = c % w, c // w
            for dj in (-1, 0, 1):
                for di in (-1, 0, 1):
                    n = c + dj * w + di
                    if (di or dj) and 0 <= i + di < w and 0 <= j + dj < h and n in left:
                        left.discard(n); q.append(n); part.append(n)
        if len(part) < minimum: continue
        xs = [c % w for c in part]; ys = [c // w for c in part]
        i0, i1, j0, j1 = min(xs), max(xs), min(ys), max(ys)
        if solid and (i1 - i0 < 2 or j1 - j0 < 2): continue
        out.append((len(part), i0, j0, i1, j1))
    return sorted(out, reverse=True)


def rooms_mm(e):
    """Room polygons in the robot's millimetres, and whether that frame is checked."""
    m = e.map_data or {}; rooms = m.get("rooms") or []
    k = 20 if m.get("simulated") else 1             # simulator map units are 20 mm
    out = [(str(r.get("id")), str(r.get("name") or r.get("id")), [(q[0] * k, q[1] * k) for q in r.get("polygon") or []])
           for r in rooms if isinstance(r, dict) and len(r.get("polygon") or []) >= 3]
    return out, bool(m.get("simulated"))


def _inside(pt, poly):
    x, y = pt; hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1): hit = not hit
    return hit


def room_at(rooms, pt):
    for rid, name, poly in rooms:
        if _inside(pt, poly): return rid, name
    return None, None


def _item(g, part, rooms, kind=None):
    n, i0, j0, i1, j1 = part
    c = g.cell_mm((i0 + i1) / 2, (j0 + j1) / 2)
    rid, name = room_at(rooms, c)
    out = {"center": [round(c[0]), round(c[1])], "area_m2": round(n * (CELL_MM / 1000) ** 2, 2),
           "size_cm": [(i1 - i0 + 1) * CELL_MM // 10, (j1 - j0 + 1) * CELL_MM // 10], "room": name, "room_id": rid,
           "box": [i0, j0, i1, j1]}
    if kind: out["kind"] = kind
    return out


def layers(g, rooms):
    """Every layer of the lidar map: floor, carpets, possible obstacles, rooms the robot coloured."""
    cells, d, w, h = g.cells, g.detail, g.w, g.h; m2 = (CELL_MM / 1000) ** 2
    floor = sum(1 for c in cells if c == FLOOR)
    out = {"map_kind": g.kind, "floor_m2": round(floor * m2, 1), "walls_m": round(sum(1 for c in cells if c == WALL) * CELL_MM / 1000, 1)}
    things = clusters([k for k, c in enumerate(cells) if c == OBSTACLE], w, h, MIN_THING)
    if g.kind != "raster":
        out.update(carpet_m2=None, carpets=[], things=[], segments=None,
                   note="Векторная карта deebot-client не содержит слоёв ковров и препятствий — они есть только в растровой.")
        return out
    out["things"] = [_item(g, p, rooms) for p in things[:60]]
    out["things_m2"] = round(sum(p[0] for p in things) * m2, 2)
    carpet = [k for k in range(w * h) if d[k] == 1 and cells[k] == FLOOR]
    out["carpet_m2"] = round(len(carpet) * m2, 1)
    out["carpets"] = [_item(g, p, rooms) for p in clusters(carpet, w, h, MIN_CARPET)[:30]]
    by = {}
    for c in out["carpets"]:
        if c["room_id"]: by.setdefault(c["room_id"], [c["room"], 0.0]); by[c["room_id"]][1] += c["area_m2"]
    out["carpet_rooms"] = [{"id": k, "name": v[0], "area_m2": round(v[1], 1)} for k, v in by.items()]
    segs = 0
    for colour in range(10, 16):
        segs += len(clusters([k for k in range(w * h) if d[k] == colour], w, h, SEGMENT))
    out["segments"] = segs or None
    return out


def picture(g, marks, limit=200):
    """A small picture of the lidar layers: rows of 0 unknown, 1 floor, 2 wall, 3 possible
    obstacle, 4 carpet; `marks` (things, carpets, changes) as boxes in picture cells."""
    f = max(1, math.ceil(max(g.w, g.h) / limit)); W, H = math.ceil(g.w / f), math.ceil(g.h / f)
    rank = {"2": 4, "3": 3, "4": 2, "1": 1, "0": 0}; rows = []; d = g.detail
    for J in range(H):
        row = []
        for I in range(W):
            best = "0"
            for j in range(J * f, min(g.h, J * f + f)):
                for i in range(I * f, min(g.w, I * f + f)):
                    k = j * g.w + i; c = g.cells[k]
                    v = "4" if c == FLOOR and d is not None and d[k] == 1 else str(c)
                    if rank[v] > rank[best]: best = v
            row.append(best)
        rows.append("".join(row))
    # Robot millimetres of picture pixel (0, 0) and per pixel, for laying the Wi-Fi map over it
    # (deebot-client calc_point at rotation 0: x = svg x · 50, y = −svg y · 50).
    place = {"mm0": [g.ox * CELL_MM, -g.oy * CELL_MM], "mmpp": f * CELL_MM} if g.rotation == 0 else {}
    return {"w": W, "h": H, "rows": rows, **place,
            "marks": [{"kind": m.get("kind", "thing"), "box": [round(v / f, 1) for v in m["box"]]} for m in marks[:120]]}


def snapshot(g):
    """A compact copy of the lidar map to compare with the next one (robot frame, 50 mm cells)."""
    pack = lambda b: base64.b64encode(zlib.compress(bytes(b), 6)).decode()
    return {"ox": g.ox, "oy": g.oy, "w": g.w, "h": g.h, "kind": g.kind, "rotation": g.rotation,
            "cells": pack(g.cells), "detail": pack(g.detail) if g.detail is not None else None}


def unpack(s):
    from .explore import Grid
    g = Grid(s["w"], s["h"], s["ox"], s["oy"], bytearray(zlib.decompress(base64.b64decode(s["cells"]))), s["kind"], s.get("rotation") or 0)
    g.detail = bytearray(zlib.decompress(base64.b64decode(s["detail"]))) if s.get("detail") else None
    return g


def compare(old, new, rooms):
    """What changed between two lidar maps, matched cell by cell in SVG (= robot) coordinates."""
    if old.kind != new.kind or old.rotation != new.rotation:
        return {"comparable": False, "reason": "карта сменила формат или поворот — сравнивать нечего"}
    dx, dy = new.ox - old.ox, new.oy - old.oy
    if abs(dx - round(dx)) > 1e-6 or abs(dy - round(dy)) > 1e-6:
        return {"comparable": False, "reason": "клетки карт не совпадают"}
    dx, dy = round(dx), round(dy)
    both = after = 0; before = sum(1 for c in old.cells if c == FLOOR)     # all of it: a map that moved away shares nothing
    came, gone, grown, rug_in, rug_out = [], [], [], [], []
    od, nd = old.detail, new.detail
    for j in range(new.h):
        oj = j + dy
        for i in range(new.w):
            k = j * new.w + i; b = new.cells[k]; oi = i + dx
            a = old.cells[oj * old.w + oi] if 0 <= oi < old.w and 0 <= oj < old.h else UNKNOWN
            if b == FLOOR: after += 1
            if a == FLOOR:
                if b == FLOOR:
                    both += 1
                    if od is not None and nd is not None:
                        was = od[oj * old.w + oi] == 1; now = nd[k] == 1
                        if now and not was: rug_in.append(k)
                        elif was and not now: rug_out.append(k)
                elif b in (WALL, OBSTACLE): came.append(k)
            elif a in (WALL, OBSTACLE) and b == FLOOR: gone.append(k)
            elif a == UNKNOWN and b == FLOOR: grown.append(k)
    if before and both / min(before, max(1, after)) < 0.6:
        return {"comparable": False, "reason": "карта сильно отличается от прошлой — похоже, это другая или заново построенная карта"}
    w, h = new.w, new.h
    items = ([_item(new, p, rooms, "new") for p in clusters(came, w, h, MIN_CHANGE, True)[:20]]
             + [_item(new, p, rooms, "gone") for p in clusters(gone, w, h, MIN_CHANGE, True)[:20]]
             + [_item(new, p, rooms, "grown") for p in clusters(grown, w, h, MIN_GROWN)[:10]]
             + [_item(new, p, rooms, "rug_new") for p in clusters(rug_in, w, h, MIN_CARPET)[:10]]
             + [_item(new, p, rooms, "rug_gone") for p in clusters(rug_out, w, h, MIN_CARPET)[:10]])
    m2 = (CELL_MM / 1000) ** 2
    return {"comparable": True, "items": items, "floor_before_m2": round(before * m2, 1), "floor_after_m2": round(after * m2, 1)}


CHANGE_TEXT = {"new": "появилось препятствие", "gone": "освободилось место", "grown": "карта расширилась",
               "rug_new": "появился ковёр", "rug_gone": "ковёр убран"}


def describe(items):
    parts = []
    for x in items[:6]:
        where = (" · " + x["room"]) if x.get("room") else ""
        size = (_n(x["area_m2"]) + " м²") if x["kind"] in ("grown", "rug_new", "rug_gone") else (str(x["size_cm"][0]) + "×" + str(x["size_cm"][1]) + " см")
        parts.append(CHANGE_TEXT[x["kind"]] + where + " (" + size + ")")
    return "; ".join(parts) + ("; и ещё " + str(len(items) - 6) if len(items) > 6 else "")


# ---------------------------------------------------------------------------------- the engine
class Sensing:
    def __init__(self, engine):
        self.e = engine; self.clock = time.time
        self.values = {}; self.read_at = -1e9; self.read_error = None
        self.prev_status = None; self.snap_due = None; self.snap_at = -1e9; self.snapping = False
        engine.db.db.executescript("""
        CREATE TABLE IF NOT EXISTS wifi_samples(t REAL NOT NULL, frame TEXT NOT NULL, x REAL NOT NULL, y REAL NOT NULL, rssi REAL NOT NULL, run TEXT);
        CREATE INDEX IF NOT EXISTS wifi_samples_t ON wifi_samples(t);""")

    # ---- storage ----
    def _get(self, key):
        rows = self.e.db.rows("SELECT value FROM metadata WHERE key=?", (key,))
        try: return json.loads(rows[0]["value"]) if rows else None
        except (ValueError, TypeError): return None

    def _put(self, key, value):
        self.e.db.write("INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))

    # ---- binding the Home Assistant sensors ----
    async def bind(self, connector=DirectConnect, now=None, force=False):
        """Find the robot's Wi-Fi and mop sensors in Home Assistant, switch the RSSI sensor on if
        the integration left it off, remember them. Returns the channel state."""
        e = self.e; p = e.p; now = time.monotonic() if now is None else now
        if p.name != "home_assistant": return self._get("sensing_channel")
        ch = self._get("sensing_channel") or {}
        if not force and now - ch.get("mono", -1e9) < RETRY and ch.get("status") not in ("enabling", "waiting_idle") and ch.get("pid") == id(p):
            return ch
        found = dict(getattr(p, "sensor_entities", {}) or {}); inventory = None; notes = []; status = "ok"
        try:
            res = await ws_commands(p, [{"type": "config/entity_registry/list"}], connector=connector)
            entries = res[0] if res else None
        except Exception as exc:
            log.warning("entity registry unavailable: %s", type(exc).__name__); entries = None
        if isinstance(entries, list):
            rows = [x for x in entries if isinstance(x, dict) and isinstance(x.get("entity_id"), str)]
            device = next((x.get("device_id") for x in rows if x["entity_id"] == p.entity), None)
            mine = [x for x in rows if device and x.get("device_id") == device]
            inventory = [{"entity_id": x["entity_id"], "domain": x["entity_id"].split(".")[0], "key": x.get("translation_key"),
                          "name": x.get("name") or x.get("original_name") or x["entity_id"], "disabled_by": x.get("disabled_by")} for x in mine][:120]
            for key, role in ROLES.items():
                hits = [x for x in mine if x.get("platform") == "ecovacs" and x.get("translation_key") == key]
                if len(hits) != 1: continue
                x = hits[0]; ent = x["entity_id"]
                if x.get("disabled_by") == "user":
                    notes.append("«" + ent + "» выключен вами в Home Assistant — Vacuum его не включает"); found.pop(role, None); continue
                if x.get("disabled_by"):
                    if key not in ENABLE: found.pop(role, None); continue
                    if (e.state or {}).get("status") not in ("idle", "docked"):
                        status = "waiting_idle"; continue
                    if not await switch_on(p, ent, connector):
                        notes.append("Home Assistant не разрешил включить «" + ent + "» (нужны права администратора)"); status = "not_allowed"; continue
                    e.db.event("setup", {"result": "Включён датчик уровня Wi-Fi робота в Home Assistant: " + ent + ". Vacuum будет строить карту покрытия Wi-Fi во время уборок."})
                    for row in inventory:
                        if row["entity_id"] == ent: row["disabled_by"] = None
                    status = "enabling"
                found[role] = ent
            # v0.47: the ECOVACS integration creates the settings Vacuum changes (passes, carpet boost,
            # edges, safety switches…) disabled; without their entity a setting «does not apply».
            # Switched on only while the robot rests; never one the person disabled.
            if (e.state or {}).get("status") in ("idle", "docked"):
                on = []
                for x in mine:
                    if x.get("platform") == "ecovacs" and x.get("translation_key") in CONTROL_KEYS and x.get("disabled_by") == "integration":
                        if await switch_on(p, x["entity_id"], connector):
                            on.append(x["entity_id"])
                            for row in inventory:
                                if row["entity_id"] == x["entity_id"]: row["disabled_by"] = None
                if on:
                    e.db.event("setup", {"result": "Включены настройки робота в Home Assistant, которыми управляет Vacuum: " + ", ".join(on) +
                                         ". Через минуту они появятся в «Пульт → Мытьё и настройки»."})
                    self.e.controls_enabled = on
        else:
            try: states = await p._call("GET", "/api/states")
            except ProviderError: states = []
            stem = p.entity.split(".", 1)[-1]
            ids = [x.get("entity_id") for x in states if isinstance(x, dict)] if isinstance(states, list) else []
            for role, (domain, suffix) in SUFFIX.items():
                hits = [i for i in ids if isinstance(i, str) and i.startswith(domain + "." + stem) and i.endswith(suffix)]
                if len(hits) == 1: found[role] = hits[0]
            inventory = [{"entity_id": i, "domain": i.split(".")[0], "key": None, "name": i, "disabled_by": None}
                         for i in ids if isinstance(i, str) and i.split(".", 1)[-1].startswith(stem)][:120]
            notes.append("реестр сущностей Home Assistant недоступен — датчики найдены по именам, выключенные не видны")
            status = "no_registry"
        if found != getattr(p, "sensor_entities", None):
            p.sensor_entities = found
            try: remember(found)
            except (OSError, ValueError) as exc: log.warning("sensors not saved: %s", exc)
        ch = {"status": status, "entities": found, "notes": notes, "inventory": inventory, "mono": now, "pid": id(p), "at": stamp()}
        self._put("sensing_channel", ch)
        return ch

    # ---- reading ----
    async def tick(self):
        """Every cycle, outside the command lock: read the sensors, pair Wi-Fi with position,
        take a lidar snapshot after a clean."""
        e = self.e; p = e.p; now = self.clock(); status = (e.state or {}).get("status")
        cleaning = status == "cleaning"
        if hasattr(p, "sensors") and e.online and now - self.read_at >= (READ_CLEANING if cleaning else READ_IDLE):
            self.read_at = now
            try: self.values = await p.sensors() or {}; self.read_error = None
            except (ProviderError, ValueError, TypeError, KeyError, AttributeError) as exc:
                self.read_error = type(exc).__name__
            else:
                if cleaning: self.sample(now)
        mops = (self.values.get("mop_attached") or {}).get("state")
        if cleaning and self.prev_status != "cleaning":
            if mops == "off":
                e.db.event("sensing", {"kind": "mops", "text": "Уборка началась без установленных мопов: робот будет только пылесосить. Для мытья поставьте мопы на робота."})
        if self.prev_status in ("cleaning", "returning", "servicing") and status in ("docked", "idle"):
            self.snap_due = now + SNAP_AFTER
        self.prev_status = status
        if self.snap_due and now >= self.snap_due and now - self.snap_at >= SNAP_EVERY and not self.snapping:
            self.snap_due = None
            try: await self.lidar(auto=True)
            except Exception as exc: log.warning("lidar snapshot failed: %s", type(exc).__name__)

    def sample(self, now=None):
        """One Wi-Fi reading at the robot's last stored position (coverage.py recorder)."""
        raw = (self.values.get("rssi") or {}).get("state")
        try: rssi = float(raw)
        except (TypeError, ValueError): return
        if not -120 <= rssi <= 0: return
        run = getattr(self.e.coverage, "run", None)
        if not run: return
        rows = self.e.db.rows("SELECT t.t,t.x,t.y,r.frame FROM pose_track t JOIN pose_runs r ON r.id=t.run WHERE t.run=? ORDER BY t.t DESC LIMIT 1", (run,))
        if not rows or time.time() - rows[0]["t"] > POSE_FRESH: return
        r = rows[0]
        self.e.db.write("INSERT INTO wifi_samples VALUES(?,?,?,?,?,?)", (time.time(), r["frame"], r["x"], r["y"], rssi, run))

    # ---- lidar ----
    async def lidar(self, auto=False):
        """Read the lidar map now: its layers, and what changed since the last snapshot."""
        e = self.e
        if not hasattr(e.p, "map_image"): raise MapFormat("это подключение не отдаёт изображение карты")
        self.snapping = True
        try:
            try: content, mime = await e.p.map_image()
            except ProviderError as exc: raise MapFormat("изображение карты недоступно (" + str(exc)[:80] + ")") from None
            if mime != "image/svg+xml": raise MapFormat("карта отдаётся картинкой " + mime + ", а не SVG deebot-client")
            if not (e.map_data or {}).get("rooms") and hasattr(e, "refresh_map"):
                await e.refresh_map()                 # nobody opened the map yet: rooms name what the lidar saw
            m = e.map_data or {}; rooms, checked = rooms_mm(e); prev = self._get("sensing_snapshot")

            def work():
                g = read_svg(content, m.get("rotation") or 0)
                lay = layers(g, rooms)
                ch = compare(unpack(prev), g, rooms) if prev else None
                marks = [{**x, "kind": "thing"} for x in lay["things"]] + [{**x, "kind": "carpet"} for x in lay["carpets"]] + ((ch or {}).get("items") or [])
                lay["picture"] = picture(g, marks)
                return g, lay, ch
            g, lay, ch = await asyncio.to_thread(work)
        finally:
            self.snapping = False
        self.snap_at = self.clock()
        self._put("sensing_snapshot", snapshot(g))
        result = {"at": stamp(), "auto": auto, "layers": lay, "changes": ch, "rooms_checked": checked}
        self._put("sensing_lidar", result)
        if ch and ch.get("comparable") and ch["items"]:
            e.db.event("sensing", {"kind": "lidar", "text": "Лидар заметил изменения: " + describe(ch["items"]) + "."})
        return result

    # ---- Wi-Fi map ----
    def wifi(self):
        since = time.time() - WIFI_DAYS * 86400
        frames = self.e.db.rows("SELECT frame, COUNT(*) n FROM wifi_samples WHERE t>=? GROUP BY frame ORDER BY MAX(t) DESC", (since,))
        if not frames: return {"samples": 0, "cells": [], "weak": [], "rooms": []}
        frame = frames[0]["frame"]
        rows = self.e.db.rows("SELECT x,y,rssi FROM wifi_samples WHERE t>=? AND frame=?", (since, frame))
        grid = {}
        for r in rows: grid.setdefault((math.floor(r["x"] / WIFI_CELL_MM), math.floor(r["y"] / WIFI_CELL_MM)), []).append(r["rssi"])
        rooms, checked = rooms_mm(self.e)
        cells = []; per = {}
        for (i, j), v in grid.items():
            c = ((i + .5) * WIFI_CELL_MM, (j + .5) * WIFI_CELL_MM); med = statistics.median(v)
            rid, name = room_at(rooms, c) if frame in ("sim_mm", "robot_raw") else (None, None)
            cells.append({"i": i, "j": j, "center": [round(c[0]), round(c[1])], "rssi": round(med), "n": len(v), "room": name})
            if name: per.setdefault(name, []).extend(v)
        cells.sort(key=lambda c: (c["j"], c["i"]))
        weak = sorted([c for c in cells if c["rssi"] <= WEAK_DBM and c["n"] >= 2], key=lambda c: c["rssi"])[:12]
        all_ = [r["rssi"] for r in rows]
        return {"samples": len(rows), "frame": frame, "cell_mm": WIFI_CELL_MM, "cells": cells[:4000], "weak": weak,
                "min": round(min(all_)), "median": round(statistics.median(all_)), "max": round(max(all_)),
                "quality": quality(statistics.median(all_)), "rooms_checked": checked,
                "rooms": sorted([{"name": k, "rssi": round(statistics.median(v)), "quality": quality(statistics.median(v)), "n": len(v)} for k, v in per.items()], key=lambda r: r["rssi"])}

    # ---- the panel ----
    async def inventory(self):
        p = self.e.p
        if hasattr(p, "sensor_inventory"): rows = await p.sensor_inventory()
        else: rows = (self._get("sensing_channel") or {}).get("inventory") or []
        role_of = {v: k for k, v in (getattr(p, "sensor_entities", {}) or {}).items()}
        out = []
        for r in rows:
            key = r.get("key") or ""
            use = USES.get(key) or ("Ресурс расходников" if key.startswith("lifespan") else None)
            if r.get("domain") == "image": use = USES["map"]
            if r.get("domain") == "vacuum": use = "Управление и состояние"
            if r["entity_id"] == getattr(p, "error_entity", None): use = USES["error"]
            out.append({**r, "state": ("выключен вами" if r.get("disabled_by") == "user" else "выключен Home Assistant" if r.get("disabled_by") else "включён"),
                        "role": role_of.get(r["entity_id"]), "use": use})
        return out

    def public(self):
        p = self.e.p; ch = self._get("sensing_channel") or {}
        v = self.values; rssi = (v.get("rssi") or {}).get("state")
        try: dbm = round(float(rssi))
        except (TypeError, ValueError): dbm = None
        mops = (v.get("mop_attached") or {}).get("state")
        bound = dict(getattr(p, "sensor_entities", {}) or {}) if p.name == "home_assistant" else ({"rssi": "sim", "ssid": "sim", "mop_attached": "sim"} if hasattr(p, "sensors") else {})
        return {"rssi": dbm, "quality": quality(dbm), "ssid": (v.get("ssid") or {}).get("state"),
                "mops": {"on": True, "off": False}.get(mops), "bound": bound, "channel": {k: ch.get(k) for k in ("status", "notes", "at")},
                "read_error": self.read_error, "lidar": self._get("sensing_lidar")}

    def summary(self):
        v = self.values; rssi = (v.get("rssi") or {}).get("state")
        try: dbm = round(float(rssi))
        except (TypeError, ValueError): dbm = None
        return {"rssi": dbm, "mops": {"on": True, "off": False}.get((v.get("mop_attached") or {}).get("state"))}


def remember(found):
    from .setup import config_path, load_config, save_config
    import os
    saved = {}
    load_config(config_path(), saved); saved["HA_SENSOR_ENTITIES"] = json.dumps(found, separators=(",", ":")); save_config(config_path(), saved)
    os.environ["HA_SENSOR_ENTITIES"] = saved["HA_SENSOR_ENTITIES"]


# ---------------------------------------------------------------------------------------- routes
@router.get("")
async def read(req: Request):
    e = req.app.state.engine
    return {**e.sensing.public(), "inventory": await e.sensing.inventory()}


@router.post("/bind")
async def bind(req: Request):
    e = req.app.state.engine
    if e.p.name != "home_assistant": raise HTTPException(409, "Датчики привязываются только при подключении через Home Assistant")
    ch = await e.sensing.bind(force=True)
    return {**e.sensing.public(), "channel": {k: ch.get(k) for k in ("status", "notes", "at")}, "inventory": await e.sensing.inventory()}


@router.post("/lidar")
async def lidar(req: Request):
    e = req.app.state.engine
    if e.sensing.snapping: raise HTTPException(409, "Карта уже читается")
    try: return {"available": True, **await e.sensing.lidar()}
    except MapFormat as exc: return {"available": False, "reason": str(exc)}


@router.get("/wifi")
async def wifi(req: Request):
    return req.app.state.engine.sensing.wifi()


@router.post("/carpets")
async def carpets(req: Request):
    """Mark the rooms where the lidar sees carpet as carpet rooms in «Тонкая настройка»."""
    from . import tuning
    e = req.app.state.engine
    last = e.sensing._get("sensing_lidar") or {}
    found = [r for r in (last.get("layers") or {}).get("carpet_rooms") or [] if r["area_m2"] >= 0.5]
    if not found: raise HTTPException(409, "На последнем снимке лидара нет ковров площадью от 0,5 м² в комнатах карты")
    known = {str(r.get("id")) for r in (e.map_data or {}).get("rooms") or []}
    ids = [r["id"] for r in found if r["id"] in known]
    async with e.lock:
        t = tuning.load(e.db)
        merged = list(dict.fromkeys(list(t.carpet_rooms) + ids))[:50]
        t = tuning.Tuning.model_validate({**t.model_dump(), "carpet_rooms": merged})
        tuning.save(e.db, t)
    e.db.event("sensing", {"kind": "carpets", "text": "Комнаты с коврами по данным лидара: " + ", ".join(r["name"] for r in found if r["id"] in known) + "."})
    return {"carpet_rooms": merged, "added": [r["name"] for r in found if r["id"] in known]}
