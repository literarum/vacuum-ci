"""Read-only spatial modelling. Results are estimates, never navigation commands."""
import math, uuid
from typing import Literal, Annotated
from fastapi import APIRouter, HTTPException
from pydantic import Field, ValidationError
from shapely.geometry import Polygon, LineString, Point as GeoPoint, box
from shapely.ops import unary_union, nearest_points
from shapely import STRtree
from .mapstudio import Strict, Plan, Feature, Point

router=APIRouter(prefix="/api/map-studio/spatial")
def polygon(f): return Polygon(f.points)
def reject(message): raise HTTPException(422,message)
def parts(g):
    if g.geom_type=="Polygon": return [g] if not g.is_empty else []
    return [p for q in getattr(g,"geoms",[]) for p in parts(q)]
def geometry(g):
    return [{"outer":list(q.exterior.coords),"holes":[list(r.coords) for r in q.interiors]} for q in parts(g)]
def require_scale(p):
    if p.meters_per_unit is None: reject("Calibrate plan first")
    return p.meters_per_unit
def validated(p,features):
    try: return Plan.model_validate({**p.model_dump(),"features":features})
    except ValidationError: reject("Operation produces invalid or overlapping geometry")

CATALOG={
    "Диван":(2.1,.9,.85,.10), "Кровать":(2.0,1.6,.65,.12),
    "Стол":(1.4,.8,.75,.65), "Шкаф":(1.2,.6,2.1,0),
    "Кресло":(.85,.85,.9,.08), "Тумба":(.6,.45,.7,.05),
    "Ковёр":(2,1.4,.015,0), "Стул":(.5,.5,.85,.42),
    "Холодильник":(.6,.7,1.85,0), "Комод":(1,.45,.9,0),
}
@router.get("/catalog")
def catalog():
    return [{"name":k,"width_m":v[0],"depth_m":v[1],"height_m":v[2],"clearance_m":v[3]} for k,v in CATALOG.items()]

class Cad(Strict):
    plan:Plan
    id:str
    operation:Literal["snap","orthogonal","door","wall","room_height"]
    tolerance_m:float=Field(default=.05,gt=0,le=1)
    width_m:float=Field(default=.8,gt=0,le=5)
    fraction:float=Field(default=.5,ge=0,le=1)
    thickness_m:float=Field(default=.15,gt=0,le=2)
    height_m:float=Field(default=2.6,gt=0,le=20)

@router.post("/cad")
def cad(b:Cad):
    scale=require_scale(b.plan)
    f=next((f for f in b.plan.features if f.id==b.id),None)
    if not f: reject("Select an object")
    fs=b.plan.model_dump()["features"]; d=next(x for x in fs if x["id"]==f.id)
    if b.operation=="snap":
        candidates=[]
        for g in b.plan.features:
            if g.id!=f.id and g.kind in ("room","wall"):
                candidates.append(LineString(g.points if g.kind=="wall" else g.points+[g.points[0]]))
        if not candidates: reject("No neighboring edges")
        edges=unary_union(candidates)
        d["points"]=[tuple(q.coords[0]) if q.distance(GeoPoint(x))<=b.tolerance_m/scale else x for x in f.points for q in [nearest_points(GeoPoint(x),edges)[1]]]
    elif b.operation=="orthogonal":
        # Snap near-horizontal / vertical edges, not arbitrary angles.
        if f.kind not in ("room","wall","door"): reject("Select room or line")
        pts=[list(x) for x in f.points]; n=len(pts)
        pairs=[(i,(i+1)%n) for i in range(n if f.kind=="room" else n-1)]
        # Coordinate constraints solved by connected components, not sequential drift.
        for axis in (0,1):
            links=[set([i]) for i in range(n)]
            for i,j in pairs:
                if abs(pts[i][axis]-pts[j][axis])<=b.tolerance_m/scale and abs(pts[i][1-axis]-pts[j][1-axis])>b.tolerance_m/scale:
                    group=links[i]|links[j]
                    for k in group: links[k]=group
            for i in range(n):
                if i==min(links[i]):
                    mean=sum(pts[k][axis] for k in links[i])/len(links[i])
                    for k in links[i]: pts[k][axis]=mean
        if any(math.dist(p,q)*scale>b.tolerance_m*1.01 for p,q in zip(f.points,pts)): reject("Alignment would move a vertex beyond tolerance")
        d["points"]=pts
    elif b.operation=="room_height":
        if f.kind!="room": reject("Select a room")
        d["height_m"]=b.height_m
    elif b.operation=="wall":
        if f.kind!="wall": reject("Select a wall line")
        d.update(thickness_m=b.thickness_m,height_m=b.height_m)
    else:
        if f.kind!="wall": reject("Select a wall line")
        length=math.dist(*f.points); half=b.width_m/(2*scale)
        center=b.fraction*length
        if center-half<0 or center+half>length: reject("Door exceeds wall")
        a,z=f.points
        pts=[(a[0]+(z[0]-a[0])*t/length,a[1]+(z[1]-a[1])*t/length) for t in (center-half,center+half)]
        # Reject overlapping door openings.
        new=LineString(pts)
        if any(new.intersection(LineString(g.points)).length>1e-6 for g in b.plan.features if g.kind=="door"): reject("Door openings overlap")
        number=1+sum(1 for g in b.plan.features if g.kind=="door")
        fs.append(Feature(id=uuid.uuid4().hex,name=f"Дверь {number}",kind="door",points=pts,height_m=min(2.1,b.height_m)).model_dump())
    return {"plan":validated(b.plan,fs).model_dump()}

class Align(Strict):
    base:Plan
    scan:Plan
    anchors:list[tuple[Point,Point]]=Field(default_factory=list,max_length=60) # (scan, base)
    max_error_m:float=Field(default=.15,gt=0,le=2)

def registration(b):
    scale=require_scale(b.base)
    if b.base.floor!=b.scan.floor: reject("Different floors")
    pairs=b.anchors
    if not pairs:
        def unique(p):
            names={}
            for f in p.features:
                if f.kind=="room": names.setdefault(f.name.casefold().strip(),[]).append(f)
            return {k:v[0] for k,v in names.items() if len(v)==1}
        a,z=unique(b.scan),unique(b.base)
        pairs=[(tuple(polygon(a[k]).centroid.coords[0]),tuple(polygon(z[k]).centroid.coords[0])) for k in sorted(a.keys()&z.keys())]
    if len(pairs)<3: reject("Need three non-collinear corresponding anchors or unique room names")
    if any(abs(v)>100000 for pair in pairs for pt in pair for v in pt): reject("Anchor outside range")
    n=len(pairs)
    sx,sy=(sum(x[i] for x,y in pairs)/n for i in (0,1))
    tx,ty=(sum(y[i] for x,y in pairs)/n for i in (0,1))
    a=[(x[0]-sx,x[1]-sy) for x,y in pairs]; z=[(y[0]-tx,y[1]-ty) for x,y in pairs]
    # Non-collinear in both frames; reject ill-conditioned correspondences.
    for pts in (a,z):
        xx=sum(x*x for x,y in pts); yy=sum(y*y for x,y in pts); xy=sum(x*y for x,y in pts)
        if xx+yy<1e-10 or (xx*yy-xy*xy)/(xx+yy)**2<1e-5: reject("Anchors are collinear or ill-conditioned")
    den=sum(x*x+y*y for x,y in a)
    c=sum(x*u+y*v for (x,y),(u,v) in zip(a,z))/den
    s=sum(x*v-y*u for (x,y),(u,v) in zip(a,z))/den
    ratio=math.hypot(c,s)
    if not 1e-6<=ratio<=1e6: reject("Invalid registration scale")
    if b.scan.meters_per_unit is not None and abs(ratio*scale/b.scan.meters_per_unit-1)>.05: reject("Registration contradicts calibrated scan scale")
    dx,dy=tx-c*sx+s*sy,ty-s*sx-c*sy
    def transform(p): return (c*p[0]-s*p[1]+dx,s*p[0]+c*p[1]+dy)
    errors=[math.dist(transform(x),y)*scale for x,y in pairs]
    if max(errors)>b.max_error_m: reject("Registration residual exceeds tolerance")
    fs=[]
    for f in b.scan.features:
        fs.append({**f.model_dump(),"points":[transform(p) for p in f.points]})
    # Do not attach an untransformed image or claim source frame identity.
    aligned=validated(b.base.model_copy(update={"reference_id":None,"source_frame":None,"source_revision":None}),fs)
    old=[f for f in b.base.features if f.kind=="room"]
    new=[f for f in aligned.features if f.kind=="room"]
    additions=[]; changes=[]; matched=set()
    for f in new:
        g=polygon(f)
        scores=[(g.intersection(polygon(o)).area/g.union(polygon(o)).area,o) for o in old]
        score,match=max(scores,key=lambda x:x[0],default=(0,None))
        overlap=sum(g.intersection(polygon(o)).area for o in old)
        if overlap<=1e-6:
            additions.append({**f.model_dump(),"id":uuid.uuid4().hex})
        elif score>.5:
            matched.add(match.id)
            changes.append({"scan":f.name,"base":match.name,"iou":score,"difference_m2":g.symmetric_difference(polygon(match)).area*scale**2})
        else: changes.append({"scan":f.name,"base":None,"iou":score,"difference_m2":None})
    # Compare explicit walls by nearest line; geometry, not claimed obstacle detections.
    base_walls=[f for f in b.base.features if f.kind=="wall"]
    wall_changes=[]
    for f in aligned.features:
        if f.kind!="wall": continue
        g=LineString(f.points)
        distance,match=min(((g.hausdorff_distance(LineString(o.points))*scale,o) for o in base_walls),key=lambda v:v[0],default=(None,None))
        wall_changes.append({"scan":f.name,"nearest_base":match.name if match else None,"hausdorff_m":distance})
    # Candidate only: existing geometry never changed.
    return {"aligned":aligned.model_dump(),"additions":additions,"changes":changes,
            "unmatched_base":[o.name for o in old if o.id not in matched],"wall_changes":wall_changes,"anchor_count":n,
            "rms_m":math.sqrt(sum(x*x for x in errors)/n),"max_error_m":max(errors),
            "rotation_deg":math.degrees(math.atan2(s,c)),"scale_ratio":ratio,
            "translation":[dx,dy],"mode":"manual" if b.anchors else "room-centroids"}
@router.post("/align")
def align(b:Align): return registration(b)

class Analyze(Strict):
    plan:Plan
    robot_diameter_m:float=Field(default=.35,gt=0,le=2)
    robot_height_m:float=Field(default=.1,gt=0,le=2)
    cleaning_width_m:float=Field(default=.25,gt=0,le=2)
    trace:list[list[Point]]=Field(default_factory=list,max_length=100)
    trace_source:Literal["none","manual","simulated","recorded"]="none"
    max_gap_m:float=Field(default=.75,gt=0,le=10)
    wall_thickness_m:float=Field(default=.15,gt=0,le=2)
    start:Point|None=None
    heat_cell_m:float=Field(default=.5,ge=.1,le=5)

def free_space(plan, wall_thickness_m=.15, robot_height_m=.1):
    scale=require_scale(plan)
    rooms=[f for f in plan.features if f.kind=="room"]
    if not rooms: reject("Add rooms first")
    floor=unary_union([polygon(f) for f in rooms])
    # Doors subtract only from explicitly drawn walls. Do not invent connections across gaps.
    doors=[LineString(f.points) for f in plan.features if f.kind=="door"]
    solids=[]; clearance_candidates=[]; warnings=[]
    for f in plan.features:
        if f.kind=="wall":
            wall=LineString(f.points).buffer((f.thickness_m or wall_thickness_m)/(2*scale),cap_style=2)
            centerline=LineString(f.points)
            openings=[d.buffer((f.thickness_m or wall_thickness_m)/scale,cap_style=2) for d in doors if centerline.buffer(1e-6).covers(d)]
            solids.append(wall.difference(unary_union(openings)))
        elif f.kind in ("no_go","obstacle"): solids.append(polygon(f))
        elif f.kind=="furniture":
            # Conservative: even a table with high clearance can have legs.
            if f.clearance_m is None or f.clearance_m<robot_height_m:
                solids.append(polygon(f))
            else:
                warnings.append(f.name+": достаточный заявленный просвет; ножки и свесы не моделируются")
                clearance_candidates.append(polygon(f))
                solids.append(polygon(f)) # no falsely safe routes
    free=floor.difference(unary_union(solids))
    # Upper bound on additional free area if these high-clearance footprints had no legs.
    optimistic_extra=unary_union(clearance_candidates).intersection(floor).difference(free)
    # Areas intersecting other solids must not be counted as potentially free.
    fixed=[]
    for f in plan.features:
        if f.kind in ("no_go","obstacle") or (f.kind=="furniture" and (f.clearance_m is None or f.clearance_m<robot_height_m)):
            fixed.append(polygon(f))
        elif f.kind=="wall":
            line=LineString(f.points); width=(f.thickness_m or wall_thickness_m)/scale
            fixed.append(line.buffer(width/2,cap_style=2).difference(unary_union([d.buffer(width,cap_style=2) for d in doors if line.buffer(1e-6).covers(d)])))
    optimistic_extra=optimistic_extra.difference(unary_union(fixed))
    return rooms, floor, free, optimistic_extra, warnings

@router.post("/analyze")
def analyze(b:Analyze):
    scale=require_scale(b.plan)
    if sum(map(len,b.trace))>4000 or any(abs(v)>100000 for seg in b.trace for pt in seg for v in pt): reject("Trace exceeds limits")
    if b.trace and b.trace_source=="none": reject("Specify trace provenance")
    rooms, floor, free, optimistic_extra, warnings = free_space(b.plan,b.wall_thickness_m,b.robot_height_m)
    centers=free.buffer(-b.robot_diameter_m/(2*scale))
    components=parts(centers)
    reachable=None
    if b.start is not None:
        if any(abs(v)>100000 for v in b.start): reject("Start outside range")
        hit=[g for g in components if g.covers(GeoPoint(b.start))]
        reachable=hit[0] if hit else GeoPoint().buffer(0)
    lines=[]; gaps=0
    for seg in b.trace:
        for a,z in zip(seg,seg[1:]):
            if 0<math.dist(a,z)*scale<=b.max_gap_m: lines.append(LineString([a,z]))
            elif a!=z: gaps+=1
    # Limit union complexity; no interpolation across segment breaks or gaps.
    swept=unary_union([g.buffer(b.cleaning_width_m/(2*scale),quad_segs=4) for g in lines]).intersection(free) if lines else None
    heat=[]; heat_cell=None
    if lines and not free.is_empty:
        # Bounded grid; count line intersections as sampling density, not physical pass count.
        x0,y0,x1,y1=free.bounds; cell=b.heat_cell_m/scale
        cell=max(cell,(x1-x0)/100,(y1-y0)/100)
        nx=max(1,math.ceil((x1-x0)/cell)); ny=max(1,math.ceil((y1-y0)/cell))
        tree=STRtree(lines)
        for i in range(nx):
            for j in range(ny):
                x,y=x0+i*cell,y0+j*cell
                tile=box(x,y,x+cell,y+cell)
                if not tile.intersects(free): continue
                length=sum(lines[k].intersection(tile).length for k in tree.query(tile,predicate="intersects"))
                if length>0: heat.append({"x":x,"y":y,"size":cell,"path_m":length*scale})
        heat_cell=cell*scale
    rows=[]
    for f in rooms:
        g=polygon(f); avail=g.intersection(free)
        area=avail.area*scale**2
        cover=avail.intersection(swept).area*scale**2 if swept is not None else None
        rows.append({"id":f.id,"name":f.name,"area_m2":g.area*scale**2,"free_m2":area,"center_m2":g.intersection(centers).area*scale**2,"covered_m2":cover,
                     "coverage_pct":100*cover/area if area>0 and cover is not None else None})
    return {"rooms":rows,"free_m2":free.area*scale**2,"blocked_m2":floor.difference(free).area*scale**2,
            "center_m2":centers.area*scale**2,"components":len(components),"reachable_m2":reachable.area*scale**2 if reachable is not None else None,
            "covered_m2":swept.area*scale**2 if swept is not None else None,"trace_source":b.trace_source,
            "gaps":gaps,"segments_used":len(lines),"path_length_m":sum(g.length for g in lines)*scale,"heat":heat,"heat_cell_m":heat_cell,"optimistic_clearance_extra_m2":optimistic_extra.area*scale**2,"warnings":warnings,"free":geometry(free),"centers":geometry(centers),
            "reachable":geometry(reachable) if reachable is not None else [],"coverage":geometry(swept) if swept is not None else [],
            "uncovered":geometry(free.difference(swept)) if swept is not None else []}

class CloudCompare(Strict):
    alignment:Align
    base_points:list[Point]=Field(min_length=1,max_length=5000)
    scan_points:list[Point]=Field(min_length=1,max_length=5000)
    tolerance_m:float=Field(default=.1,gt=0,le=2)

@router.post("/cloud-compare")
def cloud_compare(b:CloudCompare):
    r=registration(b.alignment)
    scale=require_scale(b.alignment.base)
    ang=math.radians(r["rotation_deg"]); factor=r["scale_ratio"]
    c,s=math.cos(ang)*factor,math.sin(ang)*factor
    dx,dy=r["translation"]
    if any(abs(v)>100000 for pt in b.base_points+b.scan_points for v in pt): reject("Cloud coordinate outside range")
    transformed=[(c*x-s*y+dx,s*x+c*y+dy) for x,y in b.scan_points]
    if any(abs(v)>100000 for pt in transformed for v in pt): reject("Aligned cloud outside range")
    a=[GeoPoint(pt) for pt in b.base_points]; z=[GeoPoint(pt) for pt in transformed]
    def unmatched(q,reference):
        tree=STRtree(reference)
        return [tuple(pt.coords[0]) for pt in q if pt.distance(reference[int(tree.nearest(pt))])*scale>b.tolerance_m]
    old=unmatched(a,z); new=unmatched(z,a)
    return {"base_count":len(a),"scan_count":len(z),"old_unmatched":old,"new_unmatched":new,
            "tolerance_m":b.tolerance_m,"rms_m":r["rms_m"],"note":"Несовпадающие точки могут объясняться перекрытием обзора или плотностью измерений, а не реальными изменениями"}

class Frontier(Strict):
    plan:Plan
    origin:Point
    cell_m:float=Field(gt=0,le=5)
    cells:list[Annotated[list[Literal[-1,0,1]],Field(min_length=1,max_length=160)]]=Field(min_length=1,max_length=160)
    start:tuple[int,int]|None=None # row, column

@router.post("/frontiers")
def frontiers(b:Frontier):
    """Four-neighbor frontiers in an externally supplied occupancy grid; no navigation."""
    from collections import deque
    scale=require_scale(b.plan); step=b.cell_m/scale
    rows=len(b.cells); cols=len(b.cells[0])
    if not 1<=cols<=160 or any(len(row)!=cols for row in b.cells): reject("Grid must be rectangular, up to 160 by 160")
    if any(abs(v)>100000 for v in b.origin) or abs(b.origin[0]+cols*step)>100000 or abs(b.origin[1]+rows*step)>100000: reject("Grid outside plan coordinates")
    def neighbors(rc):
        r,c=rc
        return [(i,j) for i,j in ((r-1,c),(r+1,c),(r,c-1),(r,c+1)) if 0<=i<rows and 0<=j<cols]
    free={(i,j) for i in range(rows) for j in range(cols) if b.cells[i][j]==0}
    if b.start is not None:
        if b.start not in free: reject("Start is not a known free cell")
        reachable={b.start}; queue=deque([b.start])
        while queue:
            for n in neighbors(queue.popleft()):
                if n in free and n not in reachable: reachable.add(n);queue.append(n)
        free=reachable
    border={rc for rc in free if any(b.cells[i][j]==-1 for i,j in neighbors(rc))}
    groups=[]
    while border:
        start=min(border);border.remove(start);queue=deque([start]);group=[start]
        while queue:
            for n in neighbors(queue.popleft()):
                if n in border: border.remove(n);queue.append(n);group.append(n)
        groups.append(sorted(group))
    groups.sort(key=lambda g:(-len(g),g[0]))
    def coord(rc):
        i,j=rc
        return [b.origin[0]+(j+.5)*step,b.origin[1]+(i+.5)*step]
    return {"groups":[{"count":len(g),"points":[coord(rc) for rc in g]} for g in groups],
            "cell_units":step,"free_cells":len(free),"unknown_cells":sum(row.count(-1) for row in b.cells),
            "note":"Только кандидаты границ по сетке; физическая достижимость, габарит робота и навигация не подтверждены"}


class RoutePreview(Strict):
    plan:Plan
    points:list[Point]=Field(min_length=2,max_length=200)
    diameter_m:float=Field(default=.35,gt=.05,le=2)
    margin_m:float=Field(default=.03,ge=0,le=.5)

@router.post("/route-preview")
def route_preview(b:RoutePreview):
    scale=require_scale(b.plan)
    diameter=b.diameter_m+2*b.margin_m
    if diameter>2: reject("Combined diameter exceeds limits")
    center=free_space(b.plan)[2].buffer(-diameter/(2*scale))
    segments=[]
    for a,z in zip(b.points,b.points[1:]):
        length=math.dist(a,z)*scale
        ok=bool(length>0 and center.covers(LineString([a,z])))
        segments.append({"from":a,"to":z,"length_m":length,"clear":ok})
    return {"segments":segments,"length_m":sum(s["length_m"] for s in segments),
            "all_clear":all(s["clear"] for s in segments),"dispatch":False,
            "warning":"Только геометрия; реальное движение и текущие препятствия не проверены"}


class RoutePlan(Strict):
    plan:Plan
    start:Point
    goal:Point
    diameter_m:float=Field(default=.35,gt=.05,le=2)
    margin_m:float=Field(default=.03,ge=0,le=.5)

def visibility_path(center,start,goal,max_vertices=350,edge_budget=130000):
    """Shared bounded geometry-only path search; return (points, reason)."""
    from heapq import heappush, heappop
    from shapely.prepared import prep
    a,z=GeoPoint(start),GeoPoint(goal)
    component=next((g for g in parts(center) if g.covers(a)),None)
    if component is None or not component.covers(z):
        return [],"Start and goal must belong to the same free component"
    prepared=prep(component)
    def visible(a,z):return prepared.covers(LineString([a,z]))
    if visible(start,goal):return [start,goal],None
    vertices=list(dict.fromkeys([start,goal]+[tuple(pt) for ring in [component.exterior,*component.interiors] for pt in list(ring.coords)[:-1]]))
    if len(vertices)>max_vertices:return [],"Route geometry too complex; select a smaller or simpler local plan"
    costs={0:0.0};previous={};closed=set();checks=0
    queue=[(math.dist(start,goal),0.0,0)]
    while queue:
        _,cost,i=heappop(queue)
        if i in closed or cost!=costs.get(i):continue
        if i==1:
            path=[i]
            while path[-1]!=0:path.append(previous[path[-1]])
            points=[vertices[k] for k in reversed(path)]
            if len(points)>200:return [],"Path has more than 200 points"
            if not all(visible(a,z) for a,z in zip(points,points[1:])):return [],"Path failed final geometry validation"
            return points,None
        closed.add(i)
        for j,v in enumerate(vertices):
            if j in closed:continue
            new=cost+math.dist(vertices[i],v)
            if new>=costs.get(j,math.inf):continue
            checks+=1
            if checks>edge_budget:return [],"Path search budget exceeded"
            if not visible(vertices[i],v):continue
            costs[j]=new;previous[j]=i
            heappush(queue,(new+math.dist(v,goal),new,j))
    return [],"No route found in the polygon model"

@router.post("/route-plan")
def route_plan(b:RoutePlan):
    """Shortest visibility-graph path in the bounded polygonal clearance model."""
    scale=require_scale(b.plan)
    diameter=b.diameter_m+2*b.margin_m
    if diameter>2: reject("Combined diameter exceeds limits")
    if any(abs(v)>100000 for point in (b.start,b.goal) for v in point):
        reject("Route coordinate outside range")
    if b.start==b.goal: reject("Choose two distinct points")
    center=free_space(b.plan)[2].buffer(-diameter/(2*scale))
    base={"dispatch":False,"warning":"Только геометрия; фактическая навигация, препятствия и актуальность карты не проверены"}
    points,reason=visibility_path(center,b.start,b.goal)
    if not points:
        if reason in ("Route geometry too complex; select a smaller or simpler local plan","Path has more than 200 points","Path failed final geometry validation","Path search budget exceeded"):reject(reason)
        return {**base,"found":False,"reason":reason,"points":[],"length_m":None}
    return {**base,"found":True,"points":points,"length_m":sum(math.dist(a,z) for a,z in zip(points,points[1:]))*scale}
