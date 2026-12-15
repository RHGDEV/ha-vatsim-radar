"""Tests for authenticated Radar requests and response parsing."""

from __future__ import annotations

from typing import Any

import pytest

from custom_components.vatsim_radar.api import (
    VatsimRadarApiClient,
    VatsimRadarApiError,
    VatsimRadarAuthenticationError,
    parse_favorite_lists,
    parse_live_activity,
)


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
async def test_favorite_request_sends_bearer_token() -> None:
    """Send the token only in the Radar authorization header."""
    session = MockSession(MockResponse(200, []))
    client = VatsimRadarApiClient(session, "test-secret")

    assert await client.async_get_favorite_lists() == ()

    _, kwargs = session.calls[0]
    assert kwargs["headers"] == {"Authorization": "Bearer test-secret"}


def test_parse_multiple_lists_and_preserve_metadata() -> None:
    """Keep list properties and each user's ID/comment across multiple lists."""
    lists = parse_favorite_lists(
        [
            {
                "id": 7,
                "name": "Local",
                "color": "#123456",
                "type": "private",
                "showInMenu": True,
                "users": [
                    {
                        "cid": 1001,
                        "name": "Pilot One",
                        "comment": "Arrives on Fridays",
                        "userId": 18,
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
    assert lists[0].color == "#123456"
    assert lists[0].list_type == "private"
    assert lists[0].show_in_menu is True
    assert lists[0].users[0].cid == "1001"
    assert lists[0].users[0].comment == "Arrives on Fridays"
    assert lists[0].users[0].user_id == 18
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
