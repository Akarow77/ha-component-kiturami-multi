"""Shared fixtures for the Home Assistant tests."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kiturami_multi.const import DOMAIN
from custom_components.kiturami_multi.protocol import RoomDevice

NODE_ID = "12010100:12:345678"
ROOMS = [
    RoomDevice("1", NODE_ID, "01", "거실", "우리집"),
    RoomDevice("1", NODE_ID, "02", "안방", "우리집"),
]
USER_INPUT = {
    CONF_USERNAME: "user",
    CONF_PASSWORD: "secret",
    CONF_SCAN_INTERVAL: 1,
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    return


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="귀뚜라미 멀티 (user)",
        unique_id=f"{DOMAIN}_multi_user",
        data=dict(USER_INPUT),
    )


@pytest.fixture
def mode_info() -> dict[str, dict[str, Any]]:
    """Mode responses by room id; tests edit this to change device state."""
    return {
        "01": {"deviceMode": "0102", "currentTemp": "14", "value": "16"},
        "02": {"deviceMode": "0101", "currentTemp": "15", "value": "14"},
    }


@pytest.fixture
def mock_client(mode_info) -> Generator[AsyncMock]:
    """Replace the cloud client everywhere it is created."""
    with (
        patch(
            "custom_components.kiturami_multi.KrbClient", autospec=True
        ) as client_cls,
        patch("custom_components.kiturami_multi.config_flow.KrbClient", new=client_cls),
    ):
        client = client_cls.return_value
        client.login_scheme = "current"
        client.auth_key = "key"
        client.async_login.return_value = "key"
        client.async_get_room_devices.return_value = list(ROOMS)

        async def post(path: str, payload: dict[str, Any], **_: Any):
            if path == "device/getDeviceModeInfo":
                return dict(mode_info.get(payload["slaveId"], {}))
            return {"responseCode": "100"}

        client._async_post.side_effect = post
        yield client
