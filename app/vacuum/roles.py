"""What a device signed in with the code may do (v0.56, ТЗ SYS-01).

«Всё» — as before. «Только уборку» (home) is for the family: see the map and the state, start, pause
and stop cleans, wash and empty at the station, say who is at home. Settings, plans, saved cleans,
the robot's own settings, manual driving, the journal, copies and access stay with the owner.
The list below names what is allowed; whatever is added to Vacuum later is closed until it is listed."""
import re

from fastapi import HTTPException

ROLES = ("full", "home")
REFUSED = "Это устройство может только убирать. Остальное меняет владелец на компьютере с Vacuum."
READ = {"/api/state", "/api/state/stream", "/api/map", "/api/map/image", "/api/map/overlay", "/api/recipes", "/api/station", "/api/systems", "/api/controls", "/api/lan",
        "/api/here", "/api/explore", "/api/guard", "/api/tuning", "/api/mop-care", "/api/quiet-hours", "/api/workflow-runs", "/api/analytics/eta", "/api/analytics/estimate",
        "/api/maintenance/consumables"}
WRITE = {("POST", "/api/commands"), ("POST", "/api/recipes/now"), ("POST", "/api/recipes/preview"), ("POST", "/api/guard/answer"), ("POST", "/api/here/start"),       # away from the station «Убрать весь дом» is this
         ("POST", "/api/here/cancel"), ("POST", "/api/here/extend"), ("POST", "/api/here/extend/dismiss"),
         ("POST", "/api/explore/cancel"), ("POST", "/api/robot/station/stop"), ("PUT", "/api/senses/presence"), ("POST", "/api/logout")}
PATTERNS = [("GET", r"/api/commands/[^/]+"), ("POST", r"/api/recipes/[^/]+/start"), ("POST", r"/api/recipes/runs/[^/]+/retry"), ("PUT", r"/api/recipes/runs/[^/]+/queue"),
            ("POST", r"/api/workflow-runs/[^/]+/cancel")]
ACTIONS = {"start", "pause", "resume", "stop", "dock", "cancel_dock", "rooms", "zone", "spot", "locate", "empty", "wash", "dry", "power", "water", "mode"}


def allowed(role, method, path):
    if role != "home": return True
    if method in ("GET", "HEAD") and path in READ or (method, path) in WRITE: return True
    return any(method == m and re.fullmatch(p, path) for m, p in PATTERNS)


def command(role, action):
    if role == "home" and action not in ACTIONS: raise HTTPException(403, REFUSED)
