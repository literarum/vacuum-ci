from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from vacuum.app import create_app
from vacuum.providers import Simulator
from desktop_setup import build_config
from launch import validate_ha_url

ROOT=Path(__file__).resolve().parents[1]
H={"X-Vacuum-Client":"1"}

def test_state_freshness_and_pending(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        state=c.get("/api/state").json()
        assert state["online"] and state["observation_age_seconds"]>=0
        assert state["start_pending"] is False
        e=c.app.state.engine
        import time
        e.pending_start_until=time.monotonic()+20
        assert c.get("/api/state").json()["start_pending"] is True

def test_map_freshness_while_offline(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        c.get("/api/state")
        e=c.app.state.engine
        e.online=False
        e.last_map=0
        assert c.get("/api/map").json()["stale"] is True

def test_map_freshness_cached_old_state(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        c.get("/api/state")
        assert c.get("/api/map").json()["stale"] is False
        c.app.state.engine.last_good=0
        assert c.get("/api/map").json()["stale"] is True

def test_desktop_wizard_preserves_secrets_and_other_settings():
    old={"VACUUM_PROVIDER":"home_assistant","VACUUM_TOKEN":"a"*16,"VACUUM_DB":"old.sqlite3","HA_TOKEN":"old-token",
         "HA_URL":"http://host:8123","HA_ENTITY":"vacuum.foo","VACUUM_SECRET_STORE":"keyring"}
    config=build_config(old,"home_assistant",{"HA_URL":"http://host:8123","HA_ENTITY":"vacuum.foo"},validate_ha_url)
    assert config["HA_TOKEN"]=="old-token" and config["VACUUM_TOKEN"]=="a"*16     # empty secret keeps the saved one
    assert config["VACUUM_DB"]=="old.sqlite3" and config["VACUUM_SECRET_STORE"]=="keyring"
    # v0.27: the demo and the Open API key are gone; their leftovers are dropped on save.
    with pytest.raises(ValueError): build_config(old,"simulator",{},validate_ha_url)
    with pytest.raises(ValueError): build_config(old,"official",{},validate_ha_url)
    legacy={**old,"VACUUM_PROVIDER":"official","ECOVACS_AK":"secret","ECOVACS_NICK":"x"}
    result=build_config(legacy,"home_assistant",{"HA_URL":"http://host:8123","HA_ENTITY":"vacuum.foo"},validate_ha_url)
    assert "ECOVACS_AK" not in result and "VACUUM_DB" not in result and legacy["ECOVACS_AK"]=="secret"

@pytest.mark.parametrize("entity,url",[("light.foo","http://host:8123"),("vacuum.foo","file:///tmp/a"),("vacuum.foo","http://user:pw@host")])
def test_desktop_wizard_rejects_invalid_ha(entity,url):
    with pytest.raises(ValueError):
        build_config({},"home_assistant",{"VACUUM_TOKEN":"a"*16,"HA_TOKEN":"key","HA_ENTITY":entity,"HA_URL":url},validate_ha_url)

def test_desktop_wizard_valid_ha_and_newlines():
    v={"VACUUM_TOKEN":"a"*16,"HA_TOKEN":"key","HA_ENTITY":"vacuum.foo","HA_URL":"http://host:8123/"}
    assert build_config({},"home_assistant",v,validate_ha_url)["HA_URL"]=="http://host:8123"
    v["HA_TOKEN"]="key\nnewline"
    with pytest.raises(ValueError):build_config({},"home_assistant",v,validate_ha_url)

def test_experience_assets_and_version(tmp_path):
    with TestClient(create_app(Simulator(),str(tmp_path/"db"),token="",background=False)) as c:
        from vacuum import __version__
        assert c.get("/api/system/overview").json()["version"]==__version__
        assert c.get("/static/experience.js").status_code==200
        assert c.get("/static/icon.svg").status_code==200
        html=c.get("/").text
        assert 'id="guide-dialog"' in html and 'id="ms-focus"' in html
        assert 'id="next-action"' in html and 'class="bottom-nav"' in html
