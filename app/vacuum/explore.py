"""v0.44 «Разведка территории»: Vacuum itself finds every place where the robot's map ends in the
unknown — floor that stops without a wall — and sends the robot exactly there, wave after wave,
until no such place the robot can drive to is left. The firmware adds what the robot sees to its
saved map; Vacuum checks after every visit what changed and keeps a grown map as a plan version.

What is not duplicated (and how it differs):
- «Обследовать новое пространство» (mission): one survey run, the robot decides where to go;
- «Полное пересканирование»: a new map from scratch;
- «Дополнить карту по пути пульта» / «Уборка с места»: only where a person drove or put the robot;
- «Пропущенные места» (after-clean visits): spots inside the map the track missed.
Here the targets are the map's own open edges (frontiers), found by Vacuum, visited one by one,
checked after each visit, and new edges found behind them are visited next.

Where the edges come from (nothing guessed; deebot-client 18.8 source, src/map/*.rs):
- the map image Home Assistant serves for an ECOVACS robot is deebot-client's SVG;
- older maps: an embedded indexed PNG, 1 pixel = 50 mm (PIXEL_WIDTH), palette (background_image.rs):
  transparent = never seen, #badaff floor, #4e96e2 wall, #1a81ed carpet, #dee9fb «not scanned space»,
  #edf3fb «possible obstacle», six room colours (= floor); the image sits at viewBox (min_x, min_y),
  and a robot coordinate (x, y) in mm is drawn at (x/50, −y/50) (calc_point, rotation 0);
- newer maps (MapInfo): the explored area is drawn as a filled outline (class «u»), the walls as the
  same outline stroked (class «f o s2»), and a point the firmware marks as not connected becomes a
  move («m») — a gap in the wall. Rotation 90/180/270 is applied to these (calc_point).
A frontier is floor touching never-seen space with no wall between. Openings narrower than 40 cm
are listed as «щели» and never driven into: the robot cannot pass them.

The robot is sent with the ECOVACS customArea zone (the same command «Пропущенные места» use) in the
survey profile (lowest suction, mops not used). Whether the firmware drives into never-seen cells of
a zone is not published (НЕТ ДАННЫХ ДЛЯ НАДЁЖНОГО ВЫВОДА); reaching the edge is what matters: the
lidar sees beyond it from there, and the comparison after the visit says what really happened.
Not verified on a live T30C: which of the two map forms it sends, and that customArea takes the
same coordinates as the map. If the map cannot be read, the page says so and nothing is sent.
"""
import asyncio
import base64
import json
import math
import re
import struct
import time
import uuid
import zlib
from collections import deque

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import autotune
from .commands import Command
from .providers import ProviderError, stamp

CELL_MM = 50                 # deebot-client PIXEL_WIDTH
UNKNOWN, FLOOR, WALL, OBSTACLE = 0, 1, 2, 3
_ROOM_RGB = [(0xa2, 0xbc, 0xe7), (0xec, 0xd0, 0x99), (0x9b, 0xd4, 0xda), (0xec, 0xc6, 0xc9), (0xd7, 0xbc, 0xe3), (0xc3, 0xe2, 0xb6)]
RGB = {(0xba, 0xda, 0xff): FLOOR, (0x1a, 0x81, 0xed): FLOOR, (0x4e, 0x96, 0xe2): WALL,
       (0xde, 0xe9, 0xfb): UNKNOWN, (0xed, 0xf3, 0xfb): OBSTACLE, **{c: FLOOR for c in _ROOM_RGB}}
# v0.45 (sensing.py): what the lidar map says beyond floor/wall — carpet, and the room colour a
# newer robot paints each room with (index % 6: a colour, not a room id).
DETAIL = {(0x1a, 0x81, 0xed): 1, **{c: 10 + k for k, c in enumerate(_ROOM_RGB)}}
MAX_SIDE = 800               # deebot-client MAP_MAX_SIZE
PASSABLE = 8                 # cells: an opening of 40 cm or more can be explored
CLEAR = 4                    # cells (20 cm) from anything that is not floor: where the robot's centre can be
NEAR_MM = 700                # a frontier this close to a visited one is the same place
PAD_MM = 700                 # zone margin around an edge
PUSH_MM = 900                # and how far it reaches into the unknown
MIN_SIDE_MM = 1400
MAX_SIDE_MM = 3600
MIN_BATTERY = 40             # to start
RUN_BATTERY = 30             # to send the next visit; below it the robot charges first
RESUME_BATTERY = 80
BUSY_LIMIT = 900       # v0.57: a session that could not go on waited for six hours before
START_GRACE = 180
VISIT_LIMIT = 3600           # one visit longer than this is stopped
HOME_WAIT = 900
SETTLE = 15                  # s for the map to arrive after a visit
LOST = {"1068", "1088", "410", "420"}
PHASES = {"go": "Еду к следующей границе", "run": "Разведываю", "settle": "Смотрю, что добавилось на карте",
          "charge": "Подзаряжаюсь, потом продолжу", "wait": "Жду", "home": "Возвращаюсь на станцию",
          "done": "Разведка завершена", "failed": "Разведка не удалась", "cancelled": "Разведка остановлена"}


class MapFormat(Exception):
    """The map image cannot be read for exploration; the text says why (in Russian)."""


# ---------------------------------------------------------------------------------- the map image
def png_indexed(data, detail=None):
    """(width, height, cells, unrecognised share) from deebot-client's indexed PNG. With a list
    `detail`, a bytearray of DETAIL values (0 none, 1 carpet, 10+k room colour k) is appended to it."""
    if data[:8] != b"\x89PNG\r\n\x1a\n": raise MapFormat("растр карты не PNG")
    pos = 8; w = h = None; plte = b""; trns = b""; idat = []
    while pos + 8 <= len(data):
        ln, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + ln]; pos += 12 + ln
        if typ == b"IHDR":
            w, h, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or ctype != 3 or interlace: raise MapFormat("растр карты в незнакомом формате")
            if not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE): raise MapFormat("растр карты слишком велик")
        elif typ == b"PLTE": plte = body
        elif typ == b"tRNS": trns = body
        elif typ == b"IDAT": idat.append(body)
        elif typ == b"IEND": break
    if not w or not plte: raise MapFormat("в растре карты нет палитры")
    want = (w + 1) * h
    d = zlib.decompressobj(); raw = d.decompress(b"".join(idat), want + 1)
    if len(raw) != want: raise MapFormat("растр карты повреждён")
    lut = []; dlut = bytearray(256)
    for i in range(256):
        if i < len(trns) and trns[i] == 0: lut.append(UNKNOWN); continue          # transparent: never seen
        rgb = tuple(plte[i * 3:i * 3 + 3])
        lut.append(RGB.get(rgb, -1) if len(rgb) == 3 else -1); dlut[i] = DETAIL.get(rgb, 0)
    cells = bytearray(w * h); prev = bytearray(w); odd = 0; seen = 0
    extra = bytearray(w * h) if detail is not None else None
    for y in range(h):
        f = raw[y * (w + 1)]; line = bytearray(raw[y * (w + 1) + 1:(y + 1) * (w + 1)])
        if f == 1:
            for x in range(1, w): line[x] = (line[x] + line[x - 1]) & 255
        elif f == 2:
            for x in range(w): line[x] = (line[x] + prev[x]) & 255
        elif f == 3:
            for x in range(w): line[x] = (line[x] + (((line[x - 1] if x else 0) + prev[x]) >> 1)) & 255
        elif f == 4:
            for x in range(w):
                a = line[x - 1] if x else 0; b = prev[x]; c = prev[x - 1] if x else 0
                p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif f != 0: raise MapFormat("растр карты повреждён")
        for x in range(w):
            k = lut[line[x]]
            if k < 0: odd += 1; k = UNKNOWN
            elif k != UNKNOWN: seen += 1
            cells[y * w + x] = k
        if extra is not None: extra[y * w:(y + 1) * w] = bytes(line).translate(dlut)
        prev = line
    if extra is not None: detail.append(extra)
    return w, h, cells, odd / max(1, odd + seen)


def _attrs(text):
    return dict(re.findall(r'([\w:-]+)="([^"]*)"', text))


_NUM = r"-?(?:\d+\.?\d*|\.\d+)(?:e-?\d+)?"


def path_points(d):
    """Subpaths [[(x, y), …], …] of the M/m/L/l/H/h/V/v/Z paths deebot-client writes (points.rs)."""
    toks = re.findall(r"[MmLlHhVvZz]|" + _NUM, d)
    subs, cur = [], []; x = y = 0.0; cmd = None; k = 0
    while k < len(toks):
        t = toks[k]
        if t[0].isalpha():
            cmd = t; k += 1
            if cmd in "Zz" and cur:
                if len(cur) > 1: subs.append(cur + [cur[0]])
                x, y = cur[0]; cur = [cur[0]]
            continue
        if cmd is None or cmd in "Zz": break
        if cmd in "MmLl":
            if k + 1 >= len(toks) or toks[k + 1][0].isalpha(): break
            a, b = float(toks[k]), float(toks[k + 1]); k += 2
            nx, ny = (a, b) if cmd in "ML" else (x + a, y + b)
            if cmd in "Mm":
                if len(cur) > 1: subs.append(cur)
                cur = [(nx, ny)]; cmd = "L" if cmd == "M" else "l"     # pairs after a move are line-tos
            else:
                cur.append((nx, ny))
            x, y = nx, ny
        else:
            v = float(toks[k]); k += 1
            if cmd in "Hh": x = v if cmd == "H" else x + v
            else: y = v if cmd == "V" else y + v
            cur.append((x, y))
    if len(cur) > 1: subs.append(cur)
    return subs


class Grid:
    """Cells of 50 mm in SVG units: cell (i, j) covers SVG x ∈ [ox+i, ox+i+1), y ∈ [oy+j, oy+j+1)."""

    def __init__(self, w, h, ox, oy, cells, kind, rotation=0):
        self.w, self.h, self.ox, self.oy, self.cells, self.kind, self.rotation = w, h, ox, oy, cells, kind, rotation
        self.charger = None; self.robot = None; self.detail = None

    def at(self, i, j):
        return self.cells[j * self.w + i] if 0 <= i < self.w and 0 <= j < self.h else UNKNOWN

    def to_mm(self, sx, sy):
        """SVG point → robot millimetres (inverse of deebot-client calc_point)."""
        r = self.rotation
        if r == 90: return sy * CELL_MM, sx * CELL_MM
        if r == 180: return -sx * CELL_MM, sy * CELL_MM
        if r == 270: return -sy * CELL_MM, -sx * CELL_MM
        return sx * CELL_MM, -sy * CELL_MM

    def cell_mm(self, i, j):
        return self.to_mm(self.ox + i + 0.5, self.oy + j + 0.5)

    def to_cell(self, sx, sy):
        return int(math.floor(sx - self.ox)), int(math.floor(sy - self.oy))

    def floor_m2(self):
        return sum(1 for c in self.cells if c == FLOOR) * (CELL_MM / 1000) ** 2


def _fill(cells, w, h, ox, oy, subs, value):
    """Even-odd scanline fill of polygons (SVG units) into cells."""
    edges = []
    for s in subs:
        for (x1, y1), (x2, y2) in zip(s, s[1:] + s[:1]):
            if y1 != y2: edges.append((x1, y1, x2, y2))
    for j in range(h):
        yc = oy + j + 0.5; xs = []
        for x1, y1, x2, y2 in edges:
            if (y1 <= yc < y2) or (y2 <= yc < y1): xs.append(x1 + (yc - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        for a, b in zip(xs[0::2], xs[1::2]):
            i0 = max(0, int(math.ceil(a - ox - 0.5))); i1 = min(w - 1, int(math.floor(b - ox - 0.5)))
            for i in range(i0, i1 + 1): cells[j * w + i] = value


def _line(cells, w, h, ox, oy, subs, value):
    for s in subs:
        for (x1, y1), (x2, y2) in zip(s, s[1:]):
            n = max(1, int(math.ceil(max(abs(x2 - x1), abs(y2 - y1)) * 2)))
            for k in range(n + 1):
                i = int(math.floor(x1 + (x2 - x1) * k / n - ox)); j = int(math.floor(y1 + (y2 - y1) * k / n - oy))
                if 0 <= i < w and 0 <= j < h: cells[j * w + i] = value


def read_svg(content, rotation=0):
    """The robot's map image (deebot-client SVG) as a Grid, or MapFormat with the reason."""
    if isinstance(content, bytes):
        if len(content) > 6_000_000: raise MapFormat("карта слишком велика")
        content = content.decode("utf-8", "replace")
    if "<svg" not in content[:2000]: raise MapFormat("карта отдаётся картинкой без разметки (не SVG deebot-client): границ неизвестного по ней не найти")
    uses = {}
    for m in re.finditer(r"<use\b([^>]*)>", content):
        a = _attrs(m.group(1)); ref = a.get("href") or a.get("xlink:href")
        try: uses.setdefault(ref, (float(a["x"]), float(a["y"])))
        except (KeyError, ValueError): pass
    img = re.search(r"<image\b([^>]*)>", content)
    if img:
        a = _attrs(img.group(1)); href = a.get("href") or a.get("xlink:href") or ""
        if not href.startswith("data:image/png;base64,"): raise MapFormat("растр карты не встроен в SVG")
        if rotation not in (None, 0):
            # deebot-client turns positions and the trace but not the raster: they would not match.
            raise MapFormat("карта повёрнута в настройках интеграции, а растр deebot-client не поворачивается — "
                            "совместить его с координатами робота нельзя (поставьте поворот 0°)")
        layers = []
        w, h, cells, odd = png_indexed(base64.b64decode(href[22:], validate=False), layers)
        if odd > 0.02: raise MapFormat("цвета растра не совпадают с палитрой deebot-client — формат изменился")
        try: ox, oy = float(a["x"]), float(a["y"])
        except (KeyError, ValueError): raise MapFormat("у растра карты нет положения") from None
        if int(float(a.get("width", w))) != w or int(float(a.get("height", h))) != h: raise MapFormat("размер растра не совпадает с разметкой")
        g = Grid(w, h, ox, oy, cells, "raster", 0); g.detail = layers[0]
    else:
        vb = re.search(r'viewBox="(' + _NUM + r")[ ,](" + _NUM + r")[ ,](" + _NUM + r")[ ,](" + _NUM + r')"', content)
        if not vb: raise MapFormat("в карте нет ни растра, ни контура")
        ox, oy, vw, vh = (float(v) for v in vb.groups())
        w, h = int(math.ceil(vw)) + 2, int(math.ceil(vh)) + 2; ox -= 1; oy -= 1
        if w > MAX_SIDE + 4 or h > MAX_SIDE + 4: raise MapFormat("контур карты слишком велик")
        area, walls, rooms, seen_rooms = [], [], [], False
        for m in re.finditer(r'<g\b([^>]*)>(.*?)</g>', content, re.S):
            cls = set(_attrs(m.group(1)).get("class", "").split())
            tags = [_attrs(p.group(1)) for p in re.finditer(r"<path\b([^>]*)>", m.group(2))]
            paths = [path_points(t.get("d", "")) for t in tags]
            if cls == {"u"}: area += [s for p in paths for s in p]
            elif {"f", "o"} <= cls: walls += [s for p in paths for s in p]
            elif cls == {"ru"}: rooms += [s for p in paths for s in p]
            elif cls <= {"o"} and not seen_rooms and any(re.fullmatch(r"r\d", t.get("class", "")) for t in tags):
                # deebot-client 18.x with block lines (map data type "6") draws no "u" group: the explored
                # area is then the union of the room polygons (first room group; the later one holds the lines).
                seen_rooms = True; rooms += [s for p in paths for s in p]
        union = not area
        if union: area = rooms
        if not area or not walls: raise MapFormat("в векторной карте нет контура исследованной области")
        cells = bytearray(w * h)
        for part in ([[s] for s in area] if union else [area]):      # room polygons overlap: fill each (a union)
            _fill(cells, w, h, ox, oy, part, FLOOR)
        _line(cells, w, h, ox, oy, walls, WALL)
        g = Grid(w, h, ox, oy, cells, "vector", rotation if rotation in (0, 90, 180, 270) else 0)
    g.charger = uses.get("#c"); g.robot = uses.get("#d")
    return g


def svg_rooms(content):
    """v0.47: room polygons of deebot-client's SVG in drawing order and the viewBox, for clickable
    rooms over the map picture. deebot-client draws them in the order of the robot's map data and
    writes no room id; which polygon is which room is matched by the caller (see app.py)."""
    if isinstance(content, bytes): content = content.decode("utf-8", "replace")
    vb = re.search(r'viewBox="(' + _NUM + r")[ ,](" + _NUM + r")[ ,](" + _NUM + r")[ ,](" + _NUM + r')"', content[:4000])
    if not vb: return None, []
    for m in re.finditer(r'<g\b([^>]*)>(.*?)</g>', content, re.S):
        cls = set(_attrs(m.group(1)).get("class", "").split())
        if not cls <= {"o"}: continue
        tags = [_attrs(p.group(1)) for p in re.finditer(r"<path\b([^>]*)>", m.group(2))]
        if not tags or not all(re.fullmatch(r"r\d", t.get("class", "")) for t in tags): continue
        out = []
        for t in tags:
            subs = path_points(t.get("d", ""))
            out.append([[round(x, 1), round(y, 1)] for x, y in max(subs, key=len)] if subs else [])
        return [float(v) for v in vb.groups()], out
    return [float(v) for v in vb.groups()], []


# ------------------------------------------------------------------------------- frontier analysis
def clearance(g):
    """Chessboard distance (cells) from every cell to the nearest cell that is not floor."""
    w, h, c = g.w, g.h, g.cells; big = w + h; d = [0 if c[k] != FLOOR else big for k in range(w * h)]
    for j in range(h):
        for i in range(w):
            k = j * w + i
            if not d[k]: continue
            if i == 0 or j == 0 or i == w - 1 or j == h - 1: d[k] = 1; continue
            d[k] = min(d[k], d[k - 1] + 1, d[k - w] + 1, d[k - w - 1] + 1, d[k - w + 1] + 1)
    for j in range(h - 1, -1, -1):
        for i in range(w - 1, -1, -1):
            k = j * w + i
            if not d[k]: continue
            if i < w - 1: d[k] = min(d[k], d[k + 1] + 1)
            if j < h - 1:
                d[k] = min(d[k], d[k + w] + 1)
                if i < w - 1: d[k] = min(d[k], d[k + w + 1] + 1)
                if i > 0: d[k] = min(d[k], d[k + w - 1] + 1)
    return d


def reachable(g, dist):
    """Cells the robot's centre can reach from its station (or itself); None when neither is on the map."""
    w, h = g.w, g.h
    starts = [p for p in (g.charger, g.robot) if p]
    seed = None
    for sx, sy in starts:
        ci, cj = g.to_cell(sx, sy); best = None
        for j in range(max(0, cj - 20), min(h, cj + 21)):
            for i in range(max(0, ci - 20), min(w, ci + 21)):
                if dist[j * w + i] >= CLEAR:
                    dd = (i - ci) ** 2 + (j - cj) ** 2
                    if best is None or dd < best[0]: best = (dd, i, j)
        if best: seed = best[1:]; break
    if not seed: return None
    seen = bytearray(w * h); q = deque([seed]); seen[seed[1] * w + seed[0]] = 1
    while q:
        i, j = q.popleft()
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            a, b = i + di, j + dj
            if 0 <= a < w and 0 <= b < h:
                k = b * w + a
                if not seen[k] and dist[k] >= CLEAR: seen[k] = 1; q.append((a, b))
    return seen


def frontiers(g, nogo=()):
    """Every open edge of the map: [{kind: target|narrow|unreachable|nogo, center, rect, width_m, …}]."""
    w, h, c = g.w, g.h, g.cells
    edge = bytearray(w * h); out_dir = {}
    for j in range(h):
        for i in range(w):
            if c[j * w + i] != FLOOR: continue
            unk = [(di, dj) for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)) if g.at(i + di, j + dj) == UNKNOWN]
            if not unk: continue
            if g.kind == "vector" and any(g.at(i + a, j + b) == WALL for a in (-1, 0, 1) for b in (-1, 0, 1)):
                continue      # the drawn outline is the wall; its line and the fill may differ by a cell
            edge[j * w + i] = 1; out_dir[j * w + i] = (sum(d[0] for d in unk), sum(d[1] for d in unk))
    dist = clearance(g); reach = reachable(g, dist)
    found = []; seen = bytearray(w * h)
    for start in range(w * h):
        if not edge[start] or seen[start]: continue
        q = deque([start]); seen[start] = 1; cl = []
        while q:
            k = q.popleft(); cl.append(k); i, j = k % w, k // w
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    a, b = i + di, j + dj
                    if 0 <= a < w and 0 <= b < h:
                        kk = b * w + a
                        if edge[kk] and not seen[kk]: seen[kk] = 1; q.append(kk)
        if len(cl) < 2: continue            # one stray pixel is noise, not a gap
        xs = [k % w for k in cl]; ys = [k // w for k in cl]
        span = max(max(xs) - min(xs), max(ys) - min(ys)) + 1 + (2 if g.kind == "vector" else 0)   # the cell kept off each wall end
        ci, cj = sum(xs) / len(xs), sum(ys) / len(ys)
        center = g.to_mm(g.ox + ci + 0.5, g.oy + cj + 0.5)
        vx = sum(out_dir[k][0] for k in cl); vy = sum(out_dir[k][1] for k in cl); n = math.hypot(vx, vy) or 1.0
        # direction into the unknown, in cells → in millimetres (same transform as points)
        p0 = g.to_mm(0, 0); p1 = g.to_mm(vx / n, vy / n); ux, uy = p1[0] - p0[0], p1[1] - p0[1]; un = math.hypot(ux, uy) or 1.0
        ux, uy = ux / un, uy / un
        corners = [g.cell_mm(min(xs), min(ys)), g.cell_mm(max(xs), max(ys))]
        x1 = min(p[0] for p in corners) - PAD_MM; x2 = max(p[0] for p in corners) + PAD_MM
        y1 = min(p[1] for p in corners) - PAD_MM; y2 = max(p[1] for p in corners) + PAD_MM
        if ux > 0.3: x2 += PUSH_MM
        if ux < -0.3: x1 -= PUSH_MM
        if uy > 0.3: y2 += PUSH_MM
        if uy < -0.3: y1 -= PUSH_MM
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        sw = min(MAX_SIDE_MM, max(MIN_SIDE_MM, x2 - x1)); sh = min(MAX_SIDE_MM, max(MIN_SIDE_MM, y2 - y1))
        rect = [round(cx - sw / 2), round(cy - sh / 2), round(cx + sw / 2), round(cy + sh / 2)]
        if span < PASSABLE: kind = "narrow"
        elif reach is not None and not any(reach[b * w + a] for k in cl for a in range(max(0, k % w - CLEAR - 2), min(w, k % w + CLEAR + 3))
                                           for b in range(max(0, k // w - CLEAR - 2), min(h, k // w + CLEAR + 3))):
            kind = "unreachable"
        elif any(z.contains(_pt(center)) for z in nogo): kind = "nogo"
        else: kind = "target"
        found.append({"kind": kind, "center": [round(center[0]), round(center[1])], "rect": rect, "width_m": round(span * CELL_MM / 1000, 2),
                      "cells": [min(xs), min(ys), max(xs), max(ys)]})
    found.sort(key=lambda f: -f["width_m"])
    return found, reach is not None


def _pt(p):
    from shapely.geometry import Point
    return Point(p)


def preview(g, found, limit=240):
    """A small picture of what exploration sees: rows of 0 unknown / 1 floor / 2 wall / 3 obstacle."""
    f = max(1, math.ceil(max(g.w, g.h) / limit)); W, H = math.ceil(g.w / f), math.ceil(g.h / f)
    rank = {WALL: 3, FLOOR: 2, OBSTACLE: 1, UNKNOWN: 0}; rows = []
    for J in range(H):
        row = []
        for I in range(W):
            best = UNKNOWN
            for j in range(J * f, min(g.h, J * f + f)):
                for i in range(I * f, min(g.w, I * f + f)):
                    v = g.cells[j * g.w + i]
                    if rank[v] > rank[best]: best = v
            row.append(str(best))
        rows.append("".join(row))
    def cell(p): i, j = g.to_cell(*p); return [round(i / f, 1), round(j / f, 1)]
    return {"w": W, "h": H, "rows": rows, "kind": g.kind,
            "edges": [{"kind": x["kind"], "box": [round(v / f, 1) for v in x["cells"]], "width_m": x["width_m"]} for x in found[:80]],
            "charger": cell(g.charger) if g.charger else None, "robot": cell(g.robot) if g.robot else None}


# ----------------------------------------------------------------------------------- the session
class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visits: int = Field(default=20, ge=1, le=40)


class Explore:
    def __init__(self, engine):
        self.e = engine; self.settle = SETTLE; self.look_cache = None; self.clock = time.time

    # ---- storage ----
    def _get(self, key):
        rows = self.e.db.rows("SELECT value FROM metadata WHERE key=?", (key,))
        try: return json.loads(rows[0]["value"]) if rows else None
        except (ValueError, TypeError): return None

    def _put(self, key, value):
        if value is None: self.e.db.write("DELETE FROM metadata WHERE key=?", (key,))
        else: self.e.db.write("INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))

    def session(self): return self._get("explore_session")

    def active(self):
        s = self.session()
        return bool(s and s.get("phase") not in ("done", "failed", "cancelled"))

    def log(self, s, text, event=True):
        s.setdefault("log", []).append({"at": stamp(), "text": text}); s["log"] = s["log"][-60:]; s["note"] = text
        if event: self.e.db.event("explore", {"id": s["id"], "text": text})

    def counts(self, s):
        t = s.get("targets") or []
        return {k: sum(1 for x in t if x["status"] == k) for k in ("queued", "done", "stuck", "going")}

    def summary(self):
        s = self.session()
        if not s: return None
        return {"id": s["id"], "active": s["phase"] not in ("done", "failed", "cancelled"), "phase": s["phase"],
                "title": PHASES.get(s["phase"], s["phase"]), "note": s.get("note") or "", "visits": s.get("visits", 0),
                "limit": s["limit"], **self.counts(s)}

    # ---- the map ----
    async def look(self):
        """Read the robot's map image now and find its open edges. Never sends a robot command."""
        e = self.e
        if not hasattr(e.p, "map_image"):
            raise MapFormat("это подключение не отдаёт изображение карты")
        try: content, mime = await e.p.map_image()
        except ProviderError as exc: raise MapFormat("изображение карты недоступно (" + str(exc)[:80] + ")") from None
        if mime != "image/svg+xml": raise MapFormat("карта отдаётся картинкой " + mime + ", а не SVG deebot-client: границ неизвестного по ней не найти")
        m = e.map_data or {}
        try: nogo = e.follow.nogo("sim_mm" if m.get("simulated") else "robot_raw")
        except Exception: nogo = []

        def work():
            g = read_svg(content, m.get("rotation") or 0)
            return (g, *frontiers(g, nogo))
        # Pure computation on up to 800×800 cells: off the event loop, so STOP is never delayed.
        g, found, checked = await asyncio.to_thread(work)
        self.look_cache = {"at": self.clock(), "grid": g, "found": found, "checked": checked}
        return g, found, checked

    def analysis(self, g, found, checked):
        by = {k: [f for f in found if f["kind"] == k] for k in ("target", "narrow", "unreachable", "nogo")}
        return {"map_kind": {"raster": "растр", "vector": "контур"}[g.kind], "floor_m2": round(g.floor_m2(), 1),
                "targets": len(by["target"]), "narrow": len(by["narrow"]), "unreachable": len(by["unreachable"]), "nogo": len(by["nogo"]),
                "reach_checked": checked,
                "narrow_list": [{"center": f["center"], "width_m": f["width_m"]} for f in by["narrow"][:20]],
                "preview": preview(g, found)}

    # ---- start / stop ----
    def blocked(self):
        e = self.e; st = e.state or {}
        if e.drive.active(): return "роботом управляют с пульта"
        if e.here.active(): return "идёт уборка с места"
        if e.workflows.active(): return "выполняется программа уборки"
        if e.trials.active(): return "идёт полная проверка робота"
        if e.station.occupied(): return "станция ещё выполняет операцию"
        if e.follow.state: return "идёт проход после уборки"
        if e.db.rows("SELECT id FROM missions WHERE status IN ('ready','running') LIMIT 1"): return "идёт миссия"
        if st.get("status") not in ("idle", "docked"): return e.busy_reason().split(": ", 1)[-1].rstrip(".")
        return None

    async def start_locked(self, body):
        e = self.e
        await e.refresh(force=True)
        if not e.online: raise HTTPException(503, "Нет связи с роботом: разведка не начата")
        if self.active(): raise HTTPException(409, "Разведка уже идёт")
        why = self.blocked()
        if why: raise HTTPException(409, "Сейчас нельзя: " + why)
        if (e.caps or {}).get("zone") not in ("declared", "verified", "simulated", "experimental"):
            raise HTTPException(409, "У этого подключения нет зональной уборки: послать робота к границе карты нельзя")
        b = (e.state or {}).get("battery")
        if b is None or b < MIN_BATTERY: raise HTTPException(409, "Заряд " + str(b) + "%: для разведки нужно от " + str(MIN_BATTERY) + "%")
        from . import quiet
        try:
            if quiet.inside(quiet.settings(e.db), __import__("datetime").datetime.now().astimezone()): raise HTTPException(409, "Сейчас тихие часы")
        except HTTPException: raise
        except Exception: pass
        try: g, found, checked = await self.look()
        except MapFormat as exc: raise HTTPException(409, "Разведка недоступна: " + str(exc)) from None
        targets = [f for f in found if f["kind"] == "target"]
        if not targets:
            a = self.analysis(g, found, checked)
            raise HTTPException(409, "На карте нет открытых границ, до которых робот может доехать" +
                                (": щелей уже 40 см — " + str(a["narrow"]) if a["narrow"] else "") +
                                (", недоступных — " + str(a["unreachable"]) if a["unreachable"] else "") + ".")
        from .anywhere import snapshot
        m = await e.refresh_map()
        s = {"id": uuid.uuid4().hex[:12], "started": self.clock(), "phase": "go", "limit": body.visits, "visits": 0, "wave": 1,
             "memory": {}, "log": [], "floor0": round(g.floor_m2(), 2), "map_before": snapshot(m) if not m.get("stale") else None,
             "targets": [self._target(f, 1) for f in targets]}
        e.alerts.clear("explore:failed")
        self.log(s, "Разведка начата: открытых границ " + str(len(targets)) + ", пол на карте " + _n(round(g.floor_m2(), 1)) + " м². "
                 "Робот поедет к каждой, после каждой проверю карту и найду новые.")
        self._put("explore_session", s)
        return await self.step(s)

    def _target(self, f, wave):
        return {"id": uuid.uuid4().hex[:6], "center": f["center"], "rect": f["rect"], "width_m": f["width_m"], "status": "queued",
                "tries": 0, "wave": wave, "note": ""}

    async def cancel_locked(self, by="person"):
        s = self.session()
        if not s or not self.active(): raise HTTPException(409, "Разведка не идёт")
        if (self.e.state or {}).get("status") in ("cleaning", "paused") and s.get("run"):
            await self.send(s, "stop", {}, "cancel")
        return await self.end(s, "cancelled", "Разведка остановлена вами." if by == "person" else by)

    def overridden(self, action):
        s = self.session()
        if not s or not self.active(): return
        s["overridden"] = action; self._put("explore_session", s)

    async def end(self, s, phase, text):
        await self.restore(s)
        s["phase"] = phase; s["ended"] = self.clock(); s["result"] = text
        self.log(s, text)
        self._put("explore_last", s); self._put("explore_session", None)
        if phase == "failed": self.e.alerts.raise_("explore:failed", "Разведка территории не удалась", text, level="warning")
        return s

    async def restore(self, s):
        if not s.get("memory"): return
        done, skipped = await autotune.restore(self.e, s["memory"], "explore-" + s["id"] + "-restore")
        s["memory"] = {}
        if done or skipped: s["restore_text"] = autotune.text(done, skipped, "Настройки возвращены")

    async def send(self, s, action, args, tag):
        try:
            row = await self.e.run_locked(Command(action=action, args=args, key="explore-" + s["id"] + "-" + tag))
        except HTTPException as exc:
            d = exc.detail
            return False, d if isinstance(d, str) else str(d.get("message", d)) if isinstance(d, dict) else str(d)
        return row["status"] in ("acknowledged", "verified"), row.get("detail") or row["status"]

    # ---- the loop ----
    async def tick_locked(self):
        s = self.session()
        if not s or s.get("phase") in ("done", "failed", "cancelled"): return
        await self.step(s)

    async def step(self, s):
        e = self.e; st = e.state or {}; now = self.clock()
        if s.get("overridden"):
            return await self.end(s, "cancelled", "Остановлено вами: " + ("робот отправлен на станцию." if s["overridden"] == "dock" else "разведка прервана."))
        if e.drive.active(): return await self.end(s, "cancelled", "Остановлено: роботом стали управлять с пульта.")
        if not e.online:
            since = s.setdefault("offline_since", now)
            if now - since > 600: return await self.end(s, "failed", "Нет связи с роботом больше 10 минут.")
            self._put("explore_session", s); return s
        s.pop("offline_since", None)
        out = await {"go": self.go, "run": self.run, "settle": self.after, "charge": self.charge, "wait": self.go, "home": self.home}[s["phase"]](s, st, now)
        if out is not None and out.get("phase") not in ("done", "failed", "cancelled"): self._put("explore_session", out)
        return out

    def _next(self, s, st):
        q = [t for t in s["targets"] if t["status"] == "queued"]
        if not q: return None
        pose = st.get("pose") or {}
        here = s.get("last_center") or ([pose["x"], pose["y"]] if isinstance(pose.get("x"), (int, float)) and pose.get("frame") else None)
        q.sort(key=lambda t: (t["wave"], math.dist(here, t["center"]) if here else 0))
        return q[0]

    async def go(self, s, st, now):
        status = st.get("status")
        if s["visits"] >= s["limit"]:
            return await self.wrap(s, "Достигнут предел разведки: " + str(s["limit"]) + " поездок. Остальные границы можно разведать в следующий раз.")
        if now - s["started"] > 6 * 3600:
            return await self.wrap(s, "Разведка идёт больше 6 часов — заканчиваю.")
        t = self._next(s, st)
        if not t: return await self.wrap(s, None)
        if status not in ("idle", "docked") or self.e.station.occupied():
            since = s.setdefault("busy_since", now)
            if now - since > BUSY_LIMIT: return await self.end(s, "failed", "Робот больше 15 минут не освобождается: " + self.e.busy_reason().split(": ", 1)[-1] + " Разведка остановлена, настройки возвращены.")
            return s
        s.pop("busy_since", None)
        if time.monotonic() < getattr(self.e, "pending_start_until", 0): return s     # the last start is still being confirmed
        battery = st.get("battery") or 0
        if battery < RUN_BATTERY:
            s["phase"] = "charge"; self.log(s, "Заряд " + str(battery) + "% — сначала подзаряжусь до " + str(RESUME_BATTERY) + "%, потом продолжу.")
            if status != "docked": await self.send(s, "dock", {}, "charge-" + str(s["visits"]))
            return s
        from . import quiet
        try: q = quiet.inside(quiet.settings(self.e.db), __import__("datetime").datetime.now().astimezone())
        except Exception: q = False
        if q:
            if s["phase"] != "wait": s["phase"] = "wait"; self.log(s, "Тихие часы — продолжу разведку, когда они закончатся.")
            return s
        if not s.get("tuned"):
            s["tuned"] = True
            done, skipped = await autotune.apply(self.e, {"survey": True}, "explore-" + s["id"] + "-survey", s["memory"])
            self.log(s, "Режим разведки: только езда и карта. " + autotune.text(done, skipped), event=False)
            self.e.coverage.fast(seconds=6 * 3600, purpose="scan")
        s["visits"] += 1; t["status"] = "going"; t["tries"] += 1
        ok, why = await self.send(s, "zone", {"rect": t["rect"], "count": 1}, "visit-" + str(s["visits"]))
        if not ok:
            # A refusal is not an answer about the edge: it stays in the queue, the visit is not counted.
            t["status"] = "queued"; t["tries"] -= 1; s["visits"] -= 1
            s["fails"] = s.get("fails", 0) + 1
            if s["fails"] >= 3: return await self.end(s, "failed", "Робот трижды не принял поездку к границе: " + why)
            self.log(s, "Поездка к границе не принята (" + why + ") — попробую ещё раз."); return s
        s["fails"] = 0; s["phase"] = "run"
        s["run"] = {"at": now, "seen": None, "target": t["id"], "code0": _digits(st.get("error")), "done0": st.get("completion") == "workComplete"}
        self.log(s, "Поездка " + str(s["visits"]) + ": к границе шириной " + _n(t["width_m"]) + " м (волна " + str(t["wave"]) + ").")
        return s

    async def run(self, s, st, now):
        r = s["run"]; status = st.get("status"); code = _digits(st.get("error"))
        fresh = code if code and code != r.get("code0") else ""
        if fresh in LOST:
            await self.send(s, "stop", {}, "lost-" + str(s["visits"]))
            return await self.end(s, "failed", "Робот потерял положение (код ECOVACS " + fresh + ") — остановил его, чтобы он не испортил карту. "
                                  "Поставьте его на станцию.")
        if status == "error":
            return await self.end(s, "failed", "Робот сообщил об ошибке (" + str(st.get("error")) + ") — подробности в оповещении.")
        if status in ("cleaning", "servicing") and not r["seen"]: r["seen"] = now
        if not r["seen"]:
            # The command ledger knows when the robot was seen cleaning after this visit's start
            # (engine.watch_outcome), even if the whole zone fitted between two of our reads.
            row = self.e.db.rows("SELECT status FROM commands WHERE key=?", ("explore-" + s["id"] + "-visit-" + str(s["visits"]),))
            if row and row[0]["status"] == "verified": r["seen"] = r["at"]
        if not r["seen"]:
            # A tiny zone done between two reads. «workComplete» left over from an earlier clean does not
            # count: the robot may still be standing on its station, about to leave.
            if st.get("completion") == "workComplete" and now - r["at"] > 2 and (status == "returning" or (status in ("docked", "idle") and not r.get("done0"))):
                return await self.visited(s, st, now)
            if now - r["at"] > START_GRACE:
                self._target_by(s, r["target"])["note"] = "робот не начал поездку"
                self._target_by(s, r["target"])["status"] = "stuck"
                s["phase"] = "go"; s["run"] = None; self.log(s, "Робот не начал поездку за 3 минуты — пропускаю эту границу.")
            return s
        if status in ("cleaning", "paused", "servicing"):
            if now - r["seen"] > VISIT_LIMIT:
                await self.send(s, "stop", {}, "long-" + str(s["visits"]))
                self.log(s, "Поездка идёт больше часа — остановил её.")
                return await self.visited(s, st, now)
            return s
        return await self.visited(s, st, now)

    def _target_by(self, s, tid):
        return next(t for t in s["targets"] if t["id"] == tid)

    async def visited(self, s, st, now):
        t = self._target_by(s, s["run"]["target"]); s["last_center"] = t["center"]
        more = any(x["status"] == "queued" for x in s["targets"])
        if st.get("status") == "returning" and (st.get("battery") or 0) >= RUN_BATTERY + 5:
            # Going home after every zone would double the way: stand still, look, go on from here.
            ok, _ = await self.send(s, "stop", {}, "stay-" + str(s["visits"]))
            s["stopped"] = ok
        s["phase"] = "settle"; s["settle_at"] = now; s["run"] = None; s["visited"] = t["id"]; s["more"] = more
        return s

    async def after(self, s, st, now):
        if now - s["settle_at"] < self.settle: return s
        if st.get("status") in ("cleaning",): return s
        t = self._target_by(s, s["visited"])
        try: g, found, checked = await self.look()
        except MapFormat as exc:
            return await self.wrap(s, "Карту после поездки прочитать не удалось: " + str(exc) + ".")
        floor = round(g.floor_m2(), 2); gain = round(floor - s.get("floor_last", s["floor0"]), 2); s["floor_last"] = floor
        open_ = [f for f in found if f["kind"] == "target"]
        near = [f for f in open_ if math.dist(f["center"], t["center"]) < NEAR_MM]
        if near and gain < 0.5:
            if t["tries"] >= 2:
                t["status"] = "stuck"; t["note"] = "робот доехал, но карта здесь не растёт: дальше лидар ничего не видит"
                self.log(s, "Граница у (" + _xy(t["center"]) + ") не продвинулась после двух поездок — оставляю её.")
            else:
                t["status"] = "queued"; t["center"] = near[0]["center"]; t["rect"] = near[0]["rect"]
                self.log(s, "Граница почти не продвинулась — попробую её ещё раз позже.", event=False)
        else:
            t["status"] = "done"; t["gain_m2"] = max(0.0, gain)
            self.log(s, "Граница разведана" + (": карта выросла на " + _n(gain) + " м²." if gain >= 0.1 else "."))
        added = 0
        for f in open_:
            # An edge still open next to a visited one is visited again (as the next wave); next to
            # one already queued or given up it is the same place.
            if any(math.dist(f["center"], x["center"]) < NEAR_MM for x in s["targets"] if x["status"] != "done"): continue
            s["targets"].append(self._target(f, t["wave"] + 1)); added += 1
        if added:
            s["wave"] = max(s["wave"], t["wave"] + 1)
            self.log(s, "За разведанным открылось новых границ: " + str(added) + ".")
        s["narrow"] = [{"center": f["center"], "width_m": f["width_m"]} for f in found if f["kind"] == "narrow"][:20]
        s["unreachable"] = sum(1 for f in found if f["kind"] == "unreachable")
        s["phase"] = "go"
        if (st.get("battery") or 0) < RUN_BATTERY and st.get("status") != "docked":
            s["phase"] = "charge"; await self.send(s, "dock", {}, "charge-" + str(s["visits"]))
            self.log(s, "Заряд " + str(st.get("battery")) + "% — еду подзарядиться, потом продолжу.")
        return s

    async def charge(self, s, st, now):
        status = st.get("status"); b = st.get("battery") or 0
        if status == "docked" and b >= RESUME_BATTERY:
            s["phase"] = "go"; self.log(s, "Заряд " + str(b) + "% — продолжаю разведку."); return s
        if status == "idle" and not s.get("charge_sent"):
            s["charge_sent"] = True; await self.send(s, "dock", {}, "charge2-" + str(s["visits"]))
        if status == "docked": s.pop("charge_sent", None)
        return s

    async def wrap(self, s, reason):
        """No more edges (or a limit): back to the station, then the result."""
        s["phase"] = "home"; s["home_at"] = self.clock(); s["wrap"] = reason
        self.log(s, (reason + " " if reason else "Открытых границ, до которых робот может доехать, больше нет. ") + "Возвращаюсь на станцию.")
        return await self.home(s, self.e.state or {}, self.clock())

    async def home(self, s, st, now):
        status = st.get("status")
        if status == "idle" and not s.get("dock_sent"):
            s["dock_sent"] = True
            ok, why = await self.send(s, "dock", {}, "home")
            if not ok: return await self.finish(s, "Вернуть робота на станцию не удалось: " + why + ".")
            return s
        if status == "docked" or now - s["home_at"] > HOME_WAIT:
            return await self.finish(s, "Робот на станции." if status == "docked" else "Робот не доехал до станции за 15 минут.")
        return s

    async def finish(self, s, tail):
        e = self.e
        await e.coverage.finish()
        c = self.counts(s)
        bits = ["Разведка завершена: поездок " + str(s["visits"]) + ", границ разведано " + str(c["done"]) + "."]
        if s.get("wrap"): bits.append(s["wrap"])
        if c["stuck"]: bits.append("Не продвинулось: " + str(c["stuck"]) + " (дальше лидар ничего не увидел).")
        if c["queued"]: bits.append("Осталось на следующий раз: " + str(c["queued"]) + ".")
        if s.get("narrow"): bits.append("Щелей уже 40 см, куда робот не пролезет: " + str(len(s["narrow"])) + ".")
        if s.get("unreachable"): bits.append("Границ за узкими проходами: " + str(s["unreachable"]) + ".")
        if "floor_last" in s:
            gain = round(s["floor_last"] - s["floor0"], 1)
            bits.append("Пол на карте: " + _n(round(s["floor0"], 1)) + " → " + _n(round(s["floor_last"], 1)) + " м²" + (" (+" + _n(gain) + ")." if gain > 0 else "."))
        try:
            from .anywhere import compare, snapshot, save_grown
            after = await e.refresh_map()
            if s.get("map_before") and not after.get("stale"):
                grew, text = compare(s["map_before"], snapshot(after))
                if grew: text += await save_grown(e, "Карта после разведки", "explore-" + s["id"], s)
                bits.append(text)
        except Exception as exc:
            bits.append("Сравнить комнаты до и после не удалось: " + str(exc)[:80] + ".")
        await self.restore(s)
        if s.get("restore_text"): bits.append(s["restore_text"])
        bits.append(tail)
        return await self.end(s, "done", " ".join(bits))

    def public(self):
        s = self.session() or self._get("explore_last")
        out = {"session": None, "last": None}
        if s:
            view = {k: s.get(k) for k in ("id", "phase", "note", "visits", "limit", "wave", "result", "narrow", "unreachable")} | {
                "title": PHASES.get(s.get("phase"), s.get("phase")), "active": s.get("phase") not in ("done", "failed", "cancelled"),
                "targets": [{k: t.get(k) for k in ("id", "status", "width_m", "wave", "note", "gain_m2", "center")} for t in s.get("targets") or []],
                "log": (s.get("log") or [])[-12:], **self.counts(s)}
            out["session" if view["active"] else "last"] = view
        return out


def _digits(error):
    raw = str(error or "").strip()
    return "".join(ch for ch in raw.split()[0] if ch.isdigit()) if raw else ""


def _n(v):
    """A number the Russian way: 3,7 — not 3.7."""
    return str(v).replace(".", ",")


def _xy(c):
    return _n(round(c[0] / 1000, 1)) + "; " + _n(round(c[1] / 1000, 1)) + " м"


# ---------------------------------------------------------------------------------------- routes
router = APIRouter(prefix="/api/explore")


@router.get("")
async def read(req: Request):
    return req.app.state.engine.explore.public()


@router.post("/look")
async def look(req: Request):
    """What exploration sees on the map right now (no robot command)."""
    e = req.app.state.engine
    async with e.lock:
        try: g, found, checked = await e.explore.look()
        except MapFormat as exc: return {"available": False, "reason": str(exc)}
        return {"available": True, **e.explore.analysis(g, found, checked)}


@router.post("/start")
async def start(body: Start, req: Request):
    e = req.app.state.engine
    async with e.lock:
        await e.explore.start_locked(body)
        return e.explore.public()


@router.post("/cancel")
async def cancel(req: Request):
    e = req.app.state.engine
    async with e.lock:
        await e.explore.cancel_locked()
        return e.explore.public()
