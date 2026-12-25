"""Shared command schema and argument validation."""
import math
import uuid
from typing import Any, Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field
from .controls import CATALOG, DIRECT

class Command(BaseModel):
    action: Literal["start","pause","resume","stop","dock","power","water","mode","rooms","locate","empty","wash","dry","cancel_dock","extra","spot","zone"]
    args: dict[str,Any]=Field(default_factory=dict)
    key: str=Field(default_factory=lambda:uuid.uuid4().hex,min_length=8,max_length=80)
def matrix(plan,rooms):
    """v0.54: per-room settings of one trip (protocol.matrix_item)."""
    from .protocol import SUCTION, WATER
    keys={"id","passes","power","water","mode"}
    if not isinstance(plan,list) or [p.get("id") if isinstance(p,dict) else None for p in plan]!=rooms: raise HTTPException(422,"Plan must match the rooms")
    for p in plan:
        if set(p)-keys or not str(p["id"]).isdigit() or type(p.get("passes",1)) is not int or p.get("passes",1) not in range(1,5) or p.get("power","standard") not in SUCTION \
           or type(p.get("water",2)) is not int or p.get("water",2) not in WATER or type(p.get("mode",0)) is not int or p.get("mode",0) not in range(4): raise HTTPException(422,"Invalid room settings")
def validate(c):
    a=c.args
    allowed={"start":{"mode"},"rooms":{"rooms","mode","revision","count","plan"},"power":{"value"},"water":{"value"},"mode":{"value"},"extra":{"control","value"},"zone":{"rect","count"}}.get(c.action,set())
    if set(a)-allowed: raise HTTPException(422,"Unexpected command parameter")
    if "mode" in a and (type(a["mode"]) is not int or a["mode"] not in range(4)): raise HTTPException(422,"Invalid mode")
    if c.action=="rooms":
        if "revision" in a and (not isinstance(a["revision"],str) or len(a["revision"])>160): raise HTTPException(422,"Invalid map revision")
        r=a.get("rooms")
        if not isinstance(r,list) or not 1<=len(r)<=30 or any(not isinstance(i,str) or not 1<=len(i)<=80 for i in r) or len(set(r))!=len(r): raise HTTPException(422,"Invalid room selection")
        if "count" in a and (type(a["count"]) is not int or a["count"] not in range(1,5)): raise HTTPException(422,"Invalid pass count")
        if "plan" in a: matrix(a["plan"],r)
    if c.action=="power" and (not isinstance(a.get("value"),str) or not 1<=len(a["value"])<=40): raise HTTPException(422,"Invalid power")
    if c.action in ("water","mode") and (type(a.get("value")) is not int or a["value"] not in (range(1,5) if c.action=="water" else range(4))): raise HTTPException(422,"Invalid value")

    if c.action=="zone":
        r=a.get("rect")
        if not isinstance(r,list) or len(r)!=4 or any(type(v) is not int or abs(v)>1_000_000 for v in r) or r[0]>=r[2] or r[1]>=r[3]: raise HTTPException(422,"Invalid zone rectangle")
        if a.get("count",1) not in (1,2,3,4) or type(a.get("count",1)) is not int: raise HTTPException(422,"Invalid zone count")
    if c.action=="extra":
        if not isinstance(a.get("control"),str) or a["control"] not in CATALOG and a["control"] not in DIRECT: raise HTTPException(422,"Unknown control")
        v=a.get("value")
        if v is not None and type(v) not in (bool,int,float,str): raise HTTPException(422,"Invalid control value")
        if type(v) in (int,float) and (abs(v)>1e12 or not math.isfinite(v)): raise HTTPException(422,"Invalid numeric value")
        if isinstance(v,str) and len(v)>120: raise HTTPException(422,"Invalid control value")
