"""Local architectural plans. No write operation calls the robot."""
import hashlib, json, math, uuid
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely.geometry import Polygon, LineString
from shapely.ops import split, unary_union
from shapely import STRtree
from .providers import stamp, ProviderError

class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid", allow_inf_nan=False)
Point=tuple[float,float]
Kind=Literal["room","furniture","obstacle","no_go","wall","door","annotation","threshold"]
class Feature(Strict):
    id:str=Field(min_length=1,max_length=80,pattern=r"^[A-Za-z0-9_-]+$")
    name:str=Field(min_length=1,max_length=80)
    kind:Kind
    points:list[Point]=Field(min_length=2,max_length=256)
    category:str=Field(default="",max_length=40)
    note:str=Field(default="",max_length=500)
    height_m:float|None=Field(default=None,gt=0,le=20)
    clearance_m:float|None=Field(default=None,ge=0,le=10)
    thickness_m:float|None=Field(default=None,gt=0,le=2)
    @model_validator(mode="after")
    def geometry(self):
        if self.height_m is not None and self.clearance_m is not None and self.clearance_m>self.height_m: raise ValueError("Clearance exceeds height")
        if any(abs(v)>100000 for p in self.points for v in p):
            raise ValueError("Coordinate outside supported range")
        if len(set(self.points))!=len(self.points):
            raise ValueError("Duplicate vertices")
        if self.kind in ("wall","door","threshold"):
            if len(self.points)!=2 or LineString(self.points).length<1e-6: raise ValueError("Line requires two distinct points")
        else:
            if len(self.points)<3: raise ValueError("Polygon requires at least three points")
            g=Polygon(self.points)
            if not g.is_valid or g.area<1e-6: raise ValueError("Polygon self-intersects or has no area")
        return self
class Plan(Strict):
    name:str=Field(min_length=1,max_length=80)
    floor:str=Field(default="1",min_length=1,max_length=40)
    meters_per_unit:float|None=Field(default=None,gt=0,le=100)
    features:list[Feature]=Field(default_factory=list,max_length=300)
    source_revision:str|None=Field(default=None,max_length=160)
    source_frame:str|None=Field(default=None,max_length=160)
    reference_id:str|None=Field(default=None,pattern=r"^[a-f0-9]{64}$")
    @model_validator(mode="after")
    def validate_plan(self):
        if self.meters_per_unit is not None and self.meters_per_unit<1e-8: raise ValueError("Scale too small")
        if len({f.id for f in self.features})!=len(self.features): raise ValueError("Duplicate feature IDs")
        # Rooms on the same floor must not overlap; annotations/furniture may.
        rooms=[Polygon(f.points) for f in self.features if f.kind=="room"]
        if rooms:
            tree=STRtree(rooms)
            for i,a in enumerate(rooms):
                for j in tree.query(a):
                    if j>i and a.intersection(rooms[j]).area>1e-6: raise ValueError("Rooms overlap")
        return self
class Save(Strict):
    revision:int=Field(ge=1)
    plan:Plan
class Restore(Strict):
    revision:int=Field(ge=1)
    version:int=Field(ge=1)
class GeometryOp(Strict):
    operation:Literal["split","merge"]
    plan:Plan
    ids:list[str]=Field(min_length=1,max_length=20)
    line:tuple[Point,Point]|None=None
class Calibration(Strict):
    a:Point
    b:Point
    meters:float=Field(gt=0,le=10000)
class Capture(Strict):
    name:str=Field(default="Новый план",min_length=1,max_length=80)
    floor:str=Field(default="1",min_length=1,max_length=40)
    mode:Literal["auto","image"]="auto"

def metrics(plan):
    scale=plan.meters_per_unit
    rows=[]
    for f in plan.features:
        g=LineString(f.points) if f.kind in ("wall","door","threshold") else Polygon(f.points)
        bounds=g.bounds
        rows.append({"id":f.id,"area_m2":g.area*scale**2 if scale is not None and g.geom_type=="Polygon" else None,
            "length_m":g.length*scale if scale is not None else None,
            "width_m":(bounds[2]-bounds[0])*scale if scale is not None else None,
            "height_m":(bounds[3]-bounds[1])*scale if scale is not None else None,
            "edges_m":[math.dist(a,b)*scale for a,b in zip(f.points,f.points[1:]+(f.points[:1] if g.geom_type=="Polygon" else []))] if scale is not None else None})
    rooms=[r for r,f in zip(rows,plan.features) if f.kind=="room"]
    return {"calibrated":scale is not None,"room_count":len(rooms),"total_room_area_m2":sum(r["area_m2"] for r in rooms) if scale is not None else None,"features":rows}

def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS map_plans(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, data TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS map_plan_versions(plan_id TEXT NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL, at TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(plan_id,revision));
    CREATE TABLE IF NOT EXISTS map_references(id TEXT PRIMARY KEY, mime TEXT NOT NULL, data BLOB NOT NULL, width REAL NOT NULL, height REAL NOT NULL);
    """)
    db.commit()

def get(db,id):
    row=db.execute("SELECT * FROM map_plans WHERE id=?",(id,)).fetchone()
    if not row: raise HTTPException(404,"Plan not found")
    return row

def result(row):
    plan=Plan.model_validate_json(row["data"])
    return {"id":row["id"],"revision":row["revision"],"updated_at":row["updated_at"],"plan":plan.model_dump(),"metrics":metrics(plan)}

def check_ref(db,plan):
    if plan.reference_id and not db.execute("SELECT id FROM map_references WHERE id=?",(plan.reference_id,)).fetchone():
        raise HTTPException(422,"Unknown reference image")
def save(db,id,plan,revision=None,reason="edit"):
    check_ref(db,plan)
    data=plan.model_dump_json(); now=stamp()
    with db:
        if revision is None:
            revision=1
            db.execute("INSERT INTO map_plans VALUES(?,?,?,?)",(id,revision,data,now))
        else:
            old=revision; revision+=1
            changed=db.execute("UPDATE map_plans SET revision=?,data=?,updated_at=? WHERE id=? AND revision=?",(revision,data,now,id,old)).rowcount
            if not changed: raise HTTPException(409,"Plan changed in another tab; reload or export your draft")
        db.execute("INSERT INTO map_plan_versions VALUES(?,?,?,?,?)",(id,revision,data,now,reason))
    return result(get(db,id))

def geom_op(body):
    if len(set(body.ids))!=len(body.ids): raise HTTPException(422,"Duplicate IDs")
    selected=[f for f in body.plan.features if f.id in body.ids]
    if len(selected)!=len(body.ids) or any(f.kind!="room" for f in selected): raise HTTPException(422,"Select existing rooms")
    if body.operation=="split":
        if len(selected)!=1 or body.line is None or body.line[0]==body.line[1]: raise HTTPException(422,"Select one room and a cutting line")
        if any(abs(v)>100000 for p in body.line for v in p): raise HTTPException(422,"Cut outside range")
        pieces=list(split(Polygon(selected[0].points),LineString(body.line)).geoms)
        if len(pieces)!=2: raise HTTPException(422,"Cut must divide the room into exactly two parts")
    else:
        if len(selected)<2: raise HTTPException(422,"Select at least two rooms")
        merged=unary_union([Polygon(f.points) for f in selected])
        if merged.geom_type!="Polygon" or len(merged.interiors): raise HTTPException(422,"Rooms must share an edge and form a single polygon without holes")
        pieces=[merged]
    features=[f for f in body.plan.features if f.id not in body.ids]
    try:
        for i,g in enumerate(pieces):
            features.append(Feature(id=uuid.uuid4().hex,name=(selected[0].name+(" "+str(i+1) if len(pieces)>1 else " · объединено"))[:80],kind="room",points=list(g.exterior.coords)[:-1]))
        return Plan.model_validate({**body.plan.model_dump(),"features":[f.model_dump() for f in features]})
    except ValueError as e: raise HTTPException(422,"Geometry operation produces unsupported plan") from e

router=APIRouter(prefix="/api/map-studio")
def db(req): return req.app.state.engine.db.db

@router.get("/plans")
async def plans(req:Request):
    out=[]
    for r in db(req).execute("SELECT id,revision,data,updated_at FROM map_plans ORDER BY updated_at DESC"):
        data=json.loads(r["data"])
        out.append({"id":r["id"],"revision":r["revision"],"name":data["name"],"floor":data["floor"],"updated_at":r["updated_at"]})
    return out
@router.post("/plans")
async def create(plan:Plan,req:Request): return save(db(req),uuid.uuid4().hex,plan,reason="create")
@router.get("/plans/{id}")
async def read(id:str,req:Request): return result(get(db(req),id))
@router.put("/plans/{id}")
async def update(id:str,body:Save,req:Request):
    get(db(req),id)
    return save(db(req),id,body.plan,body.revision)
@router.delete("/plans/{id}")
async def delete_plan(id:str,req:Request):
    e=req.app.state.engine
    async with e.lock:
        get(db(req),id)
        # A plan pinned by an unfinished mission must stay available for its next step.
        for row in db(req).execute("SELECT context FROM missions WHERE status IN ('ready','blocked')").fetchall():
            if id in json.loads(row[0]).values(): raise HTTPException(409,"Plan is used by an unfinished mission")
        with db(req):
            db(req).execute("DELETE FROM map_plan_versions WHERE plan_id=?",(id,))
            db(req).execute("DELETE FROM map_plans WHERE id=?",(id,))
    return {"ok":True}
@router.get("/plans/{id}/versions")
async def versions(id:str,req:Request):
    get(db(req),id)
    return [dict(r) for r in db(req).execute("SELECT revision,at,reason FROM map_plan_versions WHERE plan_id=? ORDER BY revision DESC",(id,))]
@router.get("/plans/{id}/versions/{version}")
async def version(id:str,version:int,req:Request):
    r=db(req).execute("SELECT data FROM map_plan_versions WHERE plan_id=? AND revision=?",(id,version)).fetchone()
    if not r: raise HTTPException(404,"Version not found")
    plan=Plan.model_validate_json(r[0])
    return {"plan":plan.model_dump(),"metrics":metrics(plan)}
@router.post("/plans/{id}/restore")
async def restore(id:str,body:Restore,req:Request):
    old=await version(id,body.version,req)
    return save(db(req),id,Plan.model_validate(old["plan"]),body.revision,"restore:"+str(body.version))
@router.post("/measure")
async def measure(plan:Plan): return metrics(plan)
@router.post("/calibrate")
async def calibrate(body:Calibration):
    distance=math.dist(body.a,body.b)
    if not math.isfinite(distance) or distance<1e-6: raise HTTPException(422,"Calibration points must be distinct")
    scale=body.meters/distance
    if not 1e-8<=scale<=100: raise HTTPException(422,"Scale outside range")
    return {"meters_per_unit":scale}
@router.post("/geometry")
async def geometry(body:GeometryOp):
    plan=geom_op(body)
    return {"plan":plan.model_dump(),"metrics":metrics(plan)}
@router.post("/refresh-source")
async def refresh_source(req:Request):
    e=req.app.state.engine
    async with e.map_lock:
        data=await e.refresh_map()
    if data.get("stale"): raise HTTPException(502,"Robot map unavailable; local plans unchanged")
    return {"source":data,"physical_rescan":False,"note":"Карта перечитана из источника; физическое сканирование не выполнялось"}
async def capture_locked(e,db,body,id=None):
    """Caller serializes map access (engine or map lock). Stable IDs support idempotent mission snapshots."""
    if id and db.execute("SELECT id FROM map_plans WHERE id=?",(id,)).fetchone():
        return result(get(db,id))
    data={"kind":"image","revision":None} if body.mode=="image" else await e.refresh_map()
    if data.get("stale"): raise HTTPException(502,"Robot map unavailable")
    if data.get("kind")=="vector" or data.get("geometry_source")=="ha_sensor":
        try:
            frame=data.get("source_frame") or "simulator"
            features=[Feature(id=hashlib.sha256((frame+":"+str(r["id"])).encode()).hexdigest()[:32],name=str(r["name"])[:80],kind="room",points=r["polygon"]) for r in data["rooms"]]
            plan=Plan(name=body.name,floor=body.floor,features=features,source_revision=data.get("revision"),source_frame=frame,
                      # v0.54: the robot's own coordinates are millimetres (the simulator's map unit is 20 mm)
                      meters_per_unit=.02 if data.get("simulated") else .001 if data.get("geometry_source")=="ha_sensor" else None)
        except (ValueError,KeyError,TypeError) as exc: raise HTTPException(422,"Source geometry cannot be imported") from exc
    elif data.get("kind")=="image" and hasattr(e.p,"map_image"):
        try: content,mime=await e.p.map_image()
        except ProviderError: raise HTTPException(502,"Source image unavailable")
        try: ref=store_reference(db,content,mime)
        except ValueError: raise HTTPException(422,"Unsupported map image")
        plan=Plan(name=body.name,floor=body.floor,reference_id=ref,source_revision=data.get("revision"))
    else:
        raise HTTPException(409,"Adapter has no geometric map; create a manual plan")
    return save(db,id or uuid.uuid4().hex,plan,reason="source-capture")

@router.post("/capture")
async def capture(body:Capture,req:Request):
    e=req.app.state.engine
    async with e.map_lock:
        return await capture_locked(e,db(req),body)

def store_reference(db,content,mime):
    """Store immutable source image; never inline provider SVG into HTML."""
    if len(content)>5_000_000: raise ValueError("Image too large")
    if mime=="image/svg+xml":
        from defusedxml.ElementTree import fromstring
        try:
            root=fromstring(content)
            if root.tag!="{http://www.w3.org/2000/svg}svg": raise ValueError()
            box=root.get("viewBox")
            if box: _,_,w,h=map(float,box.replace(","," ").split())
            else: w,h=(float(root.get(k,"").removesuffix("px")) for k in ("width","height"))
        except Exception as exc: raise ValueError("Invalid SVG bounds") from exc
    elif mime in ("image/png","image/jpeg","image/webp"):
        import io
        from PIL import Image
        try:
            with Image.open(io.BytesIO(content)) as image:
                w,h=image.size
                too_large=w*h>16_000_000
                if not too_large:
                    out=io.BytesIO(); image.convert("RGB").save(out,format="PNG")
                    content=out.getvalue();mime="image/png"
        except Exception as exc: raise ValueError("Invalid raster") from exc
        # Raised outside the decoder guard so the real reason is not reported as "invalid".
        if too_large: raise ValueError("Image too large")
    else: raise ValueError("Unsupported MIME")
    if not all(math.isfinite(v) and 0<v<=100000 for v in (w,h)) or len(content)>10_000_000: raise ValueError("Invalid image bounds")
    id=hashlib.sha256(mime.encode()+b"\0"+content).hexdigest()
    with db: db.execute("INSERT OR IGNORE INTO map_references VALUES(?,?,?,?,?)",(id,mime,content,w,h))
    return id

@router.get("/references/{id}")
async def reference(id:str,req:Request):
    row=db(req).execute("SELECT * FROM map_references WHERE id=?",(id,)).fetchone()
    if not row: raise HTTPException(404,"Reference not found")
    return Response(row["data"],media_type=row["mime"],headers={"Content-Security-Policy":"sandbox; default-src 'none'","Content-Disposition":"inline"})
@router.get("/references/{id}/info")
async def reference_info(id:str,req:Request):
    row=db(req).execute("SELECT width,height FROM map_references WHERE id=?",(id,)).fetchone()
    if not row: raise HTTPException(404,"Reference not found")
    return dict(row)

@router.post("/references")
async def upload_reference(req:Request):
    mime=req.headers.get("content-type","").split(";")[0]
    if mime not in ("image/png","image/jpeg","image/webp"): raise HTTPException(415,"Use PNG, JPEG or WebP")
    content=bytearray()
    async for chunk in req.stream():
        content.extend(chunk)
        if len(content)>5_000_000: raise HTTPException(413,"Image too large (5 MB maximum)")
    try: id=store_reference(db(req),bytes(content),mime)
    except ValueError as exc:
        if str(exc)=="Image too large": raise HTTPException(413,"Image too large (16 megapixels maximum)") from None
        raise HTTPException(422,"Invalid image") from None
    row=db(req).execute("SELECT width,height FROM map_references WHERE id=?",(id,)).fetchone()
    return {"id":id,**dict(row)}
