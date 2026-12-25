"""A DEEBOT T30C behind Home Assistant, faithful where Vacuum used to be fooled (v0.54).

Not a mock of Vacuum's expectations but of what the sources describe (docs/PROTOCOL_T30C.md):
- Home Assistant answers 200 to every vacuum.send_command, whatever the robot said;
- an unknown clean_V2 content type is refused with 20011, an unknown command with 20003, and only
  Vacuum's bridge shows that;
- in the middle of a job the robot goes to its station to wash the mops and Home Assistant says «docked»;
- the end of a job is told by the event entity;
- the station dries the mops after the job;
- the connection can be lost.
Time is moved by the test (`tick`), nothing sleeps."""
import json
import httpx
from vacuum.providers import HomeAssistant
from vacuum.robotside import pack

ENTITY = "vacuum.t30c"
FEATURES = 4 | 8 | 16 | 256 | 512 | 4096 | 8192 | 32
ENV = {"HA_URL": "http://ha.local:8123", "HA_TOKEN": "x" * 40, "HA_ENTITY": ENTITY, "HA_STATION_ENTITY": "sensor.t30c_station_state"}


class T30C:
    def __init__(self, bridge=True, station=True, event=True, accepts=("freeClean",), wash_every=2, rooms=None):
        self.bridge = bridge; self.station_on = station; self.event_on = event; self.accepts = accepts; self.wash_every = wash_every
        self.rooms = rooms or {"kitchen": 1, "hall": 2, "bedroom": 3, "bath": 4}
        self.state = "docked"; self.station = "idle"; self.battery = 90; self.offline = False; self.silent = False
        self.settings = {"getCleanCount": {"count": 1}, "getWashInfo": {"mode": 1, "wiseMode": 0, "interval": 15}, "getBlock": {"enable": 0, "start": "22:00", "end": "08:00"},
                         "getWaterInfo": {"customAmount": 20, "sweepType": 1}, "getCustomAreaMode": {"sweepMode": 0}}
        self.fan = "normal"; self.maps = [{"mid": "11", "name": "Дом", "using": 1, "built": 1}, {"mid": "12", "name": "Мансарда", "using": 0, "built": 1}]
        self.zones = []; self.ignore_zones = False
        self.event_at = "unknown"; self.event_type = None; self.clock = 0
        self.queue = []; self.done = 0; self.sent = []; self.jobs = []; self.dry_after = True

    # ---- the firmware ----
    def order(self, command, p):
        """(code, data) as the robot answers."""
        self.sent.append((command, p))
        if self.silent: return None, None
        if command == "clean_V2":
            c = p.get("content") or {}
            if p.get("act") == "start" and c.get("type") not in self.accepts: return 20011, None
            if p.get("act") == "start":
                if self.state == "paused": return 30007, None       # an unfinished task (homebridge-ecovacs PR #330)
                items = c["value"].split(";")
                self.jobs.append(items); self.queue = list(items); self.done = 0; self.state = "cleaning"; self.station = "idle"
            return 0, None
        if command == "getWorkState":
            robot = "cleaning" if self.queue else "idle"
            return 0, {"robotState": {"state": robot}, "stationState": {"state": self.station}, "paused": 0}
        if command == "getCachedMapInfo": return 0, {"info": self.maps}
        if command == "setCachedMapInfo":
            for m in self.maps: m["using"] = int(m["mid"] == p["mid"])
            return 0, None
        if command == "getMapSet_V2":
            return 0, {"mid": p["mid"], "type": p["type"], "subsets": pack([[z["id"], "1", *map(str, z["v"])] for z in self.zones if z["type"] == p["type"]])}
        if command == "setMapSubSet":
            if self.ignore_zones: return 0, None
            if p["act"] == "add": self.zones.append({"id": str(len(self.zones) + 5), "type": p["type"], "v": json.loads(p["value"])})
            else: self.zones = [z for z in self.zones if z["id"] != p["mssid"]]
            return 0, None
        if command == "stationAction":
            if p["act"] == 4: self.station = "idle"
            else: self.station = {1: "emptying_dustbin", 2: "drying_mop", 4: "washing_mop"}[p["type"]]
            return 0, None
        if command == "setCleanCount": self.settings["getCleanCount"] = dict(p); return 0, None
        if command in ("setWashInfo", "setBlock", "setWaterInfo", "setCustomAreaMode"): self.settings["get" + command[3:]].update(p); return 0, None
        if command == "setWorkMode": return 0, None
        if command in self.settings: return 0, dict(self.settings[command])
        return 20003, None

    def tick(self):
        """One stage of the job: a room is cleaned, a wash in the middle, the end."""
        self.clock += 1
        if self.state == "cleaning":
            self.queue.pop(0); self.done += 1; self.battery -= 5
            if not self.queue: self.finish("finished")
            elif self.done % self.wash_every == 0: self.state = "docked"; self.station = "washing_mop"
        elif self.state == "docked" and self.queue: self.station = "idle"; self.state = "cleaning"
        elif self.station in ("washing_mop", "emptying_dustbin"): self.station = "idle"

    def finish(self, how):
        self.queue = []; self.state = "docked"; self.station = "drying_mop" if self.dry_after else "idle"
        self.event_at = f"2026-12-25T10:{self.clock // 60:02d}:{self.clock % 60:02d}+00:00"; self.event_type = how

    # ---- Home Assistant ----
    def handler(self, req):
        path = req.url.path
        if self.offline: raise httpx.ConnectError("down")
        ok = lambda body: httpx.Response(200, json=body)
        if path == "/api/config": return ok({"components": ["ecovacs", "vacuum"] + (["vacuum_bridge"] if self.bridge else [])})
        if req.method == "GET":
            states = self.states()
            if path == "/api/states": return ok(states)
            hit = next((s for s in states if s["entity_id"] == path.rsplit("/", 1)[-1]), None)
            return ok(hit) if hit else httpx.Response(404, json={})
        body = json.loads(req.content or b"{}")
        if path == "/api/services/vacuum_bridge/ask":
            code, data = self.order(body["command"], body["params"])
            return ok({"service_response": {"code": code, "msg": "", "data": data}})
        if path == "/api/services/vacuum_bridge/logs": return ok({"service_response": {"logs": [{"ts": 1766600000, "area": 41, "last": 2400, "type": "spotArea", "stopReason": 1}]}})
        if path == "/api/services/vacuum/send_command": self.order(body["command"], body.get("params") or {}); return ok([])
        if path == "/api/services/vacuum/set_fan_speed": self.fan = body["fan_speed"]; self.sent.append(("fan", body["fan_speed"])); return ok([])
        if path.startswith("/api/services/vacuum/"):
            act = path.rsplit("/", 1)[-1]; self.sent.append((act, {}))
            if act == "stop":
                if self.queue: self.finish("manually_stopped")
                if self.state != "docked": self.state = "idle"
            elif act == "return_to_base":
                if self.queue: self.state = "paused"            # «charge» alone only parks the task
                else: self.state = "docked"
            elif act == "pause": self.state = "paused"
            elif act == "start":
                if self.state == "paused": self.state = "cleaning"
                else: self.queue = ["all"] * 4; self.jobs.append(["all"]); self.done = 0; self.state = "cleaning"; self.station = "idle"
            return ok([])
        if path.endswith("raw_get_positions"): return ok({"service_response": {ENTITY: {"resp": {"body": {"data": {"deebotPos": {"x": 0, "y": 0, "a": 0}}}}}}})
        if path == "/api/template": return ok({"model": "DEEBOT T30C", "model_id": "x9ugz3", "sw_version": "1.41.0"})
        return ok([])

    def states(self):
        out = [{"entity_id": ENTITY, "state": self.state, "attributes": {"supported_features": FEATURES, "battery_level": self.battery, "fan_speed": self.fan,
                "fan_speed_list": ["quiet", "normal", "max", "max_plus"], "rooms": self.rooms}},
               {"entity_id": "person.anna", "state": getattr(self, "anna", "home"), "attributes": {"friendly_name": "Анна"}},
               {"entity_id": "binary_sensor.bedroom", "state": getattr(self, "bedroom", "off"), "attributes": {}}]
        if self.station_on: out.append({"entity_id": "sensor.t30c_station_state", "state": self.station, "attributes": {}})
        if self.event_on: out.append({"entity_id": "event.t30c_last_job", "state": self.event_at, "attributes": {"event_types": ["finished", "finished_with_warnings", "manually_stopped"], "event_type": self.event_type}})
        return out

    def provider(self, monkeypatch):
        for k in ("HA_ROOM_AREAS", "HA_GEOMETRY_ENTITY", "HA_MAP_ENTITY", "HA_CONTROLS", "HA_JOB_ENTITY", "HA_STATION_ENTITY", "HA_BATTERY_ENTITY", "HA_ERROR_ENTITY"): monkeypatch.delenv(k, raising=False)
        for k, v in ENV.items():
            if k != "HA_STATION_ENTITY" or self.station_on: monkeypatch.setenv(k, v)
        p = HomeAssistant(); p.http = httpx.AsyncClient(base_url=ENV["HA_URL"], transport=httpx.MockTransport(self.handler)); return p

    def cleans(self): return [p["content"] for c, p in self.sent if c == "clean_V2" and p.get("act") == "start"]
