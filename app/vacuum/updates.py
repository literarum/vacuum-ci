"""Settings → «Обновление» (v0.36.0): check GitHub, download, restart into the new version.

The heavy lifting is in self_update.py (shared with the launcher). This router only:
- GET  /api/update          what is installed, what is waiting, how the last update ended;
- POST /api/update/check    asks GitHub (cached for an hour unless force);
- POST /api/update/install  downloads and unpacks the new version, then restarts Vacuum: a
                            detached launcher waits for this server to stop, puts the new files in
                            place (keeping settings, maps, history and Home Assistant) and starts it;
- POST /api/update/token    saves or clears the read-only GitHub token for a private repository.
Only from this computer, like quitting Vacuum."""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import __version__, self_update

log = logging.getLogger("vacuum.update")
router = APIRouter(prefix="/api/update")
ROOT = Path(__file__).resolve().parent.parent
CACHE_SECONDS = 3600


def token():
    return (os.getenv("VACUUM_GITHUB_TOKEN") or "").strip() or None


def can_restart(req):
    """Restart needs the launcher (a double-click start); Docker and dev servers update differently."""
    return getattr(req.app.state, "uvicorn_server", None) is not None and (ROOT / "launch.py").is_file() \
        and not Path("/.dockerenv").exists()


def public(info):
    return {k: v for k, v in info.items() if not k.startswith("_")}


@router.get("")
def status(req: Request):
    st = req.app.state
    cached = getattr(st, "update_check", None)
    return {"current": __version__, "pending": self_update.pending(ROOT), "last": self_update.last_result(ROOT),
            "can_restart": can_restart(req), "token_set": token() is not None, "repo": self_update.REPO,
            "check": public(cached[1]) if cached else None, "checked_at": cached[0] if cached else None,
            "busy": bool(getattr(st, "update_busy", False)), "previous": self_update.previous_version(ROOT)}


class CheckBody(BaseModel):
    force: bool = False
    background: bool = False


async def checked(req, force, background=False):
    st = req.app.state
    cached = getattr(st, "update_check", None)
    if cached and not force and time.time() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        info = await asyncio.to_thread(self_update.check, token())
    except self_update.UpdateError as exc:
        if background:
            status="access_required" if isinstance(exc,self_update.RepositoryUnavailable) else "check_failed"
            return {"status":status,"message":str(exc)}
        raise HTTPException(502, str(exc)) from None
    st.update_check = (time.time(), info)
    return info


@router.post("/check")
async def check(req: Request, body: CheckBody | None = None):
    from .setup import guard
    guard(req)
    return public(await checked(req, bool(body and body.force), bool(body and body.background and not body.force)))


def relaunch():
    """A detached launcher that waits for this server to stop, installs and starts Vacuum."""
    from launch import detached, open_log, quiet_python
    with open_log() as out:
        out.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} restarting into the downloaded update\n")
        out.flush()
        subprocess.Popen([str(quiet_python(sys.executable)), str(ROOT / "launch.py"), "--after-update"],
                         cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **detached())


@router.post("/install")
async def install(req: Request):
    from .setup import guard
    guard(req)
    st = req.app.state
    e = st.engine
    if not can_restart(req):
        raise HTTPException(409, "This Vacuum was not started by its launcher: update it the way it was installed")
    if e.workflows.active() or e.drive.active():
        raise HTTPException(409, "A program or manual drive is running: finish it, then update")
    if getattr(st, "update_busy", False):
        raise HTTPException(409, "The update is already being downloaded")
    st.update_busy = True
    try:
        info = await checked(req, True)
        if not info["available"]:
            raise HTTPException(409, "This is already the newest version")
        try:
            ready = await asyncio.to_thread(self_update.stage, ROOT, info, token())
        except self_update.UpdateError as exc:
            raise HTTPException(502, str(exc)) from None
        e.db.event("login", {"result": f"Скачано обновление {ready['version']}: Vacuum перезапускается для установки"})
        await asyncio.to_thread(relaunch)
    finally:
        st.update_busy = False
    from .ha_local import quit_vacuum, QuitBody
    await quit_vacuum(req, QuitBody(force=False))
    return {"ok": True, "version": ready["version"], "restarting": True}


@router.post("/rollback")
async def rollback(req: Request):
    """Back to the version that was installed before the last update."""
    from .setup import guard
    guard(req)
    e = req.app.state.engine
    if not can_restart(req):
        raise HTTPException(409, "This Vacuum was not started by its launcher: update it the way it was installed")
    if e.workflows.active() or e.drive.active():
        raise HTTPException(409, "A program or manual drive is running: finish it, then update")
    try:
        ready = await asyncio.to_thread(self_update.stage_rollback, ROOT)
    except self_update.UpdateError as exc:
        raise HTTPException(409, str(exc)) from None
    e.db.event("login", {"result": f"Возврат к версии {ready['version']}: Vacuum перезапускается"})
    await asyncio.to_thread(relaunch)
    from .ha_local import quit_vacuum, QuitBody
    await quit_vacuum(req, QuitBody(force=False))
    return {"ok": True, "version": ready["version"], "restarting": True}


class TokenBody(BaseModel):
    token: str = Field("", max_length=200)


@router.post("/token")
def save_token(req: Request, body: TokenBody):
    from .setup import guard
    from .ha_local import save
    guard(req)
    value = body.token.strip()
    if value and (not value.isascii() or any(c.isspace() for c in value) or len(value) < 20):
        raise HTTPException(422, "This does not look like a GitHub token")
    save({"VACUUM_GITHUB_TOKEN": value})
    if not value:
        os.environ.pop("VACUUM_GITHUB_TOKEN", None)
    req.app.state.update_check = None
    return {"token_set": bool(value)}
