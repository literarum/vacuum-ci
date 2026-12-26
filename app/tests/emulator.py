"""A whole DEEBOT T30C + OMNI home behind Home Assistant, moving in time (v0.57).

Written after the owner's real record of 25.12.2026, with everything that fooled Vacuum there:
- a robot stopped on its way home reports «idle, idle», deebot-client drops that, and Home Assistant
  keeps «returning» for good (`mended=True` is the new bridge that repairs it);
- Home Assistant answers 200 whatever the robot said; only the bridge knows the code;
- rooms that were never named come as "", "_2", "_3";
- getCleanPreference and getRecognization are answered with 20005;
- the mops dry for hours after washing.
Not a record of a real home: the rooms are those of the developer simulator.

`Home(speed=60)` lives sixty times faster than the clock. Used by the unit tests (MockTransport) and,
as `python tests/emulator.py 8199`, by the browser checks (a real HTTP server)."""
import json
import math
import sys
import time

from vacuum.providers import ROOMS, Simulator, sim_lanes, sim_svg

ENTITY = "vacuum.t30c"
DOCK = (3500, 3700)
FEATURES = 4 | 8 | 16 | 256 | 512 | 4096 | 8192 | 32
IDS = {"": 3, "_2": 4, "_3": 5, "kitchen": 6}
HIDDEN = {"getMopExpandState": {"enable": 1}, "getWashInfo": {"mode": 1, "wiseMode": 0, "interval": 10, "dryMop": 0}, "getDryingDuration": {"duration": 240}, "getAutoEmpty": {"enable": 1, "intensity": 1},
          "getCfState": {"enable": 0}, "getWaterInfo": {"enable": 1, "amount": 2, "customAmount": 30, "sweepType": 2}, "getCustomAreaMode": {"sweepMode": 1}, "getCleanCount": {"count": 2}, "getWorkMode": {"mode": 0},
          "getBlock": {"enable": 0, "start": "22:00", "end": "08:00"}, "getVolume": {"volume": 5, "total": 10}, "getSpeed": {"speed": 0}, "getChildLock": {"on": 0}, "getTrueDetect": {"enable": 1}, "getStats": {"area": 0, "time": 0},
          "getTotalStats": {"area": 4210, "time": 262800, "count": 118}, "getNetInfo": {"ip": "192.168.1.77", "ssid": "HomeNet", "rssi": "-52", "mac": "aa:bb:cc:dd:ee:ff"}, "getError": {"code": [0]}, "getMultiMapState": {"enable": 1},
          "getOta": {"ver": "1.43.0", "status": "idle"}, "getBreakPoint": {"enable": 1}, "getCarpertPressure": {"enable": 1}}
SET = {"setMopExpandState": "getMopExpandState", "setWashInfo": "getWashInfo", "setDryingDuration": "getDryingDuration", "setAutoEmpty": "getAutoEmpty", "setCfState": "getCfState", "setWaterInfo": "getWaterInfo",
       "setCustomAreaMode": "getCustomAreaMode", "setCleanCount": "getCleanCount", "setWorkMode": "getWorkMode", "setBlock": "getBlock"}


class Home:
    def __init__(self, speed=1.0, bridge=True, act=True, mended=True, moves=True):
        self.speed = speed; self.bridge = bridge; self.act = act; self.mended = mended; self.moves = moves
        self.t0 = time.monotonic(); self.at = 0.0; self.x, self.y = DOCK; self.a = 0
        self.robot = "idle"; self.paused = False; self.charging = True; self.ha = "docked"; self.battery = 92.0
        self.path = []; self.lag = 0.0; self.returning = False; self.station = "idle"; self.station_until = 0.0; self.dirty = False
        self.fan = "normal"; self.fw = json.loads(json.dumps(HIDDEN)); self.switches = {}; self.sent = []; self.drive = None; self.voice = 0; self.drive_until = 0.0
        self.offline = False; self.refuses = set(); self.silent = set(); self.stubborn = set(); self.sim = Simulator()
        self.entities = {"number.t30c_volume": ["5", {"min": 0, "max": 10, "step": 1}], "switch.t30c_child_lock": ["off", {}], "switch.t30c_carpet_auto_boost": ["on", {}], "switch.t30c_true_detect": ["on", {}]}

    # ---- time ----
    def now(self): return (time.monotonic() - self.t0) * self.speed

    def step(self):
        """Live up to now in slices of a quarter second."""
        end = self.now()
        if end - self.at > 7200: self.at = end - 7200
        while self.at < end:
            dt = min(0.25, end - self.at); self.at += dt; self._live(dt)

    def _toward(self, p, dt, speed=300):
        d = math.dist((self.x, self.y), p)
        if d <= speed * dt: self.x, self.y = p; return True
        self.a = round(math.degrees(math.atan2(p[1] - self.y, p[0] - self.x))) % 360
        self.x += (p[0] - self.x) / d * speed * dt; self.y += (p[1] - self.y) / d * speed * dt; return False

    def _live(self, dt):
        if self.station_until and self.at >= self.station_until:
            was, self.station, self.station_until = self.station, "idle", 0.0
            if was == "washing": self.station = "drying"; self.station_until = self.at + self.fw["getDryingDuration"]["duration"] * 60
            self._push()
        if self.charging: self.battery = min(100, self.battery + dt * 0.02)
        else: self.battery = max(0, self.battery - dt * 0.008)
        if self.drive:
            if self.at > self.drive_until: self.drive = None
            else:
                if self.drive in ("forward", "backward"):
                    s = 200 * dt * (1 if self.drive == "forward" else -1); self.x += s * math.cos(math.radians(self.a)); self.y += s * math.sin(math.radians(self.a)); self.charging = False
                else: self.a = (self.a + (60 if self.drive == "SpinLeft" else -60) * dt) % 360
                if self.ha == "docked" and not self.charging: self.ha = "idle"
        if self.robot == "cleaning" and not self.paused:
            if self.lag > 0:
                self.lag -= dt
                if self.lag <= 0: self.ha = "cleaning"; self.charging = False
                return
            if self.path:
                if self._toward(self.path[0], dt): self.path.pop(0)
            if not self.path: self.robot = "idle"; self.returning = True; self.station = "goCharging"; self.ha = "returning"; self.dirty = True
        elif self.returning and self._toward(DOCK, dt):
            self.returning = False; self.charging = True; self.ha = "docked"; self.station = "idle"
            if self.dirty and self.fw["getWorkMode"]["mode"] != 1: self.station = "washing"; self.station_until = self.at + 60
            self.dirty = False

    def _push(self):
        """onWorkState as deebot-client understands it: «idle, idle» changes nothing unless mended."""
        if self.robot == "idle" and self.station == "idle" and not self.returning:
            if self.mended and self.bridge: self.ha = "docked" if self.charging else "idle"

    # ---- the firmware ----
    def order(self, command, p):
        """(code, data)"""
        p = p or {}; self.sent.append((round(self.at, 1), command, p))
        if command in self.silent: return None, None
        if command in self.refuses: return 20003, None
        if command == "clean_V2": return self._clean(p.get("act"), p.get("content") or {})
        if command == "charge":
            if self.charging: return 30007, None
            self.robot = "idle"; self.paused = False; self.path = []; self.returning = True; self.station = "goCharging"; self.ha = "returning"; return 0, None
        if command == "playSound": self.voice += 1; return 0, None
        if command == "move":
            self.drive = None if p.get("act") == "stop" else p["act"]; self.drive_until = self.at + 1.5 * max(1, self.speed); return 0, None
        if command == "stationAction":
            if p["act"] == 4: self.station = "idle"; self.station_until = 0; self._push(); return 0, None
            if not self.charging: return 30000, None
            self.station, span = {1: ("emptying", 12), 2: ("drying", 14400), 4: ("washing", 60)}[p["type"]]; self.station_until = self.at + span; return 0, None
        if command == "getWorkState": return 0, {"robotState": {"state": self.robot}, "stationState": {"state": self.station}, "paused": int(self.paused)}
        if command == "getChargeState": return 0, {"isCharging": int(self.charging), "mode": "slot"}
        if command == "getBattery": return 0, {"value": round(self.battery), "isLow": 0}
        if command == "getPos": return 0, self.position()
        if command == "getCachedMapInfo": return 0, {"enable": 1, "info": [{"mid": "11", "name": "", "using": 1, "built": 1, "index": 0}]}
        if command in ("getCleanPreference", "getRecognization"): return 20005, None
        if command in ("getMapSet", "getMapSet_V2"): return 0, {"mid": p.get("mid"), "type": p.get("type"), "subsets": []}
        if command == "getQuickCommand": return 0, []
        if command == "setSwitchState": self.switches.update(p); return 0, None
        if command in SET:
            if command not in self.stubborn: self.fw[SET[command]].update(p)
            return 0, None
        return (0, dict(self.fw[command])) if command in self.fw else (20003, None)

    def _clean(self, act, content):
        if act == "start":
            if self.robot == "cleaning": return 30007, None
            kind = content.get("type")
            if kind == "auto": path = [pt for r in ROOMS for pt in self._lanes(r)]
            elif kind == "freeClean":
                path = []
                for item in content["value"].split(";"):
                    f = item.split(",")
                    path += sim_lanes(*map(int, f[2:6])) if f[0] == "3" else self._lanes(ROOMS[(list(IDS.values()).index(int(f[1]))) % len(ROOMS)])
            else: return 20011, None
            self.path = path * self.fw["getCleanCount"]["count"]; self.robot = "cleaning" if self.moves else "idle"; self.paused = False; self.returning = False; self.lag = 4.0; self.station = "idle"; self.station_until = 0; return 0, None
        if act == "pause":
            if self.robot != "cleaning": return 30000, None
            self.paused = True; self.ha = "paused"; return 0, None
        if act == "resume":
            if not self.paused: return 30000, None
            self.paused = False; self.ha = "cleaning"; return 0, None
        self.robot = "idle"; self.paused = False; self.path = []; self.returning = False; self.lag = 0
        if self.station == "goCharging": self.station = "idle"
        if self.ha in ("cleaning", "paused") and not self.mended: self.ha = "idle"      # the library does understand this one
        self._push(); return 0, None

    @staticmethod
    def _lanes(r): return sim_lanes(*(round(v * 20) for v in (min(p[0] for p in r["polygon"]), min(p[1] for p in r["polygon"]), max(p[0] for p in r["polygon"]), max(p[1] for p in r["polygon"]))))

    def position(self): return {"deebotPos": {"x": round(self.x), "y": round(self.y), "a": round(self.a) % 360, "invalid": 0}, "chargePos": [{"x": DOCK[0], "y": DOCK[1], "a": 0, "invalid": 0}]}

    # ---- Home Assistant ----
    def states(self):
        up = "unavailable" if self.offline else None; name = "Пылесос"
        out = [{"entity_id": ENTITY, "state": up or self.ha, "attributes": {"friendly_name": name, "supported_features": FEATURES, "fan_speed": self.fan, "fan_speed_list": ["quiet", "normal", "max", "max_plus"], "rooms": dict(IDS)}},
               {"entity_id": "sensor.t30c_battery", "state": up or str(round(self.battery)), "attributes": {"unit_of_measurement": "%", "device_class": "battery"}},
               {"entity_id": "sensor.t30c_error", "state": up or "0", "attributes": {"description": "NoError: Robot is operational"}},
               {"entity_id": "sensor.t30c_station_state", "state": up or {"washing": "washing_mop", "drying": "drying_mop", "emptying": "emptying_dustbin"}.get(self.station, "idle"), "attributes": {"device_class": "enum"}},
               {"entity_id": "image.t30c_map", "state": "2026-12-25T20:00:00+00:00", "attributes": {}},
               {"entity_id": "event.t30c_last_job", "state": "unknown", "attributes": {"event_types": ["finished", "finished_with_warnings", "manually_stopped"], "event_type": None}}]
        for key, v in (("main_brush", 81), ("side_brush", 64), ("filter", 47), ("round_mop", 38), ("unit_care", 9)): out.append({"entity_id": f"sensor.t30c_{key}_lifespan", "state": str(v), "attributes": {"unit_of_measurement": "%"}})
        return out + [{"entity_id": k, "state": up or v[0], "attributes": v[1]} for k, v in self.entities.items()]

    def answer(self, method, path, body):
        """(status, body, content type) of Home Assistant."""
        self.step(); path = path.split("?")[0]; ok = lambda b: (200, b, "application/json")
        if path == "/api/": return ok({"message": "API running."})
        if path == "/api/config": return ok({"version": "2026.12.0", "components": ["ecovacs", "vacuum"] + (["vacuum_bridge"] if self.bridge else [])})
        if path == "/api/services" and method == "GET": return ok([{"domain": "vacuum", "services": {"start": {}}}] + ([{"domain": "vacuum_bridge", "services": {"ask": {}, "logs": {}, **({"act": {}} if self.act else {})}}] if self.bridge else []))
        if path == "/api/states": return ok(self.states())
        if path.startswith("/api/states/"):
            hit = next((s for s in self.states() if s["entity_id"] == path.rsplit("/", 1)[-1]), None); return ok(hit) if hit else (404, {"message": "Entity not found."}, "application/json")
        if path.startswith("/api/image_proxy/"):
            self.sim.motion.x, self.sim.motion.y = self.x / 20, self.y / 20; self.sim.state["status"] = "docked" if self.charging else "idle"; return 200, sim_svg(self.sim).encode(), "image/svg+xml"
        if path == "/api/template": return ok({"manufacturer": "ECOVACS", "model": "DEEBOT T30C", "model_id": "x9ugz3", "sw_version": "1.43.0", "hw_version": None, "name": "Пылесос"})
        body = body or {}
        if self.offline and path.startswith("/api/services/"): return 500, {"message": "unavailable"}, "application/json"
        if path == "/api/services/vacuum_bridge/ask": code, data = self.order(body["command"], body.get("params")); return ok({"service_response": {"code": code, "msg": "ok" if code == 0 else "fail", "data": data}})
        if path == "/api/services/vacuum_bridge/act": return ok({"service_response": self._act(body["action"])}) if self.act else (400, {}, "application/json")
        if path == "/api/services/vacuum_bridge/logs": return ok({"service_response": {"logs": [{"ts": 1766600000, "area": 41, "last": 2400, "type": "auto", "stopReason": 1}]}})
        if path.endswith("raw_get_positions"): return ok({"service_response": {ENTITY: {"resp": {"body": {"data": self.position()}}}}})
        if path == "/api/services/vacuum/send_command": self.order(body["command"], body.get("params")); return ok([])
        if path == "/api/services/vacuum/set_fan_speed": self.fan = body["fan_speed"]; return ok([])
        if path.startswith("/api/services/vacuum/"): self._act({"return_to_base": "dock"}.get(path.rsplit("/", 1)[-1], path.rsplit("/", 1)[-1])); return ok([])
        e = self.entities.get(body.get("entity_id"))
        if e:
            verb = path.rsplit("/", 1)[-1]
            e[0] = {"turn_on": "on", "turn_off": "off"}.get(verb) or str(body.get("value", body.get("option")))
        return ok([])

    def _act(self, action):
        command, p = {"dock": ("charge", {"act": "go"}), "locate": ("playSound", {})}.get(action) or ("clean_V2", {"act": "resume" if action in ("start", "resume") and self.paused else "start" if action in ("start", "resume") else action, "content": {"type": "auto"}})
        code, _ = self.order(command, p); return {"code": code, "msg": "ok" if code == 0 else "fail", "data": None, "command": command}

    ENV = {"VACUUM_PROVIDER": "home_assistant", "HA_TOKEN": "x" * 40, "HA_ENTITY": ENTITY, "HA_BATTERY_ENTITY": "sensor.t30c_battery", "HA_ERROR_ENTITY": "sensor.t30c_error", "HA_MAP_ENTITY": "image.t30c_map", "HA_JOB_ENTITY": "event.t30c_last_job", "HA_STATION_ENTITY": "sensor.t30c_station_state",
           "HA_CONTROLS": json.dumps({"volume": "number.t30c_volume", "child_lock": "switch.t30c_child_lock", "carpet_boost": "switch.t30c_carpet_auto_boost", "true_detect": "switch.t30c_true_detect"}), "HA_EVENTS": "0"}

    def provider(self, monkeypatch):
        import httpx
        from vacuum.providers import HomeAssistant
        for k in ("HA_ROOM_AREAS", "HA_GEOMETRY_ENTITY", "HA_STATION_SENSORS", "HA_SENSOR_ENTITIES"): monkeypatch.delenv(k, raising=False)
        for k, v in {**self.ENV, "HA_URL": "http://ha.local:8123"}.items(): monkeypatch.setenv(k, v)

        def handler(req):
            code, body, kind = self.answer(req.method, str(req.url.path), json.loads(req.content) if req.content else None)
            return httpx.Response(code, content=body, headers={"content-type": kind}) if isinstance(body, bytes) else httpx.Response(code, json=body)
        p = HomeAssistant(); p.http = httpx.AsyncClient(base_url="http://ha.local:8123", headers=p.http.headers, transport=httpx.MockTransport(handler)); return p


def serve(port, speed):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    home = Home(speed); lock = threading.Lock()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def go(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            with lock: code, body, kind = home.answer(self.command, self.path, json.loads(raw) if raw else None)
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
        do_GET = do_POST = go
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


if __name__ == "__main__": serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8199, float(sys.argv[2]) if len(sys.argv) > 2 else 1.0)
