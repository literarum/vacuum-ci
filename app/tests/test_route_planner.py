import pytest
from test_mapstudio import post, plan, feature

def route(c,p,start,goal,**kwargs):
    return post(c,"/spatial/route-plan",{"plan":p,"start":start,"goal":goal,**kwargs})

def test_direct(c):
    r=route(c,plan(feature()),[50,50],[350,50]).json()
    assert r["found"] and r["points"]==[[50,50],[350,50]]
    assert r["length_m"]==pytest.approx(3) and r["dispatch"] is False

def test_detour_and_independent_validation(c):
    p=plan(feature(),feature("ob",160,100,80,100,"obstacle"))
    r=route(c,p,[50,150],[350,150]).json()
    assert r["found"] and len(r["points"])>2 and r["length_m"]>3
    check=post(c,"/spatial/route-preview",{"plan":p,"points":r["points"]}).json()
    assert check["all_clear"] and check["length_m"]==pytest.approx(r["length_m"])
    assert not c.get("/api/history").json()["commands"]

def test_disconnected(c):
    r=route(c,plan(feature(),feature("b",500)),[50,50],[550,50]).json()
    assert not r["found"] and not r["points"]

def test_obstacle_goal(c):
    p=plan(feature(),feature("ob",160,100,80,100,"obstacle"))
    assert not route(c,p,[50,50],[200,150]).json()["found"]

def test_clearance(c):
    p=plan(feature(),feature("ob",170,0,60,275,"obstacle"))
    assert not route(c,p,[50,150],[350,150]).json()["found"]
    r=route(c,p,[50,150],[350,150],diameter_m=.12,margin_m=.01).json()
    assert r["found"]

def test_invalid(c):
    assert route(c,plan(feature(),scale=None),[50,50],[100,100]).status_code==422
    assert route(c,plan(feature()),[50,50],[50,50]).status_code==422
    assert route(c,plan(feature()),[50,50],[100,100],diameter_m=2,margin_m=.1).status_code==422
