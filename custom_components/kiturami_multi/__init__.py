"""Kiturami IoT Multi Manager integration."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import KrbAPI, KrbAuthError, KrbClient, KrbError
from .const import DEFAULT_SCAN_INTERVAL, PLATFORMS
from .coordinator import KituramiCoordinator, KituramiData

type KituramiConfigEntry = ConfigEntry[KituramiData]


def scan_interval_minutes(entry: ConfigEntry) -> int:
    """Return the polling interval, preferring the options set after setup."""
    return int(
        entry.options.get(
            CONF_SCAN_INTERVAL,
            entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )
    )


async def async_setup_entry(hass: HomeAssistant, entry: KituramiConfigEntry) -> bool:
    """Set up the integration from a config entry."""
    client = KrbClient(
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        async_get_clientsession(hass),
    )
    try:
        await client.async_login()
        rooms = await client.async_get_room_devices()
    except KrbAuthError as ex:
        raise ConfigEntryAuthFailed(f"귀뚜라미 멀티 매니저 인증 실패: {ex}") from ex
    except KrbError as ex:
        raise ConfigEntryNotReady(f"귀뚜라미 멀티 매니저 연결 실패: {ex}") from ex
    if not rooms:
        raise ConfigEntryNotReady("멀티 매니저 계정에서 각방 조절기를 찾지 못했습니다")

    api = KrbAPI(client)
    coordinator = KituramiCoordinator(
        hass,
        entry,
        api,
        rooms,
        timedelta(minutes=scan_interval_minutes(entry)),
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = KituramiData(api=api, coordinator=coordinator, rooms=rooms)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KituramiConfigEntry) -> bool:
    """Unload the integration."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
