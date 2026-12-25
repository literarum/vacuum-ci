"""Bounded, exclusive manual drive.

The simulator moves a modelled robot. Since v0.36 a robot connected through Home Assistant is
driven with ECOVACS' own manual-control command (vacuum.send_command "move" {act: forward|
backward|SpinLeft|SpinRight|stop}, the 950-type JSON protocol exactly as ecovacs-deebot.js
library/950type/dictionary.js MOVE_ACTION spells it). ECOVACS does not publish which models
accept it, so the mode is marked experimental: if the robot rejects it, Home Assistant's log says
why and the page shows it. Safety: a lease of 2 s that every pulse renews; letting go, losing the
page or the lease sends move "stop".

v0.37: letting go sends only move "stop" — the earlier extra vacuum.stop ended the robot's task
(the robot said «Task ended»). A lease that nobody has pulsed for 0.6 s can be taken over: a
quick second press no longer reports «already open in another window» while the first release
is still on its way. The robot's own position and heading (ecovacs.raw_get_positions) are shown."""
import asyncio
import math
import secrets
import time
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict
from fastapi import APIRouter, HTTPException, Request

LEASE_SECONDS=2.0
MAX_PULSE_MS=400
class Pulse(BaseModel):
    model_config=ConfigDict(extra="forbid", strict=True)
    lease: str=Field(min_length=20,max_length=80)
    seq: int=Field(ge=1,le=1_000_000)
    direction: Literal["forward","backward","left","right","forward_left","forward_right","backward_left","backward_right"]
    speed: int=Field(ge=1,le=100)
    duration_ms: int=Field(ge=100,le=MAX_PULSE_MS)
class Release(BaseModel):
    model_config=ConfigDict(extra="forbid")
    lease: str=Field(min_length=20,max_length=80)

class SimMotion:
    def __init__(self,clock=time.monotonic):
        self.clock=clock; self.x=175.; self.y=185.; self.angle=0.
        self.until=0.; self.updated=clock(); self.direction=None; self.speed=0.
    def update(self):
        now=self.clock()
        dt=max(0.,min(now,self.until)-self.updated)
        if self.direction and dt:
            d=self.direction; sign=-1 if d.startswith("backward") else 1
            turn=(1 if d.endswith("right") else -1 if d.endswith("left") else 0)
            linear=0 if d in ("left","right") else sign*42*self.speed
            omega=turn*135*self.speed
            # exact arc integration for constant curvature, screen y down
            a=math.radians(self.angle); b=a+math.radians(omega*dt)
            if omega:
                r=linear/math.radians(omega)
                dx=r*(math.sin(b)-math.sin(a)); dy=r*(math.cos(a)-math.cos(b))
            else: dx=linear*dt*math.cos(a); dy=linear*dt*math.sin(a)
            # synthetic bounded arena, not an obstacle avoidance simulator
            # v0.42: the arena reaches past the demo flat (x up to 460) so the Pult can lead the
            # robot onto new ground next to the map, as a person would in a real home.
            self.x=max(10,min(460,self.x+dx)); self.y=max(10,min(295,self.y+dy)); self.angle=math.degrees(b)%360
        self.updated=now
        if now>=self.until: self.direction=None
    def pulse(self,direction,speed,ms):
        self.update(); self.direction=direction; self.speed=speed/100; self.until=self.clock()+ms/1000
    def stop(self):
        self.update(); self.until=self.clock(); self.direction=None
    def pose(self):
        self.update()
        return {"x":round(self.x,2),"y":round(self.y,2),"heading":round(self.angle,2),"moving":self.direction is not None}

# The ECOVACS manual moves (ecovacs-deebot.js 950type MOVE_ACTION: forward, backward, SpinLeft,
# SpinRight, stop). «left»/«right» turn on the spot. v0.47: the protocol has no arc move, so an arc
# on a real robot is a composite: ARC_DRIVE s forward, then ARC_TURN s turning, repeated while held.
CLOUD_MOVES={"forward":"forward","backward":"backward","left":"SpinLeft","right":"SpinRight",
             "forward_left":"SpinLeft","forward_right":"SpinRight","backward_left":"SpinLeft","backward_right":"SpinRight"}
ARC_DRIVE=1.6; ARC_TURN=0.8
TAKEOVER_IDLE=0.6

class DriveManager:
    def __init__(self,engine,clock=time.monotonic):
        self.e=engine; self.clock=clock; self.lease=None; self.deadline=0.; self.seq=0; self.last_pulse=-100.
        self.sent=None; self.sent_at=-100.; self.error=None; self.tasks=set()
        self.armed_at=-100.; self.cloud_pose=None; self.pose_at=-100.; self.pose_error=None; self.pose_seen=None
        # v0.42: the path the person drove (robot positions only, never a guess) — see remote.py.
        self.trail=[]; self.trail_frame=None; self.released_at=None
        self.direction=None; self.direction_at=-100.
    def _task(self,coro):
        t=asyncio.create_task(coro); self.tasks.add(t); t.add_done_callback(self.tasks.discard)
    def supported(self):
        return self.simulated() or self.cloud()
    def simulated(self): return self.e.p.name=="simulator" and hasattr(self.e.p,"motion")
    def cloud(self): return self.e.p.name=="home_assistant" and hasattr(self.e.p,"drive") and "drive" in (self.e.caps or {})
    def active(self):
        if self.lease and self.clock()>=self.deadline: self.release()
        return self.lease is not None
    def note(self,pose):
        """Keep a valid position of the robot while the person drives it (no extra robot calls:
        only positions already read for the panel). 5 cm apart at least, 5000 points at most."""
        if not self.lease or not pose or pose.get("invalid") or pose.get("x") is None: return
        frame=pose.get("frame") or "robot_raw"
        if self.trail_frame and frame!=self.trail_frame: return
        self.trail_frame=frame; pt=(float(pose["x"]),float(pose["y"]))
        unit=50 if frame in ("sim_mm","robot_raw") else 2.5
        if self.trail and math.dist(self.trail[-1],pt)<unit: return
        if len(self.trail)<5000: self.trail.append(pt)
    def sim_pose(self):
        p=self.e.p.motion.pose()
        return {"x":round(p["x"]*20),"y":round(p["y"]*20),"heading":p.get("heading"),"frame":"sim_mm","invalid":False}
    def release(self):
        if self.lease and self.trail:
            if self.simulated(): self.note(self.sim_pose())
            trail,frame=self.trail,self.trail_frame
            self.trail=[]; self.trail_frame=None
            try: self.e.remote.finished(trail,frame)
            except Exception: pass                 # a record of the drive must never block letting go
        self.released_at=self.clock() if self.lease else self.released_at
        if self.simulated() and self.lease:
            self.e.p.motion.stop()
            if self.e.p.state["status"]=="moving": self.e.p.state["status"]="idle"
        if self.cloud() and self.lease and self.sent:
            self._task(self.e.p.drive("stop"))
        self.lease=None; self.deadline=0.; self.sent=None; self.direction=None
    async def arm(self):
        if not self.supported(): raise HTTPException(409,"Manual driving not verified for this hardware")
        if self.active():
            # A lease that is not being pulsed is a press that already ended (its release is still
            # in flight) or a closed tab: take it over. A held button pulses every 200 ms.
            if self.clock()-max(self.last_pulse,self.armed_at)<TAKEOVER_IDLE:
                raise HTTPException(409,"Another manual control session is active")
            if self.trail and hasattr(self.e,"remote"): self.e.remote.finished(self.trail,self.trail_frame)
            self.lease=None; self.deadline=0.
        await self.e.refresh(force=True)
        # A delayed start can still take effect while telemetry reports idle.
        if time.monotonic()<self.e.pending_start_until:
            raise HTTPException(409,"Previous start has not been reconciled")
        battery=self.e.state.get("battery")
        low=(battery or 0)<20 if self.simulated() else (battery is not None and battery<20)
        if not self.e.online or self.e.station.active() or self.e.workflows.active() or self.e.state.get("status") not in ("idle","docked") or low or self.e.state.get("station") not in ("idle",None if self.cloud() else "idle"):
            raise HTTPException(409,"Robot must be idle, station idle, battery at least 20%, no workflow")
        self.error=None
        self.lease=secrets.token_urlsafe(24); self.deadline=self.clock()+LEASE_SECONDS; self.seq=0; self.last_pulse=-100.; self.armed_at=self.clock()
        self.trail=[]; self.trail_frame=None
        if hasattr(self.e,"remote"): self.e.remote.armed()
        if self.simulated(): self.note(self.sim_pose())
        elif self.cloud_pose and self.pose_seen and time.time()-self.pose_seen<10: self.note(self.cloud_pose)
        return {"lease":self.lease,"lease_ms":int(LEASE_SECONDS*1000),"max_pulse_ms":MAX_PULSE_MS}
    async def pulse(self,p):
        if not self.active() or not secrets.compare_digest(self.lease,p.lease): raise HTTPException(409,"Manual session expired or invalid")
        if p.seq<=self.seq: raise HTTPException(409,"Stale pulse")
        if self.clock()-self.last_pulse<.10: raise HTTPException(429,"Pulse rate exceeded")
        if self.cloud(): return await self.cloud_pulse(p)
        await self.e.p.read()
        if self.e.p.state.get("battery",0)<20 or self.e.p.state.get("status") not in ("idle","docked","moving") or self.e.workflows.active():
            self.release(); raise HTTPException(409,"Manual session interrupted")
        self.seq=p.seq; self.last_pulse=self.clock(); self.deadline=self.clock()+LEASE_SECONDS
        self.note(self.sim_pose())
        self.e.p.motion.pulse(p.direction,p.speed,p.duration_ms)
        self.e.p.state.update(status="moving",station="idle")
        if hasattr(self.e.p,"driven"): self.e.p.driven()
        return self.status()
    async def cloud_pulse(self,p):
        if self.e.workflows.active() or self.e.state.get("status") in ("cleaning","returning","servicing","error"):
            self.release(); raise HTTPException(409,"Manual session interrupted")
        self.seq=p.seq; self.last_pulse=self.clock(); self.deadline=self.clock()+LEASE_SECONDS
        if p.direction!=self.direction: self.direction=p.direction; self.direction_at=self.clock()
        act=self.cloud_act(p.direction)
        # A cloud round trip takes about a second: send on a change of direction, then once a second.
        if act!=self.sent or self.clock()-self.sent_at>=1.0:
            first=self.sent is None and self.error is None
            from .providers import ProviderError
            try:
                # v0.47: between driving and turning the robot is stopped first — otherwise the turn
                # starts while it still rolls and a «turn on the spot» comes out as an arc.
                if self.sent and act!=self.sent and (self.sent in ("forward","backward"))!=(act in ("forward","backward")):
                    await self.e.p.drive("stop")
                self.sent=act; self.sent_at=self.clock()
                await self.e.p.drive(act)
            except ProviderError: self.release(); raise HTTPException(502,"Home Assistant did not accept the move command") from None
            if first and self.e.ha_log: self._task(self.check_rejection())
        await self.refresh_pose()
        return self.status()
    def cloud_act(self,direction):
        """The ECOVACS move for a pad direction now; arcs alternate driving and turning."""
        if direction not in ("forward_left","forward_right","backward_left","backward_right"): return CLOUD_MOVES[direction]
        t=(self.clock()-self.direction_at)%(ARC_DRIVE+ARC_TURN)
        return ("forward" if direction.startswith("forward") else "backward") if t<ARC_DRIVE else CLOUD_MOVES[direction]
    def real_pose(self):
        """A real robot with a position channel (ECOVACS getPos through Home Assistant), driving or not."""
        return not self.simulated() and self.e.p.name!="none" and hasattr(self.e.p,"pose")
    async def refresh_pose(self,every=1.0):
        """The robot's own position and heading (raw map frame), at most once a second. v0.39: also
        when manual driving is not available and while the robot is idle — the panel is never empty
        without a reason."""
        if not self.real_pose() or self.clock()-self.pose_at<every: return self.cloud_pose
        self.pose_at=self.clock()
        try:
            pose=await self.e.p.pose()
            if pose: self.cloud_pose=pose; self.pose_seen=time.time(); self.pose_error=None; self.note(pose)
            else: self.pose_error="Робот ответил, но положения в ответе нет: он не знает, где находится (нет карты или нужна перелокализация)."
        except Exception as exc:
            text=str(exc)[:160]
            self.pose_error=("Home Assistant не знает команду положения робота (ecovacs.raw_get_positions): обновите интеграцию ECOVACS." if "raw_get_positions" in text or "not found" in text.lower()
                             else "Робот не сообщил положение: "+(text or "нет ответа")+".")
        return self.cloud_pose
    async def check_rejection(self):
        await asyncio.sleep(3)
        try: log=await self.e.ha_log()
        except Exception: return
        lines=[l for l in str(log).splitlines() if 'Command "move"' in l and ("not success" in l or "rcp not support" in l)]
        if lines:
            self.error=("Робот не принимает ручное управление через облако ECOVACS"+(" (код 20003: прошивка не поддерживает команду)" if "20003" in lines[-1] else "")+
                        ". Ручное управление этой модели доступно только в приложении ECOVACS HOME.")
            self.release()
    def status(self):
        active=self.active()
        return {"supported":self.supported(),"active":active,"simulated":self.simulated(),"experimental":self.cloud(),"error":self.error,
                "pose":self.e.p.motion.pose() if self.simulated() else self.cloud_pose,
                "pose_source":"simulator" if self.simulated() else "robot" if self.cloud_pose else None,
                "pose_age_s":None if self.simulated() or not self.pose_seen else round(time.time()-self.pose_seen),
                "pose_error":None if self.simulated() else self.pose_error if self.real_pose() else "Это подключение не сообщает положение робота."}
router=APIRouter(prefix="/api/drive")
@router.get("")
async def status(req:Request):
    e=req.app.state.engine
    async with e.lock:
        await e.drive.refresh_pose(every=3.0)
        return e.drive.status()
@router.post("/arm")
async def arm(req:Request):
    e=req.app.state.engine
    async with e.lock: return await e.drive.arm()
@router.post("/pulse")
async def pulse(body:Pulse,req:Request):
    e=req.app.state.engine
    async with e.lock: return await e.drive.pulse(body)
@router.post("/release")
async def release(body:Release,req:Request):
    e=req.app.state.engine
    async with e.lock:
        if e.drive.active() and secrets.compare_digest(e.drive.lease,body.lease): e.drive.release()
        return {"released":not e.drive.active()}
