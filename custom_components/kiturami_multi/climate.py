"""Climate entities for Kiturami IoT Multi Manager rooms."""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from enum import StrEnum
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import KituramiConfigEntry
from .api import KrbAPI, KrbError
from .const import DEFAULT_HEAT_TEMP, DOMAIN, MAX_TEMP, MIN_TEMP, MODEL, TITLE
from .coordinator import KituramiCoordinator, keep_warm_room_keys, room_key
from .protocol import (
    RoomDevice,
    heating_demand,
    temperature_from_hex,
    whole_degrees,
)

_LOGGER = logging.getLogger(__name__)

# Only one control command is sent to the cloud at a time per entry.
PARALLEL_UPDATES = 1

DEVICE_MODE_OFF = "0101"
DEVICE_MODE_AWAY = "0106"
TARGET_TEMPERATURE_KEYS = ("value", "currentValue", "realValue", "selectValue")
ATTR_HEAT_TEMPERATURE = "heat_temperature"
NATIVE_TEMPERATURE_API = hasattr(ClimateEntity, "native_current_temperature")


class PresetMode(StrEnum):
    """Modes confirmed to carry a per-room identifier."""

    HEAT = "난방"
    AWAY = "외출"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KituramiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one climate entity per room controller."""
    data = entry.runtime_data
    keep_warm = keep_warm_room_keys(entry, data.rooms)
    async_add_entities(
        KituramiRoomClimate(
            data.coordinator, data.api, room, room_key(room) in keep_warm
        )
        for room in data.rooms
    )


class KituramiRoomClimate(
    CoordinatorEntity[KituramiCoordinator], ClimateEntity, RestoreEntity
):
    """A single room attached to a Kiturami Multi Manager.

    A "keep warm" room (normally the living room) shares its controller with
    the boiler's hot water. Cutting its power would also cut hot water, so
    for that room "off" means the minimum target temperature, and "on"
    restores the last heating temperature.
    """

    _attr_has_entity_name = True
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_preset_modes = [PresetMode.HEAT, PresetMode.AWAY]
    _attr_precision = 1
    _attr_min_temp = MIN_TEMP
    _attr_max_temp = MAX_TEMP
    _attr_target_temperature_step = 1
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    # Home Assistant 2026.11 renamed the temperature members to native_*;
    # the old names stop working in 2027.11. Provide whichever this core has.
    if NATIVE_TEMPERATURE_API:
        _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

        @property
        def native_current_temperature(self) -> float | None:
            return self._current_temperature

        @property
        def native_target_temperature(self) -> float | None:
            return self._target_temperature

    else:
        _attr_temperature_unit = UnitOfTemperature.CELSIUS

        @property
        def current_temperature(self) -> float | None:
            return self._current_temperature

        @property
        def target_temperature(self) -> float | None:
            return self._target_temperature

    _current_temperature: float | None = None
    _target_temperature: float | None = None

    def __init__(
        self,
        coordinator: KituramiCoordinator,
        api: KrbAPI,
        room: RoomDevice,
        keep_warm: bool = False,
    ) -> None:
        super().__init__(coordinator)
        self._api = api
        self._room = room
        self._key = room_key(room)
        self._keep_warm = keep_warm
        self._heat_temperature = float(DEFAULT_HEAT_TEMP)
        self._heat_temperature_seen = False
        self._device_mode = ""

        safe_node = room.node_id.replace(":", "_")
        self._attr_unique_id = f"{DOMAIN}-{safe_node}-{room.room_id}"
        self._attr_name = room.name
        self._attr_hvac_action = HVACAction.OFF
        self._attr_hvac_mode = HVACMode.OFF
        self._attr_preset_mode = PresetMode.HEAT
        self._attr_device_info = DeviceInfo(
            configuration_url="https://krb.co.kr",
            identifiers={(DOMAIN, room.node_id)},
            name=f"{TITLE} {room.device_name}",
            manufacturer="귀뚜라미",
            model=MODEL,
        )
        self._apply_state(coordinator.data.get(self._key) if coordinator.data else None)

    @property
    def available(self) -> bool:
        return super().available and bool(
            self.coordinator.data and self._key in self.coordinator.data
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes = {
            "parent_id": self._room.parent_id,
            "node_id": self._room.node_id,
            "room_id": self._room.room_id,
            "device_mode": self._device_mode,
        }
        if self._keep_warm:
            attributes[ATTR_HEAT_TEMPERATURE] = self._heat_temperature
        return attributes

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if not self._keep_warm or self._heat_temperature_seen:
            return
        # The device reports MIN_TEMP while the room is "off", so the
        # temperature to go back to survives restarts through the last state.
        last_state = await self.async_get_last_state()
        if last_state is None:
            return
        try:
            restored = float(last_state.attributes[ATTR_HEAT_TEMPERATURE])
        except KeyError, TypeError, ValueError:
            return
        if MIN_TEMP < restored <= MAX_TEMP:
            self._heat_temperature = restored

    @callback
    def _handle_coordinator_update(self) -> None:
        self._apply_state(
            self.coordinator.data.get(self._key) if self.coordinator.data else None
        )
        super()._handle_coordinator_update()

    def _apply_state(self, result: dict[str, Any] | None) -> None:
        """Copy one room's mode response onto the entity attributes."""
        if not result:
            return
        self._device_mode = str(result.get("deviceMode") or "")
        self._attr_hvac_mode = (
            HVACMode.OFF if self._device_mode == DEVICE_MODE_OFF else HVACMode.HEAT
        )
        self._attr_preset_mode = (
            PresetMode.AWAY
            if self._device_mode == DEVICE_MODE_AWAY
            else PresetMode.HEAT
        )

        current = result.get("currentTemp")
        target = next(
            (
                result[key]
                for key in TARGET_TEMPERATURE_KEYS
                if result.get(key) not in (None, "")
            ),
            None,
        )
        try:
            if current not in (None, ""):
                self._current_temperature = temperature_from_hex(current)
            if target is not None:
                self._target_temperature = temperature_from_hex(target)
        except TypeError, ValueError:
            _LOGGER.debug("온도 응답을 해석하지 못했습니다: %s", result)
        if self._keep_warm and self._device_mode not in (
            DEVICE_MODE_OFF,
            DEVICE_MODE_AWAY,
        ):
            if self._is_keep_warm_off(self._target_temperature):
                self._attr_hvac_mode = HVACMode.OFF
            elif self._target_temperature is not None:
                self._remember_heat_temperature(self._target_temperature)
        self._update_hvac_action()

    @staticmethod
    def _is_keep_warm_off(target: float | None) -> bool:
        return target is not None and target <= MIN_TEMP

    def _remember_heat_temperature(self, temperature: float) -> None:
        self._heat_temperature = temperature
        self._heat_temperature_seen = True

    def _update_hvac_action(self) -> None:
        """Expose the same heat-demand estimate used by Multi Manager."""
        if self._attr_hvac_mode == HVACMode.OFF:
            self._attr_hvac_action = HVACAction.OFF
        elif heating_demand(self._current_temperature, self._target_temperature):
            self._attr_hvac_action = HVACAction.HEATING
        else:
            self._attr_hvac_action = HVACAction.IDLE

    async def _async_control(self, action: str, request: Awaitable[None]) -> None:
        """Send one command, turning API failures into a readable HA error."""
        try:
            await request
        except KrbError as ex:
            raise HomeAssistantError(f"{self._room.name} {action} 실패: {ex}") from ex

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if kwargs.get(ATTR_HVAC_MODE) == HVACMode.OFF:
            await self.async_set_hvac_mode(HVACMode.OFF)
            return
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None:
            if (hvac_mode := kwargs.get(ATTR_HVAC_MODE)) is not None:
                await self.async_set_hvac_mode(hvac_mode)
            return
        # The 0102 command used by Multi Manager applies heat mode and the
        # target temperature together. Sending a separate power-on command
        # immediately before it can make the controller drop the second
        # request.
        # The controller only takes whole degrees; show what is really sent.
        await self._async_send_temperature(float(whole_degrees(temperature)))

    async def _async_send_temperature(self, temperature: float) -> None:
        await self._async_control(
            "온도 설정",
            self._api.async_set_temperature(
                self._room.node_id, self._room.room_id, temperature
            ),
        )
        self._attr_hvac_mode = HVACMode.HEAT
        self._attr_preset_mode = PresetMode.HEAT
        self._target_temperature = temperature
        if self._keep_warm:
            if self._is_keep_warm_off(temperature):
                self._attr_hvac_mode = HVACMode.OFF
            else:
                self._remember_heat_temperature(temperature)
        self._update_hvac_action()
        self.async_write_ha_state()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == PresetMode.HEAT and self._keep_warm:
            await self._async_send_temperature(self._heat_temperature)
            return
        if preset_mode == PresetMode.HEAT:
            request = self._api.async_turn_on(self._room.node_id, self._room.room_id)
        elif preset_mode == PresetMode.AWAY:
            request = self._api.async_set_away(self._room.node_id, self._room.room_id)
        else:
            raise ValueError(f"지원하지 않는 각방 모드: {preset_mode}")
        await self._async_control("모드 변경", request)
        self._attr_hvac_mode = HVACMode.HEAT
        self._attr_preset_mode = preset_mode
        self._update_hvac_action()
        self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if self._keep_warm and hvac_mode in (HVACMode.HEAT, HVACMode.OFF):
            # One 0102 command sets heat mode and the target together, so the
            # controller keeps running for hot water in both directions.
            await self._async_send_temperature(
                self._heat_temperature
                if hvac_mode == HVACMode.HEAT
                else float(MIN_TEMP)
            )
            return
        if hvac_mode == HVACMode.HEAT:
            request = self._api.async_turn_on(self._room.node_id, self._room.room_id)
        elif hvac_mode == HVACMode.OFF:
            request = self._api.async_turn_off(self._room.node_id, self._room.room_id)
        else:
            raise ValueError(f"지원하지 않는 HVAC 모드: {hvac_mode}")
        await self._async_control("전원 제어", request)
        self._attr_hvac_mode = hvac_mode
        if hvac_mode == HVACMode.HEAT:
            self._attr_preset_mode = PresetMode.HEAT
        self._update_hvac_action()
        self.async_write_ha_state()

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
