"""Consistent SQLite snapshots without copying a live WAL file."""
import asyncio
from contextlib import closing
import logging
import os
import re
from pathlib import Path
import sqlite3
import tempfile
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

router = APIRouter(prefix="/api/system")


def copy_database(source, target):
    """SQLite online backup includes committed changes still in the WAL."""
    with closing(sqlite3.connect(target)) as dest:
        deadline = time.monotonic() + 30
        def check(status, remaining, total):
            if time.monotonic() > deadline:
                raise RuntimeError("Snapshot deadline exceeded")
        source.backup(dest, pages=256, progress=check, sleep=.1)
        if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("Snapshot integrity check failed")


def copy_file(path, target):
    source = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        copy_database(source, target)
    finally:
        source.close()


def db_file(db):
    return next((row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main"), "")


@router.get("/overview")
async def overview(req: Request):
    e = req.app.state.engine
    db = e.db.db
    tables = {"commands": "commands", "events": "events", "observations": "telemetry",
              "schedules": "schedules", "presets": "presets", "programs": "workflows",
              "maintenance": "notes", "station_operations": "station_operations", "station_maintenance": "station_maintenance_log"}
    existing = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for name, table in (("plans", "map_plans"), ("versions", "map_plan_versions"), ("missions", "missions")):
        if table in existing:
            tables[name] = table
    # Only hardcoded table names, never from a request.
    counts = {key: db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
              for key, table in tables.items()}
    return {"version": req.app.version, "provider": e.p.name, "counts": counts,
            "database_bytes": db.execute("PRAGMA page_count").fetchone()[0] *
                              db.execute("PRAGMA page_size").fetchone()[0],
            "online": e.online, "local_backup": True}


@router.get("/backup")
async def backup(req: Request):
    # Authentication is enforced by the application middleware.
    app = req.app
    if getattr(app.state, "backup_running", False):
        raise HTTPException(409, "Another backup is in progress")
    app.state.backup_running = True
    path = None
    handed_off = False
    try:
        fd, name = tempfile.mkstemp(prefix="vacuum-backup-", suffix=".sqlite3")
        os.close(fd)
        path = Path(name)
        db = app.state.engine.db.db
        source = db_file(db)
        if source:
            # A separate reader connection avoids blocking the command event loop.
            task = asyncio.create_task(asyncio.to_thread(copy_file, source, path))
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # Do not delete an in-flight snapshot while the worker is using it.
                await task
                raise
        else:
            copy_database(db, path)
        # Local wall-clock time in the name, as users see it in their file manager.
        filename = "vacuum-" + datetime.now().astimezone().strftime("%Y%m%d-%H%M%S") + ".sqlite3"
        response = FileResponse(path, media_type="application/octet-stream", filename=filename,
                                background=BackgroundTask(path.unlink, missing_ok=True))
        handed_off = True
        return response
    except (OSError, sqlite3.Error, RuntimeError):
        raise HTTPException(500, "Backup failed; verify disk space and database health") from None
    finally:
        app.state.backup_running = False
        if path is not None and not handed_off:
            path.unlink(missing_ok=True)

def auto_settings(store):
    row=store.rows("SELECT value FROM metadata WHERE key='auto_backup'")
    return bool(row and row[0]["value"]=="1")

def backup_folder(source):
    source=Path(source).resolve()
    return source.parent / (source.name+".backups")

def snapshot_daily(source, day):
    folder=backup_folder(source)
    folder.mkdir(mode=0o700,exist_ok=True)
    if folder.is_symlink(): raise RuntimeError("Backup folder must not be a symlink")
    target=folder/(day+".sqlite3")
    if target.exists(): return False
    fd,name=tempfile.mkstemp(prefix=".pending-",dir=folder)
    os.close(fd)
    try:
        copy_file(source,name)
        os.replace(name,target)
        # Only snapshots created by this routine, never unrelated user files.
        items=sorted((x for x in folder.iterdir() if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.sqlite3",x.name) and x.is_file() and not x.is_symlink()),reverse=True)
        for x in items[7:]: x.unlink()
        return True
    finally: Path(name).unlink(missing_ok=True)

async def auto_loop(e):
    last=None; failed_day=None
    while True:
        day=datetime.now(timezone.utc).date().isoformat()
        try:
            source=db_file(e.db.db)
            if auto_settings(e.db) and source and day!=last:
                try:
                    task=asyncio.create_task(asyncio.to_thread(snapshot_daily,source,day))
                    try: created=await asyncio.shield(task)
                    except asyncio.CancelledError:
                        await task
                        raise
                    if created:
                        e.db.event("backup",{"result":"Ежедневная копия создана"})
                    last=day
                except (OSError,sqlite3.Error,RuntimeError):
                    # Retry every cycle, but report a failure once per day, not every 5 minutes.
                    if failed_day!=day:
                        e.db.event("backup",{"result":"Не удалось создать копию; проверьте диск"})
                        failed_day=day
        except asyncio.CancelledError: raise
        except Exception:
            logging.getLogger("vacuum").exception("Automatic backup cycle failed")
        await asyncio.sleep(300)

class AutoBackup(BaseModel):
    enabled:bool

@router.get("/auto-backup")
async def auto_status(req:Request):
    e=req.app.state.engine
    source=db_file(e.db.db)
    return {"enabled":auto_settings(e.db),"available":bool(source),"retention":7,"location":Path(source).name+".backups" if source else None}

@router.post("/auto-backup")
async def auto_config(b:AutoBackup,req:Request):
    e=req.app.state.engine
    if b.enabled and not db_file(e.db.db): raise HTTPException(409,"Disk database required")
    e.db.write("INSERT OR REPLACE INTO metadata VALUES('auto_backup',?)",("1" if b.enabled else "0",))
    return {"enabled":b.enabled}
