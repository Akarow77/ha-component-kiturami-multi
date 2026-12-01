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

from .api import KrbAPI, KrbAuthError, KrbError
from .const import CONF_KEEP_WARM_ROOMS, DOMAIN, KEEP_WARM_NAME_HINT
from .protocol import RoomDevice

_LOGGER = logging.getLogger(__name__)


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

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        data: dict[str, dict[str, Any]] = {}
        last_error: KrbError | None = None
        # Requests are sent one at a time: the cloud API is shared by every
        # room and the app itself never queries rooms in parallel.
        for room in self.rooms:
            try:
                result = await self.api.async_device_mode_info(
                    room.parent_id, room.node_id, room.room_id
                )
            except KrbAuthError as ex:
                raise ConfigEntryAuthFailed(str(ex)) from ex
            except KrbError as ex:
                _LOGGER.warning("%s 상태 조회 실패: %s", room.name, ex)
                last_error = ex
                continue
            if result:
                data[room_key(room)] = result
            else:
                _LOGGER.debug("%s 상태 응답에 방 정보가 없습니다", room.name)

        if not data and last_error is not None:
            raise UpdateFailed(f"각방 상태 조회 실패: {last_error}") from last_error
        return data
