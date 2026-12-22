import hashlib
import zipfile
import plistlib
import pytest
from startup import set_startup,startup_entry
from update_manager import prepare_update
from vacuum.app import Store

def archive(path,extra=None):
    with zipfile.ZipFile(path,"w") as z:
        for name in ("app/launch.py","app/requirements.txt","app/vacuum/main.py","app/vacuum/app.py","Запустить Vacuum.cmd","Запустить Vacuum.command","README.md"):
            z.writestr("Vacuum/"+name,"not executed")
        if extra:z.writestr(extra,"bad")
    return hashlib.sha256(path.read_bytes()).hexdigest()

def test_update_side_by_side(tmp_path):
    root=tmp_path/"original"/"app";root.mkdir(parents=True);(root/"launch.py").write_text("old")
    db=Store(str(root/"vacuum-simulator.sqlite3"),"simulator")
    db.write("INSERT INTO schedules VALUES(?,?,?,?,?,NULL)",("x","Morning","09:00",30,1));db.db.close()
    pkg=tmp_path/"update.zip";sha=archive(pkg)
    result=prepare_update(root,pkg,sha,True)
    assert result.parent==tmp_path and (root/"launch.py").read_text()=="old"
    assert (result/"app/launch.py").read_text()=="not executed"
    import sqlite3
    with sqlite3.connect(next((result/"app/recovered").glob("*.sqlite3"))) as conn:
        assert conn.execute("SELECT enabled FROM schedules").fetchone()[0]==0
    with sqlite3.connect(root/"vacuum-simulator.sqlite3") as conn:
        assert conn.execute("SELECT enabled FROM schedules").fetchone()[0]==1

def test_update_hash_and_traversal(tmp_path):
    root=tmp_path/"original";root.mkdir()
    pkg=tmp_path/"update.zip";sha=archive(pkg,"Vacuum/../../evil")
    with pytest.raises(ValueError):prepare_update(root,pkg,"0"*64)
    with pytest.raises(ValueError):prepare_update(root,pkg,sha)
    assert not list(tmp_path.glob("Vacuum-update-*")) and not (tmp_path/"evil").exists()

@pytest.mark.parametrize("platform",["linux","darwin","win32"])
def test_startup_opt_in_and_ownership(tmp_path,platform):
    root=tmp_path/"my vacuum";root.mkdir()
    kw=dict(platform=platform,home=tmp_path,environ={"APPDATA":str(tmp_path/"AppData")})
    path,content=startup_entry(root,**kw)
    assert not path.exists()
    set_startup(root,True,**kw);assert path.read_bytes()==content
    if platform=="darwin": assert plistlib.loads(content)["ProgramArguments"][-2:]==["--background","--no-browser"]
    set_startup(root,False,**kw);assert not path.exists()
    path.write_bytes(b"foreign")
    with pytest.raises(ValueError):set_startup(root,False,**kw)
    assert path.read_bytes()==b"foreign"


def test_update_carries_the_built_in_home_assistant_over(tmp_path):
    from launch import save_config
    root=tmp_path/"original"/"app";ha=root/".vacuum-runtime/homeassistant/config"
    (ha/".storage").mkdir(parents=True);(ha/".storage/core.config_entries").write_text("{ecovacs}")
    (ha/"home-assistant_v2.db").write_text("big history");(ha/"home-assistant.log").write_text("log")
    save_config(root/".env",{"VACUUM_PROVIDER":"home_assistant","VACUUM_HA_MANAGED":"1"})
    pkg=tmp_path/"update.zip";sha=archive(pkg)
    result=prepare_update(root,pkg,sha,True)
    copied=result/"app/.vacuum-runtime/homeassistant/config"
    assert (copied/".storage/core.config_entries").read_text()=="{ecovacs}"
    assert not (copied/"home-assistant_v2.db").exists() and not (copied/"home-assistant.log").exists()

@pytest.mark.parametrize("member",["Vacuum/START-VACUUM.sh","Vacuum/app/.env","Vacuum/app/vacuum/.hidden/x.py","Vacuum/other.py","Vacuum/app/evil.exe"])
def test_update_rejects_files_outside_the_layout(tmp_path,member):
    root=tmp_path/"original"/"app";root.mkdir(parents=True)
    pkg=tmp_path/"update.zip";sha=archive(pkg,member)
    with pytest.raises(ValueError):prepare_update(root,pkg,sha)
