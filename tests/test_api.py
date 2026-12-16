"""Tests for authenticated Radar requests and response parsing."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.vatsim_radar.api import (
    AuthenticatedUser,
    VatsimRadarApiClient,
    VatsimRadarApiError,
    VatsimRadarAuthenticationError,
    VatsimRadarInvalidTokenError,
    parse_authenticated_user,
    parse_favorite_lists,
    parse_live_activity,
)
from custom_components.vatsim_radar.const import RADAR_USER_URL


class MockResponse:
    """Minimal asynchronous response for the API client."""

    def __init__(self, status: int, payload: Any) -> None:
        self.status = status
        self._payload = payload

    async def __aenter__(self) -> MockResponse:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def json(self, *, content_type: str | None = None) -> Any:
        return self._payload


class MockSession:
    """Capture requests and return a configured response."""

    def __init__(self, response: MockResponse) -> None:
        self.response = response
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, **kwargs: Any) -> MockResponse:
        self.calls.append((url, kwargs))
        return self.response


@pytest.mark.asyncio
async def test_favorite_request_sends_cookie_accept_and_user_agent_headers() -> None:
    """Send the access-token cookie and expected headers to Radar."""
    session = MockSession(MockResponse(200, []))
    client = VatsimRadarApiClient(session, "test-token")

    assert await client.async_get_favorite_lists() == ()

    _, kwargs = session.calls[0]
    assert kwargs["headers"] == {
        "Accept": "application/json",
        "Cookie": "access-token=test-token",
        "User-Agent": "HomeAssistantRuntime",
    }
    assert "Authorization" not in kwargs["headers"]


@pytest.mark.asyncio
async def test_authenticated_user_request_uses_profile_endpoint() -> None:
    """Fetch the linked VATSIM identity using the Radar access-token cookie."""
    session = MockSession(MockResponse(200, {"cid": "1350969", "fullName": "Tim Mak"}))
    client = VatsimRadarApiClient(session, "test-token")

    assert await client.async_get_authenticated_user() == AuthenticatedUser(
        cid="1350969", full_name="Tim Mak"
    )
    assert session.calls[0][0] == RADAR_USER_URL
    assert session.calls[0][1]["headers"]["Cookie"] == "access-token=test-token"


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {"cid": "1350969", "fullName": "Tim Mak"},
            AuthenticatedUser(cid="1350969", full_name="Tim Mak"),
        ),
        (
            {"cid": "1350969", "fullName": None},
            AuthenticatedUser(cid="1350969", full_name=None),
        ),
        ({"id": 37377}, AuthenticatedUser(cid=None, full_name=None)),
    ],
)
def test_parse_authenticated_user(payload: Any, expected: AuthenticatedUser) -> None:
    """Use VATSIM profile fields, not Radar's internal numeric user ID."""
    assert parse_authenticated_user(payload) == expected


def test_parse_multiple_lists_and_preserve_metadata() -> None:
    """Keep list properties and each user's ID/comment across multiple lists."""
    lists = parse_favorite_lists(
        [
            {
                "id": 7,
                "name": "Local",
                "userId": 18,
                "color": "#123456",
                "type": "private",
                "showInMenu": True,
                "users": [
                    {
                        "cid": 1001,
                        "name": "Pilot One",
                        "comment": "Arrives on Fridays",
                    }
                ],
            },
            {
                "id": "controllers",
                "name": "Controllers",
                "color": "blue",
                "type": "public",
                "showInMenu": False,
                "users": [],
            },
        ]
    )

    assert len(lists) == 2
    assert lists[0].list_id == "7"
    assert lists[0].name == "Local"
    assert lists[0].user_id == 18
    assert lists[0].color == "#123456"
    assert lists[0].list_type == "private"
    assert lists[0].show_in_menu is True
    assert lists[0].users[0].cid == "1001"
    assert lists[0].users[0].comment == "Arrives on Fridays"
    assert lists[1].users == ()


def test_parse_empty_favorite_lists() -> None:
    """An account with no lists returns a valid empty collection."""
    assert parse_favorite_lists([]) == ()


def test_parse_pilots_and_controllers() -> None:
    """Parse flight-plan fields for pilots and position/frequency for controllers."""
    activity = parse_live_activity(
        {
            "pilots": [
                {
                    "cid": 1001,
                    "name": "Pilot One",
                    "callsign": "UAL123",
                    "flight_plan": {
                        "departure": "KSEA",
                        "arrival": "KJFK",
                        "aircraft_short": "B738",
                    },
                    "altitude": 34000,
                    "groundspeed": 450,
                }
            ],
            "controllers": [
                {
                    "cid": 2002,
                    "name": "Controller Two",
                    "callsign": "KSEA_TWR",
                    "frequency": "119.900",
                    "facility": 4,
                    "position": "Tower",
                }
            ],
        }
    )

    assert activity["1001"].kind == "pilot"
    assert activity["1001"].departure == "KSEA"
    assert activity["1001"].destination == "KJFK"
    assert activity["1001"].aircraft == "B738"
    assert activity["1001"].altitude == 34000
    assert activity["1001"].groundspeed == 450
    assert activity["2002"].kind == "controller"
    assert activity["2002"].frequency == "119.900"
    assert activity["2002"].facility == 4
    assert activity["2002"].position == "Tower"


@pytest.mark.asyncio
async def test_rejected_token_does_not_leak_in_error() -> None:
    """A 401 maps to an auth error that does not contain the supplied token."""
    secret = "never-log-this-token"
    client = VatsimRadarApiClient(
        MockSession(MockResponse(401, {})),
        secret,
    )

    with pytest.raises(VatsimRadarAuthenticationError) as error:
        await client.async_get_favorite_lists()

    assert secret not in str(error.value)


@pytest.mark.asyncio
async def test_api_failure_is_explicit() -> None:
    """Non-authentication HTTP failures raise an API error."""
    client = VatsimRadarApiClient(MockSession(MockResponse(503, {})), "token")

    with pytest.raises(VatsimRadarApiError, match="HTTP 503"):
        await client.async_get_favorite_lists()


@pytest.mark.parametrize(
    ("submitted_token", "expected_token"),
    [
        ("  token-value \r\n", "token-value"),
        ('  "token-value"  ', "token-value"),
        (" ' token-value ' ", "token-value"),
    ],
)
@pytest.mark.asyncio
async def test_token_input_is_normalized_before_cookie_authentication(
    submitted_token: str, expected_token: str
) -> None:
    """Remove pasted outer whitespace and one matching quote pair."""
    session = MockSession(MockResponse(200, []))
    client = VatsimRadarApiClient(session, submitted_token)

    await client.async_get_favorite_lists()

    assert session.calls[0][1]["headers"] == {
        "Accept": "application/json",
        "Cookie": f"access-token={expected_token}",
        "User-Agent": "HomeAssistantRuntime",
    }


@pytest.mark.parametrize("submitted_token", ["", "  ", '"unfinished', "unfinished'"])
def test_invalid_token_format_is_rejected_without_disclosing_token(
    submitted_token: str,
) -> None:
    """Reject empty and mismatched quoted input locally."""
    with pytest.raises(VatsimRadarInvalidTokenError) as error:
        VatsimRadarApiClient(MockSession(MockResponse(200, [])), submitted_token)

    assert str(error.value) in {
        "Access token is empty",
        "Access token has unmatched quotation marks",
        "Access token has invalid surrounding quotation marks",
    }
    if submitted_token:
        assert submitted_token not in str(error.value)


@pytest.mark.parametrize(
    "submitted_token", ["token;other=value", "token\r\nInjected: true"]
)
def test_cookie_unsafe_token_is_rejected_without_disclosing_token(
    submitted_token: str,
) -> None:
    """Reject values that could alter the Cookie header."""
    with pytest.raises(VatsimRadarInvalidTokenError) as error:
        VatsimRadarApiClient(MockSession(MockResponse(200, [])), submitted_token)

    assert "not valid in a cookie value" in str(error.value)
    assert submitted_token not in str(error.value)
