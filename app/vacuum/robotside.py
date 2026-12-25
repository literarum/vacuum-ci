"""What is stored on the robot itself (v0.54): floors, its own no-go and no-mop zones, its «do not
disturb», its cleaning log, and the station stop. Until now only ECOVACS HOME showed these.

Everything here is read from the robot's own answers, so it needs a connection that returns them
(Vacuum's built-in Home Assistant). A write counts as done only when reading back shows it.

Evidence (not from a robot of Vacuum's own; every write is therefore proved by a read-back):
- getCachedMapInfo {info:[{mid,name,using,built,index}]}; setCachedMapInfo {act:"userchangemap"}: ecovacs-deebot.js,
  captures of the ECOVACS app (DeebotUniverse/client.py#2027);
- getMapSet_V2 {mid,type:"vw"|"mw"}: subsets = base64 LZMA of [[id,("1"),x,y,...]] (deebot-client GetMapSetV2);
- setMapSubSet {act:"add"|"del"}: ecovacs-deebot.js AddMapVirtualBoundary / DeleteMapVirtualBoundary;
- getBlock / setBlock {enable,start,end}: ecovacs-deebot.js;
- stationAction {act:4,type}: captures of the ECOVACS app;
- getFurnitureInfo_V2 {mid}: content "x,y;x,y;…;<type>" in mm, type 20 is a carpet (client.py#2088, DEEBOT T80 OMNI),
  8 a bed (client.py#2030). No source names the other numbers, so they are shown as numbers."""
import base64
import json
import lzma
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .providers import ProviderError

router = APIRouter(prefix="/api/robot")
KINDS = {"vw": "Запретная зона", "mw": "Без мытья"}
NEEDS = "Нужны ответы робота: они доступны через встроенный Home Assistant Vacuum"
STATION = {"wash": 4, "dry": 2, "empty": 1}


def unpack(value):
    """ECOVACS «LZMA alone» with a 4-byte size (the standard has 8), or plain JSON."""
    if isinstance(value, list): return value
    if not isinstance(value, str) or len(value) > 400_000: return []
    if value.lstrip().startswith("["): raw = value.encode()
    else:
        b = base64.b64decode(value, validate=True)
        def read(size): return lzma.LZMADecompressor(lzma.FORMAT_ALONE).decompress(b[:5] + size + b[9:], 2_000_000)
        # Some builds of liblzma (Python for Windows and macOS) refuse a stream that names its size and
        # also carries an end mark; the same stream read by its end mark is fine everywhere.
        try: raw = read(b[5:9] + b"\0\0\0\0")
        except lzma.LZMAError: raw = read(b"\xff" * 8)[:int.from_bytes(b[5:9], "little")]
    return json.loads(raw)


def pack(rows):
    """The same format, for the simulator and tests."""
    raw = json.dumps(rows, separators=(",", ":")).encode()
    z = lzma.compress(raw, lzma.FORMAT_ALONE, filters=[{"id": lzma.FILTER_LZMA1, "dict_size": 1 << 18, "lc": 3, "lp": 0, "pb": 2}])
    return base64.b64encode(z[:5] + len(raw).to_bytes(4, "little") + z[13:]).decode()


def parse_zones(data, kind):
    out = []
    for row in unpack(data.get("subsets") or "[]"):
        if isinstance(row, dict): row = [row.get("mssid")] + (unpack(row["value"]) if isinstance(row.get("value"), str) else row.get("value") or [])
        row = list(row); id = str(row.pop(0))
        if len(row) % 2: row.pop(0)
        pts = [round(float(v)) for v in row]
        if len(pts) >= 4: out.append({"id": id, "kind": kind, "points": [[pts[i], pts[i + 1]] for i in range(0, len(pts), 2)], "line": len(pts) == 4})
    return out


THINGS = {20: "Ковёр", 8: "Кровать"}


def parse_things(data):
    """Furniture and carpets the robot keeps on its own map."""
    out = []
    for r in (data or {}).get("info") or []:
        if not isinstance(r, dict) or type(r.get("type")) is not int: continue
        pts = []
        for p in str(r.get("content") or "").split(";"):
            m = re.fullmatch(r"\s*(-?\d{1,6}(?:\.\d+)?),(-?\d{1,6}(?:\.\d+)?)\s*", p)
            if m: pts.append([round(float(m[1])), round(float(m[2]))])
        if 3 <= len(pts) <= 40: out.append({"id": str(r.get("fid", len(out)))[:20], "type": r["type"], "name": THINGS.get(r["type"]) or f"Предмет (тип {r['type']})", "carpet": r["type"] == 20, "points": pts})
    return out[:200]


class Zone(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["vw", "mw"]
    points: list[tuple[int, int]] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def shape(self):
        if len(self.points) == 3: raise ValueError("A line has two points, an area four")
        if any(abs(v) > 1_000_000 for p in self.points for v in p) or len(set(self.points)) != len(self.points): raise ValueError("Invalid zone")
        if self.kind == "mw" and len(self.points) != 4: raise ValueError("A no-mop zone is an area")
        return self


class Floor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mid: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")


class Silence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enable: bool
    start: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    end: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class RobotSide:
    def __init__(self, e): self.e = e

    async def ask(self, command, params=None):
        fw = self.e.firmware
        if not fw.can_read(): raise HTTPException(409, NEEDS)
        try: a = await fw.ask(command, params or {})
        except ProviderError: raise HTTPException(502, "Команда не дошла через Home Assistant") from None
        fw.record(command + (":" + params["type"] if command == "getMapSet_V2" else ""), a, None)
        if not a or a.get("code") is None: raise HTTPException(504, "Робот не ответил. Попробуйте ещё раз")
        if a["code"] != 0: raise HTTPException(409, "Прошивка робота этого не поддерживает (код ECOVACS " + str(a["code"]) + ")")
        return a.get("data")

    async def floors(self):
        d = await self.ask("getCachedMapInfo"); rows = (d or {}).get("info") if isinstance(d, dict) else None
        out = []
        for m in rows or []:
            if not isinstance(m, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", str(m.get("mid", ""))) or m.get("built") == 0: continue
            out.append({"mid": str(m["mid"]), "name": str(m.get("name") or "")[:60] or "Карта " + str(len(out) + 1), "using": m.get("using") == 1})
        return out

    async def current(self):
        m = next((f for f in await self.floors() if f["using"]), None)
        if not m: raise HTTPException(409, "Робот не назвал свою текущую карту")
        return m["mid"]

    def idle(self):
        st = self.e.state or {}
        if st.get("status") not in ("idle", "docked") or self.e.workflows.active() or self.e.follow.busy(): raise HTTPException(409, "Idle robot required")

    async def switch(self, mid):
        self.idle(); rows = await self.floors()
        if mid not in [f["mid"] for f in rows]: raise HTTPException(404, "У робота нет такой карты")
        await self.ask("setCachedMapInfo", {"act": "userchangemap", "userUsing": 1, "mid": mid})
        now = await self.floors()
        if not next(f for f in now if f["mid"] == mid)["using"]: raise HTTPException(409, "Робот принял команду, но карту не сменил")
        self.e.last_map = float("-inf")
        if hasattr(self.e.p, "_rooms"): self.e.p._rooms = None
        self.e.db.event("robotside", {"result": "Карта робота: " + next(f["name"] for f in now if f["mid"] == mid)})
        return now

    async def zones(self, mid=None):
        mid = mid or await self.current(); out = []
        for kind in KINDS:
            d = await self.ask("getMapSet_V2", {"mid": mid, "type": kind})
            try: out += parse_zones(d or {}, kind)
            except (ValueError, TypeError, KeyError, lzma.LZMAError, EOFError): raise HTTPException(502, "Робот ответил, но формат его зон Vacuum не понял") from None
        return mid, out

    async def things(self):
        return parse_things(await self.ask("getFurnitureInfo_V2", {"mid": await self.current()}))

    async def add(self, z):
        self.idle(); mid, before = await self.zones(); flat = [v for p in z.points for v in p]
        await self.ask("setMapSubSet", {"act": "add", "mid": mid, "type": z.kind, "value": json.dumps(flat, separators=(",", ":"))})
        _, after = await self.zones(mid); old = {(x["kind"], x["id"]) for x in before}
        new = [x for x in after if (x["kind"], x["id"]) not in old and x["kind"] == z.kind]
        if not new: raise HTTPException(409, "Робот принял команду, но зона на нём не появилась. Создайте её в ECOVACS HOME")
        self.e.passport.set("robot_zones", "verified", "Зона создана и прочитана обратно")
        return new[-1], after

    async def remove(self, kind, id):
        self.idle(); mid, before = await self.zones()
        if not any(x["kind"] == kind and x["id"] == id for x in before): raise HTTPException(404, "У робота нет такой зоны")
        await self.ask("setMapSubSet", {"act": "del", "mid": mid, "type": kind, "mssid": id})
        _, after = await self.zones(mid)
        if any(x["kind"] == kind and x["id"] == id for x in after): raise HTTPException(409, "Робот принял команду, но зона осталась. Удалите её в ECOVACS HOME")
        return after

    async def prove_zones(self):
        """The passport's check: a small no-mop square is written, read back and removed again."""
        p = self.e.passport; pose = await self.e.p.pose() if hasattr(self.e.p, "pose") else None
        x, y = (int(pose["x"]), int(pose["y"])) if pose and not pose.get("invalid") else (0, 0)
        z = Zone(kind="mw", points=[(x + 600, y + 600), (x + 900, y + 600), (x + 900, y + 900), (x + 600, y + 900)])
        try: made, _ = await self.add(z)
        except HTTPException as exc:
            p.set("robot_zones", "unsupported" if "код ECOVACS" in str(exc.detail) else "failed", str(exc.detail)); return p.public()
        try: await self.remove("mw", made["id"])
        except HTTPException as exc: p.set("robot_zones", "failed", "Пробная зона создана, но не удалилась: " + str(exc.detail))
        else: p.set("robot_zones", "verified", "Зона создана, прочитана обратно и удалена")
        return p.public()

    async def quiet_stop(self):
        """Stop the drying because a clean starts now (the command lock is already held)."""
        order = {"act": 4, "type": STATION["dry"]}
        if self.e.p.name == "simulator": await self.e.p.raw("stationAction", order)
        else: await self.ask("stationAction", order)

    async def stop_station(self):
        from .station import normalize
        now = normalize((self.e.state or {}).get("station")); what = {"washing": "wash", "drying": "dry", "spinDrying": "dry", "emptying": "empty"}.get(now)
        if not what: raise HTTPException(409, "Станция сейчас не моет и не сушит")
        if self.e.p.name == "simulator": await self.e.p.raw("stationAction", {"act": 4, "type": STATION[what]})
        else: await self.ask("stationAction", {"act": 4, "type": STATION[what]})
        op = self.e.station.active()
        if op and op["status"] != "uncertain": self.e.station.change(op, "ended", "Остановлено человеком")
        self.e.db.event("station", {"action": what, "status": "stopped"})
        await self.e.refresh(force=True)
        return {"stopped": what, "station": (self.e.state or {}).get("station")}


# ---- the robot's own cleaning log -----------------------------------------------------------------
STOP = {1: "закончена", 2: "остановлена с кнопки робота", 3: "остановлена из приложения", 4: "прервана"}


def logs(rows):
    out = []
    for r in rows or []:
        if not isinstance(r, dict): continue
        num = lambda k: r[k] if type(r.get(k)) in (int, float) and 0 <= r[k] < 1e11 else None
        if num("ts") is None: continue
        out.append({"at": num("ts"), "area": num("area"), "seconds": num("last"), "type": str(r.get("type") or "")[:40], "reason": STOP.get(r.get("stopReason"))})
    return sorted(out, key=lambda r: -r["at"])[:100]


# ---- firmware and security --------------------------------------------------------------------------
def version(text):
    m = re.match(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?", str(text or ""))
    return tuple(int(x or 0) for x in m.groups()) if m else None


def security(info):
    """Only what the public advisory says; the T30C is not named in it."""
    v = version(info.get("sw_version")); model = str(info.get("model") or "")
    note = {"advisory": "CISA ICSA-25-135-19: у DEEBOT T30 и ряда других моделей станция принимала поддельные обновления; исправлено в прошивках начиная с 1.100.0 (для T30).",
            "applies": "НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА, относится ли это к T30C: модель в сообщении не названа.",
            "advice": "Держите прошивку робота и станции последней: ECOVACS HOME → робот → «Обновление прошивки»."}
    exact = bool(re.search(r"\bT30S?\b(?!\s*C)", model.upper())) and "T30C" not in model.upper()
    if exact and v: note["applies"] = "Прошивка вашего робота " + ("старше исправленной — обновите её." if v < (1, 100, 0) else "уже с исправлением.")
    return {"model": model or None, "firmware": info.get("sw_version"), **note}


def side(req): return req.app.state.engine.robotside


@router.get("/floors")
async def floors(req: Request):
    s = side(req)
    async with s.e.lock: return {"floors": await s.floors()}


@router.post("/floors")
async def change_floor(b: Floor, req: Request):
    s = side(req)
    async with s.e.lock: return {"floors": await s.switch(b.mid)}


@router.get("/zones")
async def zones(req: Request):
    s = side(req)
    async with s.e.lock: mid, rows = await s.zones()
    return {"mid": mid, "zones": rows, "kinds": KINDS}


@router.post("/zones")
async def add_zone(z: Zone, req: Request):
    s = side(req)
    async with s.e.lock: made, rows = await s.add(z)
    return {"created": made, "zones": rows}


@router.get("/things")
async def things(req: Request):
    s = side(req)
    # A firmware that does not know the request has no furniture on its map: that is an answer, not a failure.
    async with s.e.lock:
        try: return {"things": await s.things(), "reason": None}
        except HTTPException as x:
            if x.status_code == 409: return {"things": [], "reason": str(x.detail)}
            raise


@router.delete("/zones/{kind}/{id}")
async def delete_zone(kind: Literal["vw", "mw"], id: str, req: Request):
    s = side(req)
    async with s.e.lock: return {"zones": await s.remove(kind, id)}


def silence(d):
    if not isinstance(d, dict): raise HTTPException(502, "Робот ответил непонятно")
    t = lambda v: ":".join(p.zfill(2) for p in str(v or "").split(":")[:2]) if re.fullmatch(r"\d{1,2}:\d{1,2}(:\d{1,2})?", str(v or "")) else None
    return {"enable": d.get("enable") in (1, True), "start": t(d.get("start")), "end": t(d.get("end"))}


@router.get("/dnd")
async def dnd(req: Request):
    s = side(req)
    async with s.e.lock: return silence(await s.ask("getBlock"))


@router.put("/dnd")
async def set_dnd(b: Silence, req: Request):
    s = side(req)
    async with s.e.lock:
        await s.ask("setBlock", {"enable": int(b.enable), "start": b.start, "end": b.end}); now = silence(await s.ask("getBlock"))
    if now["enable"] != b.enable or (b.enable and (now["start"], now["end"]) != (b.start, b.end)): raise HTTPException(409, "Робот принял команду, но оставил прежнее время")
    return now


@router.get("/logs")
async def clean_logs(req: Request):
    s = side(req)
    if not hasattr(s.e.p, "clean_logs"): return {"available": False, "reason": NEEDS, "logs": []}
    try: rows = await s.e.p.clean_logs()
    except ProviderError: return {"available": False, "reason": "ECOVACS не отдал журнал", "logs": []}
    return {"available": rows is not None, "reason": None if rows is not None else NEEDS, "logs": logs(rows)}


@router.get("/security")
async def firmware_security(req: Request):
    p = side(req).e.p
    try: info = await p.device_info() if hasattr(p, "device_info") else {}
    except ProviderError: info = {}
    return security(info)


@router.post("/station/stop")
async def station_stop(req: Request):
    s = side(req)
    async with s.e.lock: return await s.stop_station()
