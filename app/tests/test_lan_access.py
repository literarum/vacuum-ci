"""Vacuum on other devices in the same network (v0.34): QR code, pairing code, its safety rules."""
import hashlib, socket
import httpx, pytest
from fastapi.testclient import TestClient
from vacuum import qr, lan
from vacuum.app import create_app
from vacuum.providers import Simulator

H={"x-vacuum-client":"1"}

@pytest.fixture(autouse=True)
def isolated(tmp_path,monkeypatch):
    for k in ("VACUUM_LAN","VACUUM_LAN_PORT","VACUUM_TOKEN"): monkeypatch.delenv(k,raising=False)
    monkeypatch.setenv("VACUUM_CONFIG_FILE",str(tmp_path/".env"))
    monkeypatch.setenv("VACUUM_LAN_BIND","127.0.0.1")
    monkeypatch.setattr(lan,"addresses",lambda:["192.168.1.5"])
    yield

PC=[]
def phone(app,ip="192.168.1.20",host="192.168.1.5:8001"):
    """A device in the network, as the «other devices» listener hands its requests over. Runs in
    the event loop of the computer's client (the app's database belongs to that thread)."""
    async def tagged(scope,receive,send):
        if scope["type"]=="http": scope=dict(scope,vacuum_lan=True)
        await app(scope,receive,send)
    c=TestClient(tagged,client=(ip,50000),base_url="http://"+host)
    c._transport.portal_factory=PC[-1]._portal_factory
    return c

def bits(m): return "".join("".join("1" if v else "0" for v in r) for r in m)

def test_qr_code_matches_the_reference_encoder():
    # Fingerprints of matrices checked against Project Nayuki's qrcodegen and decoded by zxing-cpp.
    assert hashlib.sha256(bits(qr.encode("http://192.168.1.5:8001/#pair=123456")).encode()).hexdigest()[:16]=="2cb1dd7b317dad34"
    assert hashlib.sha256(bits(qr.encode("http://10.0.0.2:8001/")).encode()).hexdigest()[:16]=="84aeff83377a947d"
    ref=pytest.importorskip("qrcodegen")
    for text in ("http://192.168.1.5:8001/#pair=123456","Ж"*30,"x"*120):
        for mask in range(8):
            mine=qr.encode(text,mask=mask)
            q=ref.QrCode.encode_segments([ref.QrSegment.make_bytes(text.encode())],ref.QrCode.Ecc.MEDIUM,len(mine)//4-4,len(mine)//4-4,mask,False)
            assert mine==[[q.get_module(x,y) for x in range(q.get_size())] for y in range(q.get_size())]

def test_qr_svg_path_and_limits():
    assert qr.svg_path([[True,True,False],[False,True,True]])=="M4,4h2v1h-2zM5,5h2v1h-2z"
    with pytest.raises(ValueError): qr.encode("x"*400)

def test_host_names_from_the_network():
    assert lan.host_ok("192.168.1.5") and lan.host_ok("10.0.0.7") and lan.host_ok(socket.gethostname()+".local")
    assert not lan.host_ok("attacker.example") and not lan.host_ok("8.8.8.8") and not lan.host_ok("")

def test_a_phone_signs_in_with_the_code_from_the_computer(tmp_path):
    app=create_app(Simulator(),str(tmp_path/"db"),token="",background=False)
    with TestClient(app) as pc:
        PC.append(pc)
        p=phone(app)
        # Off: nothing listens on the network, and a code is never accepted.
        assert pc.get("/api/lan").json()["enabled"] is False
        assert p.post("/api/pair",json={"code":"000000"},headers=H).status_code==403
        v=pc.post("/api/lan",json={"enabled":True},headers=H).json()
        try:
            assert v["enabled"] and v["running"] and v["urls"]==[f"http://192.168.1.5:{v['port']}/"] and len(v["code"])==6
            assert v["qr"]["size"]>=29 and v["qr"]["path"].startswith("M")
            assert "VACUUM_LAN=" in (tmp_path/".env").read_text()
            # Without a session nothing but the sign-in works, even though Vacuum has no password.
            assert p.get("/api/state").status_code==401
            a=p.get("/api/auth").json()
            assert a=={"required":True,"authenticated":False,"remote":True,"pairing":True,"password":False}
            assert pc.get("/api/state").status_code==200, "this computer works as before"
            assert p.post("/api/pair",json={"code":"999999" if v["code"]!="999999" else "111111"},headers=H).status_code==401
            r=p.post("/api/pair",json={"code":v["code"]},headers=H)
            assert r.status_code==200 and "vacuum_session" in r.cookies
            assert p.get("/api/state").status_code==200 and p.get("/api/auth").json()["authenticated"]
            # Setup, the journal and turning Vacuum off stay on the computer.
            assert p.post("/api/setup/apply",json={"provider":"home_assistant","values":{}},headers=H).status_code==403
            assert p.get("/api/setup/local-ha/journal").status_code==403
            assert p.post("/api/lan",json={"enabled":False},headers=H).status_code==403
            assert p.get("/api/lan").json()=={"remote":True,"enabled":True}
            sessions=pc.get("/api/sessions").json()["sessions"]
            assert any(s["address"]=="192.168.1.20" for s in sessions)
            # Turning it off signs the phone out.
            pc.post("/api/lan",json={"enabled":False},headers=H)
            assert p.get("/api/state").status_code==401
        finally: pc.post("/api/lan",json={"enabled":False},headers=H)

def test_foreign_host_name_is_refused_on_the_network_listener(tmp_path):
    app=create_app(Simulator(),str(tmp_path/"db"),token="",background=False)
    with TestClient(app) as pc:
        PC.append(pc)
        assert phone(app,host="attacker.example:8001").get("/api/auth").status_code==400
        assert phone(app,host=socket.gethostname()+".local:8001").get("/api/auth").status_code==200
        # The local listener keeps its strict list.
        assert TestClient(app,base_url="http://192.168.1.5:8000").get("/api/auth").status_code==400

def test_wrong_codes_burn_the_code(tmp_path):
    app=create_app(Simulator(),str(tmp_path/"db"),token="",background=False)
    with TestClient(app) as pc:
        PC.append(pc)
        code=pc.post("/api/lan",json={"enabled":True},headers=H).json()["code"]
        try:
            wrong=f"{(int(code)+1)%10**6:06d}"
            for i in range(lan.CODE_TRIES):
                assert phone(app,ip=f"192.168.1.{30+i}").post("/api/pair",json={"code":wrong},headers=H).status_code==401
            assert phone(app,ip="192.168.1.99").post("/api/pair",json={"code":code},headers=H).status_code==401, "a burnt code"
            new=pc.get("/api/lan").json()["code"]
            assert phone(app,ip="192.168.1.99").post("/api/pair",json={"code":new},headers=H).status_code==200
        finally: pc.post("/api/lan",json={"enabled":False},headers=H)

def test_password_still_works_on_the_network_and_the_lockout_applies(tmp_path):
    app=create_app(Simulator(),str(tmp_path/"db"),token="a-long-password-for-tests",background=False)
    with TestClient(app) as pc:
        PC.append(pc)
        pc.post("/api/login",json={"token":"a-long-password-for-tests"},headers=H)
        pc.post("/api/lan",json={"enabled":True},headers=H)
        try:
            p=phone(app)
            assert p.get("/api/auth").json()["password"] is True
            assert p.post("/api/login",json={"token":"a-long-password-for-tests"},headers=H).status_code==200
            assert p.get("/api/state").status_code==200
        finally: pc.post("/api/lan",json={"enabled":False},headers=H)

def test_real_listener_serves_the_network_and_stops(tmp_path):
    app=create_app(Simulator(),str(tmp_path/"db"),token="",background=False)
    with TestClient(app) as pc:
        PC.append(pc)
        v=pc.post("/api/lan",json={"enabled":True},headers=H).json()
        try:
            base=f"http://127.0.0.1:{v['port']}"
            assert httpx.get(base+"/api/health").status_code==200
            assert httpx.get(base+"/api/state").status_code==401, "marked as a request from another device"
            assert httpx.get(base+"/").status_code==200
            r=httpx.post(base+"/api/pair",json={"code":v["code"]},headers=H)
            assert r.status_code==200
            assert httpx.get(base+"/api/state",cookies=r.cookies).status_code==200
        finally: pc.post("/api/lan",json={"enabled":False},headers=H)
        with pytest.raises(httpx.HTTPError): httpx.get(base+"/api/health",timeout=2)

def test_listener_comes_back_after_a_restart(tmp_path,monkeypatch):
    monkeypatch.setenv("VACUUM_LAN","1")
    app=create_app(Simulator(),str(tmp_path/"db"),token="")
    with TestClient(app) as pc:
        PC.append(pc)
        v=pc.get("/api/lan").json()
        assert v["running"] and httpx.get(f"http://127.0.0.1:{v['port']}/api/health").status_code==200
