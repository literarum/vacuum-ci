import io
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator, HomeAssistant
from PIL import Image
import httpx

H={"X-Vacuum-Client":"1"}
URL="/api/map-studio"
def feature(id="a",x=0,y=0,w=400,h=300,kind="room"):
    return {"id":id,"name":id,"kind":kind,"points":[[x,y],[x+w,y],[x+w,y+h],[x,y+h]]}
def plan(*features,scale=.01,**kw):
    return {"name":"Home","floor":"1","meters_per_unit":scale,"features":list(features),**kw}
@pytest.fixture
def c(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"maps.db"),token="",background=False)) as client:
        yield client
def post(c,path,data): return c.post(URL+path,json=data,headers=H)
def test_measurement(c):
    r=post(c,"/measure",plan(feature())).json()
    assert r["total_room_area_m2"]==pytest.approx(12)
    assert r["features"][0]["length_m"]==pytest.approx(14)
    assert r["features"][0]["edges_m"]==pytest.approx([4,3,4,3])
    assert r["features"][0]["width_m"]==4
def test_uncalibrated(c):
    r=post(c,"/measure",plan(feature(),scale=None)).json()
    assert r["total_room_area_m2"] is None and r["features"][0]["length_m"] is None
def test_calibration(c):
    assert post(c,"/calibrate",{"a":[0,0],"b":[300,400],"meters":5}).json()["meters_per_unit"]==.01
    assert post(c,"/calibrate",{"a":[0,0],"b":[0,0],"meters":5}).status_code==422
def test_geometry_rejects_self_intersection(c):
    f=feature();f["points"]=[[0,0],[10,10],[0,10],[10,0]]
    assert post(c,"/plans",plan(f)).status_code==422
def test_geometry_rejects_overlap(c):
    assert post(c,"/plans",plan(feature(),feature("b",100))).status_code==422
    assert post(c,"/plans",plan(feature(),feature("b",400))).status_code==200
def test_furniture_overlap_allowed(c):
    r=post(c,"/measure",plan(feature(),feature("sofa",100,100,100,80,"furniture"))).json()
    assert r["total_room_area_m2"]==pytest.approx(12) and r["room_count"]==1
    assert r["features"][1]["area_m2"]==pytest.approx(.8)
def test_wall_length(c):
    r=post(c,"/measure",plan({"id":"w","name":"Wall","kind":"wall","points":[[0,0],[300,400]]})).json()
    assert r["features"][0]["length_m"]==5 and r["features"][0]["area_m2"] is None
def test_invalid_coordinates(c):
    for points in ([[0,0],[0,0],[1,1]],[[0,0],[100001,0],[0,1]],[[0,0],[1,0]]):
        f=feature();f["points"]=points
        assert post(c,"/measure",plan(f)).status_code==422
def test_duplicate_ids(c):
    assert post(c,"/measure",plan(feature(),feature("a",400))).status_code==422
def test_split_merge(c):
    p=plan(feature())
    split=post(c,"/geometry",{"operation":"split","plan":p,"ids":["a"],"line":[[200,-10],[200,310]]})
    assert split.status_code==200,split.text
    v=split.json()
    assert v["metrics"]["room_count"]==2 and v["metrics"]["total_room_area_m2"]==pytest.approx(12)
    merged=post(c,"/geometry",{"operation":"merge","plan":v["plan"],"ids":[f["id"] for f in v["plan"]["features"]]})
    assert merged.status_code==200 and merged.json()["metrics"]["total_room_area_m2"]==pytest.approx(12)
def test_bad_split_merge(c):
    assert post(c,"/geometry",{"operation":"split","plan":plan(feature()),"ids":["a"],"line":[[200,100],[200,200]]}).status_code==422
    assert post(c,"/geometry",{"operation":"merge","plan":plan(feature(),feature("b",500)),"ids":["a","b"]}).status_code==422
def test_save_conflict_restore(c):
    r=post(c,"/plans",plan(feature())).json();id=r["id"]
    assert r["revision"]==1
    updated=plan(feature(),feature("b",400))
    assert c.put(URL+"/plans/"+id,json={"revision":1,"plan":updated},headers=H).json()["revision"]==2
    assert c.put(URL+"/plans/"+id,json={"revision":1,"plan":updated},headers=H).status_code==409
    assert c.get(URL+"/plans/"+id+"/versions/1").json()["metrics"]["room_count"]==1
    restored=post(c,"/plans/"+id+"/restore",{"revision":2,"version":1}).json()
    assert restored["revision"]==3 and restored["metrics"]["room_count"]==1
    assert len(c.get(URL+"/plans/"+id+"/versions").json())==3
def test_capture_independent_stable_ids(c):
    a=post(c,"/capture",{"name":"One"}).json()
    b=post(c,"/capture",{"name":"Two"}).json()
    assert a["id"]!=b["id"] and a["plan"]["features"]==b["plan"]["features"]
    assert a["metrics"]["calibrated"] and a["plan"]["meters_per_unit"]==.02   # v0.54: the scale comes from the robot
    assert not c.get("/api/history").json()["commands"]
    assert post(c,"/refresh-source",{}).json()["physical_rescan"] is False
    assert len(c.get(URL+"/plans").json())==2
def test_persistence(tmp_path):
    path=str(tmp_path/"m.db")
    with TestClient(create_app(Simulator(),path,token="",background=False)) as c:
        id=post(c,"/plans",plan(feature())).json()["id"]
    with TestClient(create_app(Simulator(),path,token="",background=False)) as c:
        assert c.get(URL+"/plans/"+id).json()["metrics"]["total_room_area_m2"]==pytest.approx(12)
def test_protected_map(c,tmp_path):
    assert c.post(URL+"/plans",json=plan(feature())).status_code==403
    with TestClient(create_app(Simulator(),str(tmp_path/"auth.db"),token="a-long-secret-token",background=False)) as other:
        assert other.get(URL+"/plans").status_code==401
        assert post(other,"/plans",plan(feature())).status_code==401
def test_reference(c):
    buf=io.BytesIO();Image.new("RGB",(120,80),"white").save(buf,format="PNG")
    r=c.post(URL+"/references",content=buf.getvalue(),headers={**H,"Content-Type":"image/png"})
    assert r.status_code==200,r.text
    d=r.json();assert d["width"]==120 and d["height"]==80
    ref=c.get(URL+"/references/"+d["id"])
    assert ref.headers["content-type"]=="image/png" and "sandbox" in ref.headers["content-security-policy"]
    assert post(c,"/plans",plan(reference_id=d["id"])).status_code==200
    assert post(c,"/plans",plan(reference_id="a"*64)).status_code==422
    assert c.post(URL+"/references",content=b"not image",headers={**H,"Content-Type":"image/png"}).status_code==422
    assert c.post(URL+"/references",content=b"<svg/>",headers={**H,"Content-Type":"image/svg+xml"}).status_code==415
def test_ha_geometry_capture(tmp_path,monkeypatch):
    monkeypatch.setenv("HA_TOKEN","fake-test-token")
    monkeypatch.setenv("HA_GEOMETRY_ENTITY","sensor.my_geometry")
    monkeypatch.setenv("HA_MAP_ENTITY","")
    ha=HomeAssistant()
    def mock(req):
        assert req.url.path=="/api/states/sensor.my_geometry"
        return httpx.Response(200,json={"state":"1","attributes":{"schema_version":2,"active_map_id":"mid1","rooms":[{"id":1,"name":"Kitchen","coordinates":[[0,0],[400,0],[400,300],[0,300],[0,0]]}]}})
    import asyncio
    asyncio.run(ha.http.aclose());ha.http=httpx.AsyncClient(base_url="http://ha",transport=httpx.MockTransport(mock))
    with TestClient(create_app(ha,str(tmp_path/"ha.db"),token="a-long-secret-token",background=False)) as c:
        c.post("/api/login",json={"token":"a-long-secret-token"},headers=H)
        r=post(c,"/capture",{"name":"Captured"})
        assert r.status_code==200,r.text
        assert r.json()["plan"]["source_frame"].startswith("ha:") and r.json()["metrics"]["room_count"]==1
        assert r.json()["metrics"]["calibrated"] and r.json()["plan"]["meters_per_unit"]==.001   # robot millimetres
def test_ha_image_capture(tmp_path,monkeypatch):
    monkeypatch.setenv("HA_TOKEN","fake-test-token")
    monkeypatch.setenv("HA_GEOMETRY_ENTITY","")
    monkeypatch.setenv("HA_MAP_ENTITY","image.my_map")
    ha=HomeAssistant()
    def mock(req):
        assert req.url.path=="/api/image_proxy/image.my_map"
        return httpx.Response(200,content=b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-10 -20 400 300"><path d="M0 0L10 10"/></svg>',headers={"Content-Type":"image/svg+xml"})
    import asyncio
    asyncio.run(ha.http.aclose());ha.http=httpx.AsyncClient(base_url="http://ha",transport=httpx.MockTransport(mock))
    with TestClient(create_app(ha,str(tmp_path/"ha.db"),token="a-long-secret-token",background=False)) as c:
        c.post("/api/login",json={"token":"a-long-secret-token"},headers=H)
        r=post(c,"/capture",{"name":"Image"})
        assert r.status_code==200,r.text
        ref=r.json()["plan"]["reference_id"]
        assert c.get(URL+"/references/"+ref+"/info").json()=={"width":400,"height":300}
        assert c.get(URL+"/references/"+ref).headers["content-security-policy"]=="sandbox; default-src 'none'"

def test_capture_image_explicit_fallback(tmp_path,monkeypatch):
    monkeypatch.setenv("HA_TOKEN","fake-test-token")
    monkeypatch.setenv("HA_GEOMETRY_ENTITY","sensor.my_geometry")
    monkeypatch.setenv("HA_MAP_ENTITY","image.my_map")
    ha=HomeAssistant()
    def mock(req):
        if req.url.path.startswith("/api/states/"):
            return httpx.Response(200,json={"state":"unavailable","attributes":{}})
        return httpx.Response(200,content=b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"/>',headers={"Content-Type":"image/svg+xml"})
    import asyncio
    asyncio.run(ha.http.aclose());ha.http=httpx.AsyncClient(base_url="http://ha",transport=httpx.MockTransport(mock))
    with TestClient(create_app(ha,str(tmp_path/"ha.db"),token="a-long-secret-token",background=False)) as c:
        c.post("/api/login",json={"token":"a-long-secret-token"},headers=H)
        assert post(c,"/capture",{"name":"Geometry"}).status_code==502
        assert post(c,"/capture",{"name":"Raster","mode":"image"}).status_code==200
        assert len(c.get(URL+"/plans").json())==1
def test_capture_rooms_only(tmp_path):
    class RoomsOnly(Simulator):
        async def map(self): return {"kind":"rooms","rooms":[{"id":"a","name":"A"}],"revision":"1"}
    with TestClient(create_app(RoomsOnly(),str(tmp_path/"db"),token="",background=False)) as c:
        assert post(c,"/capture",{"name":"Rooms"}).status_code==409
        assert c.get(URL+"/plans").json()==[]
def test_reject_duplicate_merge_ids(c):
    assert post(c,"/geometry",{"operation":"merge","plan":plan(feature()),"ids":["a","a"]}).status_code==422
def test_reject_hole_merge(c):
    # Four non-overlapping rectangles form a ring; holes are not silently dropped.
    p=plan(feature("top",0,0,300,100),feature("left",0,100,100,100),
           feature("right",200,100,100,100),feature("bottom",0,200,300,100))
    assert post(c,"/geometry",{"operation":"merge","plan":p,"ids":["top","left","right","bottom"]}).status_code==422
def test_reference_upload_limit(c):
    assert c.post(URL+"/references",content=b"x"*5_000_001,headers={**H,"Content-Type":"image/png"}).status_code==413
def test_invalid_calibration_scale(c):
    assert post(c,"/calibrate",{"a":[0,0],"b":[.001,0],"meters":1000}).status_code==422
