"""Provider boundary. No undocumented direct-device calls."""
import asyncio, os, time, math, re, hashlib, json, ssl
from datetime import datetime, timezone
import httpx

def stamp():
    return datetime.now(timezone.utc).isoformat()

class ProviderError(Exception):
    pass

COMMANDS = ("start","pause","resume","stop","dock","power","water","mode","rooms","locate","empty","wash","dry","cancel_dock","extra","spot","zone")
ROOMS = [
    {"id":"kitchen","name":"Кухня","polygon":[[190,20],[350,20],[350,145],[190,145]],"area":20},
    {"id":"living","name":"Гостиная","polygon":[[20,20],[182,20],[182,145],[20,145]],"area":25},
    {"id":"bedroom","name":"Спальня","polygon":[[20,153],[155,153],[155,285],[20,285]],"area":19},
    {"id":"hall","name":"Коридор","polygon":[[163,153],[350,153],[350,206],[163,206]],"area":10},
    {"id":"bath","name":"Ванная","polygon":[[163,214],[350,214],[350,285],[163,285]],"area":12},
]

class Simulator:
    name="simulator"; buffers_path=True
    def __init__(self):
        self.state={"status":"docked","battery":87,"station":"idle","power":"standard","water":2,"mode":0,"area":0,"seconds":0,"error":None}
        from .drive import SimMotion
        from .controls import SimControls
        self.clock=time.monotonic; self.motion=SimMotion(); self.controls=SimControls(self)
        self.started=None; self.last=time.monotonic(); self.target=86; self.trace=[]; self.selected=[]; self.job=None; self._last_job_ns=0
        self.path=[]; self.path_at=0
        # v0.41 «Уборка с места»: where a person put the robot, and what its firmware then does
        # (ECOVACS error table, deebot-client const.ERROR_CODES): None — on or near its map;
        # "known" — off the dock inside the map; "outside" — new ground next to the map (the map
        # grows by what it explores); "lost" — a place the map does not cover: the first start
        # gives up relocalising and drives off to look for the station (1068), the next one
        # starts a temporary new map (1062) and, without a station, ends by driving back to the
        # start point (1027) until stopped.
        self.away=None; self.lost_starts=0; self.temp_map=False; self.extra_rooms=[]; self.run_away=None
        # v0.43: the hidden settings of a T30C as its firmware keeps them, and the lines Home
        # Assistant's log would show for them (firmware.py reads the robot's answers from there).
        self.fw={"getMopExpandState":{"enable":0},"getWashInfo":{"mode":1,"wiseMode":0,"interval":15,"dryMop":0},
                 "getDryingDuration":{"duration":180},"getAutoEmpty":{"enable":1,"intensity":1},
                 "getWaterInfo":{"enable":1,"amount":2,"customAmount":20,"sweepType":1},"switches":{},
                 "getBlock":{"enable":0,"start":"22:00","end":"08:00"},"getCustomAreaMode":{"sweepMode":0},"getWorkState":{},"getCachedMapInfo":{},"getMapSet_V2":{},"getAICleanItemState":{"items":[]},"getCleanCount":{"count":1}}
        self.maps=[{"mid":"101","name":"Первый этаж","using":1,"built":1,"index":0},{"mid":"102","name":"Второй этаж","using":0,"built":1,"index":1}]
        self.own_zones=[{"mid":"101","id":"0","type":"vw","value":[600,600,1400,600,1400,1200,600,1200]}]
        self.home={"person.anna":"home","binary_sensor.bedroom_occupancy":"off"}      # the simulated home (senses.py)
        self.fw_refuses={"getCfState","setCfState"}        # like a station without a detergent tank
        self.log_level="warning"; self.log=[]
        self.scenarios=[{"qcid":"5510","name":"После ужина"},{"qcid":"5511","name":"Кухня влажно"}]
        # v0.44 «Разведка»: parts of the home the robot has not seen yet (explore.py finds their edge).
        self.revealed=[]; self.zone_rect=None
        # v0.45 «Датчики и лидар»: what the simulated lidar sees besides walls (possible obstacles,
        # map units, movable in tests), whether mops are on, and where the Wi-Fi router stands.
        self.things=[list(r) for r in SIM_THINGS]; self.mops=True; self.router=(30,30)
    async def set_log_level(self,logger,level): self.log_level=level
    async def log_tail(self,lines=80): return "\n".join(self.log[-lines:])
    def _log_answer(self,command,body):
        if self.log_level!="debug": return
        t=time.time(); stamp_=time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(t))+f".{int(t*1000)%1000:03d}"
        self.log.append(f"{stamp_} DEBUG (MainThread) [deebot_client.device] Try to handle message {command}: "+repr({"header":{"ver":"0.0.1"},"body":body}))
        self.log=self.log[-400:]
    async def raw(self,command,params=None):
        """The robot's firmware for raw ECOVACS commands (the simulated T30C)."""
        params=params or {}
        if command not in self.fw_refuses and command in ("getWorkState","getCachedMapInfo","getMapSet_V2","setCachedMapInfo","setMapSubSet","setBlock","setCustomAreaMode","stationAction","getFurnitureInfo_V2"):
            data=self._robotside(command,params)
            self._log_answer(command,{"code":0,"msg":"ok",**({"data":data} if data is not None else {})}); return {"accepted":True}
        if command in self.fw_refuses or not (command in self.fw or command in ("setMopExpandState","setWashInfo","setDryingDuration","setAutoEmpty","setSwitchState","setWaterInfo","setCleanCount","getQuickCommand","clean_V2")):
            self._log_answer(command,{"code":20003,"msg":"rcp not support"}); return {"accepted":True}
        if command.startswith("get") and command in self.fw:
            self._log_answer(command,{"code":0,"msg":"ok","data":dict(self.fw[command])}); return {"accepted":True}
        if command=="getQuickCommand":
            self._log_answer(command,{"code":0,"msg":"ok","data":[{"type":1,"array":list(self.scenarios)}]}); return {"accepted":True}
        if command=="clean_V2":
            c=params.get("content") or {}
            if c.get("type")=="qcClean" and any(x["qcid"]==str(c.get("value")) for x in self.scenarios):
                try: await self.execute("start",{})
                except ProviderError: self._log_answer(command,{"code":30007,"msg":"busy"}); return {"accepted":True}
                self._log_answer(command,{"code":0,"msg":"ok"}); return {"accepted":True}
            self._log_answer(command,{"code":20003,"msg":"rcp not support"}); return {"accepted":True}
        target={"setMopExpandState":"getMopExpandState","setWashInfo":"getWashInfo","setDryingDuration":"getDryingDuration","setAutoEmpty":"getAutoEmpty","setWaterInfo":"getWaterInfo","setCleanCount":"getCleanCount"}.get(command)
        if command=="setSwitchState": self.fw["switches"].update(params)
        elif target: self.fw[target].update(params)
        if command=="setWaterInfo" and "amount" in params: self.state["water"]=params["amount"]
        self._log_answer(command,{"code":0,"msg":"ok"}); return {"accepted":True}
    def _robotside(self,command,params):
        """What the simulated robot stores itself (robotside.py): floors, zones, «do not disturb»."""
        s=self.state
        if command=="getWorkState": return {"robotState":{"state":s["status"]},"stationState":{"state":s["station"]},"paused":int(s["status"]=="paused")}
        if command=="getCachedMapInfo": return {"enable":1,"info":[dict(m) for m in self.maps]}
        if command=="setCachedMapInfo":
            for m in self.maps: m["using"]=int(m["mid"]==params.get("mid"))
        if command=="getMapSet_V2":
            from .robotside import pack
            return {"mid":params["mid"],"type":params["type"],"subsets":pack([[z["id"],"1",*map(str,z["value"])] for z in self.own_zones if z["mid"]==params["mid"] and z["type"]==params["type"]])}
        if command=="getFurnitureInfo_V2": return {"mid":params["mid"],"info":[{"fid":0,"type":20,"content":"800,800;800,2000;2800,2000;2800,800;20"},{"fid":1,"type":8,"content":"600,3400;600,5000;2200,5000;2200,3400;8"}] if params["mid"]==self.maps[0]["mid"] else []}
        if command=="setMapSubSet":
            if params["act"]=="add": self.own_zones.append({"mid":params["mid"],"type":params["type"],"id":str(max([int(z["id"]) for z in self.own_zones],default=-1)+1),"value":json.loads(params["value"])})
            else: self.own_zones=[z for z in self.own_zones if (z["type"],z["id"])!=(params["type"],params["mssid"])]
        if command=="setBlock": self.fw["getBlock"].update(params)
        if command=="setCustomAreaMode": self.fw["getCustomAreaMode"].update(params)
        if command=="stationAction" and params.get("act")==4: s["station"]="idle"; self.started=None
        return None
    async def entity_state(self,entity):
        if entity not in self.home: raise ProviderError("Entity unavailable")
        return self.home[entity]
    async def entity_list(self): return [{"id":k,"name":{"person.anna":"Анна","binary_sensor.bedroom_occupancy":"Спальня: присутствие"}.get(k,k),"state":v,"class":None} for k,v in self.home.items()]
    async def clean_logs(self): return [{"ts":int(time.time())-86400*i,"area":60+i,"last":3600+60*i,"type":"auto","stopReason":1} for i in range(1,4)]
    def _reveal(self):
        """A zone that reached into a hidden part (whose way in is already seen) lets the lidar see it."""
        r=self.zone_rect; self.zone_rect=None
        if not r: return
        known=list(self.revealed)               # what is seen beyond only shows on the next visit
        for h in SIM_HIDDEN:
            if h["id"] in known or (h["after"] and h["after"] not in known): continue
            x1,y1,x2,y2=(v*20 for v in h["rect"])
            if r[0]<x2 and r[2]>x1 and r[1]<y2 and r[3]>y1:
                self.revealed.append(h["id"])
                self.extra_rooms.append({"id":h["id"],"name":h["name"],"polygon":[[h["rect"][0],h["rect"][1]],[h["rect"][2],h["rect"][1]],[h["rect"][2],h["rect"][3]],[h["rect"][0],h["rect"][3]]],"area":h["area"]})
    async def map_image(self):
        """The map as Home Assistant serves it for an ECOVACS robot: deebot-client's SVG with the
        indexed PNG of 50 mm pixels (src/map/background_image.rs palette), positions as <use>."""
        return sim_svg(self).encode(),"image/svg+xml"
    def place(self,kind):
        """Test double: carry the robot somewhere (simulator only)."""
        if kind not in ("dock","known","outside","lost"): raise ProviderError("Unknown place")
        self.motion.stop(); self.lost_starts=0; self.temp_map=False; self.run_away=None
        self.away=None if kind=="dock" else kind
        if kind=="dock": self.state.update(status="docked",station="idle",error=None); self.motion.x,self.motion.y=175.,185.; return
        self.state.update(status="idle",station="idle",error=None,completion=None)
        self.motion.x,self.motion.y={"known":(100.,80.),"outside":(400.,80.),"lost":(900.,900.)}[kind]
    def driven(self):
        """The Pult moved the robot off its station: like a person carrying it, but the robot
        knows where it is all the way (it drove there itself)."""
        x,y=self.motion.x,self.motion.y
        inside=any(min(q[0] for q in r["polygon"])<=x<=max(q[0] for q in r["polygon"]) and min(q[1] for q in r["polygon"])<=y<=max(q[1] for q in r["polygon"]) for r in ROOMS+self.extra_rooms)
        if self.away!="lost": self.away="known" if inside else "outside"
    def _finish_away(self,now):
        """A run that started away from the station ends the way the firmware ends it."""
        a=self.run_away
        if a=="outside" and not any(r["id"]=="annex" for r in self.extra_rooms):
            # The explored ground joined the map as a new room (same map, same frame).
            self.extra_rooms.append({"id":"annex","name":"Новая зона","polygon":[[358,20],[440,20],[440,145],[358,145]],"area":10})
        if a=="lost":
            self.state.update(status="returning",station="idle",completion="workComplete",error="1027"); self.started=None   # no station on this map
        else:
            self.state.update(status="returning",station="goCharging",completion="workComplete"); self.started=now
    async def read(self):
        now=time.monotonic()
        elapsed=now-self.last; self.last=now
        self.motion.update()
        if self.state["status"]=="moving" and not self.motion.direction: self.state["status"]="idle"
        if self.state["status"]=="cleaning" and self.run_away=="lost" and not self.temp_map and self.state["seconds"]+elapsed>=5:
            # Relocalisation failed: the firmware gives up and goes looking for its station.
            self.state.update(status="returning",station="goCharging",error="1068",completion=None); self.started=None
        if self.state["status"]=="cleaning":
            self.state["area"]=min(self.target,self.state["area"]+elapsed*1.3)
            self.state["seconds"]+=elapsed
            self.state["battery"]=max(0,self.state["battery"]-elapsed*.06)
            if self.state["area"]>=self.target and self.run_away:
                self._finish_away(now)
            elif self.state["area"]>=self.target:
                self._reveal()
                self.state.update(status="docked",station="idle",completion="workComplete"); self.motion.x,self.motion.y=175.,185.
            elif self.state["battery"]<=15:
                self.state.update(status="returning",station="goCharging",completion="batteryLow")
                self.started=None if self.run_away=="lost" else now     # a lost robot never finds the station
        if self.state["status"]=="returning" and self.started and now-self.started>3:
            self.state.update(status="docked",station="idle",error=None); self.motion.x,self.motion.y=175.,185.
            self.away=None; self.run_away=None; self.temp_map=False
        if self.state["status"]=="docked":
            self.state["battery"]=min(100,self.state["battery"]+elapsed*.12)
            if self.started and now-self.started>8 and self.state["station"] in ("emptying","washing","drying","selfCleaning"):
                self.state["station"]="idle"
        return {**self.state,"battery":round(self.state["battery"]), "area":round(self.state["area"],1),"seconds":round(self.state["seconds"]),"job":self.job,"pose":self.motion.pose(),"observed_at":stamp()}
    async def capabilities(self): return {x:"simulated" for x in COMMANDS}|{"map":"simulated","history":"local","manual_drive":"simulated"}
    def _where_mm(self):
        if self.state["status"]=="cleaning" and self.path and self.path_at: return self.path[self.path_at-1]
        p=self.motion.pose(); return p["x"]*20,p["y"]*20
    def rssi_at(self,x,y):
        """Simulated Wi-Fi level (dBm) at a point in mm: free-space loss from the router plus a
        wall penalty for every room between, a dead corner in the far part of the home."""
        ux,uy=x/20,y/20; d=max(1.,math.hypot(ux-self.router[0],uy-self.router[1])*.02)
        pen=0 if ux<182 and uy<145 else 7 if ux<350 or uy<145 else 18 if ux<400 else 30
        if ux>300 and uy>214: pen+=10
        return round(-30-20*math.log10(d)-pen)
    async def sensors(self):
        """The robot's extra sensors the way Home Assistant shows them (simulated)."""
        x,y=self._where_mm()
        return {"rssi":{"state":str(self.rssi_at(x,y)),"unit":"dBm"},"ssid":{"state":"Vacuum-Sim","unit":None},
                "mop_attached":{"state":"on" if self.mops else "off","unit":None}}
    async def sensor_inventory(self):
        rows=[("vacuum.sim","vacuum",None,"Робот"),("sensor.sim_battery","sensor","battery","Заряд"),("sensor.sim_error","sensor","error","Ошибка"),
              ("sensor.sim_wi_fi_rssi","sensor","network_rssi","Wi-Fi RSSI"),("sensor.sim_wi_fi_ssid","sensor","network_ssid","Wi-Fi SSID"),
              ("binary_sensor.sim_mop_attached","binary_sensor","water_mop_attached","Мопы установлены"),("image.sim_map","image","map","Карта"),
              ("sensor.sim_main_brush_lifespan","sensor","lifespan_brush","Ресурс основной щётки"),("sensor.sim_area_cleaned","sensor","stats_area","Площадь уборки")]
        return [{"entity_id":a,"domain":b,"key":c,"name":d,"disabled_by":None} for a,b,c,d in rows]
    async def pose(self):
        """Simulated getPos in a millimetre robot frame (map units × 20). While cleaning, `trail`
        holds every point passed since the last call, so the recorded track is complete."""
        s=self.state
        if s["status"]=="cleaning" and self.path:
            upto=min(len(self.path),max(1,math.ceil(len(self.path)*s["area"]/max(1e-9,self.target))))
            trail=self.path[self.path_at:upto]; self.path_at=max(self.path_at,upto)
            x,y=self.path[upto-1]
            return {"x":x,"y":y,"heading":0,"frame":"sim_mm","invalid":False,"trail":trail}
        if self.path and self.path_at<len(self.path) and s.get("completion")=="workComplete":
            trail=self.path[self.path_at:]; self.path_at=len(self.path)    # the last metres before the job ended
            return {"x":trail[-1][0],"y":trail[-1][1],"heading":0,"frame":"sim_mm","invalid":False,"trail":trail}
        p=self.motion.pose()
        lost=self.away=="lost" and not self.temp_map and s["status"]!="docked"
        return {"x":round(p["x"]*20),"y":round(p["y"]*20),"heading":p.get("heading"),"frame":"sim_mm","invalid":lost}
    async def map(self):
        p=self.state["area"]/max(1,self.target)
        # Synthetic path deliberately not represented as physical coverage.
        pts=[[35+int(i%2)*120,35+i*13] for i in range(min(12,int(p*12)+1))]
        if self.temp_map:
            # 1062: the firmware started a temporary map of this unknown place (its own frame).
            return {"kind":"vector","revision":"temp-1","source_frame":"sim:temp","rooms":[{"id":"t1","name":"Новая карта","polygon":[[0,0],[100,0],[100,100],[0,100]],"area":25}],
                    "width":100,"height":100,"trace":[],"robot":[50,50],"dock":None,"simulated":True}
        rooms=ROOMS+self.extra_rooms
        return {"kind":"vector","revision":"demo-1"+("+"+str(len(self.extra_rooms)) if self.extra_rooms else ""),"rooms":rooms,"width":max(370+(70 if any(r["id"]=="annex" for r in self.extra_rooms) else 0),470 if "loggia" in self.revealed else 410 if "pantry" in self.revealed else 0),"height":305,"trace":pts,"robot":pts[-1] if self.state["status"]=="cleaning" else [self.motion.pose()["x"],self.motion.pose()["y"]] if self.state["status"] in ("moving","idle") else [175,185],"dock":[175,185],"simulated":True}
    async def execute(self, action, args):
        await self.read()
        s=self.state
        if action in ("start","rooms","spot","zone"):
            if s["status"] in ("cleaning","paused","returning"): raise ProviderError("Robot already has an active task")
            if s["battery"]<20: raise ProviderError("Battery below 20%")
            rooms=(await self.map())["rooms"] if action=="rooms" else []
            if action=="rooms" and not set(args["rooms"])<= {r["id"] for r in rooms}: raise ProviderError("Unknown room ID")
            self.selected=args.get("rooms",[])
            if "mode" in args: s["mode"]=args["mode"]
            self.target=sum(r["area"] for r in rooms if r["id"] in self.selected) if action=="rooms" else 4 if action=="spot" else 86
            self.zone_rect=args["rect"] if action=="zone" else None
            if action=="zone":
                x1,y1,x2,y2=args["rect"]; self.path=sim_lanes(x1,y1,x2,y2)
                self.target=max(1.0,(x2-x1)*(y2-y1)/1e6*args.get("count",1))
            elif action=="rooms":
                # The simulated robot drives lanes over each chosen room (map units × 20 = mm).
                self.path=[pt for r in rooms if r["id"] in self.selected for pt in sim_lanes(*(round(v*20) for v in (min(p[0] for p in r["polygon"]),min(p[1] for p in r["polygon"]),max(p[0] for p in r["polygon"]),max(p[1] for p in r["polygon"]))))]
            else: self.path=sim_home_path() if action=="start" else []
            self.path_at=0
            self.run_away=self.away
            if self.away=="lost":
                self.lost_starts+=1
                if self.lost_starts>=2: self.temp_map=True; s["error"]="1062"      # «Unable to locate, starting new map»
            # Workflow confirmation distinguishes successive passes by their job ID.
            # Wall-clock readings may repeat or move backwards.
            self._last_job_ns=max(time.time_ns(),self._last_job_ns+1)
            self.job=str(self._last_job_ns); s.update(status="cleaning",station="idle",area=0,seconds=0,completion=None)
        elif action=="pause":
            if s["status"]!="cleaning": raise ProviderError("Not cleaning")
            s["status"]="paused"
        elif action=="resume":
            if s["status"]!="paused": raise ProviderError("Not paused")
            s["status"]="cleaning"
        elif action=="stop":
            # STOP on a docked robot does not move it off the dock; keep the observed station state.
            self.motion.stop()
            if s["status"]=="docked": s["completion"]="stopped"
            else: s.update(status="idle",completion="stopped",station="idle",error=None); self.started=None
        elif action=="cancel_dock":
            if s["status"]!="returning": raise ProviderError("Not returning")
            s.update(status="idle",station="idle")
        elif action=="dock":
            # Already on the dock: nothing to do (a real robot does not leave and come back).
            if s["status"]!="docked": s.update(status="returning",station="goCharging"); self.started=time.monotonic()
        elif action in ("power","water","mode"):
            if action=="power" and args["value"] not in ("quiet","standard","strong","max"): raise ProviderError("Unknown suction level")
            s[action]=args["value"]
        elif action in ("empty","wash","dry"):
            if s["status"]!="docked": raise ProviderError("Robot must be docked")
            s["station"]={"empty":"emptying","wash":"washing","dry":"drying"}[action]; self.started=time.monotonic()
        elif action=="locate": s["locate_count"]=s.get("locate_count",0)+1
        elif action=="extra": await self.controls.execute(args["control"],args.get("value"))
        else: raise ProviderError("Unsupported")
        return {"accepted":True}

SIM_POCKET=(4000,2000,4800,2800)
# v0.44: the unexplored part of the simulated home (map units). The hall ends in an opening to a
# pantry; the pantry opens into a loggia; the bath wall has a 14 cm crack no robot can pass.
SIM_HIDDEN=[{"id":"pantry","name":"Кладовая","rect":[350,153,400,206],"after":None,"area":5},
            {"id":"loggia","name":"Лоджия","rect":[400,150,460,260],"after":"pantry","area":13}]
SIM_DOORS=[[182,60,190,90],[60,145,90,153],[250,145,280,153],[155,170,163,195],[250,206,280,214]]
SIM_CRACK=[300,285,307,292]
SIM_CARPETS=[[40,40,110,100]]                       # a rug in the living room (map units)
SIM_THINGS=[[220,60,228,68],[120,200,130,208]]      # a chair in the kitchen, a box in the bedroom
_PALETTE=bytes([0,0,0, 0xba,0xda,0xff, 0x4e,0x96,0xe2, 0x1a,0x81,0xed, 0xde,0xe9,0xfb, 0xed,0xf3,0xfb,
                0xa2,0xbc,0xe7, 0xec,0xd0,0x99, 0x9b,0xd4,0xda, 0xec,0xc6,0xc9, 0xd7,0xbc,0xe3, 0xc3,0xe2,0xb6])
def png_indexed_bytes(w,h,rows):
    import zlib,struct
    def chunk(t,b): return struct.pack(">I",len(b))+t+b+struct.pack(">I",zlib.crc32(t+b)&0xffffffff)
    raw=b"".join(b"\0"+bytes(r) for r in rows)
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,3,0,0,0))+chunk(b"PLTE",_PALETTE)
            +chunk(b"tRNS",bytes([0]+[255]*11))+chunk(b"IDAT",zlib.compress(raw))+chunk(b"IEND",b""))
def sim_svg(sim):
    """deebot-client layout: a robot point (x, y) mm is drawn at (x/50, −y/50); the image sits at its viewBox."""
    import base64
    def inside(rects,ux,uy): return any(r[0]<=ux<r[2] and r[1]<=uy<r[3] for r in rects)
    seen=[h for h in SIM_HIDDEN if h["id"] in sim.revealed]
    floor=[[min(p[0] for p in r["polygon"]),min(p[1] for p in r["polygon"]),max(p[0] for p in r["polygon"]),max(p[1] for p in r["polygon"])] for r in ROOMS]+SIM_DOORS+[h["rect"] for h in seen]
    floor+=[[min(p[0] for p in r["polygon"]),min(p[1] for p in r["polygon"]),max(p[0] for p in r["polygon"]),max(p[1] for p in r["polygon"])] for r in sim.extra_rooms if r["id"] not in [h["id"] for h in SIM_HIDDEN]]
    # openings where floor ends without a wall: the next hidden part not seen yet, and the crack
    nxt=[h for h in SIM_HIDDEN if h["id"] not in sim.revealed and (not h["after"] or h["after"] in sim.revealed)]
    opens=[[h["rect"][0],h["rect"][1]+3,h["rect"][0]+5,h["rect"][3]-3] for h in nxt]+[SIM_CRACK]
    W,H=200,130; cells=[[0]*W for _ in range(H)]          # 50 mm cells; map unit = 20 mm = 0.4 cell
    for r in range(H):
        for c in range(W):
            ux,uy=(c+.5)*2.5,(r+.5)*2.5
            if inside(floor,ux,uy): cells[r][c]=1
    for r in range(H):
        for c in range(W):
            if cells[r][c]: continue
            near=any(0<=r+a<H and 0<=c+b<W and cells[r+a][c+b]==1 for a in (-1,0,1) for b in (-1,0,1))
            if near and not inside(opens,(c+.5)*2.5,(r+.5)*2.5): cells[r][c]=2
    for r in range(H):
        for c in range(W):
            ux,uy=(c+.5)*2.5,(r+.5)*2.5
            if cells[r][c]==1 and inside(SIM_CARPETS,ux,uy): cells[r][c]=3
            if cells[r][c] in (1,3) and inside(sim.things,ux,uy): cells[r][c]=5
    rows=[cells[H-1-j] for j in range(H)]                     # image row j is SVG y = −H + j
    png=base64.b64encode(png_indexed_bytes(W,H,rows)).decode()
    dock=(175*20/50,-185*20/50)
    p=sim.motion.pose() if sim.state["status"]!="docked" else {"x":175,"y":185}
    bot=(p["x"]*20/50,-p["y"]*20/50)
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 '+str(-H)+' '+str(W)+' '+str(H)+'"><defs/>'
            '<image x="0" y="'+str(-H)+'" width="'+str(W)+'" height="'+str(H)+'" style="image-rendering: pixelated" href="data:image/png;base64,'+png+'"/>'
            '<use href="#d" x="'+str(round(bot[0]))+'" y="'+str(round(bot[1]))+'"/><use href="#c" x="'+str(round(dock[0]))+'" y="'+str(round(dock[1]))+'"/></svg>')   # the simulated robot skips this pocket: a gap to find and fill
def sim_lanes(x1,y1,x2,y2,step=250):
    pts=[]; y=y1+125; flip=False
    while y<=y2-100:
        row=[(x,y) for x in range(x1+125,x2-124,200)] or [(x1+125,y)]
        pts.extend(reversed(row) if flip else row); flip=not flip; y+=step
    return pts
def sim_home_path():
    """Boustrophedon over the simulated home (mm) that drives around SIM_POCKET, like a robot
    that never noticed the space behind a sofa."""
    px1,py1,px2,py2=SIM_POCKET; out=[]; skipped=False
    for x,y in sim_lanes(400,400,7000,5700):
        inside=px1-150<=x<=px2+150 and py1<=y<=py2
        if inside: skipped=True; continue
        if skipped and out and out[-1][1]==y:
            out+= [(out[-1][0],py1-200),(x,py1-200)]
        skipped=False; out.append((x,y))
    return out

class NotConnected:
    """Default adapter until a real robot is configured. It invents nothing:
    no state, no rooms, no capabilities — the UI shows honest empty states.
    `retired` names a way of connecting found in the settings that Vacuum no longer offers
    (v0.27: "official" — the ECOVACS Open API key, "simulator" — the demo mode); the
    wizard then explains it and asks for the ECOVACS account instead."""
    name="none"
    def __init__(self,retired=None): self.retired=retired
    async def read(self): raise ProviderError("Robot not connected")
    async def capabilities(self): return {}
    async def map(self): return {"kind":"none","rooms":[],"revision":"unknown"}
    async def execute(self,action,args): raise ProviderError("Robot not connected")

def decode_ha_trace(path):
    """Accept the documented compact M/m/l/h/v dialect; preserve discontinuities."""
    if not isinstance(path,str) or not path or len(path)>150000: return []
    token=re.compile(r"([Mmhlv])(-?\d{1,8})\s*(-?\d{1,8})?")
    pos=0; x=y=0; segments=[]; count=0
    while pos<len(path):
        m=token.match(path,pos)
        if not m or count>=4000: return []
        op,a,b=m.groups(); a=int(a); b=int(b) if b is not None else None
        if op in "Mml":
            if b is None: return []
        elif b is not None: return []
        if op=="M":
            if count: return []
            x,y=a,b; segments.append([])
        elif not segments: return []
        elif op in "ml":
            x+=a; y+=b
            if op=="m": segments.append([])
        elif op=="h": x+=a
        else: y+=a
        if abs(x)>100000 or abs(y)>100000 or len(segments)>100: return []
        segments[-1].append([x,y]);count+=1;pos=m.end()
    return segments

class HomeAssistant:
    name="home_assistant"
    def __init__(self):
        from .controls import HAControls, parse_mapping
        self.controls=HAControls(self,parse_mapping(os.getenv("HA_CONTROLS","{}")))
        self._cached_state=None; self._cached_at=0.; self._rooms=None; self._rooms_at=0.
        # v0.54: the end of a cleaning as the robot reports it, and the raw work state (jobs.py).
        self.job_entity=os.getenv("HA_JOB_ENTITY",""); self._job_asked=-1e9; self.job_open=False
        self._bridge=None; self._bridge_at=-1e9; self.work=None; self._work_at=-1e9
        # v0.57: the robot's own word against a stuck state, its answer to every command, and the record.
        from .truth import Truth
        self.truth=Truth(self); self._acts=None; self._acts_at=-1e9; self.answer=None; self.recorder=None
        if self.job_entity and not re.fullmatch(r"event\.[a-z0-9_]+",self.job_entity): raise RuntimeError("Invalid HA_JOB_ENTITY")
        try: self.room_areas=json.loads(os.getenv("HA_ROOM_AREAS","{}"))
        except ValueError: raise RuntimeError("Invalid HA_ROOM_AREAS") from None
        self.room_frame=os.getenv("HA_ROOM_FRAME",""); self.room_revision=os.getenv("HA_ROOM_REVISION","")
        if not isinstance(self.room_areas,dict) or len(self.room_areas)>300 or any(not isinstance(k,str) or not 1<=len(k)<=80 or not isinstance(v,str) or not re.fullmatch(r"[a-z0-9_]{1,100}",v) for k,v in self.room_areas.items()) or len(set(self.room_areas.values()))!=len(self.room_areas): raise RuntimeError("Invalid HA_ROOM_AREAS")
        if self.room_areas and (not re.fullmatch(r"ha:[0-9a-f]{64}",self.room_frame) or not re.fullmatch(r"[0-9a-f]{20}",self.room_revision)): raise RuntimeError("HA_ROOM_FRAME and HA_ROOM_REVISION required for area cleaning")
        self.entity=os.getenv("HA_ENTITY","vacuum.deebot"); self.map_entity=os.getenv("HA_MAP_ENTITY",""); self.battery_entity=os.getenv("HA_BATTERY_ENTITY",""); self.geometry_entity=os.getenv("HA_GEOMETRY_ENTITY",""); self.station_entity=os.getenv("HA_STATION_ENTITY",""); self.error_entity=os.getenv("HA_ERROR_ENTITY","")
        try: self.sensor_entities=json.loads(os.getenv("HA_SENSOR_ENTITIES","{}"))
        except ValueError: self.sensor_entities={}
        if not isinstance(self.sensor_entities,dict): self.sensor_entities={}
        self.sensor_entities={k:v for k,v in self.sensor_entities.items() if k in ("rssi","ssid","mop_attached") and isinstance(v,str) and re.fullmatch(r"(binary_)?sensor\.[a-z0-9_]+",v)}
        if not re.fullmatch(r"vacuum\.[a-z0-9_]+",self.entity): raise RuntimeError("Invalid HA_ENTITY")
        if self.room_areas and not self.geometry_entity: raise RuntimeError("HA_GEOMETRY_ENTITY required for area cleaning")
        if self.geometry_entity and not re.fullmatch(r"sensor\.[a-z0-9_]+",self.geometry_entity): raise RuntimeError("Invalid HA_GEOMETRY_ENTITY")
        if self.station_entity and not re.fullmatch(r"sensor\.[a-z0-9_]+",self.station_entity): raise RuntimeError("Invalid HA_STATION_ENTITY")
        if not os.getenv("HA_TOKEN"): raise RuntimeError("HA_TOKEN required")
        # Same rule as the setup wizard: never send the token to a URL with credentials/query.
        from urllib.parse import urlsplit
        origin=urlsplit(os.getenv("HA_URL","http://homeassistant.local:8123"))
        try: origin.port
        except ValueError: raise RuntimeError("Invalid HA_URL") from None
        if origin.scheme not in ("http","https") or not origin.hostname or origin.username or origin.password or origin.query or origin.fragment:
            raise RuntimeError("Invalid HA_URL")
        from .station import parse_sensors
        self.station_sensors=parse_sensors(os.getenv("HA_STATION_SENSORS","{}"))
        from .tlspin import context
        try: self.ssl_context=context(os.getenv("HA_TLS_CERT",""))
        except (ValueError,ssl.SSLError): raise RuntimeError("Invalid HA_TLS_CERT") from None
        self.http=httpx.AsyncClient(base_url=os.getenv("HA_URL","http://homeassistant.local:8123"),headers={"Authorization":"Bearer "+os.environ["HA_TOKEN"]},timeout=12,follow_redirects=False,trust_env=False,verify=self.ssl_context or True)
    async def _call(self,method,path,**kw):
        began=time.monotonic(); status=None; out=None; problem=None
        try:
            r=await self.http.request(method,path,**kw); status=r.status_code; r.raise_for_status(); out=r.json(); return out
        except (httpx.HTTPError,ValueError) as exc:
            problem=type(exc).__name__; raise ProviderError("Home Assistant request failed") from None
        finally:
            if self.recorder: self.recorder.http(method,path,kw.get("json"),status,out,problem,time.monotonic()-began)
    async def capabilities(self):
        # HA vacuum feature mask. Do not infer arbitrary station actions.
        d=await self._vacuum_state(cached=True)
        f=d.get("attributes",{}).get("supported_features",0)
        bits={"start":8192,"pause":4,"resume":8192,"stop":8,"dock":16,"power":32,"locate":512,"spot":1024}
        self._native_spot=isinstance(f,int) and bool(f&1024)
        extra_caps={"cancel_dock":"experimental"} if isinstance(f,int) and f&8 else {}
        ecovacs=await self.controls.ecovacs()
        if ecovacs: await self.bridge()
        m=self.controls.mapping; has=lambda bit: isinstance(f,int) and bool(f&bit)
        caps={k:"declared" for k,v in bits.items() if has(v)}|extra_caps
        if has(256): caps["drive"]="experimental"
        if m or ecovacs: caps["extra"]="declared"
        # v0.48: through the ECOVACS integration water and mode are the robot's own settings, spot
        # is a square around the robot (the modern entity has no CLEAN_SPOT), station actions are
        # direct ECOVACS commands when Home Assistant made no buttons (the T30 profile has none).
        if ecovacs: caps|={"zone":"experimental","water":"declared","mode":"declared"}|({} if has(1024) else {"spot":"experimental"})
        if "water_flow" in m: caps["water"]="declared"
        if "work_mode" in m: caps["mode"]="declared"
        caps|={k:"declared" if k in m else "experimental" for k in ("empty","wash","dry") if k in m or ecovacs}
        if (self.room_areas and has(16384)) or (not self.room_areas and self._rooms): caps["rooms"]="declared"
        return caps|{"map":"declared" if self.map_entity or self.geometry_entity else "unsupported","history":"local"}
    async def _vacuum_state(self,cached=False):
        if cached and self._cached_state is not None and time.monotonic()-self._cached_at<2: return self._cached_state
        d=await self._call("GET","/api/states/"+self.entity)
        self._cached_state=d; self._cached_at=time.monotonic(); return d
    async def read(self):
        d=await self._vacuum_state()
        a=d.get("attributes",{}); battery=a.get("battery_level")
        if self.battery_entity:
            b=await self._call("GET","/api/states/"+self.battery_entity)
            try: battery=float(b.get("state"))
            except (ValueError,TypeError): battery=None
        if isinstance(battery,bool) or not isinstance(battery,(int,float)) or not 0<=battery<=100: battery=None
        station=None
        station_raw=None
        if self.station_entity:
            from .station import normalize
            try: raw=await self._call("GET","/api/states/"+self.station_entity)
            except ProviderError: raw={}
            station_raw=raw.get("state","unknown") if isinstance(raw,dict) and raw.get("entity_id")==self.station_entity else "unknown"
            station=normalize(station_raw)
        # v0.42: the modern ECOVACS entity has no "error" attribute (only the legacy one does); the
        # robot's error code lives in sensor.<robot>_error (state = code, attribute description),
        # bound and, if Home Assistant left it disabled, switched on by robot_errors.ensure().
        error=a.get("error"); error_text=None
        if self.error_entity and re.fullmatch(r"sensor\.[a-z0-9_]+",self.error_entity):
            try: raw=await self._call("GET","/api/states/"+self.error_entity)
            except ProviderError: raw={}
            if isinstance(raw,dict) and raw.get("entity_id")==self.error_entity and raw.get("state") not in (None,"unknown","unavailable",""):
                code=str(raw["state"])[:12]; desc=(raw.get("attributes") or {}).get("description")
                if error in (None,"","no_error"): error=code
                error_text=str(desc)[:160] if desc else None
        shown=d.get("state","unknown"); status,source=await self.truth.check(shown)
        if source and shown=="error" and str(error or "0").split()[0].strip("0") not in ("","no_error"): status,source=shown,None      # a named fault stands until it is gone
        if source and self.recorder: self.recorder.differs(shown,status,source)
        return {"status":status,**({"ha_status":shown,"status_source":source} if source else {}),"battery":battery,"power":a.get("fan_speed"),"power_options":a.get("fan_speed_list",[]),"station":station,"station_raw":station_raw,"error":error,"error_text":error_text,**(await self._water_mode()),**(await self._job_signals(status,station)),"observed_at":stamp()}
    async def bridge(self):
        """Vacuum's own component inside its Home Assistant (ha_bridge): the robot's answers."""
        now=time.monotonic()
        if self._bridge is None or now-self._bridge_at>(600 if self._bridge else 60):
            self._bridge_at=now
            try: cfg=await self._call("GET","/api/config")
            except ProviderError: cfg=None
            self._bridge="vacuum_bridge" in (cfg.get("components") or []) if isinstance(cfg,dict) else False
        return self._bridge
    async def ask(self,command,params=None):
        """One command and the robot's own answer {code, msg, data}; None without the bridge. The
        command is sent exactly once: a lost answer is not a reason to repeat it."""
        if not await self.bridge(): return None
        if not command.startswith("get"): self.truth.command()
        r=await self._call("POST","/api/services/vacuum_bridge/ask?return_response",json={"entity_id":self.entity,"command":command,"params":params or {}})
        r=(r or {}).get("service_response") if isinstance(r,dict) else None
        if not isinstance(r,dict): return {"code":None,"msg":"no answer","data":None}
        return {"code":r.get("code") if type(r.get("code")) is int else None,"msg":str(r.get("msg") or "")[:120],"data":r.get("data")}
    async def acts(self):
        """Is the bridge new enough for vacuum_bridge.act (v0.57)? An older one stays loaded until
        Home Assistant restarts; then the ordinary Home Assistant services are used as before."""
        if not await self.bridge(): return False
        now=time.monotonic()
        if self._acts is None or (not self._acts and now-self._acts_at>300):
            self._acts_at=now
            try: rows=await self._call("GET","/api/services")
            except ProviderError: rows=None
            self._acts=any(isinstance(d,dict) and d.get("domain")=="vacuum_bridge" and "act" in (d.get("services") or {}) for d in rows) if isinstance(rows,list) else False
        return self._acts
    async def act(self,action):
        """start / pause / resume / stop / dock / locate and the robot's own answer; None when the
        bridge cannot say. Sent exactly once."""
        if not await self.acts(): return None
        self.truth.command()
        r=await self._call("POST","/api/services/vacuum_bridge/act?return_response",json={"entity_id":self.entity,"action":action})
        r=(r or {}).get("service_response") if isinstance(r,dict) else None
        if not isinstance(r,dict): return {"code":None,"msg":"no answer","command":None}
        code=r.get("code")
        try: code=int(code)
        except (TypeError,ValueError): code=None
        return {"code":code,"msg":str(r.get("msg") or "")[:120],"command":r.get("command")}
    async def clean_logs(self):
        if not await self.bridge(): return None
        r=await self._call("POST","/api/services/vacuum_bridge/logs?return_response",json={"entity_id":self.entity})
        rows=((r or {}).get("service_response") or {}).get("logs") if isinstance(r,dict) else None
        return rows if isinstance(rows,list) else None
    def push(self,command,data):
        """A message the robot sent by itself (ha_events.py): the raw work state, at once."""
        if self.recorder: self.recorder.push(command,data)
        if command=="onWorkState" and isinstance(data,dict): self._set_work(data)
    def _set_work(self,d):
        robot=(d.get("robotState") or {}).get("state") if isinstance(d.get("robotState"),dict) else None
        station=(d.get("stationState") or {}).get("state") if isinstance(d.get("stationState"),dict) else None
        if isinstance(robot,str): self.work={"robot":robot[:30],"station":str(station or "")[:30],"paused":d.get("paused")==1}; self._work_at=time.monotonic()
    async def _job_signals(self,status,station):
        """What can tell a station visit from the end of a cleaning; {} when nothing can."""
        now=time.monotonic(); out={}
        if not self.job_entity and now-self._job_asked>1800 and await self.controls.ecovacs():
            # Recognised by its event types, not by its name (Home Assistant translates names).
            self._job_asked=now; stem=self.entity.split(".",1)[1]
            try: states=await self._call("GET","/api/states")
            except ProviderError: states=[]
            hits=[x["entity_id"] for x in states if isinstance(x,dict) and str(x.get("entity_id","")).startswith("event.")
                  and "finished_with_warnings" in ((x.get("attributes") or {}).get("event_types") or [])] if isinstance(states,list) else []
            hits=[h for h in hits if stem in h] or hits
            if len(hits)==1 and re.fullmatch(r"event\.[a-z0-9_]+",hits[0]): self.job_entity=hits[0]
        if self.job_entity:
            try: raw=await self._call("GET","/api/states/"+self.job_entity)
            except ProviderError: raw={}
            if isinstance(raw,dict) and raw.get("entity_id")==self.job_entity and raw.get("state") not in (None,"unavailable"):
                at=raw["state"] if raw["state"]!="unknown" else None
                out["event"]={"at":at,"type":(raw.get("attributes") or {}).get("event_type")}
        if station is not None: out["station"]=True
        if self.job_open and status=="docked" and now-self._work_at>8:
            try: a=await self.ask("getWorkState")
            except ProviderError: a=None
            if a and a["code"]==0 and isinstance(a["data"],dict): self._set_work(a["data"])
        if self.work and now-self._work_at<60: out["work"]=self.work
        return {"job_signals":out} if out else {}
    # v0.48: water level 1–4 and the work mode, which the ECOVACS vacuum entity does not take as
    # arguments, are the robot's own settings (water_flow, work_mode). Vacuum offers them as the
    # ordinary «Вода» and «Режим» everywhere and translates; the current values are read back.
    MODES={0:"both",1:"vacuum",2:"mop",3:"vacuum_then_mop"}
    async def _setting(self,key):
        from .controls import DIRECT,direct_descriptor
        if key in self.controls.mapping:
            try:
                d=await self.controls.get(key)
                if d.get("status")=="declared": return d
            except ProviderError: pass
        if key in DIRECT and await self.controls.ecovacs():
            real=await self._from_robot(key)
            if real is not None: return {**direct_descriptor(key,real),"status":"declared"}
            return direct_descriptor(key,self.controls.sent.get(key))
        return None
    async def _from_robot(self,key):
        """v0.57: the value the robot itself reports for a setting without an entity (work mode, water).
        Asked once in five minutes and right after a change; without the bridge only «last sent» is known."""
        fw=self.controls.firmware; now=time.monotonic(); real=getattr(self,"_real",None)
        if real is None: real=self._real={}
        if fw is None or not await self.bridge(): return None
        value,at=real.get(key,(None,-1e9))
        if now-at<300 and (value is None or self.controls.sent.get(key)==value): return value if value is not None and self.controls.sent.get(key)==value else None
        try: value=await asyncio.wait_for(fw.read_value(key),6)
        except (ProviderError,asyncio.TimeoutError): value=None
        real[key]=(value,now); return value
    async def _water_mode(self):
        now=time.monotonic()
        # Only mapped entities can report a value. A direct ECOVACS write
        # records a request, even if the HA service returned HTTP 200.
        if now-getattr(self,"_wm_at",-1e9)<5: return getattr(self,"_wm",{})
        self._wm_at=now; out={}; requested={}
        try:
            w=await self._setting("water_flow")
            if w and w.get("value") is not None:
                if w.get("kind")=="number" and w.get("max"):
                    lo,hi=w.get("min",0),w["max"]; share=(float(w["value"])-lo)/((hi-lo) or 1)
                    level=0 if w["value"]==0 else max(1,min(4,round(share*4 if lo<=0 else share*3+1)))
                    values=requested if w.get("status")=="command" else out
                    values["water"]=level
                elif w.get("options"):
                    from .mopcare import rank
                    ordered=sorted(w["options"],key=rank)
                    if w["value"] in ordered: out["water"]=1+round(ordered.index(w["value"])*3/max(1,len(ordered)-1))
            m=await self._setting("work_mode")
            if m:
                from .autotune import MODE_OPTIONS, pick_mode
                out["mode_options"]=[key for key in MODE_OPTIONS if pick_mode(m,key) is not None]
                v=str(m.get("value") or "").lower()
                mode=next((k for k,names in MODE_OPTIONS.items() if v in names),None)
                if mode is not None:
                    values=requested if m.get("status")=="command" else out
                    values["mode"]=mode
        except ProviderError: pass
        if requested: out["last_requested"]=requested
        self._wm=out; return out
    async def _set_water(self,level):
        from .controls import ControlRejected
        from .mopcare import water_number,rank
        d=await self._setting("water_flow")
        if not d: raise ControlRejected("Water setting unavailable for this robot")
        if d.get("kind")=="number": v=water_number(d,int(level))
        else:
            ordered=sorted(d.get("options") or [],key=rank)
            if not ordered: raise ControlRejected("Water setting unavailable for this robot")
            v=ordered[round((int(level)-1)/3*(len(ordered)-1))]
        await self.controls.execute("water_flow",v); self._wm_at=-1e9
    async def _set_mode(self,mode):
        from .controls import ControlRejected
        from .autotune import pick_mode,MODE_OPTIONS
        if type(mode) is not int or mode not in MODE_OPTIONS: raise ControlRejected("This robot has no such work mode")
        d=await self._setting("work_mode")
        v=pick_mode(d,int(mode)) if d and d.get("kind")=="select" else None
        if v is None: raise ControlRejected("This robot has no such work mode")
        if d.get("status")=="command" or str(d.get("value") or "").lower()!=v.lower():
            await self.controls.execute("work_mode",v)
        self._wm_at=-1e9
    async def map(self):
        if self.geometry_entity:
            raw=await self._call("GET","/api/states/"+self.geometry_entity)
            a=raw.get("attributes",{})
            if raw.get("state") in ("unknown","unavailable") or a.get("schema_version") not in (1,2) or not a.get("active_map_id"):
                raise ProviderError("Geometry sensor unavailable or missing active map")
            rows=a.get("rooms")
            if not isinstance(rows,list) or not 1<=len(rows)<=300: raise ProviderError("No usable room geometry")
            rooms=[]
            for r in rows:
                if not isinstance(r,dict) or "id" not in r: raise ProviderError("Invalid room")
                ps=r.get("coordinates")
                if not isinstance(ps,list) or not 3<=len(ps)<=257: raise ProviderError("Incomplete room geometry")
                if any(not isinstance(q,list) or len(q)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>100000 for v in q) for q in ps):
                    raise ProviderError("Invalid room coordinates")
                if ps[0]==ps[-1]: ps=ps[:-1]
                if len(ps)<3: raise ProviderError("Incomplete room geometry")
                rooms.append({"id":str(r["id"]),"name":str(r.get("name") or r["id"]),"polygon":ps})
            if len({r["id"] for r in rooms})!=len(rooms): raise ProviderError("Duplicate source room IDs")
            fingerprint=hashlib.sha256(json.dumps(sorted(rooms,key=lambda r:r["id"]),sort_keys=True).encode()).hexdigest()[:20]
            frame="ha:"+hashlib.sha256((self.entity+"\0"+self.geometry_entity+"\0"+str(a["active_map_id"])).encode()).hexdigest()
            if self.room_areas:
                for room in rooms: room["cleanable"]=frame==self.room_frame and fingerprint==self.room_revision and room["id"] in self.room_areas
            # Published Ecovacs Map Data positions are raw x/y/angle, not proof of
            # current pose or raster registration. Do not choose among duplicate types.
            positions={}
            raw_positions=a.get("positions")
            if isinstance(raw_positions,list) and len(raw_positions)<=100:
                for kind in ("deebot","charger"):
                    matches=[x for x in raw_positions if isinstance(x,dict) and x.get("type")==kind]
                    if len(matches)!=1: continue
                    x=matches[0]
                    if all(type(x.get(k)) in (int,float) and math.isfinite(x[k]) and abs(x[k])<=100000 for k in ("x","y")):
                        positions[kind]=[x["x"],x["y"]]
            # Raw sensor coordinate frame, not an assumed metric scale or raster alignment.
            return {"kind":"image" if self.map_entity else "geometry","rooms":rooms,"revision":fingerprint,
                    "raw_positions":positions,"position_frame":"raw_unverified","map_observed_at":stamp(),
                    "source_frame":frame,"geometry_source":"ha_sensor","rotation":a.get("rotation"),
                    "trace":decode_ha_trace(a.get("trace_path")) if a.get("schema_version")==2 and a.get("trace_transform")=="scale(0.2 -0.2)" else [],
                    "trace_complete":a.get("trace_complete") is True,"trace_frame":"raw_unverified"}
        rooms=await self.ecovacs_rooms() if await self.controls.ecovacs() else []
        if rooms:
            # v0.47: the robot's own rooms (ECOVACS app names and ids): chips, the map overlay and
            # spotArea cleaning. The revision changes whenever the robot's room list changes.
            fp=hashlib.sha256(json.dumps(rooms,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:20]
            return {"kind":"image" if self.map_entity else "rooms","rooms":rooms,"revision":fp,"room_source":"ecovacs",
                    "source_frame":"ecovacs:"+hashlib.sha256(self.entity.encode()).hexdigest()[:16],"map_observed_at":stamp()}
        return {"kind":"image" if self.map_entity else "none","rooms":[],"revision":"unknown"}
    async def ecovacs_rooms(self,max_age=60):
        """v0.47: rooms of the robot's current map from the ECOVACS integration. Ids: the vacuum
        entity's «rooms» attribute ({slug: id | [ids]}, the current map only). Names as written in
        the ECOVACS app: the WebSocket command vacuum/get_segments ("<map>_<room>"), used only when
        one map holds all those ids; otherwise the slug is shown (Home Assistant transliterates it)."""
        if self._rooms is not None and time.monotonic()-self._rooms_at<max_age: return self._rooms
        attr=((await self._vacuum_state(cached=True)).get("attributes") or {}).get("rooms")
        ids={}
        if isinstance(attr,dict):
            for slug,v in attr.items():
                for k,x in enumerate(v if isinstance(v,list) else [v]):
                    if type(x) in (int,float) and math.isfinite(x) and 0<=x<1e6 and len(ids)<100:
                        ids[str(int(x))]=str(slug).replace("_"," ").strip().capitalize()+(" "+str(k+1) if isinstance(v,list) and k else "")
        names={}
        if ids:
            try:
                from .robot_errors import ws_commands
                res=await ws_commands(self,[{"type":"vacuum/get_segments","entity_id":self.entity}])
                segs=(res[0] or {}).get("segments") if res and isinstance(res[0],dict) else None
            except Exception: segs=None
            by_map={}
            for g in segs if isinstance(segs,list) else []:
                if isinstance(g,dict) and isinstance(g.get("id"),str) and isinstance(g.get("name"),str):
                    m,_,r=g["id"].rpartition("_"); by_map.setdefault(m,{})[r]=g["name"][:60]
            maps=[m for m,rs in by_map.items() if set(ids)<=set(rs)]
            if len(maps)==1: names=by_map[maps[0]]
        named=room_names([(k,names.get(k,v)) for k,v in sorted(ids.items(),key=lambda kv:int(kv[0]))])
        rooms=[{"id":k,"name":n,"cleanable":True} for k,n in named]
        self._rooms=rooms; self._rooms_at=time.monotonic(); return rooms
    async def map_image(self):
        if not self.map_entity or not re.fullmatch(r"image\.[a-z0-9_]+",self.map_entity): raise ProviderError("No image entity configured")
        try:
            r=await self.http.get("/api/image_proxy/"+self.map_entity); r.raise_for_status()
        except httpx.HTTPError: raise ProviderError("Map unavailable") from None
        ct=r.headers.get("content-type","").split(";")[0]
        if ct not in ("image/svg+xml","image/png","image/jpeg","image/webp") or len(r.content)>5_000_000: raise ProviderError("Invalid map image")
        return r.content,ct
    async def execute(self,action,args):
        self.answer=None
        if action in ("empty","wash","dry") and action not in self.controls.mapping and await self.controls.ecovacs():
            # v0.48: Home Assistant made no station buttons: an older deebot-client, or the T20 OMNI
            # profile that describes the T30C before Vacuum's patch (ecovacs_t30c_patch.py). The command
            # the DEEBOT T30C profile itself uses (deebot-client 18.7 hardware/ulzked.py →
            # commands/json/station_action.py): stationAction {act: 1, type: EMPTY_DUSTBIN 1 /
            # WASH_MOP 4 / DRY_MOP 2}.
            order={"act":1,"type":{"empty":1,"wash":4,"dry":2}[action]}
            answer=await self.ask("stationAction",order)            # v0.57: with the bridge the station's refusal is heard
            if answer is None: await self.raw("stationAction",order); return {"accepted":True}
            self.answer={**answer,"command":"stationAction"}; self.answer.pop("data",None)
            if answer["code"] not in (0,None):
                from .controls import ControlRejected
                from .protocol import explain
                raise ControlRejected(explain(answer["code"],"stationAction",answer.get("msg")))
            return {"accepted":True}
        if action in ("empty","wash","dry"):
            await self.controls.execute(action,None); return {"accepted":True}
        if action=="water":
            await self._set_water(args["value"]); return {"accepted":True}
        if action=="mode":
            await self._set_mode(args["value"]); return {"accepted":True}
        if action=="spot" and not getattr(self,"_native_spot",False):
            # v0.48: the modern ECOVACS entity has no CLEAN_SPOT (homeassistant/components/ecovacs/
            # vacuum.py). A spot clean is a 1.5 × 1.5 m customArea around the robot's getPos position.
            from .controls import ControlRejected
            p=await self.pose()
            if not p or p.get("invalid"): raise ControlRejected("Robot position unknown — spot cleaning needs it")
            half=750; x,y=p["x"],p["y"]
            await self.clean("zone",zones=[[x-half,y-half,x+half,y+half]],count=args.get("count"))
            return {"accepted":True}
        if action=="start" and "mode" in args:
            # v0.48: the mode goes to the robot as its setting first, then the cleaning starts.
            args=dict(args); await self._set_mode(args.pop("mode"))
        if action=="extra":
            await self.controls.execute(args["control"],args.get("value")); return {"accepted":True}
        if action=="rooms" and not self.room_areas:
            # v0.47: the robot's own rooms through clean_V2 (HA's send_command "spot_area" goes through
            # the T20 profile of an unpatched T30C and is answered «rcp not support»). v0.54: protocol.py.
            from .controls import ControlRejected
            m=await self.map()
            if m.get("stale") or not args.get("revision") or m.get("room_source")!="ecovacs" or args.get("revision")!=m.get("revision") or not set(args["rooms"])<={r["id"] for r in m["rooms"]}:
                raise ControlRejected("Room list on the robot changed — reload the map")
            if "mode" in args: await self._set_mode(args["mode"])
            if args.get("plan"): await self.clean("matrix",matrix=args["plan"])
            else: await self.clean("rooms",rooms=args["rooms"],count=args.get("count"))
            return {"accepted":True}
        if action=="rooms":
            from .controls import ControlRejected
            if "rooms" not in await self.capabilities(): raise ControlRejected("HA area cleaning not configured or mode not supported")
            try: m=await self.map()
            except ProviderError as exc: raise ControlRejected(str(exc)) from None
            if m.get("stale") or not args.get("revision") or m.get("source_frame")!=self.room_frame or args.get("revision")!=m.get("revision") or not set(args["rooms"])<= {r["id"] for r in m["rooms"] if r.get("cleanable")}: raise ControlRejected("Room mapping or current map changed")
            if "mode" in args: await self._set_mode(args["mode"])
            await self._call("POST","/api/services/vacuum/clean_area",json={"entity_id":self.entity,"cleaning_area_id":[self.room_areas[r] for r in args["rooms"]]})
            return {"accepted":True}
        if action=="zone":
            # A rectangle in the robot's own frame (mm) as raw clean_V2: the forms and their evidence
            # are in protocol.py. Not HA's send_command "custom_area": it goes through the robot's
            # deebot-client profile, which for an unpatched T30C is the T20 one. One rectangle here.
            if "zone" not in await self.capabilities(): raise ProviderError("Zone cleaning unavailable")
            x1,y1,x2,y2=args["rect"]
            await self.clean("zone",zones=[[x1,y1,x2,y2]],count=args.get("count"))
            return {"accepted":True}
        # v0.48: «Отменить возврат» — the ECOVACS entity has no cancel; stopping the robot ends the trip
        # to the station (experimental: the robot's own answer is the state that follows).
        if action=="dock" and (self.job_open or (self._cached_state or {}).get("state") in ("cleaning","paused")) and await self.controls.ecovacs():
            # v0.54: going home ends the cleaning. «charge» alone only parks it on some DEEBOTs and
            # the next start is refused (homebridge-ecovacs PR #330), so the task is stopped first.
            try:
                if not await self.act("stop"): await self._call("POST","/api/services/vacuum/stop",json={"entity_id":self.entity})
            except ProviderError: pass
        services={"start":"start","resume":"start","pause":"pause","stop":"stop","dock":"return_to_base","locate":"locate","power":"set_fan_speed","spot":"clean_spot","cancel_dock":"stop"}
        if action not in services or action not in await self.capabilities(): raise ProviderError("Unsupported HA action")
        if action=="start" and "mode" in args: raise ProviderError("HA adapter cannot select a work mode")
        data={"entity_id":self.entity}
        if action=="power":
            opts=(await self.read()).get("power_options",[])
            if args["value"] not in opts: raise ProviderError("Select a supported fan speed")
            data["fan_speed"]=args["value"]
        if action in ("start","resume","pause","stop","dock","cancel_dock","locate"):
            # v0.57: the robot's own answer, not Home Assistant's «done».
            answer=await self.act("stop" if action=="cancel_dock" else action)
            if answer:
                from .controls import ControlRejected
                self.answer=answer; code=answer["code"]
                if code not in (0,None) and not (action=="dock" and code==30007):
                    from .protocol import explain
                    raise ControlRejected(explain(code,answer.get("command") or action,answer.get("msg")))
                return {"accepted":True,"answer":answer}
        self.truth.command()
        await self._call("POST","/api/services/vacuum/"+services[action],json=data)
        return {"accepted":True}
    async def clean(self,kind,rooms=(),zones=(),count=None,matrix=()):
        """Start a cleaning in a form this robot accepts (protocol.py). Another form is sent only
        after an explicit refusal of the first; no answer is not a refusal."""
        from . import protocol
        from .controls import ControlRejected
        await self.bridge()
        fw=self.controls.firmware; readable=bool(fw and fw.can_read())
        known=self.controls.sent.get("clean_count")
        if count is not None and count!=known and (known is not None or count>1):
            # The number of passes is the robot's own setting; the forms above have no field for it.
            try: await self.controls.execute("clean_count",int(count))
            except ControlRejected:
                if count>1: raise
        refused=None
        for form in protocol.order(kind,fw.dialect(kind) if fw else None):
            params=protocol.payload(kind,form,rooms=rooms,zones=zones,count=count or 1,matrix=matrix)
            if params is None: continue
            answer=await fw.ask("clean_V2",params) if readable else await self.raw("clean_V2",params) and None
            code=(answer or {}).get("code"); self.answer=answer and {"code":code,"msg":answer.get("msg"),"command":"clean_V2","form":form}
            if code in protocol.REFUSED_FORM:
                refused=code; fw.learn(kind,form,False); continue
            if code not in (0,None): raise ControlRejected(protocol.explain(code))
            if code==0: fw.learn(kind,form,True)
            elif fw: fw.last_form=(kind,form)      # judged by what the robot does next
            return form
        raise ControlRejected(protocol.explain(refused) if refused else "Такое задание этот робот не принимает")
    async def drive(self,act):
        """ECOVACS manual control (experimental): vacuum.send_command "move" {act}.
        "stop" stops only the movement; it no longer ends the robot's task (v0.37)."""
        if act not in ("forward","backward","SpinLeft","SpinRight","stop"): raise ProviderError("Unknown move")
        await self._call("POST","/api/services/vacuum/send_command",json={"entity_id":self.entity,"command":"move","params":{"act":act}})
        return {"accepted":True}
    async def entity_state(self,entity):
        """v0.54: a state of the home for plans (senses.py); only its value is read."""
        d=await self._call("GET","/api/states/"+entity)
        if not isinstance(d,dict) or d.get("entity_id")!=entity: raise ProviderError("Entity unavailable")
        return str(d.get("state"))[:120]
    async def entity_list(self):
        rows=await self._call("GET","/api/states")
        return [{"id":r["entity_id"],"name":str((r.get("attributes") or {}).get("friendly_name") or r["entity_id"])[:80],"state":str(r.get("state"))[:40],
                 "class":(r.get("attributes") or {}).get("device_class")} for r in rows if isinstance(r,dict) and isinstance(r.get("entity_id"),str)] if isinstance(rows,list) else []
    async def set_log_level(self,logger,level):
        """Home Assistant logger.set_level (an admin service): firmware.py reads answers of hidden
        commands from the DEBUG lines of deebot-client for the few seconds of one exchange."""
        if not re.fullmatch(r"[a-z_.]+",logger) or level not in ("debug","info","warning"): raise ProviderError("Invalid log level")
        await self._call("POST","/api/services/logger/set_level",json={logger:level})
    async def raw(self,command,params=None):
        """One ECOVACS JSON command through Home Assistant (vacuum.send_command → deebot-client
        CustomCommand). Only named, validated commands reach this (see controls.py)."""
        await self._call("POST","/api/services/vacuum/send_command",json={"entity_id":self.entity,"command":command,"params":params or {}})
        return {"accepted":True}
    async def device_info(self):
        """v0.40 (DEV-02): model, device class and firmware from Home Assistant's device registry
        (the ECOVACS integration sets model = deviceName, model_id = device class, sw_version =
        firmware once the robot reported it). Read through the template API: no admin rights."""
        if not re.fullmatch(r"vacuum\.[a-z0-9_]+",self.entity or ""): raise ProviderError("No robot entity")
        e="'"+self.entity+"'"
        tpl="{{ {"+",".join(f"'{k}':device_attr({e},'{k}')" for k in ("manufacturer","model","model_id","sw_version","hw_version","name"))+"} | tojson }}"
        d=await self._call("POST","/api/template",json={"template":tpl})
        if not isinstance(d,dict): raise ProviderError("Device registry unavailable")
        return {k:(str(v)[:80] if v not in (None,"") else None) for k,v in d.items() if k in ("manufacturer","model","model_id","sw_version","hw_version","name")}
    async def sensors(self):
        """v0.45: the robot's extra sensors bound by sensing.py (Wi-Fi level and network, mops on)."""
        out={}
        for role,ent in self.sensor_entities.items():
            try: raw=await self._call("GET","/api/states/"+ent)
            except ProviderError: continue
            if isinstance(raw,dict) and raw.get("entity_id")==ent:
                out[role]={"state":str(raw.get("state"))[:40],"unit":(raw.get("attributes") or {}).get("unit_of_measurement")}
        return out
    async def pose(self):
        """Robot position and heading from ecovacs.raw_get_positions (getPos: deebotPos x, y, a)."""
        r=await self._call("POST","/api/services/ecovacs/raw_get_positions?return_response",json={"entity_id":self.entity})
        return parse_pose(r)
    async def close(self): await self.http.aclose()

ROOM_WORDS={"kitchen":"Кухня","living room":"Гостиная","livingroom":"Гостиная","bedroom":"Спальня","master bedroom":"Главная спальня","dining room":"Столовая",
    "diningroom":"Столовая","bathroom":"Ванная","toilet":"Туалет","corridor":"Коридор","hallway":"Коридор","hall":"Холл","study":"Кабинет","study room":"Кабинет","office":"Кабинет",
    "balcony":"Балкон","kids room":"Детская","children's room":"Детская","nursery":"Детская","laundry":"Прачечная","laundry room":"Прачечная","storage":"Кладовая","storage room":"Кладовая",
    "closet":"Гардеробная","cloakroom":"Гардеробная","gym":"Спортзал","garage":"Гараж","guest room":"Гостевая","lounge":"Гостиная","entrance":"Прихожая","default":""}
def room_word(name):
    """The kinds of room the integration names in English; a name the person gave stays as it is."""
    m=re.fullmatch(r"([A-Za-z][A-Za-z' _]*?)[ _]?(\d{0,2})",name)
    word=ROOM_WORDS.get(m[1].replace("_"," ").lower()) if m else None
    return name if word is None else " ".join(x for x in (word,m[2]) if x)

def room_names(rows):
    """Names a person can read. A T30C whose rooms were never named reports «», « 2», « 3» (the kind of
    room is empty and only the number is left): they become «Комната 1», «Комната 2», «Комната 3».
    Two rooms never share a name."""
    rows=[(k,room_word(" ".join(str(n or "").split()))) for k,n in rows]
    taken={n for _,n in rows if n and not n.isdigit()}|{"Комната "+n for _,n in rows if n.isdigit()}
    out=[]; used=set(); free=1
    for k,n in rows:
        if n.isdigit(): n="Комната "+n
        elif not n:
            while "Комната "+str(free) in taken: free+=1
            n="Комната "+str(free); taken.add(n)
        if n in used: n=n+" (№ "+k+")"
        used.add(n); out.append((k,n))
    return out

def parse_pose(data,depth=0):
    """Find deebotPos {x, y, a} anywhere in a getPos answer; raw robot frame (mm), not verified."""
    if depth>8: return None
    if isinstance(data,dict):
        p=data.get("deebotPos")
        if isinstance(p,list) and len(p)==1: p=p[0]
        if isinstance(p,dict) and all(type(p.get(k)) in (int,float) and math.isfinite(p[k]) and abs(p[k])<=1e6 for k in ("x","y")):
            a=p.get("a")
            return {"x":round(p["x"]),"y":round(p["y"]),"heading":round(a)%360 if type(a) in (int,float) and math.isfinite(a) else None,
                    "moving":None,"frame":"robot_raw","invalid":bool(p.get("invalid"))}
        for v in data.values():
            found=parse_pose(v,depth+1)
            if found: return found
    elif isinstance(data,list):
        for v in data[:20]:
            found=parse_pose(v,depth+1)
            if found: return found
    return None

def make_provider():
    # No demo and no Open API key for people (v0.27): a robot is connected through Home
    # Assistant — Vacuum's own (the ECOVACS account) or the person's. The simulator stays as a
    # test double for developers only, behind VACUUM_DEV_SIMULATOR=1.
    name=os.getenv("VACUUM_PROVIDER","") or "none"
    if name=="simulator" and os.getenv("VACUUM_DEV_SIMULATOR")=="1": return Simulator()
    if name in ("simulator","official"): return NotConnected(retired=name)
    adapters={"none":NotConnected,"home_assistant":HomeAssistant}
    if name not in adapters: raise RuntimeError("VACUUM_PROVIDER must be home_assistant")
    return adapters[name]()
