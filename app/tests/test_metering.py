import pytest

H={"X-Vacuum-Client":"1"}
URL="/api/metering"

def test_invalid_restored_metering_is_preserved(c):
    db=c.app.state.engine.db
    raw='[{"id":"../../commands","water_ml":2}]'
    c.portal.call(db.write,"INSERT OR REPLACE INTO metadata VALUES(?,?)",("metering.v1",raw))
    assert c.get(URL).status_code==409
    assert c.post(URL,headers=H,json={"energy_wh":2}).status_code==409
    assert c.portal.call(db.rows,"SELECT value FROM metadata WHERE key='metering.v1'")[0]["value"]==raw


def test_measurements(c):
    assert c.get(URL).json()["cycles_left"] is None
    for i,ml in enumerate([100,200,300]):
        r=c.post(URL,headers=H,json={"water_ml":ml,"remaining_ml":1050,"energy_wh":20,"detergent_ml":0})
        assert r.status_code==200
        assert r.json()["cycles_left"]==(5 if i==2 else None)
    assert r.json()["totals"]=={"water_ml":600,"energy_wh":60,"detergent_ml":0}
    assert c.post(URL,headers=H,json={"energy_wh":3}).json()["cycles_left"] is None
    assert c.get(URL).json()["totals"]["energy_wh"]==63
    key=r.json()["entries"][0]["id"]
    assert c.delete(URL+"/"+key,headers=H).json()["totals"]["water_ml"]==300
    assert c.delete(URL+"/"+key,headers=H).status_code==404

@pytest.mark.parametrize("bad",[{},{"energy_wh":True},{"water_ml":-1},{"remaining_ml":300},{"water_ml":300000},{"raw":"start"}])
def test_invalid_measurements(c,bad):
    assert c.post(URL,headers=H,json=bad).status_code==422
    assert c.get(URL).json()["entries"]==[]

def test_plugin_is_read_only(c):
    spec={"schema_version":1,"metric":"water_ml","operation":"mean","count":2}
    endpoint=URL+"/evaluate"
    for bad in ({"operation":"exec"},{"url":"https://example.invalid"},{"count":0},{"schema_version":2},{"metric":"password"}):
        assert c.post(endpoint,headers=H,json={**spec,**bad}).status_code==422
    assert c.post(endpoint,headers=H,json=spec).json()["value"] is None
    for body in ({"water_ml":100},{"water_ml":200},{"energy_wh":34},{"water_ml":0}):
        assert c.post(URL,headers=H,json=body).is_success
    before=c.get(URL).json()
    assert c.post(endpoint,headers=H,json=spec).json()=={"value":100,"samples":2,"unit":"мл"}
    assert before==c.get(URL).json()
    assert not c.get("/api/history").json()["commands"]

def test_measurements_require_login_and_csrf(tmp_path):
    from fastapi.testclient import TestClient
    from vacuum.app import create_app
    from vacuum.providers import Simulator
    token="test-only-local-owner"
    with TestClient(create_app(Simulator(),str(tmp_path/"meter.db"),token=token,background=False)) as client:
        assert client.get(URL).status_code==401
        assert client.post(URL,headers=H,json={"water_ml":1}).status_code==401
        assert client.post(URL+"/evaluate",headers=H,json={}).status_code==401
        assert client.post("/api/login",headers=H,json={"token":token}).is_success
        assert client.post(URL,json={"water_ml":1}).status_code==403
        assert client.get(URL).json()["entries"]==[]


def test_restart_and_sample_window(tmp_path):
    from fastapi.testclient import TestClient
    from vacuum.app import create_app
    from vacuum.providers import Simulator
    db=str(tmp_path/"meter.db")
    with TestClient(create_app(Simulator(),db,token="",background=False)) as client:
        for ml in [990]*5+[100]*5+[200]*5:
            assert client.post(URL,headers=H,json={"water_ml":ml,"remaining_ml":750}).is_success
    with TestClient(create_app(Simulator(),db,token="",background=False)) as client:
        data=client.get(URL).json()
        assert len(data["entries"])==15 and data["sample_count"]==10
        assert data["cycles_left"]==5 and data["totals"]["energy_wh"] is None
