"""Robot settings the autopilot applies by itself (v0.39).

A mission never asks the person to «set the power» or «check the water»: the autopilot sends the
settings this connection really has, remembers what was there before and puts it back at the end.
Profiles:

- survey: the robot only drives and maps. ECOVACS has no open «drive without cleaning» command
  (deebot-client and ecovacs-deebot.js have none; «Quick mapping» exists only in ECOVACS HOME),
  so the nearest honest thing: the lowest suction, vacuum-only work mode (mops lifted, not used),
  water flow 0, carpet boost off, continue-after-charge on.
- cleaning: power, water level, edge care and scrubbing from the mission.
- mode: the work mode of one pass (vacuum / mop / both / vacuum then mop).

Every setting reports its own result; a missing one is skipped with a reason, never pretended.
"""
from fastapi import HTTPException
from .commands import Command
from .mopcare import controls, pick_option, pick_number, rank, water_number

MODE_OPTIONS = {0: ("both", "vacuum_and_mop", "sweep_and_mop"), 1: ("vacuum", "sweep"), 2: ("mop",), 3: ("vacuum_then_mop", "mop_after_vacuum")}
MODE_NAMES = {0: "пылесос + мытьё", 1: "только пылесос", 2: "только мытьё", 3: "сначала пылесос, затем мытьё"}
POWER_NAMES = {"quiet": "тихая", "standard": "стандартная", "strong": "сильная", "max": "максимальная"}
# Home Assistant fan speed names differ by model (T30: quiet / normal / max / max_plus).
POWER_ALIASES = {"quiet": ("quiet", "silent", "eco"), "standard": ("standard", "normal", "balanced", "default"),
                 "strong": ("strong", "max", "turbo"), "max": ("max_plus", "maxplus", "max+", "max", "turbo", "strong")}


LABELS = {"work_mode": "режим работы", "water_flow": "расход воды", "carpet_boost": "усиление на коврах", "continuous": "продолжение после зарядки",
          "border_switch": "обработка границ", "mop_expand": "моп у плинтусов", "scrub_mode": "интенсивность мытья",
          "clean_count": "число проходов", "mop_wash_mode": "мойка мопов", "wash_interval": "частота мойки мопов"}


def pick_power(want, options):
    """The fan speed option of this robot closest to the wanted level."""
    if not options: return want
    low = {o.lower().replace(" ", "_"): o for o in options}
    for alias in POWER_ALIASES[want]:
        if alias in low: return low[alias]
    ordered = sorted(options, key=rank)
    return ordered[0] if want == "quiet" else ordered[-1] if want in ("strong", "max") else ordered[len(ordered) // 2]


def pick_mode(d, mode):
    for want in MODE_OPTIONS[mode]:
        for o in d.get("options") or []:
            if o.lower() == want: return o
    return None


def wanted(settings):
    """[(kind, key, goal, label)] — kind: power | water | extra."""
    out = []
    if settings.get("survey"):
        out += [("power", "power", "quiet", "минимальная тяга"), ("extra", "work_mode", ("mode", 1), "только пылесос, мопы не используются"),
                ("water0", "water_flow", 0, "подача воды 0"), ("extra", "carpet_boost", False, "без усиления на коврах"),
                ("extra", "continuous", True, "продолжение после зарядки")]
    if settings.get("power"): out.append(("power", "power", settings["power"], "мощность: " + POWER_NAMES[settings["power"]]))
    if settings.get("water"): out.append(("water", "water", settings["water"], "подача воды: уровень " + str(settings["water"])))
    if settings.get("edge"):
        out += [("extra", "border_switch", True, "обработка границ"), ("extra", "mop_expand", True, "моп у плинтусов (TruEdge)")]
    if settings.get("scrub"): out.append(("extra", "scrub_mode", ("max",), "глубокое оттирание"))
    if settings.get("continuous"): out.append(("extra", "continuous", True, "продолжение после зарядки"))
    if settings.get("wash_deep"):
        out += [("extra", "mop_wash_mode", ("deep", "intensive"), "глубокая мойка мопов"), ("extra", "wash_interval", ("by_room",), "мойка мопов после каждой комнаты")]
    if settings.get("passes"): out.append(("extra", "clean_count", settings["passes"], "проходов: " + str(settings["passes"])))
    if "mode" in settings: out.append(("extra", "work_mode", ("mode", settings["mode"]), "режим: " + MODE_NAMES[settings["mode"]]))
    return out


def value_for(d, goal):
    kind = d.get("kind")
    if kind == "switch": return bool(goal) if isinstance(goal, bool) else None
    if isinstance(goal, tuple) and goal[0] == "mode": return pick_mode(d, goal[1]) if kind == "select" else None
    if isinstance(goal, tuple) and goal[0] == "max":
        if kind == "select": return pick_option(d["options"], 2)
        if kind == "number": return d.get("max")
    # minutes: the most frequent wash, but not more often than every 5 minutes (v0.47: the range is 1–60)
    if goal == ("by_room",) and kind == "number": return max(d.get("min") or 5, 5)
    if isinstance(goal, tuple) and kind == "select":       # one of these named options, if the robot has it
        return next((o for o in d.get("options") or [] if o.lower() in goal), None)
    if kind == "number" and isinstance(goal, (int, float)) and not isinstance(goal, bool): return pick_number(d, goal)
    return None


async def apply(e, settings, key, memory, owner=None):
    """Send each wanted setting; remember previous readable values in `memory` for restore()."""
    caps = e.caps or {}; ctl = await controls(e); done, skipped = [], []
    for i, (kind, k, goal, label) in enumerate(wanted(settings)):
        cmd = None
        if kind == "power" and "power" in caps:
            memory.setdefault("power", e.state.get("power"))
            cmd = Command(action="power", args={"value": pick_power(goal, e.state.get("power_options") or ["quiet", "standard", "strong", "max"])})
        elif kind == "water" and "water" in caps:
            memory.setdefault("water", e.state.get("water"))
            cmd = Command(action="water", args={"value": goal})
        elif kind == "water" and "water_flow" in ctl and ctl["water_flow"].get("kind") == "number":
            d = ctl["water_flow"]; cmd = Command(action="extra", args={"control": "water_flow", "value": water_number(d, goal)})
        elif kind == "water" and "water_flow" in ctl and ctl["water_flow"].get("kind") == "select":
            ordered = sorted(ctl["water_flow"]["options"], key=rank)
            cmd = Command(action="extra", args={"control": "water_flow", "value": ordered[round((goal - 1) / 3 * (len(ordered) - 1))]})
        elif kind == "water0" and "water_flow" in ctl and ctl["water_flow"].get("value") is None and "work_mode" in ctl:
            # The robot does not report this setting (ECOVACS customAmount through Home Assistant), so
            # it could not be put back after the survey and the next mopping would run dry. The
            # vacuum-only work mode already keeps the mops out of use.
            skipped.append(label + " (не нужна: мопы не используются в режиме «только пылесос»)"); continue
        elif kind == "water0" and "water_flow" in ctl:
            d = ctl["water_flow"]
            if d.get("value") is None: memory.setdefault("_unknown", []).append(LABELS["water_flow"])
            v = d.get("min", 0) if d.get("kind") == "number" else sorted(d.get("options") or [None], key=lambda o: rank(o) if o else 0)[0]
            if d.get("kind") == "select" and "water" in caps: memory.setdefault("water", e.state.get("water"))
            if d.get("value") is not None: memory.setdefault("extra:water_flow", d["value"])
            if v is not None: cmd = Command(action="extra", args={"control": "water_flow", "value": v})
        elif kind == "extra" and k in ctl and "extra" in caps:
            d = ctl[k]; v = value_for(d, goal)
            if v is not None:
                if d.get("value") is None and getattr(e, "firmware", None) and "extra:" + k not in memory: d = {**d, "value": await e.firmware.read_value(k)}
                if d.get("value") is not None: memory.setdefault("extra:" + k, d["value"])
                elif "extra:" + k not in memory and LABELS.get(k, k) not in memory.get("_unknown", []):
                    memory.setdefault("_unknown", []).append(LABELS.get(k, k))
                cmd = Command(action="extra", args={"control": k, "value": v})
        if cmd is None:
            skipped.append(label); continue
        cmd.key = f"{key}-{i}"
        try:
            row = await e.run_locked(cmd, owner=owner)
            (done if row["status"] in ("acknowledged", "verified") else skipped).append(label)
        except HTTPException:
            skipped.append(label)
    return done, skipped


async def restore(e, memory, key):
    """Put back the settings remembered by apply() (only those the robot let us read)."""
    done, skipped = [], []
    for i, (name, value) in enumerate(sorted(memory.items())):
        if name == "_unknown":
            # Settings the robot does not report: Vacuum cannot know what to put back. Said, not hidden.
            skipped += [l + " — робот не сообщает прежнее значение, проверьте в приложении ECOVACS" for l in value]
            continue
        if value in (None, ""): continue
        if name == "power": cmd = Command(action="power", args={"value": value}); label = "мощность"
        elif name == "water": cmd = Command(action="water", args={"value": value}); label = "подача воды"
        elif name.startswith("extra:"): cmd = Command(action="extra", args={"control": name[6:], "value": value}); label = LABELS.get(name[6:], name[6:])
        else: continue
        cmd.key = f"{key}-{i}"
        try:
            row = await e.run_locked(cmd)
            (done if row["status"] in ("acknowledged", "verified") else skipped).append(label)
        except HTTPException:
            skipped.append(label)
    return done, skipped


def text(done, skipped, what="Применено"):
    t = (what + ": " + ", ".join(done) + ". " if done else "")
    plain = [x for x in skipped if " — " not in x]; told = [x for x in skipped if " — " in x]
    t += ("Нет у этого подключения или не принято: " + ", ".join(plain) + ". " if plain else "")
    t += ("Не возвращено: " + "; ".join(told) + "." if told else "")
    return t.strip() or "Менять нечего"
