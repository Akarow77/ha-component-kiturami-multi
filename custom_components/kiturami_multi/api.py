"""Cloud API client for Kiturami IoT Multi Manager."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any

import aiohttp

from .const import KITURAMI_API_URL
from .protocol import (
    RoomDevice,
    away_action,
    device_nodes_from_response,
    indoor_heat_action,
    legacy_room_devices_from_response,
    mode_info_from_response,
    power_action,
    room_devices_from_response,
)

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = 15
# The cloud often answers 502/503, an occasional 404, or nothing at all for
# ~20 s at the top of every hour. These pass on their own, so one request is
# retried once after a short pause before it counts as a failure.
TRANSIENT_HTTP_STATUSES = frozenset({404, 500, 502, 503, 504})


def _response_field_names(payload: Any) -> list[str]:
    """Return response field names without logging account or device values."""
    fields: set[str] = set()

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            fields.update(str(key) for key in value)
            for nested in value.values():
                collect(nested)
        elif isinstance(value, list):
            for nested in value:
                collect(nested)

    collect(payload)
    return sorted(fields)


class KrbError(Exception):
    """Base exception for the Kiturami cloud API."""


class KrbAuthError(KrbError):
    """Raised when the account cannot be authenticated."""


class KrbConnectionError(KrbError):
    """Raised when the cloud API cannot be reached or decoded."""


class KrbTransientError(KrbConnectionError):
    """Raised when the cloud is briefly unavailable (timeout, 5xx)."""


class KrbClient:
    """Small HTTPS client matching Multi Manager 2.8.4."""

    retry_delay: float = 5

    def __init__(
        self,
        username: str,
        password: str,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self.username = username
        self._password = password
        self._session = session
        self.auth_key = ""
        self.login_scheme = ""
        self._login_lock = asyncio.Lock()

    async def _request_once(
        self,
        session: aiohttp.ClientSession,
        path: str,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> tuple[int, str]:
        async with session.post(
            f"{KITURAMI_API_URL}/{path.lstrip('/')}",
            headers=headers,
            json=payload,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as response:
            return response.status, await response.text()

    async def _async_post(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        authenticated: bool = True,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        headers = {"Content-Type": "application/json; charset=UTF-8"}
        # Multi Manager's OkHttp interceptor sends this header on every request,
        # including login where its value is an empty string.
        sent_key = self.auth_key if authenticated else ""
        headers["AUTH-KEY"] = sent_key

        try:
            status, text = await self._async_send(path, payload, headers)
        except KrbTransientError as ex:
            _LOGGER.debug("Kiturami %s failed, retrying: %s", path, ex)
            await asyncio.sleep(self.retry_delay)
            status, text = await self._async_send(path, payload, headers)

        if authenticated and retry_auth and status in (401, 403):
            await self._async_relogin(sent_key)
            return await self._async_post(path, payload, retry_auth=False)
        if status != 200:
            raise KrbConnectionError(f"귀뚜라미 서버 HTTP 오류 {status}")

        try:
            result = json.loads(text)
        except (TypeError, json.JSONDecodeError) as ex:
            raise KrbConnectionError("귀뚜라미 서버 응답을 해석할 수 없습니다") from ex
        if not isinstance(result, dict):
            raise KrbConnectionError(
                "귀뚜라미 서버가 예상하지 못한 응답을 반환했습니다"
            )
        # The API uses responseCode/responseMessage for normal responses, but
        # code/message for malformed requests and some gateway errors.
        code = result.get("responseCode", result.get("code"))
        if code not in (None, 100, 200, "100", "200"):
            message = (
                result.get("responseMessage")
                or result.get("errorMessage")
                or result.get("message")
                or f"API 오류 코드 {code}"
            )
            # Login tries the current then the legacy request shape, so a
            # rejected login attempt is expected; it is reported only if
            # every shape fails.
            _LOGGER.log(
                logging.DEBUG if path == "member/login" else logging.WARNING,
                "Kiturami API rejected %s: code=%s message=%s",
                path,
                code,
                message,
            )
            if authenticated and retry_auth and str(code) in {"101", "102", "103"}:
                await self._async_relogin(sent_key)
                return await self._async_post(path, payload, retry_auth=False)
            raise KrbError(str(message))
        return result

    async def _async_send(
        self, path: str, payload: dict[str, Any], headers: dict[str, str]
    ) -> tuple[int, str]:
        """Send one request; raise KrbTransientError for passing failures."""
        try:
            if self._session is not None:
                status, text = await self._request_once(
                    self._session, path, payload, headers
                )
            else:
                async with aiohttp.ClientSession() as session:
                    status, text = await self._request_once(
                        session, path, payload, headers
                    )
        except TimeoutError as ex:
            raise KrbTransientError(
                f"귀뚜라미 서버 응답 시간 초과 ({REQUEST_TIMEOUT}초)"
            ) from ex
        except aiohttp.ClientError as ex:
            raise KrbTransientError(f"귀뚜라미 서버 연결 실패: {ex}") from ex

        logged_response = "<redacted>" if path == "member/login" else text
        _LOGGER.debug(
            "Kiturami %s status=%s response=%s", path, status, logged_response
        )
        if status in TRANSIENT_HTTP_STATUSES:
            raise KrbTransientError(f"귀뚜라미 서버 HTTP 오류 {status}")
        return status, text

    async def _async_relogin(self, rejected_key: str) -> None:
        """Log in again unless another request already replaced the key."""
        async with self._login_lock:
            if self.auth_key == rejected_key:
                await self._async_login_unlocked()

    async def async_login(self) -> str:
        """Authenticate using current and legacy Multi Manager fields."""
        async with self._login_lock:
            return await self._async_login_unlocked()

    async def _async_login_unlocked(self) -> str:
        password_hash = hashlib.sha256(self._password.encode("utf-8")).hexdigest()
        # GsonBuilder.serializeNulls() is used by Multi Manager 2.8.4. Keep the
        # complete MemberModel shape so the request matches the app exactly.
        current_payload = {
            "appcode": None,
            "emailAddress": None,
            "memberRole": None,
            "mobileNumber": None,
            "newPassword": None,
            "nickname": None,
            "password": password_hash,
            "pushToken": None,
            "userIdentifier": self.username,
            "userName": None,
        }
        login_attempts = (
            ("current", current_payload),
            (
                "legacy",
                {"memberId": self.username, "password": password_hash},
            ),
        )
        if self.login_scheme == "legacy":
            # Re-logins go straight to the shape that worked last time.
            login_attempts = login_attempts[::-1]
        last_error = "아이디 또는 비밀번호를 확인하세요"

        for scheme, payload in login_attempts:
            try:
                result = await self._async_post(
                    "member/login",
                    payload,
                    authenticated=False,
                    retry_auth=False,
                )
            except KrbConnectionError:
                raise
            except KrbError as ex:
                last_error = str(ex)
                continue

            data = result.get("data")
            nested = data if isinstance(data, dict) else {}
            auth_key = (
                result.get("authenticationKey")
                or result.get("authKey")
                or nested.get("authenticationKey")
                or nested.get("authKey")
            )
            if auth_key:
                self.auth_key = str(auth_key)
                self.login_scheme = scheme
                _LOGGER.debug("Kiturami login succeeded with %s API fields", scheme)
                return self.auth_key

            last_error = str(
                result.get("responseMessage")
                or result.get("errorMessage")
                or result.get("message")
                or last_error
            )

        _LOGGER.warning(
            "Kiturami login did not return an authentication key: %s",
            last_error,
        )
        raise KrbAuthError(last_error)

    async def async_get_room_devices(self) -> list[RoomDevice]:
        """Return all room controllers registered to the account."""
        if self.login_scheme != "legacy":
            result = await self._async_post(
                "member/getMemberEachRoomDeviceList",
                {"parentCode": "1"},
            )
            devices = room_devices_from_response(result)
            if devices:
                return devices

        # Legacy multi-room accounts first return controller nodes, then expose
        # the attached rooms through getDeviceInfo for each node.
        member_result = await self._async_post(
            "member/getMemberDeviceList",
            {"parentId": "1"},
        )
        nodes = device_nodes_from_response(member_result)
        if not nodes:
            _LOGGER.warning(
                "Kiturami member device response contained no controller nodes; "
                "fields=%s",
                _response_field_names(member_result),
            )
        legacy_devices: list[RoomDevice] = []
        for node in nodes:
            detail = await self._async_post(
                "device/getDeviceInfo",
                {"nodeId": node.node_id, "parentId": node.parent_id},
            )
            rooms = legacy_room_devices_from_response(detail, node)
            if not rooms:
                _LOGGER.warning(
                    "Kiturami device response contained no rooms; fields=%s",
                    _response_field_names(detail),
                )
            legacy_devices.extend(rooms)
        return legacy_devices


class KrbAPI:
    """High-level per-room API."""

    def __init__(self, client: KrbClient) -> None:
        self.client = client

    async def async_device_mode_info(
        self,
        parent_id: str,
        node_id: str,
        room_id: str,
        command_id: str = "0102",
    ) -> dict[str, Any]:
        payload = {
            "parentId": parent_id,
            "nodeId": node_id,
            "slaveId": room_id,
            "commandId": command_id,
        }
        if self.client.login_scheme == "legacy":
            payload.pop("commandId")
            payload["actionId"] = command_id
        result = await self.client._async_post(
            "device/getDeviceModeInfo",
            payload,
        )
        return mode_info_from_response(result, room_id)

    async def async_device_control(
        self, node_id: str, action_id: str, action_data: str
    ) -> dict[str, Any]:
        payload = {
            "nodeIds": [node_id],
            "actionID": action_id,
            "actionData": action_data,
        }
        if self.client.login_scheme == "legacy":
            payload.pop("actionID")
            payload.pop("actionData")
            payload["messageId"] = action_id
            payload["messageBody"] = action_data
        return await self.client._async_post(
            "device/deviceControl",
            payload,
        )

    async def async_turn_on(self, node_id: str, room_id: str) -> None:
        action_id, action_data = power_action(room_id, True)
        await self.async_device_control(node_id, action_id, action_data)

    async def async_turn_off(self, node_id: str, room_id: str) -> None:
        action_id, action_data = power_action(room_id, False)
        await self.async_device_control(node_id, action_id, action_data)

    async def async_set_temperature(
        self, node_id: str, room_id: str, temperature: float
    ) -> None:
        action_id, action_data = indoor_heat_action(room_id, temperature)
        await self.async_device_control(node_id, action_id, action_data)

    async def async_set_away(self, node_id: str, room_id: str) -> None:
        action_id, action_data = away_action(room_id)
        await self.async_device_control(node_id, action_id, action_data)
