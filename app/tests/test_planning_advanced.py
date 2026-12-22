import json,time,asyncio,pytest
from fastapi.testclient import TestClient
from shapely.geometry import LineString
from vacuum.app import create_app
from vacuum.mapstudio import Plan
from vacuum.spatial import free_space
from vacuum.providers import Simulator
from test_mapstudio import post, plan, feature, H

def coverage(c,p,**kw):
    return post(c,"/planning/coverage",{"plan":p,**kw})

def test_coverage_obstacle_and_perimeter(c):
    p=plan(feature(),feature("ob",150,100,90,100,"obstacle"))
    result=coverage(c,p,passes=2).json()
    assert result["dispatch"] is False and 0<result["estimated_pct"]<=100
    assert result["target_m2"]==pytest.approx(11.1)
    center=free_space(Plan.model_validate(p))[2].buffer(-20.5)
    for group in result["groups"]:
        prev=None
        for seg in group["segments"]:
            assert center.covers(LineString(seg["points"]))
            if prev is not None: assert seg["points"][0]==prev
            prev=seg["points"][-1]
    assert {s["pass"] for g in result["groups"] for s in g["segments"]}=={1,2}
    assert any(s["kind"]=="perimeter" for g in result["groups"] for s in g["segments"])
    assert not c.get("/api/history").json()["commands"]

def test_disconnected_and_selection(c):
    p=plan(feature(),feature("b",600))
    result=coverage(c,p).json()
    assert result["reposition_count"]>=1
    assert coverage(c,p,room_ids=["a"]).json()["target_m2"]==pytest.approx(12)
    assert coverage(c,p,room_ids=["missing"]).status_code==422

def test_missed_trace(c):
    p=plan(feature())
    kwargs={"target":"missed","previous_trace":[[[50,150],[75,150],[100,150]],[[300,150],[325,150]]]}
    assert coverage(c,p,**kwargs).status_code==422
    r=coverage(c,p,trace_confirmed=True,**kwargs).json()
    assert 0<r["previous_covered_m2"]<.5
    assert r["target_m2"]+r["previous_covered_m2"]==pytest.approx(12)

def test_invalid_or_unreachable(c):
    assert coverage(c,plan(feature(),scale=None)).status_code==422
    assert coverage(c,plan(feature()),spacing_m=.4).status_code==422
    r=coverage(c,plan(feature(w=10,h=10))).json()
    assert r["groups"]==[] and r["estimated_pct"]==0

def test_explore_standoff(c):
    grid=[[1]*9]+[[1,0,0,0,0,0,-1,-1,1] for _ in range(7)]+[[1]*9]
    b={"plan":plan(feature()),"origin":[0,0],"cell_m":.2,"cells":grid,"start":[4,3]}
    r=post(c,"/planning/explore",b).json()
    assert r["dispatch"] is False and r["candidates"]
    assert r["candidates"][0]["standoff_m"]>=.2
    assert post(c,"/planning/explore",{**b,"start":[4,5]}).status_code==422

def test_explore_disconnected(c):
    grid=[[1]*11]+[[1,0,0,0,1,0,0,0,-1,-1,1] for _ in range(7)]+[[1]*11]
    b={"plan":plan(feature()),"origin":[0,0],"cell_m":.2,"cells":grid,"start":[4,2]}
    assert post(c,"/planning/explore",b).json()["candidates"]==[]

BASE="/api/automation/programs"
def test_program_branch_wait_execution(c):
    spec={"name":"conditional","blocks":[{"kind":"if_battery","at_least":95,"otherwise_skip":1},
        {"kind":"clean","mode":2,"passes":2},{"kind":"wait","seconds":2},{"kind":"clean","rooms":["kitchen"],"mode":1,"passes":1}]}
    preview=c.post(BASE+"/preview",headers=H,json=spec).json()
    assert preview["steps"][0]["target"]==3 and preview["dispatch"] is False
    id=c.post(BASE,headers=H,json=spec).json()["id"]
    launch=c.post(BASE+"/"+id+"/start",headers=H,json={"key":"advanced-test"})
    assert launch.status_code==200,launch.text
    assert c.post(BASE+"/"+id+"/start",headers=H,json={"key":"advanced-test"}).json()==launch.json()
    e=c.app.state.engine
    async def tick():
        await e.refresh(force=True);await e.workflows.tick_locked()
    c.portal.call(tick)
    assert c.portal.call(e.workflows.active)["step"]==3
    c.portal.call(tick)
    assert c.portal.call(e.workflows.active)["deadline"] is not None and not c.portal.call(e.db.rows,"SELECT * FROM commands")
    c.portal.call(lambda:e.db.write("UPDATE workflow_runs SET deadline=?",(time.monotonic()-1,)))
    c.portal.call(tick);c.portal.call(tick)
    assert len(c.portal.call(e.db.rows,"SELECT * FROM commands"))==1
    e.p.last-=60
    c.portal.call(tick)
    assert c.portal.call(e.workflows.runs)[0]["status"]=="completed"

def test_program_validation(c):
    spec={"name":"bad","blocks":[{"kind":"clean"},{"kind":"skip","count":2}]}
    assert c.post(BASE+"/preview",headers=H,json=spec).status_code==422
    assert c.post(BASE,headers=H,json={"name":"no clean","blocks":[{"kind":"wait","seconds":4}]}).status_code==422
    assert c.post(BASE,json={"name":"x","blocks":[{"kind":"clean"}]}).status_code==403

def test_advanced_runs_on_a_real_robot(tmp_path):
    """v0.48: multi-step programs are no longer simulator-only."""
    class Real(Simulator): name="home_assistant"
    with TestClient(create_app(Real(),str(tmp_path/"db"),token="1234567890123456",background=False)) as c:
        assert c.get("/api/state/stream").status_code==401
        assert c.post("/api/login",headers=H,json={"token":"1234567890123456"}).status_code==200
        id=c.post(BASE,headers=H,json={"name":"x","blocks":[{"kind":"clean"}]}).json()["id"]
        r=c.post(BASE+"/"+id+"/start",headers=H,json={"key":"advanced-test"})
        assert r.status_code==200 and r.json()["status"]=="queued", r.text

def test_stream_and_discovery(c):
    state=c.get("/api/state").json()
    stream=c.get("/api/state/stream")
    assert stream.status_code==200 and "text/event-stream" in stream.headers["content-type"]
    row=json.loads(stream.text.split("data: ",1)[1])
    assert row["state"]==state["state"]
    result=c.get("/api/system/devices").json()
    assert result["read_only"] and result["devices"][0]["selected"]

def test_ha_discovery_and_raw_position(tmp_path,monkeypatch):
    import httpx
    from vacuum.providers import HomeAssistant
    monkeypatch.setenv("HA_TOKEN","fake-test-token")
    monkeypatch.setenv("HA_GEOMETRY_ENTITY","sensor.geometry")
    monkeypatch.setenv("HA_MAP_ENTITY","")
    monkeypatch.setenv("HA_ENTITY","vacuum.deebot")
    ha=HomeAssistant()
    async def close(): await ha.http.aclose()
    asyncio.run(close())
    def mock(req):
        assert req.method=="GET"
        if req.url.path=="/api/states":
            return httpx.Response(200,json=[{"entity_id":"vacuum.deebot","attributes":{"friendly_name":"T30C","secret":"not returned"}},{"entity_id":"sensor.private","attributes":{}}])
        if req.url.path=="/api/states/vacuum.deebot":
            return httpx.Response(200,json={"state":"docked","attributes":{"battery_level":85}})
        if req.url.path=="/api/states/sensor.geometry":
            return httpx.Response(200,json={"state":"1","attributes":{"schema_version":2,"active_map_id":"1","rooms":[{"id":"a","name":"A","coordinates":[[0,0],[400,0],[400,300],[0,300]]}],"positions":[{"type":"deebot","x":100,"y":80},{"type":"charger","x":10,"y":20}]}})
        raise AssertionError(req.url.path)
    ha.http=httpx.AsyncClient(base_url="http://ha",transport=httpx.MockTransport(mock))
    with TestClient(create_app(ha,str(tmp_path/"db"),token="1234567890123456",background=False)) as c:
        c.post("/api/login",headers=H,json={"token":"1234567890123456"})
        d=c.get("/api/system/devices").json()
        assert d["devices"]==[{"id":"vacuum.deebot","name":"T30C","selected":True}]
        c.get("/api/state")
        m=c.get("/api/map").json()
        assert m["raw_positions"]=={"deebot":[100,80],"charger":[10,20]} and m["position_frame"]=="raw_unverified"
        assert not c.get("/api/history").json()["commands"]
