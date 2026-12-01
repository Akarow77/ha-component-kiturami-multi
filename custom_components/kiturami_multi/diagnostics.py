"""Diagnostics for Kiturami IoT Multi Manager.

The API is undocumented and field names differ between accounts, so the
downloadable diagnostics show which rooms were found and the raw mode
responses, with account details and controller serials removed.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import KituramiConfigEntry
from .coordinator import room_key

TO_REDACT = {CONF_PASSWORD, CONF_USERNAME, "node_id", "nodeId", "deviceTopic"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: KituramiConfigEntry
) -> dict[str, Any]:
    data = entry.runtime_data
    states = data.coordinator.data or {}
    controllers = list(dict.fromkeys(room.node_id for room in data.rooms))
    rooms = []
    for room in data.rooms:
        rooms.append(
            {
                # Keep rooms grouped by controller without exposing the serial.
                "controller": controllers.index(room.node_id) + 1,
                "room": async_redact_data(asdict(room), TO_REDACT),
                "state": async_redact_data(states.get(room_key(room)), TO_REDACT),
            }
        )
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "login_scheme": data.api.client.login_scheme,
        "last_update_success": data.coordinator.last_update_success,
        "rooms": rooms,
    }
