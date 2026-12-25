"""Owner-configured, outbound-only event notifications. No inbound commands."""
import asyncio
import http.client
import json
import os
import queue
import re
import threading
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import webhook
from .config import PLACEHOLDER, _keyring, load_config, save_config
from .ha_local import config_file
from .setup import guard

router = APIRouter(prefix="/api/notifications")


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    mode: Literal["all", "problems"]


class Telegram(Settings):
    token: str = Field(pattern=r"^[0-9]{5,16}:[a-zA-Z0-9_-]{30,100}$", repr=False)
    chat: str = Field(pattern=r"^-?[1-9][0-9]{0,19}$", repr=False)


class Broker(Settings):
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535)
    topic: str = Field(min_length=1, max_length=200, pattern=r"^[^+#\x00-\x1f]+$")
    tls: bool
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=256, repr=False)

    @model_validator(mode="after")
    def validate_destination(self):
        if not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                   for label in self.host.split(".")):
            raise ValueError("Проверьте адрес брокера")
        if not self.topic.strip() or any(c in self.username+self.password for c in "\r\n\0"):
            raise ValueError("Проверьте тему и данные для входа")
        if self.password and not self.username:
            raise ValueError("Укажите имя пользователя")
        if not self.tls and (self.host != "127.0.0.1" or self.username):
            raise ValueError("Требуется защищённое соединение TLS")
        return self


def telegram(config, event):
    conn = http.client.HTTPSConnection("api.telegram.org", timeout=8)
    try:
        data = json.dumps({"chat_id": config.chat, "text": "Vacuum · "+event["title"]})
        conn.request("POST", "/bot"+config.token+"/sendMessage", data,
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("Telegram rejected the request")
        result = json.loads(response.read(65537))
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise OSError("Telegram did not confirm delivery")
    finally:
        conn.close()


def mqtt(config, event):
    from paho.mqtt import client as paho
    client = paho.Client(paho.CallbackAPIVersion.VERSION2, protocol=paho.MQTTv311,
                         reconnect_on_failure=False)
    client.connect_timeout = 5
    if config.tls:
        client.tls_set()
    if config.username:
        client.username_pw_set(config.username, config.password)

    def wait_for(done):
        while not done():
            if time.monotonic() >= end or client.loop(timeout=0.25) != paho.MQTT_ERR_SUCCESS:
                raise OSError("Broker acknowledgement missing")

    try:
        end = time.monotonic()+10
        client.connect(config.host, config.port, keepalive=20)
        wait_for(client.is_connected)
        result = client.publish(config.topic, json.dumps(event, ensure_ascii=False), qos=1, retain=False)
        if result.rc != paho.MQTT_ERR_SUCCESS:
            raise OSError("Broker unavailable")
        wait_for(result.is_published)
    finally:
        client.disconnect()


LABELS = {
    "online":"связь восстановлена", "offline":"нет связи", "docked":"на станции",
    "idle":"ожидание", "paused":"пауза", "cleaning":"уборка", "returning":"возврат на станцию", "servicing":"на станции посреди уборки",
    "error":"ошибка", "verified":"подтверждено", "rejected":"отклонено", "failed":"сбой",
    "resolved":"проблема устранена", "warning":"предупреждение", "danger":"опасность",
    "acknowledged":"принято", "uncertain":"результат неизвестен", "stopped":"остановлено",
    "timeout":"время ожидания истекло", "no_effect":"нет реакции", "cancelled":"отменено",
    "unverified":"не подтверждено", "completed":"завершено",
}


def message(kind, data):
    # Never send user-supplied names, details, coordinates, settings or raw error text.
    event = webhook.sender.message(kind, {})
    event["schema_version"] = 1
    for key in ("to", "status", "level", "autopilot", "result"):
        value = data.get(key)
        if isinstance(value, str) and value in LABELS:
            event["data"][key] = value
            event["title"] += " · "+LABELS[value]
            break
    return event


class Channel:
    def __init__(self, name, model, deliver):
        self.key = "VACUUM_"+name.upper()
        self.model = model
        self.deliver = deliver
        self.lock = threading.Lock()
        self.jobs = queue.Queue(maxsize=64)
        self.worker = None
        self.last = None
        self.generation = 0

    def settings(self):
        raw = os.getenv(self.key)
        if raw:
            try:
                return self.model.model_validate_json(raw)
            except ValidationError:
                return None

    def status(self):
        cfg = self.settings()
        return {"enabled":bool(cfg), "invalid":bool(os.getenv(self.key) and not cfg),
                "mode":cfg.mode if cfg else None, "last":self.last}

    def replace(self, config):
        # Only one settings change at a time. Invalidate queued work even after A→B→A.
        with self.lock:
            path = config_file()
            saved = {}
            value = config.model_dump_json() if config else ""
            try:
                # Round-trip unrelated keyring references without resolving them.
                load_config(path, saved, resolve_secrets=False)
                previous = saved.get(self.key, "")
                saved[self.key] = value
                strict = bool(config and saved.get("VACUUM_SECRET_STORE") == "keyring")
                save_config(path, saved, require_keyring=strict)
            except (ValueError, OSError):
                raise HTTPException(409, "Проверьте файл настроек и системное хранилище паролей.") from None
            os.environ[self.key] = value
            self.generation += 1
            self.last = None
            if not config and previous.startswith(PLACEHOLDER):
                try:
                    _keyring().delete_password("vacuum-"+previous[len(PLACEHOLDER):], self.key)
                except Exception:
                    # Delivery must remain disabled even if the keyring is offline.
                    return {**self.status(), "cleanup_failed":True}
            return self.status()

    def send(self, generation, event):
        with self.lock:
            config = self.settings()
            if self.generation != generation or not config:
                return None
        try:
            self.deliver(config, event)
            ok = True
        except (OSError, http.client.HTTPException, ValueError, RuntimeError, ImportError):
            # Transport exceptions can contain a token or a broker address.
            ok = False
        result = {"ok":ok, "at":time.time(), "kind":event["kind"]}
        with self.lock:
            if generation != self.generation:
                return None
            self.last = result
        return result

    def run(self):
        while True:
            job = self.jobs.get()
            try:
                self.send(*job)
            finally:
                self.jobs.task_done()

    def forward(self, kind, data):
        if not os.getenv(self.key) or kind not in webhook.SENT:
            return False
        with self.lock:
            cfg = self.settings()
            if not cfg or (cfg.mode=="problems" and not webhook.important(kind, data)):
                return False
            if not self.worker or not self.worker.is_alive():
                self.worker = threading.Thread(target=self.run, name=self.key, daemon=True)
                self.worker.start()
            try:
                self.jobs.put_nowait((self.generation, message(kind, data)))
            except queue.Full:
                self.last = {"ok":False, "at":time.time(), "kind":"overflow"}
                return False
        return True


channels = {"telegram":Channel("telegram", Telegram, telegram), "mqtt":Channel("mqtt", Broker, mqtt)}
Name = Literal["telegram", "mqtt"]


@router.get("")
async def status(req: Request):
    guard(req)
    return {name:channel.status() for name,channel in channels.items()}


@router.post("/{name}")
async def configure(name: Name, req: Request):
    guard(req)
    data = bytearray()
    async for chunk in req.stream():
        if len(data)+len(chunk)>4096:
            raise HTTPException(413, "Слишком большой запрос")
        data.extend(chunk)
    try:
        cfg = channels[name].model.model_validate_json(data)
    except ValidationError:
        # Avoid FastAPI's default reflection of invalid input, including a token.
        raise HTTPException(422, "Проверьте параметры канала и защищённое соединение.") from None
    return channels[name].replace(cfg)


@router.delete("/{name}")
async def disable(name: Name, req: Request):
    guard(req)
    return channels[name].replace(None)


@router.post("/{name}/test")
async def test_delivery(name: Name, req: Request):
    guard(req)
    channel = channels[name]
    result = await asyncio.to_thread(channel.send, channel.generation, message("test", {}))
    if result is None:
        raise HTTPException(409, "Сначала сохраните настройки канала.")
    return result
