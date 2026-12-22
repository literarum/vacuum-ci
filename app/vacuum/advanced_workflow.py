"""Deterministic bounded workflows integrated with the existing exclusive workflow runner."""
import json, uuid
from typing import Annotated, Literal
from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, model_validator
from .mapstudio import Strict
from .workflows import Step, Launch
from .providers import stamp

router=APIRouter(prefix="/api/automation/programs")

class Clean(Step):
    kind:Literal["clean"]="clean"

class Wait(Strict):
    kind:Literal["wait"]
    seconds:int=Field(ge=2,le=600,strict=True)

class Branch(Strict):
    kind:Literal["if_battery"]
    at_least:int=Field(ge=0,le=100,strict=True)
    otherwise_skip:int=Field(ge=1,le=12,strict=True)

class Jump(Strict):
    kind:Literal["skip"]
    count:int=Field(ge=1,le=12,strict=True)

class Repeat(Strict):
    kind:Literal["repeat"]
    previous:int=Field(ge=1,le=8,strict=True)
    times:int=Field(ge=2,le=5,strict=True)

class Service(Strict):
    kind:Literal["station"]
    action:Literal["empty","wash","dry","clean_base"]

Block=Annotated[Clean|Wait|Branch|Jump|Repeat|Service,Field(discriminator="kind")]

class Program(Strict):
    name:str=Field(min_length=1,max_length=80)
    blocks:list[Block]=Field(min_length=1,max_length=16)
    min_battery:int=Field(default=30,ge=20,le=100,strict=True)
    @model_validator(mode="after")
    def bounds(self):
        if not any(isinstance(x,(Clean,Service)) for x in self.blocks): raise ValueError("At least one cleaning or station block required")
        for i,b in enumerate(self.blocks):
            if isinstance(b,(Branch,Jump)) and i+1+(b.otherwise_skip if isinstance(b,Branch) else b.count)>len(self.blocks):
                raise ValueError("Skip goes beyond program")
            if isinstance(b,Repeat):
                if b.previous>i or not all(isinstance(x,(Clean,Wait)) for x in self.blocks[i-b.previous:i]):
                    raise ValueError("Repeat must refer to preceding cleaning/wait blocks only")
        # Branches may not enter the middle of a repeated range or its repeat instruction.
        for i,b in enumerate(self.blocks):
            if isinstance(b,Repeat):
                for j,a in enumerate(self.blocks):
                    if isinstance(a,(Branch,Jump)):
                        dest=j+1+(a.otherwise_skip if isinstance(a,Branch) else a.count)
                        if i-b.previous<dest<=i:
                            raise ValueError("Branch enters a repeated range")
        compiled=compile_program(self)["steps"]
        if sum(x["kind"]=="clean" for x in compiled)>24: raise ValueError("Too many cleaning passes")
        if sum(x.get("seconds",0) for x in compiled if x["kind"]=="wait")>1800: raise ValueError("Total wait exceeds 30 minutes")
        if len(compiled)>96: raise ValueError("Too many instructions")
        return self

def compile_program(spec):
    """Translate block-index forward branches to instruction-index jumps."""
    positions=[]; steps=[]
    def linear(b):
        if isinstance(b,Clean):
            return [{"kind":"clean","rooms":b.rooms,"mode":b.mode} for _ in range(b.passes)]
        return [b.model_dump()]
    for i,b in enumerate(spec.blocks):
        positions.append(len(steps))
        if isinstance(b,Repeat):
            for _ in range(b.times-1):
                for part in spec.blocks[i-b.previous:i]:
                    steps.extend(linear(part))
        else: steps.extend(linear(b))
    positions.append(len(steps))
    for i,b in enumerate(spec.blocks):
        if isinstance(b,Branch): steps[positions[i]]["target"]=positions[i+1+b.otherwise_skip]
        if isinstance(b,Jump): steps[positions[i]]["target"]=positions[i+1+b.count]
    return {"steps":steps,"min_battery":spec.min_battery}

def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS advanced_programs(id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    db.commit()

@router.get("")
async def list_programs(req:Request):
    e=req.app.state.engine
    rows=[{"id":r["id"],**json.loads(r["data"])} for r in e.db.rows("SELECT * FROM advanced_programs")]
    return sorted(rows,key=lambda r:(r["name"].casefold(),r["id"]))

@router.post("")
async def create(spec:Program,req:Request):
    e=req.app.state.engine
    id=uuid.uuid4().hex
    e.db.write("INSERT INTO advanced_programs VALUES(?,?)",(id,spec.model_dump_json()))
    return {"id":id}

@router.post("/preview")
async def preview(spec:Program):
    return {**compile_program(spec),"dispatch":False}

@router.delete("/{id}")
async def delete(id:str,req:Request):
    e=req.app.state.engine
    async with e.lock:
        active=e.workflows.active()
        if active and active["workflow_id"]=="advanced-"+id: raise HTTPException(409,"Program running")
        if not e.db.rows("SELECT id FROM advanced_programs WHERE id=?",(id,)): raise HTTPException(404,"Program not found")
        e.db.write("DELETE FROM advanced_programs WHERE id=?",(id,))
    return {"ok":True}

@router.post("/{id}/start")
async def start(id:str,b:Launch,req:Request):
    e=req.app.state.engine
    async with e.lock:
        existing=e.db.rows("SELECT * FROM workflow_runs WHERE id=?",(b.key,))
        if existing:
            if existing[0]["workflow_id"]!="advanced-"+id: raise HTTPException(409,"Launch key reused")
            return e.workflows.public(existing[0])
        if e.drive.active() or e.workflows.active(): raise HTTPException(409,"Another task owns the robot")
        rows=e.db.rows("SELECT * FROM advanced_programs WHERE id=?",(id,))
        if not rows: raise HTTPException(404,"Program not found")
        spec=Program.model_validate_json(rows[0]["data"])
        await e.refresh(force=True)
        if not e.online or e.station.active() or e.state.get("station") not in (None,"idle") or e.state.get("status") not in ("idle","docked") or (e.state.get("battery") or 0)<spec.min_battery: raise HTTPException(409,"Robot unavailable, busy or low battery")
        plan = compile_program(spec)
        plan["room_map"] = await e.workflows.validate_cleaning([x for x in spec.blocks if isinstance(x, Clean)])
        if any(isinstance(x,Service) for x in spec.blocks) and not all(x.action in e.caps or (x.action=="clean_base" and "extra" in e.caps) for x in spec.blocks if isinstance(x,Service)):
            raise HTTPException(409,"Station action unavailable for this robot")
        now=stamp()
        e.db.write("INSERT INTO workflow_runs(id,workflow_id,name,plan,status,created_at,updated_at) VALUES(?,?,?,?, 'queued',?,?)",
                   (b.key,"advanced-"+id,spec.name,json.dumps(plan),now,now))
        e.workflows.last_failure = None
        e.db.event("workflow",{"id":b.key,"status":"queued"})
        return e.workflows.public(e.workflows.active())
