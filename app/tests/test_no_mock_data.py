"""v0.18: without configuration Vacuum invents nothing (no simulator by default)."""
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import make_provider, NotConnected

ROOT=Path(__file__).resolve().parents[1]
H={"X-Vacuum-Client":"1"}

@pytest.fixture
def none_client(tmp_path,monkeypatch):
    monkeypatch.delenv("VACUUM_PROVIDER",raising=False)
    monkeypatch.delenv("VACUUM_TOKEN",raising=False)
    with TestClient(create_app(None,str(tmp_path/"db"),background=False)) as c:
        yield c

def test_default_provider_is_not_connected(monkeypatch):
    monkeypatch.delenv("VACUUM_PROVIDER",raising=False)
    assert isinstance(make_provider(),NotConnected)
    monkeypatch.setenv("VACUUM_PROVIDER","")
    assert isinstance(make_provider(),NotConnected)

def test_not_connected_reports_no_invented_data(none_client):
    s=none_client.get("/api/state").json()
    assert s["provider"]=="none" and not s["online"] and s["error"]=="Robot not connected"
    assert s["state"]["battery"] is None and s["capabilities"]=={}
    m=none_client.get("/api/map").json()
    assert m["rooms"]==[] and m["kind"]=="none"
    d=none_client.get("/api/system/devices").json()
    assert d["provider"]=="none" and d["devices"]==[]

def test_not_connected_rejects_commands(none_client):
    r=none_client.post("/api/commands",json={"action":"start","key":"k-none-1"},headers=H)
    assert r.status_code in (400,409,422,503)

def test_frontend_has_honest_not_connected_states():
    i18n=(ROOT/"vacuum/static/i18n.js").read_text()
    assert '"Robot not connected"' in i18n and 'none:"Робот не подключён"' in i18n
    html=(ROOT/"vacuum/static/index.html").read_text()
    assert 'id="connection-connect"' in html
    # No invented names prefilled in forms: hints are placeholders only.
    assert 'value="Утренняя уборка"' not in html and 'value="Глубокая уборка"' not in html
    assert (ROOT/".env.example").read_text().count("VACUUM_PROVIDER=\n")==1
    # The demo is chosen explicitly per browser script; the "not connected" check runs without it.
    runner=(ROOT/"tests/browser_run.py").read_text()
    assert '"browser_check.py":("simulator",False)' in runner and '"browser_none_check.py":("",False)' in runner
    assert "tests/browser_run.py" in (ROOT.parent/".github/workflows/ci.yml").read_text()
