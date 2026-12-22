"""DEEBOT T30 family command fix for the built-in Home Assistant (Vacuum 0.36.0).

Run by Home Assistant's own Python (Docker container, WSL or the venv), never by Vacuum's:

    python ecovacs_t30c_patch.py            # patch, prints one JSON line
    python ecovacs_t30c_patch.py --check    # only report

Why: deebot-client 18.7/18.8 (Home Assistant 2026.11-2026.12) describes the DEEBOT T30C /
T30 Combo / T30C Gen2 (device classes x9ugz3, qdajz8, r0321c) with the old T20 OMNI profile.
Their firmware 1.43.0 answers that profile's commands - clean, getMapSet, getCleanInfo - with
{"code": 20003, "msg": "rcp not support"}: "Start" does nothing and the map never loads
(home-assistant/core#193295, #191721, #156496). The ECOVACS app talks to these robots with the
V2 family, as deebot-client already does for the DEEBOT T30C ulzked profile:

    clean_V2 {act: start, content: {type: auto}} / pause / resume / stop   (start, pause, stop)
    clean_V2 {act: start, content: {type: freeClean, value: "1,<room>;1,<room>"}}   (rooms)
    getMapSet_V2, getMapInfo_V2                                            (map and rooms)
    getWorkState (+ onWorkState)                                           (robot and station state)
    stationAction                                                          (empty, wash, dry)

(DeebotUniverse/client.py#2027 lists these as working on the same generation of firmware.)
The patch keeps the T20 profile for everything that works (battery, fan speed, water, life
spans, settings) and switches only the parts above. The original profile is kept next to it
(vacuum_t20_<class>.py). All-or-nothing: the new profile is imported and checked before the
answer is "applied"; on any problem the original file is put back. Idempotent: a patched file
carries MARK; a profile that already uses clean_V2 upstream is left alone."""
import importlib, importlib.util, json, os, sys

MARK = "VACUUM-T30C"
CLASSES = ("x9ugz3", "qdajz8", "r0321c")
T20_HEAD = '"""Deebot T20 Omni Capabilities."""'
T20_CLEAN = "action=CapabilityCleanAction(command=Clean, area=CleanArea)"

OVERRIDE = '''"""DEEBOT T30 family ({cls}) - VACUUM-T30C.

Firmware 1.43 answers clean / getMapSet / getCleanInfo with 20003 "rcp not support". This
profile is the original one (vacuum_t20_{cls}.py) with the V2 commands the ECOVACS app uses:
clean_V2 (rooms as freeClean "1,<room>;..."), getMapSet_V2, getMapInfo_V2, getWorkState and
the station of the DEEBOT T30C (ulzked) profile. Written by Vacuum; see ecovacs_t30c_patch.py.
"""

from __future__ import annotations

from dataclasses import replace

from deebot_client.capabilities import (
    CapabilityCleanAction,
    CapabilityEvent,
    CapabilityExecute,
)
from deebot_client.commands.json.charge_state import GetChargeState
from deebot_client.commands.json.clean import CleanAreaV2, CleanV2
from deebot_client.commands.json.map import GetMapInfoV2, GetMapSetV2
from deebot_client.commands.json.work_state import GetWorkState
from deebot_client.events import StateEvent
from deebot_client.hardware.ulzked import get_device_info as _t30c_info
from deebot_client.hardware.vacuum_t20_{cls} import get_device_info as _t20_info
from deebot_client.models import CleanAction, CleanMode


class CleanRoomsV2(CleanAreaV2):
    """Rooms the way the ECOVACS app sends them: freeClean "1,<room>;1,<room>"."""

    def __init__(
        self, mode: CleanMode, area: list[int | float], cleanings: int = 1
    ) -> None:
        if mode != CleanMode.SPOT_AREA:
            super().__init__(mode, area, cleanings)
            return
        self._additional_content = {{
            "type": CleanMode.FREE_CLEAN.value,
            "value": ";".join(f"1,{{int(room)}}" for room in area),
        }}
        CleanV2.__init__(self, CleanAction.START)


def get_device_info():
    """T20 profile with the T30 commands (VACUUM-T30C)."""
    base = _t20_info()
    caps = base.capabilities
    t30c = _t30c_info().capabilities
    changes = {{
        "clean": replace(
            caps.clean,
            action=CapabilityCleanAction(command=CleanV2, area=CleanRoomsV2),
        ),
        "state": CapabilityEvent(StateEvent, [GetChargeState(), GetWorkState()]),
    }}
    if caps.map is not None:
        changes["map"] = replace(
            caps.map,
            set=CapabilityExecute(GetMapSetV2),
            info=CapabilityExecute(GetMapInfoV2),
        )
    if getattr(t30c, "station", None) is not None and hasattr(caps, "station"):
        changes["station"] = t30c.station
    return replace(base, capabilities=replace(caps, **changes))
'''


def hardware_dir():
    spec = importlib.util.find_spec("deebot_client")
    if not spec or not spec.submodule_search_locations:
        raise LookupError("deebot_client is not installed")
    return os.path.join(list(spec.submodule_search_locations)[0], "hardware")


def plan(hw):
    """Per class: 'patched', 'upstream', 'absent', 'unsupported' or 'ok' (to patch)."""
    out = {}
    if not os.path.exists(os.path.join(hw, "ulzked.py")):
        return {cls: "unsupported" for cls in CLASSES}
    for cls in CLASSES:
        path = os.path.join(hw, cls + ".py")
        if not os.path.exists(path):
            out[cls] = "absent"
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if MARK in text:
            out[cls] = "patched"
        elif "CleanV2" in text or "GetMapSetV2" in text:
            out[cls] = "upstream"
        elif text.startswith(T20_HEAD) and text.count(T20_CLEAN) == 1:
            out[cls] = "ok"
        else:
            out[cls] = "unsupported"
    return out


def check(cls):
    """Import the new profile and build the commands it sends (raises on any problem)."""
    for name in list(sys.modules):
        if name.startswith("deebot_client.hardware." ) and name.rsplit(".", 1)[-1] in (cls, "vacuum_t20_" + cls):
            del sys.modules[name]
    importlib.invalidate_caches()
    module = importlib.import_module("deebot_client.hardware." + cls)
    caps = module.get_device_info().capabilities
    from deebot_client.models import CleanAction, CleanMode
    start = caps.clean.action.command(CleanAction.START)
    rooms = caps.clean.action.area(CleanMode.SPOT_AREA, [1, 3], 1)
    assert start.NAME == "clean_V2" and start._args["content"]["type"] == "auto", start._args
    assert rooms.NAME == "clean_V2" and rooms._args["content"] == {"type": "freeClean", "value": "1,1;1,3"}, rooms._args
    if caps.map is not None:
        assert caps.map.set.execute("1", "ar").NAME == "getMapSet_V2"


def apply(hw, cls):
    path = os.path.join(hw, cls + ".py")
    keep = os.path.join(hw, "vacuum_t20_" + cls + ".py")
    with open(path, encoding="utf-8") as f:
        original = f.read()
    with open(keep + ".vacuum-tmp", "w", encoding="utf-8") as f:
        f.write(original)
    os.replace(keep + ".vacuum-tmp", keep)
    with open(path + ".vacuum-tmp", "w", encoding="utf-8") as f:
        f.write(OVERRIDE.format(cls=cls))
    os.replace(path + ".vacuum-tmp", path)
    try:
        check(cls)
    except Exception:
        with open(path + ".vacuum-tmp", "w", encoding="utf-8") as f:
            f.write(original)
        os.replace(path + ".vacuum-tmp", path)
        os.remove(keep)
        raise


def main(argv):
    try:
        hw = hardware_dir()
        classes = plan(hw)
        versions = {}
        try:
            from importlib.metadata import version
            versions = {"deebot_client": version("deebot-client")}
        except Exception:
            pass
        todo = [c for c, s in classes.items() if s == "ok"]
        if todo and "--check" not in argv:
            for cls in todo:
                apply(hw, cls)
                classes[cls] = "applied"
        states = set(classes.values())
        if "applied" in states:
            status = "applied"
        elif todo:
            status = "ok"
        elif "unsupported" in states:
            status = "unsupported:hardware"
        elif states <= {"absent"}:
            status = "absent"
        elif "patched" in states:
            status = "patched"
        else:
            status = "upstream"
        print(json.dumps({"status": status, "classes": classes, **versions}))
        return 0
    except Exception as exc:   # report, never crash the caller's parsing
        print(json.dumps({"status": "error", "error": type(exc).__name__ + ": " + str(exc)[:300]}))
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
