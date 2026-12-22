from datetime import datetime,timezone
from vacuum.automation import Rule,upcoming,tick
from test_mapstudio import H

def test_edit_disables_and_preserves_history(c):
    data={"name":"A","at":"09:00","action":"notify"}
    id=c.post("/api/automation/rules",json=data,headers=H).json()["id"]
    c.patch("/api/automation/rules/"+id,json={"enabled":True},headers=H)
    c.get("/api/state")
    now=datetime(2030,1,1,9,0,tzinfo=timezone.utc)
    c.portal.call(tick,c.app.state.engine,now)
    old=c.get("/api/automation/rules").json()["rules"][0]
    assert c.put("/api/automation/rules/"+id,json={"rule":{**data,"name":"B"},"revision":old["revision"]},headers=H).status_code==200
    r=c.get("/api/automation/rules").json()
    assert r["rules"][0]["name"]=="B" and not r["rules"][0]["enabled"]
    assert r["rules"][0]["last_day"]=="2030-01-01" and len(r["runs"])==1
    assert c.put("/api/automation/rules/"+id,json={"rule":data,"revision":old["revision"]},headers=H).status_code==409

def test_duplicate_disabled(c):
    data={"name":"A","at":"09:00","action":"start"}
    id=c.post("/api/automation/rules",json=data,headers=H).json()["id"]
    c.patch("/api/automation/rules/"+id,json={"enabled":True},headers=H)
    new=c.post("/api/automation/rules/"+id+"/duplicate",headers=H).json()["id"]
    r=next(r for r in c.get("/api/automation/rules").json()["rules"] if r["id"]==new)
    assert not r["enabled"] and r["last_day"] is None and "копия" in r["name"]
    assert not c.get("/api/history").json()["commands"]

def test_edit_refuses_enabled(c):
    data={"name":"A","at":"09:00"}
    id=c.post("/api/automation/rules",json=data,headers=H).json()["id"]
    r=c.get("/api/automation/rules").json()["rules"][0]
    assert c.put("/api/automation/rules/"+id,json={"rule":{**data,"enabled":True},"revision":r["revision"]},headers=H).status_code==422

def test_dst_upcoming():
    r=Rule(name="A",at="01:30",timezone="Europe/London")
    spring=upcoming(r,datetime(2026,3,28,12,tzinfo=timezone.utc))
    assert spring[0]["local"].startswith("2026-03-30")
    autumn=upcoming(r,datetime(2026,10,24,12,tzinfo=timezone.utc))
    assert autumn[0]["local"]=="2026-10-25T01:30:00+01:00"
    assert sum(x["local"].startswith("2026-10-25") for x in autumn)==1

def test_preview_read_only(c):
    r=c.post("/api/automation/preview",json={"name":"A","at":"09:00"},headers=H).json()
    assert len(r["upcoming"])==7 and r["dispatch"] is False
    assert not c.get("/api/history").json()["commands"]
