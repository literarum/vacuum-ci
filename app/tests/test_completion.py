import io,json,hashlib,zipfile
import pytest
from test_mapstudio import post, plan, feature, H
from release_fetch import latest,download_and_prepare,version_tuple,RestrictedRedirect
from lan_discovery import candidate
from vacuum.advanced_workflow import Program,compile_program

def test_repeat_compile():
    spec=Program.model_validate({"name":"loop","blocks":[{"kind":"clean"},{"kind":"wait","seconds":5},{"kind":"repeat","previous":2,"times":3}]})
    steps=compile_program(spec)["steps"]
    assert [s["kind"] for s in steps]==["clean","wait"]*3

@pytest.mark.parametrize("blocks",[
    [{"kind":"clean"},{"kind":"repeat","previous":2,"times":2}],
    [{"kind":"clean","passes":3}]*2+[{"kind":"repeat","previous":2,"times":5}],
    [{"kind":"if_battery","at_least":50,"otherwise_skip":1},{"kind":"clean"},{"kind":"wait","seconds":3},{"kind":"repeat","previous":2,"times":3}],
    [{"kind":"clean"},{"kind":"wait","seconds":600},{"kind":"repeat","previous":2,"times":5}],
])
def test_repeat_reject(blocks):
    with pytest.raises(ValueError):Program.model_validate({"name":"bad","blocks":blocks})

def test_repeat_preview(c):
    result=c.post("/api/automation/programs/preview",headers=H,json={"name":"loop","blocks":[{"kind":"clean"},{"kind":"repeat","previous":1,"times":3}]})
    assert result.status_code==200 and len(result.json()["steps"])==3 and not result.json()["dispatch"]

def test_obstacle_candidates(c):
    grid=[[0]*12 for _ in range(10)]
    for i,j in [(3,3),(3,4),(4,3),(0,1),(0,2),(0,3),(6,8),(6,9),(7,8)]:grid[i][j]=1
    grid[7][9]=-1
    p=plan(feature(w=400,h=300))
    result=post(c,"/planning/obstacles",{"plan":p,"origin":[0,0],"cell_m":.2,"cells":grid}).json()
    assert len(result["candidates"])==1 and result["excluded_groups"]==2
    item=result["candidates"][0]
    assert item["feature"]["kind"]=="obstacle" and item["occupied_m2"]==pytest.approx(.12) and item["bounds_m2"]==pytest.approx(.16)
    assert not result["dispatch"] and not c.get("/api/history").json()["commands"]

def test_obstacle_existing_and_invalid(c):
    grid=[[0]*12 for _ in range(10)]
    for i,j in [(3,3),(3,4),(4,3)]:grid[i][j]=1
    p=plan(feature(),feature("ob",60,60,40,40,"obstacle"))
    b={"plan":p,"origin":[0,0],"cell_m":.2,"cells":grid}
    assert not post(c,"/planning/obstacles",b).json()["candidates"]
    assert post(c,"/planning/obstacles",{**b,"cells":[[0,1],[0]]}).status_code==422

class Client:
    def __init__(self,data):self.data=data;self.requests=[]
    def open(self,req,timeout):
        self.requests.append(req.full_url);return io.BytesIO(self.data)
def release_data(size=10):
    return {"tag_name":"v0.13.0","draft":False,"prerelease":False,"assets":[{"name":"Vacuum-v0.13.0.zip","size":size,"browser_download_url":"https://github.com/literarum/vacuum-ci/releases/download/v0.13.0/Vacuum-v0.13.0.zip"}]}
def test_release_metadata():
    data=release_data();result=latest(Client(json.dumps(data).encode()))
    assert version_tuple(result["tag"])>(0,12,0)
    data["assets"][0]["browser_download_url"]="https://example.org/x"
    with pytest.raises(ValueError):latest(Client(json.dumps(data).encode()))
def test_download_checked(tmp_path,monkeypatch):
    import update_manager
    root=tmp_path/"old";root.mkdir()
    data=b"archive bytes"
    rel=latest(Client(json.dumps(release_data(len(data))).encode()))
    called=[]
    def prepare(root,path,digest,copy_data):
        assert path.read_bytes()==data and copy_data
        called.append(True);return "stage"
    monkeypatch.setattr(update_manager,"prepare_update",prepare)
    with pytest.raises(ValueError):download_and_prepare(root,rel,"0"*64,Client(data))
    assert not called
    assert download_and_prepare(root,rel,hashlib.sha256(data).hexdigest(),Client(data))=="stage"
def test_redirect_block():
    from urllib.request import Request
    with pytest.raises(ValueError):
        RestrictedRedirect().redirect_request(Request("https://github.com"),None,302,"",{},"http://127.0.0.1/")
def test_lan_candidates():
    class Info:
        port=8123;name="Home Assistant"
        def parsed_addresses(self):return ["192.168.1.5","8.8.8.8","127.0.0.1","::1","224.0.0.251","garbage"]
    assert candidate(Info())==[{"address":"192.168.1.5","port":8123,"name":"Home Assistant"}]

def test_ha_event_socket():
    import asyncio
    from websockets.asyncio.server import serve
    from vacuum.ha_events import listen_once
    received=[];connected=[]
    async def exercise():
        async def handler(ws):
            await ws.send(json.dumps({"type":"auth_required"}))
            assert json.loads(await ws.recv())=={"type":"auth","access_token":"test-only"}
            await ws.send(json.dumps({"type":"auth_ok"}))
            assert json.loads(await ws.recv())=={"id":1,"type":"subscribe_events","event_type":"state_changed"}
            await ws.send(json.dumps({"id":1,"type":"result","success":True}))
            for entity in ["sensor.private","vacuum.deebot","sensor.map"]:
                await ws.send(json.dumps({"id":1,"type":"event","event":{"event_type":"state_changed","data":{"entity_id":entity}}}))
        async with serve(handler,"127.0.0.1",0) as server:
            port=server.sockets[0].getsockname()[1]
            await listen_once(f"ws://127.0.0.1:{port}/api/websocket","test-only",{"vacuum.deebot","sensor.map"},received.append,connected.append)
    asyncio.run(exercise())
    assert received==["vacuum.deebot","sensor.map"] and connected==[True]

def test_ha_url_and_filter():
    from vacuum.ha_events import websocket_url,relevant
    assert websocket_url("https://ha.example:8123")== "wss://ha.example:8123/api/websocket"
    with pytest.raises(ValueError):websocket_url("http://user:secret@ha.example")
    assert relevant({"id":2,"type":"event","event":{"event_type":"state_changed","data":{"entity_id":"vacuum.deebot"}}},{"vacuum.deebot"}) is None

def test_update_single_backslash_rejected(tmp_path):
    from update_manager import prepare_update
    root=tmp_path/"old";root.mkdir()
    archive=tmp_path/"archive.zip"
    with zipfile.ZipFile(archive,"w") as z:
        z.writestr("Vacuum/vacuum/x\\..\\evil.py","x")
    with pytest.raises(ValueError,match="Небезопасный путь в архиве"):
        prepare_update(root,archive,hashlib.sha256(archive.read_bytes()).hexdigest())

def test_coverage_detours(c):
    from shapely.geometry import LineString
    from vacuum.spatial import free_space
    from vacuum.mapstudio import Plan
    p=plan(feature(),feature("ob",150,100,90,100,"obstacle"))
    base={"plan":p,"perimeter":False}
    previous=post(c,"/planning/coverage",base).json()
    connected=post(c,"/planning/coverage",{**base,"connect_transits":True}).json()
    assert connected["connected_detours"]>0
    assert connected["reposition_count"]<previous["reposition_count"]
    assert connected["estimated_pct"]==pytest.approx(previous["estimated_pct"])
    center=free_space(Plan.model_validate(p))[2].buffer(-20.5)
    for group in connected["groups"]:
        prev=None
        for seg in group["segments"]:
            assert center.covers(LineString(seg["points"]))
            if prev is not None:assert seg["points"][0]==prev
            prev=seg["points"][-1]
