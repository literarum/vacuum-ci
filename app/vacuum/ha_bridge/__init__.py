"""Vacuum bridge: a small part of Vacuum inside its own Home Assistant.

Home Assistant's vacuum.send_command says «done» even when the robot answered «unknown type», and
gives nobody the answer. The ECOVACS integration already holds one long-lived session with the
robot; this component uses that very session — no second sign-in, no second connection:

- vacuum_bridge.ask {entity_id, command, params} → the robot's answer {code, msg, data};
- vacuum_bridge.logs {entity_id} → the robot's own list of cleanings from the ECOVACS cloud;
- vacuum_bridge.act {entity_id, action} → start / pause / resume / stop / dock / locate with the very
  command the robot's profile uses, and the robot's answer to it (Home Assistant's own services say
  «done» whatever the robot said);
- event «vacuum_bridge_message» {command, data} for every message the robot sends by itself.

It also mends one state (seen on a DEEBOT T30C, 25.12.2026): deebot-client takes «robot idle, station
idle» for no news at all (messages/json/work_state.py: (None, IDLE)), so a robot that was stopped on
its way home stayed «returning» in Home Assistant for good. Here that message asks for the charging
state, and the robot becomes «docked» or «idle».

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


def _at_rest(data):
    """«Robot idle, station idle»: the one pair of states deebot-client passes over in silence."""
    if not isinstance(data, dict) or data.get("paused") == 1:
        return False
    states = [(data.get(k) or {}).get("state") if isinstance(data.get(k), dict) else None for k in ("robotState", "stationState")]
    return states == ["idle", "idle"]


async def _settle(device):
    """Say where a resting robot is: on its station or not."""
    from deebot_client.commands.json.charge_state import GetChargeState
    from deebot_client.events import StateEvent
    from deebot_client.models import State

    last = device.events.get_last_event(StateEvent)
    if last is None or last.state in (State.DOCKED, State.IDLE):
        return
    body = _body(await device.execute_command(GetChargeState()))    # itself reports «docked» when charging
    data = body.get("data") if body else None
    if isinstance(data, dict) and data.get("isCharging") == 0:
        device.events.notify(StateEvent(State.IDLE))


async def async_setup(hass: HomeAssistant, config) -> bool:
    tapped = "_vacuum_bridge"

    def settle(did):
        for controller in _controllers(hass):
            for dev in controller.devices:
                if dev.device_info["did"] == did:
                    async def run(dev=dev):
                        try:
                            await _settle(dev)
                        except Exception as exc:  # never disturb the integration
                            _LOGGER.debug("state not settled: %s", type(exc).__name__)
                    hass.async_create_task(run())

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
                        if name == "onWorkState" and _at_rest(body["data"]):
                            settle(topic_split[3])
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

    async def act(call: ServiceCall):
        from deebot_client.commands.json.custom import CustomCommand
        from deebot_client.events import StateEvent
        from deebot_client.models import CleanAction, State

        dev = _device(hass, call.data["entity_id"])
        caps, action = dev.capabilities, call.data["action"]
        last = dev.events.get_last_event(StateEvent)
        paused = last is not None and last.state == State.PAUSED
        if action == "dock":
            command = caps.charge.execute()
        elif action == "locate":
            command = caps.play_sound.execute()
        elif action in ("start", "resume"):      # the choice deebot-client itself makes when it starts
            command = caps.clean.action.command(CleanAction.RESUME if paused else CleanAction.START)
        elif action in ("pause", "stop"):
            command = caps.clean.action.command(CleanAction(action))
        else:
            raise HomeAssistantError("Unknown action")
        # The same name and arguments as a custom command: only that one hands back a refusal.
        raw = await dev.execute_command(CustomCommand(command.NAME, command._args))
        body = _body(raw) or {"code": None, "msg": "no answer", "data": None}
        code = str(body.get("code"))
        if action == "dock" and code in ("0", "30007"):
            dev.events.notify(StateEvent(State.DOCKED if code == "30007" else State.RETURNING))
        return {**body, "command": command.NAME}

    async def logs(call: ServiceCall):
        from deebot_client.commands.json.clean_logs import GetCleanLogs

        raw = await _device(hass, call.data["entity_id"]).execute_command(GetCleanLogs(30))
        rows = raw.get("logs") if isinstance(raw, dict) else None
        keep = ("ts", "type", "area", "last", "stopReason", "imageUrl", "id")
        return {"logs": [{k: r.get(k) for k in keep} for r in rows if isinstance(r, dict)] if isinstance(rows, list) else None}

    hass.services.async_register(DOMAIN, "ask", ask, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, "act", act, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(DOMAIN, "logs", logs, supports_response=SupportsResponse.ONLY)
    tap()
    async_track_time_interval(hass, tap, timedelta(seconds=20))
    return True
