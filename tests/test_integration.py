"""Home Assistant tests for setup, config flow, entities and diagnostics."""

from __future__ import annotations

from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.climate import (
    ATTR_HVAC_ACTION,
    ATTR_HVAC_MODE,
    ATTR_PRESET_MODE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_TEMPERATURE,
    SERVICE_TURN_OFF,
    HVACAction,
    HVACMode,
)
from homeassistant.components.climate import (
    DOMAIN as CLIMATE_DOMAIN,
)
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.kiturami_multi.api import (
    KrbAuthError,
    KrbConnectionError,
    KrbError,
)
from custom_components.kiturami_multi.const import DOMAIN
from custom_components.kiturami_multi.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import NODE_ID, USER_INPUT


async def _setup(hass: HomeAssistant, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _room_entity(hass: HomeAssistant, room_id: str) -> str:
    states = hass.states.async_all(CLIMATE_DOMAIN)
    return next(s.entity_id for s in states if s.attributes["room_id"] == room_id)


def _living_room_entity(hass: HomeAssistant) -> str:
    return _room_entity(hass, "01")


def _bedroom_entity(hass: HomeAssistant) -> str:
    return _room_entity(hass, "02")


def _controls(mock_client) -> list[tuple]:
    return [
        call.args
        for call in mock_client._async_post.call_args_list
        if call.args[0] == "device/deviceControl"
    ]


async def test_setup_creates_one_entity_per_room(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    states = {s.attributes["room_id"]: s for s in hass.states.async_all(CLIMATE_DOMAIN)}
    assert set(states) == {"01", "02"}

    living = states["01"]
    assert living.state == HVACMode.HEAT
    assert living.attributes["current_temperature"] == 20
    assert living.attributes[ATTR_TEMPERATURE] == 22
    assert living.attributes[ATTR_HVAC_ACTION] == HVACAction.HEATING
    assert "last_updated" not in living.attributes

    assert states["02"].state == HVACMode.OFF
    assert states["02"].attributes[ATTR_HVAC_ACTION] == HVACAction.OFF


async def test_rooms_are_polled_once_per_interval(
    hass: HomeAssistant,
    config_entry,
    mock_client,
    mode_info,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, config_entry)
    calls = mock_client._async_post.call_count
    assert calls == 2  # one mode request per room for the first refresh

    mode_info["01"]["currentTemp"] = "16"
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert mock_client._async_post.call_count == calls + 2
    entity_id = _living_room_entity(hass)
    state = hass.states.get(entity_id)
    assert state.attributes["current_temperature"] == 22
    assert state.attributes[ATTR_HVAC_ACTION] == HVACAction.IDLE


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_failing_room_keeps_last_state_then_goes_unavailable(
    hass: HomeAssistant,
    config_entry,
    mock_client,
    mode_info,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, config_entry)
    bedroom = _bedroom_entity(hass)
    del mode_info["02"]

    # Two failed updates in a row: still the last known state.
    for _ in range(2):
        await _tick(hass, freezer)
        assert hass.states.get(bedroom).state == HVACMode.OFF

    await _tick(hass, freezer)
    assert hass.states.get(bedroom).state == STATE_UNAVAILABLE
    assert hass.states.get(_living_room_entity(hass)).state == HVACMode.HEAT

    mode_info["02"] = {"deviceMode": "0102", "currentTemp": "15", "value": "14"}
    await _tick(hass, freezer)
    assert hass.states.get(bedroom).state == HVACMode.HEAT


async def test_server_down_skips_remaining_rooms_and_keeps_state(
    hass: HomeAssistant,
    config_entry,
    mock_client,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, config_entry)
    living = _living_room_entity(hass)
    mock_client._async_post.reset_mock()
    mock_client._async_post.side_effect = KrbConnectionError("timeout")

    await _tick(hass, freezer)
    # One failed request per update, not one per room.
    assert mock_client._async_post.call_count == 1
    assert hass.states.get(living).state == HVACMode.HEAT

    await _tick(hass, freezer)
    await _tick(hass, freezer)
    assert hass.states.get(living).state == STATE_UNAVAILABLE


async def test_setup_retries_when_cloud_is_down(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    mock_client.async_login.side_effect = KrbConnectionError("down")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_rejected_password_starts_reauth(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    mock_client.async_login.side_effect = KrbAuthError("bad password")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


async def test_set_temperature_sends_single_command(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)
    entity_id = _living_room_entity(hass)

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 24},
        blocking=True,
    )

    assert _controls(mock_client) == [
        (
            "device/deviceControl",
            {
                "nodeIds": [NODE_ID],
                "actionID": "0102",
                "actionData": "010000001800",
            },
        )
    ]
    assert hass.states.get(entity_id).attributes[ATTR_TEMPERATURE] == 24


async def test_half_degree_is_sent_and_shown_as_whole_degree(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)
    entity_id = _bedroom_entity(hass)

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 22.5},
        blocking=True,
    )

    assert [args[1]["actionData"] for args in _controls(mock_client)] == [
        "020000001700"
    ]
    assert hass.states.get(entity_id).attributes[ATTR_TEMPERATURE] == 23


async def test_set_temperature_with_off_mode_turns_room_off(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)
    entity_id = _bedroom_entity(hass)

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_TEMPERATURE,
        {ATTR_ENTITY_ID: entity_id, ATTR_TEMPERATURE: 24, ATTR_HVAC_MODE: "off"},
        blocking=True,
    )

    assert [args[1]["actionData"] for args in _controls(mock_client)] == [
        "020000000002"
    ]
    assert hass.states.get(entity_id).state == HVACMode.OFF


async def test_turn_off_and_presets(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)
    entity_id = _bedroom_entity(hass)

    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    assert hass.states.get(entity_id).state == HVACMode.OFF

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_PRESET_MODE,
        {ATTR_ENTITY_ID: entity_id, ATTR_PRESET_MODE: "외출"},
        blocking=True,
    )
    state = hass.states.get(entity_id)
    assert state.state == HVACMode.HEAT
    assert state.attributes[ATTR_PRESET_MODE] == "외출"

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: entity_id, ATTR_HVAC_MODE: HVACMode.HEAT},
        blocking=True,
    )
    assert hass.states.get(entity_id).attributes[ATTR_PRESET_MODE] == "난방"

    assert [args[1]["actionID"] for args in _controls(mock_client)] == [
        "0101",
        "0106",
        "0101",
    ]


async def test_control_failure_raises_readable_error(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)
    entity_id = _living_room_entity(hass)
    mock_client._async_post.side_effect = KrbError("rejected")

    with pytest.raises(HomeAssistantError, match="rejected"):
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )
    assert hass.states.get(entity_id).state == HVACMode.HEAT


async def test_user_flow_creates_entry(hass: HomeAssistant, mock_client) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(USER_INPUT)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == USER_INPUT
    assert result["result"].unique_id == f"{DOMAIN}_multi_user"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (KrbAuthError("bad"), "invalid_auth"),
        (KrbConnectionError("down"), "cannot_connect"),
    ],
)
async def test_user_flow_errors_then_recovers(
    hass: HomeAssistant, mock_client, error, expected
) -> None:
    mock_client.async_login.side_effect = error
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(USER_INPUT)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}

    mock_client.async_login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(USER_INPUT)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_without_rooms(hass: HomeAssistant, mock_client) -> None:
    mock_client.async_get_room_devices.return_value = []
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(USER_INPUT)
    )
    assert result["errors"] == {"base": "no_rooms"}


async def test_user_flow_rejects_duplicate_account(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(USER_INPUT)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_client.async_login.assert_not_called()


async def test_reauth_updates_password(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)

    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    mock_client.async_login.side_effect = KrbAuthError("bad")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    mock_client.async_login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-secret"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_PASSWORD] == "new-secret"


async def test_options_change_scan_interval(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 5}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {
        CONF_SCAN_INTERVAL: 5,
        "keep_warm_rooms": [f"{NODE_ID}-01"],  # living room preselected by name
    }
    coordinator = config_entry.runtime_data.coordinator
    assert coordinator.update_interval == timedelta(minutes=5)


async def test_diagnostics_redact_account_and_serial(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)

    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)

    text = str(diagnostics)
    assert "secret" not in text
    assert NODE_ID not in text
    assert [room["state"]["deviceMode"] for room in diagnostics["rooms"]] == [
        "0102",
        "0101",
    ]
    assert {room["controller"] for room in diagnostics["rooms"]} == {1}


async def test_living_room_off_sets_minimum_temperature(
    hass: HomeAssistant,
    config_entry,
    mock_client,
    mode_info,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Turning the living room off must keep hot water: 5°C, not power off."""
    await _setup(hass, config_entry)
    entity_id = _living_room_entity(hass)
    assert hass.states.get(entity_id).attributes["heat_temperature"] == 22

    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    state = hass.states.get(entity_id)
    assert state.state == HVACMode.OFF
    assert state.attributes[ATTR_TEMPERATURE] == 5
    assert state.attributes["heat_temperature"] == 22

    # The controller now reports heat mode at 5°C; it must still read as off.
    mode_info["01"]["value"] = "05"
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == HVACMode.OFF

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: entity_id, ATTR_HVAC_MODE: HVACMode.HEAT},
        blocking=True,
    )
    state = hass.states.get(entity_id)
    assert state.state == HVACMode.HEAT
    assert state.attributes[ATTR_TEMPERATURE] == 22

    # Both directions use the single 0102 temperature command; never 0101 off.
    assert [args[1] for args in _controls(mock_client)] == [
        {"nodeIds": [NODE_ID], "actionID": "0102", "actionData": "010000000500"},
        {"nodeIds": [NODE_ID], "actionID": "0102", "actionData": "010000001600"},
    ]


async def test_keep_warm_rooms_can_be_changed_in_options(
    hass: HomeAssistant, config_entry, mock_client
) -> None:
    await _setup(hass, config_entry)

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SCAN_INTERVAL: 1, "keep_warm_rooms": [f"{NODE_ID}-02"]},
    )
    await hass.async_block_till_done()
    assert config_entry.options["keep_warm_rooms"] == [f"{NODE_ID}-02"]

    living = _living_room_entity(hass)
    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: living}, blocking=True
    )
    bedroom = _bedroom_entity(hass)
    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: bedroom}, blocking=True
    )
    assert [args[1]["actionData"] for args in _controls(mock_client)] == [
        "010000000002",
        "020000000500",
    ]


async def test_living_room_restores_heat_temperature_after_restart(
    hass: HomeAssistant, config_entry, mock_client, mode_info
) -> None:
    """Started while "off" at 5°C, turning on goes back to the saved target."""
    mode_info["01"]["value"] = "05"
    config_entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        CLIMATE_DOMAIN,
        DOMAIN,
        f"{DOMAIN}-{NODE_ID.replace(':', '_')}-01",
        suggested_object_id="living",
        config_entry=config_entry,
    )
    mock_restore_cache(hass, [State("climate.living", "off", {"heat_temperature": 24})])
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("climate.living").state == HVACMode.OFF
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: "climate.living", ATTR_HVAC_MODE: HVACMode.HEAT},
        blocking=True,
    )
    assert [args[1]["actionData"] for args in _controls(mock_client)] == [
        "010000001800"
    ]
