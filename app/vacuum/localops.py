"""Operations that touch this computer, available only from this computer (setup guard).

- #49 restore a backup from the browser: the uploaded file is checked and copied into a NEW
  database (recovery.restore_copy: integrity check, same connection type, schedules and rules
  switched off, unfinished commands marked uncertain). The current database is never
  overwritten; Vacuum switches to the copy live and remembers it in .env (VACUUM_DB).
- #50 start with the computer: the same per-user login entry as the desktop center
  (startup.py). It opens the launch center; the robot is never started automatically.
"""
import asyncio, os, sys, tempfile
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from .config import load_config, save_config

ROOT=Path(__file__).resolve().parent.parent
if (ROOT/"startup.py").exists() and str(ROOT) not in sys.path: sys.path.append(str(ROOT))   # desktop installs only
router=APIRouter(prefix="/api/system")
MAX_UPLOAD=512*1024*1024

def _guard(req):
    from .setup import guard
    guard(req)

@router.post("/restore")
async def restore(req:Request):
    _guard(req)
    rt=req.app.state.runtime; e=req.app.state.engine
    if getattr(req.app.state,"restore_running",False): raise HTTPException(409,"Another restore is in progress")
    if e.workflows.active() or e.drive.active(): raise HTTPException(409,"Finish the current cleaning program first")
    source=getattr(rt,"path",None)
    if not source or source==":memory:": raise HTTPException(409,"This database is in memory; restore is unavailable")
    req.app.state.restore_running=True
    fd,name=tempfile.mkstemp(prefix="vacuum-upload-",suffix=".sqlite3"); tmp=Path(name)
    try:
        size=0
        with os.fdopen(fd,"wb") as out:
            async for chunk in req.stream():
                size+=len(chunk)
                if size>MAX_UPLOAD: raise HTTPException(413,"The file is too large")
                out.write(chunk)
        if size<512: raise HTTPException(422,"Choose a Vacuum backup file")
        from .recovery import restore_copy
        folder=Path(source).resolve().parent/"recovered"
        try: new=await asyncio.to_thread(restore_copy,tmp,folder,e.p.name)
        except ValueError as exc: raise HTTPException(422,str(exc)) from None      # Russian reason from the check
        except Exception: raise HTTPException(422,"Choose a Vacuum backup file") from None
        # Remember the copy for the next start, then switch to it now.
        path=Path(os.getenv("VACUUM_CONFIG_FILE") or ROOT/".env"); saved={}
        try:
            load_config(path,saved); saved["VACUUM_DB"]=str(new); save_config(path,saved); remembered=True
        except (OSError,ValueError): remembered=False
        os.environ["VACUUM_DB"]=str(new)
        provider=type(e.p)()
        rt.override=(e.p.name,str(new))
        try: await rt.swap(provider)
        except Exception: raise HTTPException(500,"The copy is ready but could not be opened; restart Vacuum") from None
        req.app.state.engine.db.event("backup",{"result":"Восстановлено из копии; планы, расписания, правила и внешние адреса выключены — проверьте и включите нужные"})
        return {"ok":True,"database":Path(new).name,"previous":Path(source).name,"remembered":remembered}
    finally:
        req.app.state.restore_running=False
        tmp.unlink(missing_ok=True)

def _startup_supported():
    if os.path.exists("/.dockerenv") or os.getenv("VACUUM_DOCKER")=="1": return False,"Vacuum работает в контейнере: автозапуск настраивается в Docker (restart: unless-stopped)."
    if not (ROOT/"launch.py").exists(): return False,"Не найден launch.py рядом с программой."
    return True,None

@router.get("/autostart")
async def autostart(req:Request):
    _guard(req)
    ok,why=_startup_supported()
    if not ok: return {"available":False,"enabled":False,"reason":why,"tray":False}
    from startup import startup_entry
    try: target,_=startup_entry(ROOT)
    except ValueError as exc: return {"available":False,"enabled":False,"reason":str(exc),"tray":False}
    import importlib.util
    return {"available":True,"enabled":target.exists(),"reason":None,"location":str(target.parent),"tray":importlib.util.find_spec("pystray") is not None}

class Toggle(BaseModel):
    enabled:bool

@router.post("/autostart")
async def set_autostart(body:Toggle,req:Request):
    _guard(req)
    ok,why=_startup_supported()
    if not ok: raise HTTPException(409,"Autostart is not available here")
    from startup import set_startup
    try: set_startup(ROOT,body.enabled)
    except ValueError as exc: raise HTTPException(409,str(exc)) from None    # Russian reason from startup.py
    except OSError: raise HTTPException(500,"Could not change the autostart entry") from None
    req.app.state.engine.db.event("settings",{"result":"Запуск центра Vacuum при входе в систему "+("включён" if body.enabled else "выключен")})
    return await autostart(req)
