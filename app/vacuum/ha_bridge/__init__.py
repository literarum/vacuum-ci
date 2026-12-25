"""Vacuum bridge: a small part of Vacuum inside its own Home Assistant.

Home Assistant's vacuum.send_command says «done» even when the robot answered «unknown type», and
gives nobody the answer. The ECOVACS integration already holds one long-lived session with the
robot; this component uses that very session — no second sign-in, no second connection:

- vacuum_bridge.ask {entity_id, command, params} → the robot's answer {code, msg, data};
- vacuum_bridge.logs {entity_id} → the robot's own list of cleanings from the ECOVACS cloud;
- event «vacuum_bridge_message» {command, data} for every message the robot sends by itself.

It stores nothing and sends nothing anywhere but to the robot. Every reach into the integration is
guarded: if Home Assistant changes inside, the services answer «unavailable» and Vacuum goes back to
its older ways.
"""
from __future__ import annotations

from datetime import timedelta
import json
import logging
import re

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_track_time_interval

DOMAIN = "vacuum_bridge"
EVENT = "vacuum_bridge_message"
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{1,60}")
# Chatty map pieces are of no use to Vacuum and large.
QUIET = ("onMinorMap", "onMajorMap", "onMapTrace", "onMapTrace_V2", "onMapInfo_V2", "onArInfo", "onMI")
_LOGGER = logging.getLogger(__name__)


def _controllers(hass):
    for entry in hass.config_entries.async_entries("ecovacs"):
        controller = getattr(entry, "runtime_data", None)
        if controller is not None and hasattr(controller, "devices"):
            yield controller


def _device(hass, entity_id):
    entry = er.async_get(hass).async_get(entity_id)
    device = dr.async_get(hass).async_get(entry.device_id) if entry and entry.device_id else None
    dids = {i[1] for i in device.identifiers if i[0] == "ecovacs"} if device else set()
    for controller in _controllers(hass):
        for dev in controller.devices:
            if dev.device_info["did"] in dids:
                return dev
    raise HomeAssistantError("ECOVACS robot unavailable")


def _body(message):
    """{code, msg, data} wherever ECOVACS put the body."""
    if isinstance(message, (str, bytes, bytearray)):
        message = json.loads(message)
    for _ in range(4):
        if not isinstance(message, dict):
            break
        if isinstance(message.get("body"), dict):
            b = message["body"]
            return {"code": b.get("code"), "msg": str(b.get("msg") or "")[:120], "data": b.get("data")}
        message = message.get("resp")
    return None


async def async_setup(hass: HomeAssistant, config) -> bool:
    tapped = "_vacuum_bridge"

    def tap(_now=None):
        for controller in _controllers(hass):
            client = getattr(controller, "_mqtt_client", None)
            original = getattr(client, "_handle_atr", None)
            if original is None or getattr(client, tapped, False):
                continue

            def handle(topic_split, payload, original=original):
                original(topic_split, payload)
                try:
                    name = topic_split[2]
                    if name in QUIET or len(payload) > 20000:
                        return
                    body = _body(payload)
                    if body:
                        hass.bus.async_fire(EVENT, {"command": name, "did": topic_split[3], "data": body["data"]})
                except Exception as exc:  # never disturb the integration
                    _LOGGER.debug("message not forwarded: %s", type(exc).__name__)

            client._handle_atr = handle
            setattr(client, tapped, True)

    async def ask(call: ServiceCall):
        from deebot_client.commands.json.custom import CustomCommand

        command = call.data["command"]
        params = call.data.get("params") or {}
        if not isinstance(command, str) or not NAME.fullmatch(command) or not isinstance(params, (dict, list)):
            raise HomeAssistantError("Invalid command")
        raw = await _device(hass, call.data["entity_id"]).execute_command(CustomCommand(command, params))
        body = _body(raw)
        if body is None:
            return {"code": None, "msg": str((raw or {}).get("debug") or (raw or {}).get("errno") or "no answer")[:120], "data": None}
        return body

    async def logs(call: ServiceCall):
        from deebot_client.commands.json.clean_logs import GetCleanLogs

        raw = await _device(hass, call.data["entity_id"]).execute_command(GetCleanLogs(30))
        rows = raw.get("logs") if isinstance(raw, dict) else None
        keep = ("ts", "type", "area", "last", "stopReason", "imageUrl", "id")
        return {"logs": [{k: r.get(k) for k in keep} for r in rows if isinstance(r, dict)] if isinstance(rows, list) else None}

    hass.services.async_register(DOMAIN, "ask", ask, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, "logs", logs, supports_response=SupportsResponse.ONLY)
    tap()
    async_track_time_interval(hass, tap, timedelta(seconds=20))
    return True
