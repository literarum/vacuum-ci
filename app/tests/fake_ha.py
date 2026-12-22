"""Fake Home Assistant for browser checks and manual runs: python tests/fake_ha.py [port].

Serves a DEEBOT vacuum entity with its map image, battery, station state, lifespan sensors
and station buttons; accepts vacuum and button services and changes state accordingly.
POST /fake/unavailable {"on":true} makes the robot "unavailable" (the cloud lost it) and
{"on":false} brings it back, to exercise offline handling. Token: "fake-ha-token".
Not implemented: the WebSocket event API (run Vacuum with HA_EVENTS=0); the unit tests use a
real websockets server for that. Never used by the app itself.

Built-in Home Assistant mode (v0.26): `tests/fake_hass/bin/hass -c <config>` starts this server on
the port from configuration.yaml with a fresh, not yet onboarded Home Assistant: onboarding,
password sign-in, token exchange, the long-lived-token WebSocket call and the ECOVACS config flow.
The ECOVACS password "right-password" signs in, anything else is "invalid_auth"; the robot
appears only after the integration is added."""
import base64, hashlib, json, re, struct, sys, zlib
from urllib.parse import parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN="fake-ha-token"
LONG_LIVED="fake-long-lived-token-for-vacuum"   # built-in mode; HA tokens are long
ROBOT="vacuum.deebot_t30c"
STATE={"state":"docked","attributes":{"friendly_name":"DEEBOT T30C","battery_level":76,"fan_speed":"standard",
       "fan_speed_list":["quiet","standard","strong","max"],"supported_features":8192|4|8|16|32|512|1024}}
def sensor(eid,state,name,unit=None):
    return {"entity_id":eid,"state":state,"attributes":{"friendly_name":name,**({"unit_of_measurement":unit} if unit else {})}}
EXTRA=[{"entity_id":"image.deebot_t30c_map","state":"ok","attributes":{"friendly_name":"Карта DEEBOT"}},
       sensor("sensor.deebot_t30c_station_state","idle","Станция DEEBOT"),
       sensor("sensor.deebot_t30c_main_brush_lifespan","64","Основная щётка","%"),
       sensor("sensor.deebot_t30c_side_brush_lifespan","22","Боковые щётки","%"),
       sensor("sensor.deebot_t30c_filter_lifespan","9","Фильтр","%"),
       {"entity_id":"button.deebot_t30c_empty_station","state":"unknown","attributes":{"friendly_name":"Опустошить станцию"}},
       {"entity_id":"button.deebot_t30c_wash_mop","state":"unknown","attributes":{"friendly_name":"Промыть мопы"}},
       sensor("sensor.kitchen_temperature","21","Кухня","°C")]
CALLS=[]
UNAVAILABLE={"on":False}
# Built-in mode: starts empty; onboarding and the ECOVACS integration fill it in.
MANAGED={"on":False,"owner":None,"ecovacs":False}

def png(w=64,h=48):
    """A small valid PNG: light floor with a darker room outline."""
    rows=b""
    for y in range(h):
        row=bytearray([0])
        for x in range(w):
            edge=x in (4,w-5) or y in (4,h-5)
            row+=bytes((60,70,80) if edge else (235,238,240))
        rows+=bytes(row)
    def chunk(t,d): return struct.pack(">I",len(d))+t+d+struct.pack(">I",zlib.crc32(t+d)&0xffffffff)
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(rows))+chunk(b"IEND",b"")
MAP=png()

def robot():
    return {"entity_id":ROBOT,**({"state":"unavailable","attributes":{"friendly_name":"DEEBOT T30C"}} if UNAVAILABLE["on"] else STATE)}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def reply(self,code,body,ctype="application/json"):
        data=body if isinstance(body,bytes) else json.dumps(body).encode(); self.send_response(code)
        self.send_header("Content-Type",ctype); self.send_header("Content-Length",str(len(data))); self.end_headers(); self.wfile.write(data)
    def authorized(self):
        if self.headers.get("Authorization") not in ("Bearer "+TOKEN,"Bearer "+LONG_LIVED,"Bearer fake-access-token"):
            self.reply(401,{"message":"unauthorized"}); return False
        return True
    def do_GET(self):
        path=self.path.split("?",1)[0]
        if path=="/auth/providers": return self.reply(200,[{"name":"Home Assistant Local","id":None,"type":"homeassistant"}])
        if path=="/api/onboarding":
            if not MANAGED["on"] or MANAGED["owner"]: return self.reply(404,b"404: Not Found","text/plain")
            return self.reply(200,[{"step":s,"done":False} for s in ("user","core_config","analytics","integration")])
        if path=="/api/websocket" and self.headers.get("Upgrade","").lower()=="websocket": return self.websocket()
        if not self.authorized(): return
        if self.path=="/api/": return self.reply(200,{"message":"API running."})
        if path=="/api/config/config_entries/entry":
            return self.reply(200,[{"entry_id":"e1","domain":"ecovacs","title":"me","state":"loaded"}] if MANAGED["ecovacs"] else [])
        if self.path=="/api/states":
            if MANAGED["on"] and not MANAGED["ecovacs"]: return self.reply(200,[{"entity_id":"sun.sun","state":"above_horizon","attributes":{}}])
            return self.reply(200,[robot(),*EXTRA])
        if self.path.startswith("/api/states/"):
            eid=self.path.split("/api/states/",1)[1]
            found=robot() if eid==ROBOT else next((x for x in EXTRA if x["entity_id"]==eid),None)
            return self.reply(200,found) if found else self.reply(404,{"message":"Entity not found."})
        if self.path=="/api/image_proxy/image.deebot_t30c_map":
            return self.reply(503,{"message":"unavailable"}) if UNAVAILABLE["on"] else self.reply(200,MAP,"image/png")
        if self.path=="/calls": return self.reply(200,CALLS)
        self.reply(404,{"message":"not found"})
    def do_POST(self):
        n=int(self.headers.get("Content-Length") or 0); raw=self.rfile.read(n)
        if self.path=="/fake/unavailable":           # test control, no token (local only)
            try: UNAVAILABLE["on"]=bool(json.loads(raw or b"{}").get("on"))
            except ValueError: return self.reply(400,{"message":"bad json"})
            return self.reply(200,UNAVAILABLE)
        body=json.loads(raw) if raw and self.headers.get("Content-Type","").startswith("application/json") else {}
        if self.path=="/api/onboarding/users" and MANAGED["on"] and not MANAGED["owner"]:
            MANAGED["owner"]=(body.get("username"),body.get("password")); return self.reply(200,{"auth_code":"fake-code"})
        if self.path=="/auth/login_flow": return self.reply(200,{"type":"form","flow_id":"lf","step_id":"init"})
        if self.path=="/auth/login_flow/lf":
            ok=MANAGED["owner"]==(body.get("username"),body.get("password"))
            return self.reply(200,{"type":"create_entry","result":"fake-code"} if ok else {"type":"form","errors":{"base":"invalid_auth"}})
        if self.path=="/auth/token":
            form=parse_qs(raw.decode())
            if form.get("code")!=["fake-code"]: return self.reply(400,{"error":"invalid_request"})
            return self.reply(200,{"access_token":"fake-access-token","token_type":"Bearer","expires_in":1800})
        if not self.authorized(): return
        if self.path.startswith("/api/onboarding/"): return self.reply(200,{"auth_code":"fake-code"} if self.path.endswith("integration") else {})
        # The ECOVACS flow of Home Assistant 2026.12: installation mode, account, then (a new
        # device, ECOVACS' 1013) the code it e-mailed. Here the code is always "246810".
        def form(step,*fields,errors=None):
            return {"type":"form","flow_id":"f1","handler":"ecovacs","step_id":step,"errors":errors or {},"data_schema":[{"name":f} for f in fields]}
        if self.path=="/api/config/config_entries/flow": return self.reply(200,form("user","mode"))
        if self.path=="/api/config/config_entries/flow/f1":
            if body=={"mode":"cloud"}: return self.reply(200,form("auth","username","password","country"))
            if "verification_code" in body:
                if body["verification_code"]!="246810":
                    return self.reply(200,form("device_verification","verification_code",errors={"base":"invalid_verification_code"}))
                MANAGED["ecovacs"]=True; return self.reply(200,{"type":"create_entry","result":{"entry_id":"e1"},"title":"me"})
            if body.get("password")!="right-password" or not re.fullmatch(r"[A-Z]{2}",str(body.get("country",""))):
                return self.reply(200,form("auth","username","password","country",errors={"base":"invalid_auth"}))
            return self.reply(200,form("device_verification","verification_code"))
        if self.path.startswith("/api/services/vacuum/"):
            service=self.path.rsplit("/",1)[1]; CALLS.append(service)
            if UNAVAILABLE["on"]: return self.reply(500,{"message":"Entity unavailable"})
            STATE["state"]={"start":"cleaning","pause":"paused","stop":"idle","return_to_base":"returning"}.get(service,STATE["state"])
            return self.reply(200,[])
        if self.path=="/api/services/button/press":
            CALLS.append("button.press:"+str(json.loads(raw or b"{}").get("entity_id")))
            return self.reply(200,[])
        self.reply(404,{"message":"not found"})

    def websocket(self):
        """Minimal RFC 6455 server for the one call Vacuum makes: auth, then a long-lived token."""
        key=self.headers["Sec-WebSocket-Key"]
        self.protocol_version="HTTP/1.1"     # the upgrade needs an HTTP/1.1 status line
        accept=base64.b64encode(hashlib.sha1((key+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.send_response(101); self.send_header("Upgrade","websocket"); self.send_header("Connection","Upgrade")
        self.send_header("Sec-WebSocket-Accept",accept); self.end_headers(); self.wfile.flush()
        def send(obj):
            data=json.dumps(obj).encode(); n=len(data)
            head=bytes([0x81,n]) if n<126 else bytes([0x81,126])+struct.pack(">H",n)
            self.wfile.write(head+data); self.wfile.flush()
        def recv():
            b1,b2=self.rfile.read(2); n=b2&0x7f
            if n==126: n=struct.unpack(">H",self.rfile.read(2))[0]
            elif n==127: n=struct.unpack(">Q",self.rfile.read(8))[0]
            mask=self.rfile.read(4) if b2&0x80 else b"\0\0\0\0"
            data=bytes(c^mask[i%4] for i,c in enumerate(self.rfile.read(n)))
            return None if b1&0x0f==8 else json.loads(data)
        send({"type":"auth_required"})
        m=recv()
        if not m or m.get("access_token")!="fake-access-token": send({"type":"auth_invalid"}); return
        send({"type":"auth_ok"})
        m=recv()
        if m and m.get("type")=="auth/long_lived_access_token": send({"id":m["id"],"type":"result","success":True,"result":LONG_LIVED})
        self.close_connection=True

if __name__=="__main__":
    args=sys.argv[1:]
    if args[:1]==["-c"]:
        # Started as "hass -c <config dir>" by Vacuum's built-in Home Assistant manager.
        conf=open(args[1]+"/configuration.yaml",encoding="utf-8").read()
        port=int(re.search(r"server_port:\s*(\d+)",conf).group(1)); MANAGED["on"]=True
    else: port=int(args[0]) if args else 8799
    import os, time
    time.sleep(float(os.getenv("FAKE_HA_START_DELAY","0")))   # a slow first start, to see the progress bar
    ThreadingHTTPServer(("127.0.0.1",port),Handler).serve_forever()
