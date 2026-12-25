"""Notifications to other services (ТЗ DEV-06), v0.36.1.

One address chosen by the person (Node-RED «http in», a Home Assistant webhook trigger, ntfy, n8n,
an iOS Shortcuts relay...). Vacuum POSTs a small JSON message there when something happens with the
robot: a cleaning or station step ended, a schedule or rule ran, the connection dropped or came back.
- Off unless an address is saved; the address is kept like the other secrets (it often holds a key).
- Sign-in records, settings and setup events are never sent.
- A queue and one background thread: the robot never waits for a slow service; when the service is
  down, messages are dropped (and the last error is shown), not retried forever.
- No redirects: the message goes exactly where the person pointed it.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request as UrlRequest, build_opener

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import __version__

log = logging.getLogger("vacuum.webhook")
router = APIRouter(prefix="/api/webhook")
KEY = "VACUUM_WEBHOOK_URL"
SENT = {"command", "station", "schedule", "automation", "workflow", "mopcare", "connection", "state", "mission", "watchdog", "coverage", "alert", "plan", "cleaning_job"}
MODE_KEY = "VACUUM_WEBHOOK_MODE"
MODES = ("all", "problems")
# «Only problems» (v0.39): owners on Roborock, Wyze and iRobot forums ask for exactly this — no
# «cleaning finished, good job» messages, but never miss «stuck», «error» or «offline».
FAILED = {"rejected", "uncertain", "failed", "error", "timeout", "unverified", "cancelled", "stopped"}
TITLES = {"command": "Команда роботу", "station": "Станция", "schedule": "Расписание", "automation": "Автоматизация",
          "workflow": "Программа уборки", "mopcare": "Уход за мопами", "connection": "Связь", "state": "Состояние робота",
          "mission": "Миссия", "watchdog": "Надзор за роботом", "coverage": "Покрытие уборки", "alert": "Неполадка робота", "plan": "План",
          "cleaning_job": "Уборка закончена", "test": "Проверка"}


def mode():
    m = (os.getenv(MODE_KEY) or "all").strip()
    return m if m in MODES else "all"


def important(kind, data):
    """Is this message about a problem (or about a problem being gone)?"""
    data = data or {}
    if kind in ("alert", "watchdog", "connection"): return kind != "connection" or data.get("status") in ("offline", "online")
    if kind == "mission": return data.get("autopilot") == "stopped"
    if kind in ("coverage", "cleaning_job"): return False
    # A plan that did not clean, and a reminder the person asked for, are what «only problems» is for.
    if kind == "plan": return str(data.get("result", "")).startswith(("Пропущено", "Отклонено", "Не выполнено", "Напоминание"))
    return str(data.get("status", "")).lower() in FAILED


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def address():
    return (os.getenv(KEY) or "").strip() or None


def valid(url: str) -> bool:
    try:
        u = urlsplit(url)
        if u.port == 0 or u.netloc.endswith(":"): return False
    except ValueError:
        return False
    return u.scheme in ("http", "https") and bool(u.hostname) and not u.username and not u.password \
        and url.isascii() and not any(c.isspace() for c in url) and len(url) <= 500


class Sender:
    def __init__(self, opener=None):
        self.q: queue.Queue = queue.Queue(maxsize=100)
        self.opener = opener or build_opener(NoRedirect)
        self.last: dict | None = None
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()

    def message(self, kind, data):
        return {"source": "vacuum", "version": __version__, "kind": kind, "title": TITLES.get(kind, kind),
                "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "data": data}

    def post(self, url, body):
        req = UrlRequest(url, data=json.dumps(body, ensure_ascii=False).encode(), method="POST",
                         headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "Vacuum"})
        try:
            with self.opener.open(req, timeout=8) as r:
                ok = 200 <= r.status < 300
                self.last = {"at": time.time(), "ok": ok, "detail": f"HTTP {r.status}", "kind": body["kind"]}
        except Exception as exc:  # any failure of someone else's service is reported, never raised
            self.last = {"at": time.time(), "ok": False, "detail": str(getattr(exc, "reason", exc)).replace(url, "[скрыто]")[:200], "kind": body["kind"]}
        if not self.last["ok"]:
            log.info("Webhook delivery failed: %s", self.last["detail"])
        return self.last

    def run(self):
        while True:
            url, body = self.q.get()
            self.post(url, body)

    def forward(self, kind, data):
        url = address()
        if not url or not valid(url) or kind not in SENT:
            return False
        if mode() == "problems" and not important(kind, data):
            return False
        with self.lock:
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self.run, name="vacuum-webhook", daemon=True)
                self.thread.start()
        try:
            self.q.put_nowait((url, self.message(kind, data)))
        except queue.Full:
            self.last = {"at": time.time(), "ok": False, "detail": "Сервис не успевает принимать сообщения: часть пропущена", "kind": kind}
            return False
        return True


sender = Sender()


def public(url):
    if not url or not valid(url):
        return None
    u = urlsplit(url)
    return f"{u.scheme}://{u.hostname}{':' + str(u.port) if u.port else ''}/…"


@router.get("")
def status():
    return {"set": address() is not None, "target": public(address()), "last": sender.last, "kinds": sorted(SENT), "mode": mode()}


class Body(BaseModel):
    url: str = Field("", max_length=500)


@router.post("")
def save_address(req: Request, body: Body):
    from .setup import guard
    from .ha_local import save
    guard(req)
    url = body.url.strip()
    if url and not valid(url):
        raise HTTPException(422, "Enter a full http:// or https:// address")
    save({KEY: url})
    if not url:
        os.environ.pop(KEY, None)
    sender.last = None
    return status()


@router.post("/test")
async def test(req: Request):
    from .setup import guard
    import asyncio
    guard(req)
    url = address()
    if not url or not valid(url):
        raise HTTPException(409, "Save an address first")
    return await asyncio.to_thread(sender.post, url, sender.message("test", {"text": "Проверка связи из Vacuum"}))


class ModeBody(BaseModel):
    mode: str = Field(..., pattern="^(all|problems)$")


@router.post("/mode")
def save_mode(req: Request, body: ModeBody):
    from .setup import guard
    from .ha_local import save
    guard(req)
    save({MODE_KEY: body.mode})
    os.environ[MODE_KEY] = body.mode
    return status()
