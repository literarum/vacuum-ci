"""HA WebSocket events as refresh hints only. REST remains the command preflight oracle."""
import asyncio,json,logging
from urllib.parse import urlsplit,urlunsplit
from websockets.asyncio.client import connect

class DirectConnect(connect):
    # websockets 16.0: never follow redirects before sending the HA token.
    def process_redirect(self,exc):return exc

def websocket_url(base):
    p=urlsplit(str(base))
    if p.scheme not in ("http","https") or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise ValueError("Invalid HA origin")
    return urlunsplit(("wss" if p.scheme=="https" else "ws",p.netloc,p.path.rstrip("/")+"/api/websocket","",""))

def relevant(message,entities):
    if not isinstance(message,dict) or message.get("id")!=1 or message.get("type")!="event":return None
    event=message.get("event")
    if not isinstance(event,dict) or event.get("event_type")!="state_changed":return None
    data=event.get("data")
    if not isinstance(data,dict):return None
    entity=data.get("entity_id")
    return entity if isinstance(entity,str) and entity in entities else None

async def listen_once(url,token,entities,on_event,on_status=lambda _:None,connector=DirectConnect,ssl_context=None,on_message=None):
    # Suppress frame-level debug logs (auth payload includes token).
    logger=logging.getLogger("vacuum.ha_events.wire")
    logger.setLevel(logging.WARNING)
    async with connector(url,proxy=None,open_timeout=8,close_timeout=2,max_size=2*1024**2,max_queue=8,
                         ping_interval=20,ping_timeout=15,logger=logger,**({"ssl":ssl_context} if ssl_context and url.startswith("wss:") else {})) as ws:
        async def receive():
            return json.loads(await asyncio.wait_for(ws.recv(),timeout=10))
        msg=await receive()
        if not isinstance(msg,dict) or msg.get("type")!="auth_required":raise ValueError("Unexpected HA handshake")
        await ws.send(json.dumps({"type":"auth","access_token":token}))
        msg=await receive()
        if not isinstance(msg,dict) or msg.get("type")!="auth_ok":raise ValueError("HA websocket auth rejected")
        await ws.send(json.dumps({"id":1,"type":"subscribe_events","event_type":"state_changed"}))
        msg=await receive()
        if not isinstance(msg,dict) or msg.get("id")!=1 or msg.get("type")!="result" or msg.get("success") is not True:
            raise ValueError("HA subscription rejected")
        if on_message:      # v0.54: what the robot says by itself, through Vacuum's bridge
            await ws.send(json.dumps({"id":2,"type":"subscribe_events","event_type":"vacuum_bridge_message"}))
        on_status(True)
        async for raw in ws:
            msg=json.loads(raw)
            if on_message and isinstance(msg,dict) and msg.get("id")==2:
                event=msg.get("event") if msg.get("type")=="event" else None
                data=event.get("data") if isinstance(event,dict) else None
                if isinstance(data,dict) and isinstance(data.get("command"),str): on_message(data["command"],data.get("data"))
                continue
            entity=relevant(msg,entities)
            if entity:on_event(entity)

async def monitor(engine):
    p=engine.p
    delay=2
    while True:
        try:
            entities={v for v in (p.entity,p.battery_entity,p.station_entity,p.geometry_entity,p.map_entity,getattr(p,"job_entity",None)) if v}
            url=websocket_url(p.http.base_url)
            token=p.http.headers["Authorization"].removeprefix("Bearer ")
            def event(entity):
                if entity in (p.geometry_entity,p.map_entity):engine.last_map=float("-inf")
                engine.refresh_hint.set()
            def message(command,data):
                p.push(command,data)
                if command in ("onWorkState","reportStats","onEvt","onError"): engine.refresh_hint.set()
            await listen_once(url,token,entities,event,lambda status:setattr(engine,"ha_stream_connected",status),ssl_context=getattr(p,"ssl_context",None),on_message=message if await p.bridge() else None)
        except asyncio.CancelledError:raise
        except Exception as exc:
            # Only the exception type is logged: messages and frames may contain secrets or other HA entities.
            logging.getLogger("vacuum").warning("Home Assistant event stream unavailable: %s",type(exc).__name__)
        finally:
            was_connected=engine.ha_stream_connected
            engine.ha_stream_connected=False
        if was_connected:delay=2
        await asyncio.sleep(delay)
        delay=min(60,delay*2)
