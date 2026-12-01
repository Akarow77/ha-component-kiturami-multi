"""Tests for the cloud client's retry and login behaviour."""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest

from custom_components.kiturami_multi.api import (
    KrbClient,
    KrbConnectionError,
    KrbTransientError,
)


class FakeResponse:
    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self._body = body

    async def text(self) -> str:
        return json.dumps(self._body)

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class FakeSession:
    """Return queued responses (or raise queued exceptions) in order."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post(self, url: str, *, json: dict[str, Any], **_: Any) -> FakeResponse:
        self.calls.append((url.rsplit("/api/", 1)[1], json))
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


OK = FakeResponse(200, {"responseCode": "100", "deviceMode": "0102"})


def _client(session: FakeSession) -> KrbClient:
    client = KrbClient("user", "secret", session)  # type: ignore[arg-type]
    client.retry_delay = 0
    client.auth_key = "key"
    return client


@pytest.mark.parametrize(
    "first", [TimeoutError(), FakeResponse(503, {}), FakeResponse(404, {})]
)
async def test_transient_failure_is_retried_once(first) -> None:
    session = FakeSession(first, OK)
    result = await _client(session)._async_post("device/getDeviceModeInfo", {})
    assert result["deviceMode"] == "0102"
    assert len(session.calls) == 2


async def test_second_transient_failure_is_raised() -> None:
    session = FakeSession(TimeoutError(), TimeoutError())
    with pytest.raises(KrbTransientError, match="시간 초과"):
        await _client(session)._async_post("device/getDeviceModeInfo", {})
    assert len(session.calls) == 2


async def test_other_http_errors_are_not_retried() -> None:
    session = FakeSession(FakeResponse(400, {}))
    with pytest.raises(KrbConnectionError, match="400"):
        await _client(session)._async_post("device/getDeviceModeInfo", {})
    assert len(session.calls) == 1


async def test_relogin_starts_with_the_shape_that_worked(caplog) -> None:
    rejected = FakeResponse(200, {"code": 102, "message": "Invalid request."})
    accepted = FakeResponse(200, {"responseCode": "100", "authKey": "new"})
    session = FakeSession(rejected, accepted, accepted)
    client = _client(session)

    await client.async_login()
    assert client.login_scheme == "legacy"
    # The expected rejection of the first shape is not a warning.
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    await client.async_login()
    assert [call[1].get("memberId") for call in session.calls] == [
        None,
        "user",
        "user",
    ]
