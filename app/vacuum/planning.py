"""Bounded, read-only coverage and exploration planning; no hardware dispatch."""
import math
from collections import deque
from typing import Literal, Annotated
from fastapi import APIRouter
from pydantic import Field
from shapely.geometry import LineString
from shapely.ops import unary_union
from shapely.affinity import rotate
from shapely.prepared import prep
from .mapstudio import Strict, Plan, Point
from .spatial import free_space, require_scale, parts, reject, Frontier, frontiers

router=APIRouter(prefix="/api/map-studio/planning")

class Coverage(Strict):
    plan:Plan
    room_ids:list[str]=Field(default_factory=list,max_length=100)
    diameter_m:float=Field(default=.35,gt=.05,le=2)
    margin_m:float=Field(default=.03,ge=0,le=.5)
    cleaning_width_m:float=Field(default=.28,gt=.02,le=2)
    spacing_m:float=Field(default=.22,ge=.03,le=2)
    angle_deg:float=Field(default=0,ge=0,lt=180)
    perimeter:bool=True
    connect_transits:bool=False
    passes:int=Field(default=1,ge=1,le=3)
    previous_trace:list[Annotated[list[Point],Field(max_length=5000)]]=Field(default_factory=list,max_length=100)
    trace_gap_m:float=Field(default=.5,gt=.01,le=5)
    trace_confirmed:bool=False
    target:Literal["all","missed"]="all"

def lines(g):
    if g.geom_type in ("LineString","LinearRing"):
        return [LineString(g)] if not g.is_empty and g.length>1e-8 else []
    return [l for q in getattr(g,"geoms",[]) for l in lines(q)]

@router.post("/coverage")
def coverage(b:Coverage):
    scale=require_scale(b.plan)
    if b.diameter_m+2*b.margin_m>2: reject("Combined diameter exceeds limits")
    if b.spacing_m>b.cleaning_width_m: reject("Spacing exceeds cleaning width")
    if sum(len(f.points) for f in b.plan.features)>5000: reject("Plan too complex for coverage; select a simpler plan")
    rooms,_,free,_,warnings=free_space(b.plan)
    ids={f.id for f in rooms}
    if len(set(b.room_ids))!=len(b.room_ids) or not set(b.room_ids)<=ids: reject("Unknown or duplicate room ID")
    from .spatial import polygon, geometry
    selected=unary_union([polygon(f) for f in rooms if not b.room_ids or f.id in b.room_ids])
    target=free.intersection(selected)
    radius=(b.diameter_m/2+b.margin_m)/scale
    width=b.cleaning_width_m/2/scale
    center=free.buffer(-radius)
    previous=None
    if b.target=="missed":
        if not b.trace_confirmed: reject("Confirm trace coordinate frame and provenance first")
        if sum(map(len,b.previous_trace))>5000: reject("Trace exceeds limit")
        trace=[LineString([a,z]) for seg in b.previous_trace for a,z in zip(seg,seg[1:])
               if 0<math.dist(a,z)*scale<=b.trace_gap_m and all(abs(v)<=100000 for p in (a,z) for v in p)]
        if not trace: reject("No valid trace segments")
        previous=unary_union([g.buffer(width) for g in trace]).intersection(target)
        target=target.difference(previous)
    # Restrict cleaning centers to selected rooms and to the vicinity of the target.
    working=center.intersection(selected).intersection(target.buffer(width)) if not target.is_empty else target
    prepared=prep(center)
    groups=[]; swept=[]; last=None; length=0.; travel=0.; vertex_count=0; searches=0; connected=0
    def add(g,kind,pass_no):
        nonlocal last,length,travel,vertex_count,searches,connected
        ps=list(g.coords)
        if len(ps)<2 or not prepared.covers(g): return
        vertex_count+=len(ps)
        if len(swept)>=2500 or vertex_count>20000: reject("Coverage complexity limit exceeded")
        if last is None: groups.append({"segments":[],"requires_reposition":True})
        elif last!=ps[0]:
            link=LineString([last,ps[0]])
            if prepared.covers(link):
                groups[-1]["segments"].append({"kind":"transit","pass":pass_no,"points":[last,ps[0]]})
                travel+=link.length*scale
            else:
                route=[]
                if b.connect_transits and searches<12:
                    from .spatial import visibility_path
                    searches+=1
                    route,_=visibility_path(center,tuple(last),tuple(ps[0]),max_vertices=140,edge_budget=12000)
                if route and vertex_count+len(route)<=20000 and prepared.covers(LineString(route)):
                    # Maintain segment continuity; path is independently validated.
                    vertex_count+=len(route)
                    groups[-1]["segments"].append({"kind":"transit","pass":pass_no,"points":route})
                    travel+=LineString(route).length*scale;connected+=1
                else: groups.append({"segments":[],"requires_reposition":True})
        groups[-1]["segments"].append({"kind":kind,"pass":pass_no,"points":ps})
        swept.append(g); length+=g.length*scale;last=ps[-1]
    for pass_no in range(1,b.passes+1):
        for comp in parts(working):
            if b.perimeter:
                for ring in [comp.exterior,*comp.interiors]: add(LineString(ring),"perimeter",pass_no)
            angle=(b.angle_deg+90*(pass_no-1))%180
            rotated=rotate(comp,-angle,origin=(0,0))
            x0,y0,x1,y1=rotated.bounds
            count=max(1,math.ceil((y1-y0)*scale/b.spacing_m))
            if count>500 or count+len(swept)>2500: reject("Too many coverage lanes; use a smaller plan or wider spacing")
            for i in range(count):
                y=y0+(i+.5)*(y1-y0)/count
                pieces=sorted(lines(rotated.intersection(LineString([(x0-1,y),(x1+1,y)]))),key=lambda g:g.bounds[0],reverse=bool(i%2))
                for g in pieces:
                    ps=list(g.coords)
                    if (ps[0][0]>ps[-1][0])!=bool(i%2): ps.reverse()
                    path=rotate(LineString(ps),angle,origin=(0,0))
                    # Floating-point rotation may push endpoints slightly outside the polygon.
                    # Trim a microscopic amount, then recheck strictly; never bridge obstacles.
                    if not prepared.covers(path):
                        eps=min(path.length*.01,1e-5/scale)
                        if path.length>2*eps: path=LineString([path.interpolate(eps),path.interpolate(path.length-eps)])
                    add(path,"lane",pass_no)
    covered=unary_union([g.buffer(width) for g in swept]).intersection(target) if swept else target.difference(target)
    return {"groups":groups,"cleaning_length_m":length,"transit_length_m":travel,
            "target_m2":target.area*scale**2,"estimated_covered_m2":covered.area*scale**2,
            "estimated_pct":100*covered.area/target.area if target.area else None,
            "previous_covered_m2":previous.area*scale**2 if previous is not None else None,
            "uncovered":geometry(target.difference(covered)),
            "reposition_count":max(0,len(groups)-1),"connected_detours":connected,"detour_searches":searches,"dispatch":False,
            "warnings":warnings+["Геометрическая оценка, не доказательство чистоты; отдельные группы требуют переноса робота или подтверждённой навигации. Команды роботу не отправляются."]}

class Explore(Frontier):
    start:tuple[int,int]
    diameter_m:float=Field(default=.35,gt=.05,le=2)
    margin_m:float=Field(default=.03,ge=0,le=.5)

@router.post("/explore")
def explore(b:Explore):
    """Rank reachable observation cells using known-free grid only.
    Keep the full footprint clear of unknown cells and occupied cells.
    """
    # Cheap validation before the bounded but expensive grid searches.
    scale=require_scale(b.plan); step=b.cell_m/scale
    raw=frontiers(b)
    rows,cols=len(b.cells),len(b.cells[0])
    radius=(b.diameter_m/2+b.margin_m)/b.cell_m
    if b.diameter_m+2*b.margin_m>2: reject("Combined diameter exceeds limits")
    if radius>12: reject("Grid resolution too fine for bounded footprint search")
    # Conservative square stencil, includes cells that may intersect footprint.
    reach=math.ceil(radius+.5)
    offsets=[(dr,dc) for dr in range(-reach,reach+1) for dc in range(-reach,reach+1)
             if math.hypot(max(0,abs(dr)-.5),max(0,abs(dc)-.5))<=radius]
    if rows*cols*len(offsets)>3_000_000: reject("Exploration grid too complex")
    safe={(r,c) for r in range(rows) for c in range(cols)
          if all(0<=r+dr<rows and 0<=c+dc<cols and b.cells[r+dr][c+dc]==0 for dr,dc in offsets)}
    if b.start not in safe: reject("Start lacks known-free footprint clearance")
    dist={b.start:0}; parent={}; queue=deque([b.start])
    while queue:
        r,c=queue.popleft()
        for q in [(r-1,c),(r+1,c),(r,c-1),(r,c+1)]:
            if q in safe and q not in dist:
                dist[q]=dist[(r,c)]+1;parent[q]=(r,c);queue.append(q)
    def coord(rc): return [b.origin[0]+(rc[1]+.5)*step,b.origin[1]+(rc[0]+.5)*step]
    ranked=[]
    # Rank known-free observation cells nearest to the boundary, not the unknown target itself.
    # Bounded: process at most 30 largest groups; pick closest safe cell via multi-source BFS.
    for group in raw["groups"][:30]:
        goals=[(round((p[1]-b.origin[1])/step-.5),round((p[0]-b.origin[0])/step-.5)) for p in group["points"]]
        dq=deque((g,0) for g in goals); seen=set(goals); candidates=[]; depth=None
        while dq:
            (r,c),d=dq.popleft()
            if depth is not None and d>depth: break
            if (r,c) in dist:
                candidates.append((r,c));depth=d;continue
            for q in [(r-1,c),(r+1,c),(r,c-1),(r,c+1)]:
                if 0<=q[0]<rows and 0<=q[1]<cols and b.cells[q[0]][q[1]]==0 and q not in seen:
                    seen.add(q);dq.append((q,d+1))
        if not candidates: continue
        goal=min(candidates,key=lambda q:(dist[q],q)); path=[goal]
        while path[-1]!=b.start: path.append(parent[path[-1]])
        ranked.append({"frontier_cells":group["count"],"distance_m":dist[goal]*b.cell_m,"standoff_m":depth*b.cell_m,
                       "goal":coord(goal),"points":[coord(q) for q in reversed(path)]})
    ranked.sort(key=lambda x:(x["distance_m"],-x["frontier_cells"]))
    return {"candidates":ranked,"reachable_cells":len(dist),"frontier_groups":len(raw["groups"]),"dispatch":False,
            "warning":"Только импортированная сетка; физическое исследование не запускается, дальность датчиков не гарантируется."}
