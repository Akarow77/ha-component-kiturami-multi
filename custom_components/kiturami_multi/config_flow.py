"""Config flow for Kiturami IoT Multi Manager."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from aiohttp import ClientSession
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import KrbAuthError, KrbClient, KrbError
from .const import CONF_KEEP_WARM_ROOMS, DEFAULT_SCAN_INTERVAL, DOMAIN, TITLE
from .coordinator import keep_warm_room_keys, room_key

SCAN_INTERVAL_VALIDATOR = vol.All(vol.Coerce(int), vol.Range(min=1, max=60))

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Required(
            CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
        ): SCAN_INTERVAL_VALIDATOR,
    }
)
STEP_REAUTH_DATA_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): str})


async def async_validate_login(
    username: str, password: str, session: ClientSession
) -> dict[str, str]:
    client = KrbClient(username, password, session)
    try:
        await client.async_login()
        devices = await client.async_get_room_devices()
    except KrbAuthError:
        return {"base": "invalid_auth"}
    except KrbError:
        return {"base": "cannot_connect"}
    if not devices:
        return {"base": "no_rooms"}
    return {}


class KituramiMultiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure a Multi Manager account."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return KituramiMultiOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(
                f"{DOMAIN}_multi_{user_input[CONF_USERNAME]}"
            )
            self._abort_if_unique_id_configured()
            errors = await async_validate_login(
                user_input[CONF_USERNAME],
                user_input[CONF_PASSWORD],
                async_get_clientsession(self.hass),
            )
            if not errors:
                return self.async_create_entry(
                    title=f"{TITLE} 멀티 ({user_input[CONF_USERNAME]})",
                    data=user_input,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA, user_input
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Ask for a new password after the stored one stops working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        username = entry.data[CONF_USERNAME]
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await async_validate_login(
                username,
                user_input[CONF_PASSWORD],
                async_get_clientsession(self.hass),
            )
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_REAUTH_DATA_SCHEMA,
            description_placeholders={"username": username},
            errors=errors,
        )


class KituramiMultiOptionsFlow(OptionsFlow):
    """Change the polling interval without removing the account."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={**self.config_entry.options, **user_input}
            )

        entry = self.config_entry
        current = entry.options.get(
            CONF_SCAN_INTERVAL,
            entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )
        schema: dict[Any, Any] = {
            vol.Required(CONF_SCAN_INTERVAL, default=current): SCAN_INTERVAL_VALIDATOR,
        }
        # Room choices need the discovered rooms, which exist only while the
        # entry is loaded; otherwise the saved selection is left unchanged.
        if (data := getattr(entry, "runtime_data", None)) is not None:
            rooms = {room_key(room): room.name for room in data.rooms}
            selected = [
                key for key in keep_warm_room_keys(entry, data.rooms) if key in rooms
            ]
            schema[vol.Optional(CONF_KEEP_WARM_ROOMS, default=selected)] = (
                cv.multi_select(rooms)
            )
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))
