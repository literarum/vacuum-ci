"""What the robot's own track tells about the home (v0.39): rooms it entered, rooms it never entered
(usually a closed door), the passages it used between rooms (doors and openings) and the places it
could not reach even on a second visit (furniture, obstacles).

The track is in the robot's frame (millimetres); rooms come from the robot's map. They can only be
compared when both are in a known common frame:
- simulator: map units × 20 = millimetres (exact, by construction);
- Home Assistant ECOVACS: room polygons from the map sensor and getPos are both raw robot
  coordinates. That is how ECOVACS reports them, but it is NOT verified on a live T30C, so every
  result is marked «unverified».
Any other combination returns None and the caller says the comparison is impossible.
"""
from shapely.geometry import Point, Polygon, box


def scale_for(frame, mapdata):
    """Millimetres per map unit, or None when track and map frames are not known to match."""
    if frame == "sim_mm" and mapdata.get("simulated"): return 20.0, True
    if frame == "robot_raw" and mapdata.get("geometry_source") == "ha_sensor": return 1.0, False
    return None


def rooms_of(mapdata):
    out = []
    for r in mapdata.get("rooms") or []:
        try:
            g = Polygon(r["polygon"])
            if g.is_valid and g.area > 0: out.append((r["id"], r.get("name") or r["id"], g))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def room_at(rooms, x, y, slack):
    p = Point(x, y)
    for rid, _, g in rooms:
        if g.buffer(slack).contains(p): return rid
    return None


def visits(mapdata, tracks, frame):
    """{"visited": {room: points}, "closed": [rooms never entered], "doors": [...], "verified": bool}."""
    sc = scale_for(frame, mapdata)
    rooms = rooms_of(mapdata)
    if not sc or not rooms: return None
    mm, verified = sc
    slack = 150 / mm        # 15 cm: a wall's thickness of tolerance
    seen = {rid: 0 for rid, _, _ in rooms}; crossings = {}
    for t in tracks:
        prev = None
        for p in t:
            if p is None: prev = None; continue
            x, y = p[0] / mm, p[1] / mm
            rid = room_at(rooms, x, y, slack)
            inside = room_at(rooms, x, y, 0)      # a visit counts only inside the room itself
            if inside: seen[inside] += 1
            if rid and prev and prev[0] != rid:
                key = tuple(sorted((prev[0], rid)))
                crossings.setdefault(key, []).append(((prev[1] + x) / 2, (prev[2] + y) / 2))
            if rid: prev = (rid, x, y)
    names = {rid: n for rid, n, _ in rooms}
    doors = []
    for (a, b), pts in crossings.items():
        cx = sum(p[0] for p in pts) / len(pts); cy = sum(p[1] for p in pts) / len(pts)
        doors.append({"rooms": [a, b], "names": [names[a], names[b]], "point": [round(cx, 1), round(cy, 1)], "passes": len(pts)})
    return {"visited": {k: v for k, v in seen.items() if v >= 3},
            "closed": [rid for rid, n in seen.items() if n < 3], "names": names, "doors": doors,
            "verified": verified, "mm_per_unit": mm}


def door_feature(rooms, door, mm, index):
    """A short line across the wall between two rooms, through the crossing point."""
    polys = {rid: g for rid, _, g in rooms}
    a, b = polys.get(door["rooms"][0]), polys.get(door["rooms"][1])
    p = Point(door["point"])
    if a is None or b is None: return None
    pa = a.exterior.interpolate(a.exterior.project(p)); pb = b.exterior.interpolate(b.exterior.project(p))
    pts = [(round(pa.x, 2), round(pa.y, 2)), (round(pb.x, 2), round(pb.y, 2))]
    if pa.distance(pb) < 1e-3:            # rooms touch: a 0.8 m marker along x
        h = 400 / mm; pts = [(round(p.x - h, 2), round(p.y, 2)), (round(p.x + h, 2), round(p.y, 2))]
    return {"id": f"auto-door-{index}", "name": ("Дверь: " + " ↔ ".join(door["names"]))[:80], "kind": "door", "points": pts,
            "category": "auto", "note": "Найдено по треку: здесь робот проезжал между комнатами."}


def obstacle_features(rects_mm, mm, rooms):
    out = []
    for i, r in enumerate(rects_mm or []):
        x1, y1, x2, y2 = (v / mm for v in r["rect"])
        g = box(x1, y1, x2, y2)
        inside = next((n for _, n, poly in rooms if poly.intersects(g)), None)
        out.append({"id": f"auto-obstacle-{i}", "name": ("Препятствие" + (" · " + inside if inside else ""))[:80], "kind": "obstacle",
                    "points": [(round(x1, 2), round(y1, 2)), (round(x2, 2), round(y1, 2)), (round(x2, 2), round(y2, 2)), (round(x1, 2), round(y2, 2))],
                    "category": "auto", "note": f"Робот не смог сюда заехать даже при повторном заходе ({r.get('gap_m2', '?')} м²): мебель, ножки или узкий проём."})
    return out
