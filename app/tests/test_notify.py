"""Delivery boundaries. These tests must never contact an external chat or broker."""
import json
import os
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator
from vacuum import webhook

H = {"X-Vacuum-Client": "1"}
URL = "/api/notifications"
TG = {"token":"123456:"+"A"*35, "chat":"12345678", "mode":"problems"}
MQ = {"host":"127.0.0.1", "port":1883, "topic":"vacuum/events", "tls":False, "mode":"all"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("VACUUM_CONFIG_FILE", str(tmp_path/"config"))
    monkeypatch.delenv("VACUUM_TELEGRAM", raising=False)
    monkeypatch.delenv("VACUUM_MQTT", raising=False)


def test_webhook_port(c):
    for url in ("https://localhost:bad/x", "https://localhost:65536", "https://localhost:0"):
        assert not webhook.valid(url)
        assert c.post("/api/webhook",headers=H,json={"url":url}).status_code==422


def test_channels(c):
    from vacuum.config import load_config, SECRET_KEYS
    from pathlib import Path
    assert c.get(URL).status_code == 200
    for channel,body in (("telegram",TG),("mqtt",MQ)):
        key="VACUUM_"+channel.upper()
        assert key in SECRET_KEYS
        path=URL+"/"+channel
        assert c.post(path,json=body).status_code==403
        assert c.post(path+"/test",headers=H).status_code==409
        r=c.post(path,headers=H,json=body)
        assert r.status_code==200 and r.json()["enabled"]
        assert TG["chat"] not in r.text and TG["token"] not in c.get(URL).text
        saved={}
        load_config(Path(os.environ["VACUUM_CONFIG_FILE"]),saved)
        assert json.loads(saved[key])["mode"]==body["mode"]
        assert not c.delete(path,headers=H).json()["enabled"]
        assert not os.environ.get(key)


def test_owner_only(tmp_path):
    for host,token,status in (("192.0.2.5","",403),("127.0.0.1","X"*25,401)):
        with TestClient(create_app(Simulator(),str(tmp_path/"data"),token=token,background=False),client=(host,3000)) as c:
            assert c.get(URL).status_code==status
            assert c.post(URL+"/telegram",headers=H,json=TG).status_code==status
            assert c.post(URL+"/mqtt/test",headers=H).status_code==status
            assert c.delete(URL+"/telegram",headers=H).status_code==status


@pytest.mark.parametrize("change",[
    {"host":"broker.example"},{"host":"broker/path"},{"topic":"vacuum/#"},{"topic":"+"},
    {"port":0},{"port":True},{"username":"me","password":"not-for-output"},
    {"tls":True,"password":"not-for-output"},{"mode":"unknown"}])
def test_bad_broker(c,change):
    res=c.post(URL+"/mqtt",headers=H,json={**MQ,**change})
    assert res.status_code==422 and "not-for-output" not in res.text
    assert not os.getenv("VACUUM_MQTT")


def test_bad_telegram(c):
    for change in ({"chat":"user"},{"token":"bad/secret"},{"url":"https://other.invalid"}):
        res=c.post(URL+"/telegram",headers=H,json={**TG,**change})
        assert res.status_code==422 and TG["token"] not in res.text and "bad/secret" not in res.text

@pytest.mark.parametrize("ack",[True,False])
def test_mqtt_requires_ack(c,ack):
    from mqtt_peer import broker
    with broker(ack) as (port,event):
        assert c.post(URL+"/mqtt",headers=H,json={**MQ,"port":port}).is_success
        result=c.post(URL+"/mqtt/test",headers=H).json()
        topic,packet=event.result(timeout=4)
        assert topic==MQ["topic"] and packet["kind"]=="test"
        assert result["ok"] is ack
    assert c.delete(URL+"/mqtt",headers=H).is_success


def test_store_event_loopback(c):
    from mqtt_peer import broker
    with broker() as (port,event):
        assert c.post(URL+"/mqtt",headers=H,json={**MQ,"port":port}).is_success
        emit=c.app.state.engine.db.event
        c.portal.call(emit,"login",{"name":"private"})
        c.portal.call(emit,"state",{"to":"cleaning","location":"private"})
        _,packet=event.result(timeout=6)
        assert packet["kind"]=="state" and packet["data"]=={"to":"cleaning"}
        assert "private" not in json.dumps(packet)
    assert c.delete(URL+"/mqtt",headers=H).is_success


def test_telegram_protocol(c,monkeypatch):
    from vacuum import notifications as n
    calls=[]
    class Transport:
        status=200
        def __init__(self,host,timeout):
            assert host=="api.telegram.org" and timeout<=10
        def request(self,method,path,data,headers):
            assert method=="POST" and path=="/bot"+TG["token"]+"/sendMessage"
            calls.append(json.loads(data))
        def getresponse(self):
            return self
        def read(self,n):
            return b'{"ok":true}'
        def close(self):
            pass
    monkeypatch.setattr(n.http.client,"HTTPSConnection",Transport)
    assert c.post(URL+"/telegram",headers=H,json=TG).is_success
    assert not calls
    channel=n.channels["telegram"]
    assert not channel.forward("state",{"to":"cleaning"})
    assert not channel.forward("login",{"status":"failed"})
    assert c.post(URL+"/telegram/test",headers=H).json()["ok"]
    assert calls==[{"chat_id":TG["chat"],"text":"Vacuum · Проверка"}]
    Transport.status=302
    response=c.post(URL+"/telegram/test",headers=H)
    assert not response.json()["ok"] and len(calls)==2
    assert TG["token"] not in response.text
    assert c.delete(URL+"/telegram",headers=H).is_success


def test_disabling_invalidates_backlog(c,monkeypatch):
    import threading
    from vacuum import notifications as n
    entered,release=threading.Event(),threading.Event()
    calls=[]
    def deliver(cfg,event):
        calls.append(event)
        entered.set()
        assert release.wait(5)
    channel=n.Channel("telegram",n.Telegram,deliver)
    monkeypatch.setitem(n.channels,"telegram",channel)
    assert c.post(URL+"/telegram",headers=H,json=TG).is_success
    try:
        assert channel.forward("connection",{"status":"offline","reason":"private"})
        assert entered.wait(3)
        assert channel.forward("connection",{"status":"online"})
        assert c.delete(URL+"/telegram",headers=H).is_success
        assert c.post(URL+"/telegram",headers=H,json=TG).is_success
    finally:
        release.set()
    channel.jobs.join()
    assert len(calls)==1 and "private" not in str(calls)
    assert channel.last is None
    assert c.delete(URL+"/telegram",headers=H).is_success
