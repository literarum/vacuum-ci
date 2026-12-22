"""Read-only occupancy-grid candidate extraction. No semantic recognition or hardware writes."""
from collections import deque
from fastapi import APIRouter
from pydantic import Field
from shapely.geometry import box, Polygon
from shapely.ops import unary_union
from .spatial import Frontier, frontiers, require_scale
from .mapstudio import Feature
import hashlib

router=APIRouter(prefix="/api/map-studio/planning")

class Detect(Frontier):
    min_cells:int=Field(default=3,ge=1,le=1000,strict=True)

@router.post("/obstacles")
def detect(b:Detect):
    # Reuse the established shape, scale and coordinate validation.
    frontiers(b)
    scale=require_scale(b.plan)
    step=b.cell_m/scale
    rows,cols=len(b.cells),len(b.cells[0])
    rooms=[(f,Polygon(f.points)) for f in b.plan.features if f.kind=="room"]
    existing=[Polygon(f.points) for f in b.plan.features if f.kind in ("furniture","obstacle","no_go")]
    known=unary_union(existing)
    remaining={(i,j) for i,row in enumerate(b.cells) for j,v in enumerate(row) if v==1}
    candidates=[]; excluded=0; truncated=False
    while remaining:
        start=min(remaining);remaining.remove(start);q=deque([start]);group=[start]
        while q:
            i,j=q.popleft()
            for rc in ((i-1,j),(i+1,j),(i,j-1),(i,j+1)):
                if rc in remaining: remaining.remove(rc);q.append(rc);group.append(rc)
        if len(group)<b.min_cells: excluded+=1;continue
        # Interior only. Never interpret border walls or unknown-adjacent cells as furniture.
        if any(not (0<i<rows-1 and 0<j<cols-1) or any(b.cells[y][x]==-1 for y,x in ((i-1,j),(i+1,j),(i,j-1),(i,j+1))) for i,j in group):
            excluded+=1;continue
        x0=b.origin[0]+min(j for i,j in group)*step
        x1=b.origin[0]+(max(j for i,j in group)+1)*step
        y0=b.origin[1]+min(i for i,j in group)*step
        y1=b.origin[1]+(max(i for i,j in group)+1)*step
        bounds=box(x0,y0,x1,y1)
        room=next((f for f,g in rooms if g.contains(bounds) and g.boundary.distance(bounds)>=step*.5),None)
        if room is None or (not known.is_empty and known.intersects(bounds)):
            excluded+=1;continue
        if len(candidates)>=100: truncated=True;break
        ident=hashlib.sha256(repr((b.origin,b.cell_m,sorted(group))).encode()).hexdigest()[:24]
        f=Feature(id="det-"+ident,name=f"Препятствие {len(candidates)+1}",kind="obstacle",
                  points=list(bounds.exterior.coords)[:-1],category="grid_candidate",
                  note="Кандидат из сетки занятости; ограничивающий прямоугольник, тип предмета неизвестен.")
        candidates.append({"feature":f.model_dump(),"room":room.name,"cells":len(group),
                           "occupied_m2":len(group)*b.cell_m**2,"bounds_m2":bounds.area*scale**2})
    return {"candidates":candidates,"excluded_groups":excluded,"truncated":truncated,"dispatch":False,
            "warning":"Кандидаты из импортированной сетки занятости; это не распознанная мебель и не подтверждённые реальные препятствия."}
