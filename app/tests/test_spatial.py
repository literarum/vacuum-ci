import math
import pytest
from test_mapstudio import post, plan, feature, URL
from vacuum.providers import decode_ha_trace

def call(c,op,**data): return post(c,"/spatial/"+op,data)
def test_catalog(c):
    r=c.get(URL+"/spatial/catalog"); assert r.status_code==200 and len(r.json())==10
def test_no_scale(c):
    assert call(c,"analyze",plan=plan(feature(),scale=None)).status_code==422
def test_cad_snap(c):
    a=feature();b=feature("b",402)
    r=call(c,"cad",plan=plan(a,b),id="b",operation="snap",tolerance_m=.03)
    assert r.status_code==200,r.text
    assert r.json()["plan"]["features"][1]["points"][0][0]==400
def test_cad_ortho(c):
    a=feature();a["points"]=[[0,0],[400,2],[402,300],[0,300]]
    r=call(c,"cad",plan=plan(a),id="a",operation="orthogonal",tolerance_m=.04)
    assert r.status_code==200,r.text
    pts=r.json()["plan"]["features"][0]["points"]
    assert pts[0][1]==pts[1][1] and pts[1][0]==pts[2][0]
def wall():
    return {"id":"w","kind":"wall","name":"Стена","points":[[200,0],[200,300]]}
def test_wall_door(c):
    r=call(c,"cad",plan=plan(feature(),wall()),id="w",operation="wall",thickness_m=.2,height_m=3)
    p=r.json()["plan"]
    assert p["features"][1]["thickness_m"]==.2
    r=call(c,"cad",plan=p,id="w",operation="door",width_m=.8)
    assert r.status_code==200
    q=r.json()["plan"]
    assert math.dist(*q["features"][-1]["points"])==pytest.approx(80)
    assert call(c,"cad",plan=q,id="w",operation="door",width_m=.8).status_code==422
    assert call(c,"cad",plan=q,id="w",operation="door",width_m=.8,fraction=0).status_code==422
def test_room_height_and_persistence(c):
    r=call(c,"cad",plan=plan(feature()),id="a",operation="room_height",height_m=3)
    a=post(c,"/plans",r.json()["plan"]).json()
    assert c.get(URL+"/plans/"+a["id"]).json()["plan"]["features"][0]["height_m"]==3
def base_rooms(): return [feature("a",0,0,100,100),feature("b",200,0,100,100),feature("c",0,200,100,100)]
def moved(f):
    # Rotate +90, scale by 2 and translate.
    return {**f,"points":[[1000-2*y,800+2*x] for x,y in f["points"]]}
def test_align_and_add(c):
    old=base_rooms()
    scan=[moved(f) for f in old+[feature("d",200,200,100,100)]]
    r=call(c,"align",base=plan(*old),scan=plan(*scan,scale=.005))
    assert r.status_code==200,r.text
    d=r.json()
    assert d["scale_ratio"]==pytest.approx(.5) and d["rotation_deg"]==pytest.approx(-90)
    assert d["max_error_m"]<1e-7 and len(d["additions"])==1 and d["additions"][0]["name"]=="d"
    assert all(x["iou"]==pytest.approx(1) for x in d["changes"])
def test_manual_alignment(c):
    old=base_rooms();scan=[moved(f) for f in old]
    r=call(c,"align",base=plan(*old),scan=plan(*scan,scale=.005),anchors=[[[1000,800],[0,0]],[[1000,1000],[100,0]],[[800,800],[0,100]]])
    assert r.status_code==200 and r.json()["mode"]=="manual"
def test_alignment_rejects_bad_anchors(c):
    old=plan(*base_rooms())
    for anchors in ([[[0,0],[0,0]],[[1,1],[1,1]],[[2,2],[2,2]]],[[[0,0],[0,0]],[[100,0],[100,0]],[[0,100],[200,200]]]):
        assert call(c,"align",base=old,scan=old,anchors=anchors,max_error_m=.01).status_code==422
    assert call(c,"align",base=old,scan={**old,"floor":"2"}).status_code==422
    assert call(c,"align",base=old,scan=plan(*base_rooms(),scale=.02)).status_code==422
def test_alignment_rejects_ambiguous_names(c):
    old=base_rooms();old[0]["name"]=old[1]["name"]="same"
    assert call(c,"align",base=plan(*old),scan=plan(*old)).status_code==422
def test_coverage_no_route(c):
    r=call(c,"analyze",plan=plan(feature())).json()
    assert r["free_m2"]==pytest.approx(12) and r["covered_m2"] is None
    assert r["center_m2"]==pytest.approx(3.65*2.65)
def test_coverage_overlap_furniture(c):
    a=feature("f",50,50,100,100,"furniture")
    b=feature("o",100,50,100,100,"obstacle")
    r=call(c,"analyze",plan=plan(feature(),a,b)).json()
    assert r["blocked_m2"]==pytest.approx(1.5)
    assert r["free_m2"]==pytest.approx(10.5)
def test_clearance_bound(c):
    a={**feature("f",50,50,100,100,"furniture"),"height_m":.8,"clearance_m":.6}
    r=call(c,"analyze",plan=plan(feature(),a,feature("o",100,50,100,100,"obstacle"))).json()
    assert r["optimistic_clearance_extra_m2"]==pytest.approx(.5)
    assert r["blocked_m2"]==pytest.approx(1.5) and r["warnings"]
def test_bad_clearance(c):
    a={**feature("f",50,50,100,100,"furniture"),"height_m":.2,"clearance_m":.6}
    assert post(c,"/measure",plan(feature(),a)).status_code==422
def test_door_passability(c):
    q=plan(feature(),wall())
    r=call(c,"analyze",plan=q,start=[100,100]).json()
    assert r["components"]==2
    q=call(c,"cad",plan=q,id="w",operation="door",width_m=.8).json()["plan"]
    r=call(c,"analyze",plan=q,start=[100,100]).json()
    assert r["components"]==1 and r["reachable_m2"]==pytest.approx(r["center_m2"])
    r=call(c,"analyze",plan=q,robot_diameter_m=.9).json()
    assert r["components"]==2
def test_trace_gap_and_heat(c):
    r=call(c,"analyze",plan=plan(feature()),trace=[[[30,50],[80,50],[300,50]],[[50,200],[100,200]]],trace_source="recorded").json()
    assert r["gaps"]==1 and r["segments_used"]==2 and r["path_length_m"]==pytest.approx(1)
    assert .2<r["covered_m2"]<.5 and r["heat"]
    assert r["coverage"] and r["uncovered"]
def test_trace_provenance_and_limits(c):
    assert call(c,"analyze",plan=plan(feature()),trace=[[[1,1],[2,2]]]).status_code==422
    assert call(c,"analyze",plan=plan(feature()),trace=[[[1,1]]*4001],trace_source="manual").status_code==422
def test_trace_parser():
    assert decode_ha_trace("M10 20h5v-2m20 30l-1 2")==[[[10,20],[15,20],[15,18]],[[35,48],[34,50]]]
    for bad in ("M1 2C3 4 5 6 7 8","h2","M1 2M2 3","M1 2m3","M9999999999 2"):
        assert decode_ha_trace(bad)==[]
def test_spatial_never_sends_commands(c):
    call(c,"analyze",plan=plan(feature()))
    call(c,"align",base=plan(*base_rooms()),scan=plan(*base_rooms()))
    assert not c.get("/api/history").json()["commands"]

def test_cloud_comparison(c):
    old=base_rooms(); scan=[moved(f) for f in old]
    r=call(c,"cloud-compare",alignment={"base":plan(*old),"scan":plan(*scan,scale=.005)},
           base_points=[[0,0],[100,0],[300,300]],scan_points=[[1000,800],[1000,1000],[200,1600]],tolerance_m=.05)
    assert r.status_code==200,r.text
    q=r.json()
    assert len(q["old_unmatched"])==1 and len(q["new_unmatched"])==1
    assert q["new_unmatched"][0]==pytest.approx([400,400])
def test_frontier_candidates(c):
    q=plan(feature())
    r=call(c,"frontiers",plan=q,origin=[0,0],cell_m=.2,cells=[[0,0,-1],[0,1,-1],[1,1,0]],start=[0,0])
    assert r.status_code==200,r.text
    d=r.json()
    assert len(d["groups"])==1 and d["groups"][0]["points"]==[[30,10]]
    assert d["free_cells"]==3 and d["unknown_cells"]==2
    assert call(c,"frontiers",plan=q,origin=[0,0],cell_m=.2,cells=[[0,0],[0]]).status_code==422
    assert call(c,"frontiers",plan=q,origin=[0,0],cell_m=.2,cells=[[0,1]],start=[0,1]).status_code==422
def test_ha_trace_integration(monkeypatch):
    import httpx, asyncio
    from vacuum.providers import HomeAssistant
    monkeypatch.setenv("HA_TOKEN","dummy")
    monkeypatch.setenv("HA_GEOMETRY_ENTITY","sensor.geometry")
    monkeypatch.setenv("HA_MAP_ENTITY","")
    ha=HomeAssistant()
    async def scenario():
        await ha.http.aclose()
        ha.http=httpx.AsyncClient(base_url="http://example.test",transport=httpx.MockTransport(lambda req:httpx.Response(200,json={"state":"1","attributes":{"schema_version":2,"active_map_id":"floor","rooms":[{"id":1,"name":"A","coordinates":[[0,0],[100,0],[100,100],[0,100]]}],"trace_path":"M1 2h3m10 20v2","trace_transform":"scale(0.2 -0.2)","trace_complete":False}})))
        try:
            r=await ha.map()
            assert r["trace"]==[[[1,2],[4,2]],[[14,22],[14,24]]]
            assert not r["trace_complete"] and r["trace_frame"]=="raw_unverified"
        finally: await ha.close()
    asyncio.run(scenario())
