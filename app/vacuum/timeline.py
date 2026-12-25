"""«Дом по дням» (v0.56, ТЗ SYS-04): the map as it was and the rooms cleaned by any past day.

A version of the map is kept only when the robot's rooms really changed (a new scan, a division, a
rename), separately for every map of the robot, so floors do not count as changes. Nothing is
reconstructed: before the first kept version the page says that there is none, and a room without a
recorded clean is «нет данных», not «dirty»."""
import json
import time

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/timeline")
KEEP = 200


def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS map_versions(id INTEGER PRIMARY KEY, at REAL NOT NULL, frame TEXT NOT NULL, rooms TEXT NOT NULL)")


def rooms_of(m):
    """Names and outlines only; outlines are optional: many robots give just a list of rooms."""
    out = [{"id": str(r["id"]), "name": str(r.get("name") or r["id"]), "polygon": r.get("polygon") or None} for r in (m or {}).get("rooms") or []]
    return sorted(out, key=lambda r: r["id"])


def record(e):
    """After a fresh map. A temporary map of an unknown place is not a version of the home."""
    m = e.map_data or {}; rooms = rooms_of(m)
    if not rooms or any(x and x.active() for x in (getattr(e, "here", None), getattr(e, "explore", None))): return
    frame = str(m.get("source_frame") or m.get("kind") or "map"); data = json.dumps(rooms, ensure_ascii=False, sort_keys=True)
    last = e.db.rows("SELECT rooms FROM map_versions WHERE frame=? ORDER BY id DESC LIMIT 1", (frame,))
    if last and last[0]["rooms"] == data: return
    e.db.write("INSERT INTO map_versions(at,frame,rooms) VALUES(?,?,?)", (time.time(), frame, data))
    e.db.write("DELETE FROM map_versions WHERE id NOT IN (SELECT id FROM map_versions ORDER BY id DESC LIMIT ?)", (KEEP,))


def changes(old, new):
    """What a person would notice, in words. Numbers are the robot's own and are given anew after a
    scan, so a room is first looked for by its name and only then by its number."""
    if old is None: return []
    names = [r["name"] for r in old]; left = {r["id"]: r for r in old}; pairs = []; rest = []
    for r in new:
        same = next((o for o in left.values() if o["name"] == r["name"] and names.count(r["name"]) == 1), None)
        if same: pairs.append((left.pop(same["id"]), r))
        else: rest.append(r)
    out = []
    for r in rest:
        o = left.get(r["id"])
        # The same number and the same outline under another name: it was renamed. Otherwise it is another room.
        if o and o["polygon"] == r["polygon"]: del left[r["id"]]; out.append(f"«{o['name']}» теперь «{r['name']}»")
        else: out.append(f"Появилась комната «{r['name']}»")
    out += [f"Нет комнаты «{o['name']}»" for o in left.values()]
    out += [f"Изменились границы: «{r['name']}»" for o, r in pairs if o["polygon"] and r["polygon"] and o["polygon"] != r["polygon"]]
    return out


@router.get("")
async def timeline(req: Request):
    e = req.app.state.engine; before = {}; maps = []
    for r in e.db.rows("SELECT id,at,frame,rooms FROM map_versions ORDER BY id"):
        rooms = json.loads(r["rooms"]); maps.append({"at": r["at"], "frame": r["frame"], "rooms": rooms, "changes": changes(before.get(r["frame"]), rooms)}); before[r["frame"]] = rooms
    m = e.map_data or {}
    return {"maps": maps, "frame": str(m.get("source_frame") or m.get("kind") or "map"),
            "visits": e.db.rows("SELECT at,room,name,passes FROM room_visits ORDER BY at")}
