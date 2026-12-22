"""Explicit, read-only discovery against the already configured provider.
No LAN scan, arbitrary URL, token exposure, or robot selection.
"""
from fastapi import APIRouter, Request, HTTPException
from .providers import ProviderError
import re
router=APIRouter(prefix="/api/system")
@router.get("/devices")
async def discover(req:Request):
    p=req.app.state.engine.p
    try:
        if p.name=="none":
            return {"provider":p.name,"devices":[],"read_only":True}
        if p.name=="simulator":
            return {"provider":p.name,"devices":[{"id":"simulator","name":"DEEBOT · симулятор","selected":True}],"read_only":True}
        if p.name=="home_assistant":
            rows=await p._call("GET","/api/states")
            if not isinstance(rows,list): raise ProviderError("Invalid HA state list")
            result=[]
            for x in rows:
                if not isinstance(x,dict): continue
                ident=x.get("entity_id")
                if not isinstance(ident,str) or not re.fullmatch(r"vacuum\.[a-z0-9_]+",ident): continue
                attrs=x.get("attributes")
                name=attrs.get("friendly_name") if isinstance(attrs,dict) else None
                result.append({"id":ident,"name":str(name or ident)[:100],"selected":ident==p.entity})
                if len(result)>=100: break
            return {"provider":p.name,"devices":result,"read_only":True}
    except (ProviderError,ValueError,TypeError,KeyError):
        raise HTTPException(503,"Device discovery unavailable") from None
    raise HTTPException(409,"Discovery unsupported")
