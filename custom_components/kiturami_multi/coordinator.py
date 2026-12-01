"""Shared polling for every room on a Multi Manager account."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import KrbAPI, KrbAuthError, KrbConnectionError, KrbError
from .const import CONF_KEEP_WARM_ROOMS, DOMAIN, KEEP_WARM_NAME_HINT
from .protocol import RoomDevice

_LOGGER = logging.getLogger(__name__)

# A room keeps its last known state until this many updates in a row fail,
# so the cloud's short hourly outages do not flip every room unavailable.
STALE_UPDATE_LIMIT = 3


def room_key(room: RoomDevice) -> str:
    """Return the key a room's state is stored under."""
    return f"{room.node_id}-{room.room_id}"


def keep_warm_room_keys(entry: ConfigEntry, rooms: list[RoomDevice]) -> set[str]:
    """Rooms turned "off" by lowering the temperature instead of the power.

    Until the user picks rooms in the options, the living room is chosen by
    name, because its controller also keeps the boiler's hot water running.
    """
    if CONF_KEEP_WARM_ROOMS in entry.options:
        return set(entry.options[CONF_KEEP_WARM_ROOMS])
    return {room_key(room) for room in rooms if KEEP_WARM_NAME_HINT in room.name}


@dataclass
class KituramiData:
    """Objects shared by the platforms of one config entry."""

    api: KrbAPI
    coordinator: KituramiCoordinator
    rooms: list[RoomDevice]


class KituramiCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Fetch every room once per interval instead of once per entity."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        api: KrbAPI,
        rooms: list[RoomDevice],
        update_interval: timedelta,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=update_interval,
        )
        self.api = api
        self.rooms = rooms
        self._failures: dict[str, int] = {}

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        previous = self.data or {}
        data: dict[str, dict[str, Any]] = {}
        last_error: KrbError | None = None
        server_down: KrbConnectionError | None = None
        # Requests are sent one at a time: the cloud API is shared by every
        # room and the app itself never queries rooms in parallel.
        for room in self.rooms:
            key = room_key(room)
            error: KrbError | None = server_down
            if error is None:
                try:
                    result = await self.api.async_device_mode_info(
                        room.parent_id, room.node_id, room.room_id
                    )
                except KrbAuthError as ex:
                    raise ConfigEntryAuthFailed(str(ex)) from ex
                except KrbConnectionError as ex:
                    # The server itself is unreachable (already retried once);
                    # asking for the remaining rooms would only fail again.
                    error = server_down = ex
                except KrbError as ex:
                    error = ex
                else:
                    if result:
                        data[key] = result
                    else:
                        error = KrbError("상태 응답에 방 정보가 없습니다")

            if error is None:
                if self._failures.pop(key, 0) and key not in previous:
                    _LOGGER.info("%s 상태 조회가 복구되었습니다", room.name)
                continue

            last_error = error
            failures = self._failures[key] = self._failures.get(key, 0) + 1
            if failures < STALE_UPDATE_LIMIT and key in previous:
                # Keep showing the last known state through a short outage.
                data[key] = previous[key]
                _LOGGER.debug(
                    "%s 상태 조회 실패 (%s회째, 이전 상태 유지): %s",
                    room.name,
                    failures,
                    error,
                )
            elif key in previous or failures == 1:
                # Logged once, when the room becomes unavailable.
                _LOGGER.warning("%s 상태 조회 실패: %s", room.name, error)

        if not data and last_error is not None:
            raise UpdateFailed(f"각방 상태 조회 실패: {last_error}") from last_error
        return data
