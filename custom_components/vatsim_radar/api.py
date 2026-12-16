"""HTTP client and response parsing for VATSIM Radar and the VATSIM data feed."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import aiohttp

from .const import RADAR_LISTS_URL, RADAR_USER_URL, REQUEST_TIMEOUT, VATSIM_DATA_URL


class VatsimRadarApiError(Exception):
    """Base exception for API and response errors."""


class VatsimRadarAuthenticationError(VatsimRadarApiError):
    """The supplied Radar access token was rejected."""


class VatsimRadarInvalidTokenError(VatsimRadarApiError):
    """The supplied token is empty or incorrectly quoted."""


class VatsimRadarRateLimitError(VatsimRadarApiError):
    """An API request was rate limited."""


class RadarApi(Protocol):
    """Operations required by the coordinator."""

    async def async_get_favorite_lists(self) -> tuple[FavoriteList, ...]: ...

    async def async_get_authenticated_user(self) -> AuthenticatedUser: ...

    async def async_get_live_activity(self) -> dict[str, Activity]: ...


@dataclass(frozen=True, slots=True)
class Favorite:
    """A user in a Radar favorite list."""

    cid: str
    name: str
    comment: str | None


@dataclass(frozen=True, slots=True)
class FavoriteList:
    """A Radar favorite list and its users."""

    list_id: str
    name: str
    user_id: str | int | None
    color: str | None
    list_type: str | None
    show_in_menu: bool | None
    users: tuple[Favorite, ...]


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """The VATSIM identity linked to the authenticated Radar account."""

    cid: str | None
    full_name: str | None

    @property
    def display_name(self) -> str | None:
        """Return the account name with its CID, or whichever value is available."""
        if self.full_name and self.cid:
            return f"{self.full_name} (CID {self.cid})"
        return self.full_name or self.cid


@dataclass(frozen=True, slots=True)
class Activity:
    """A pilot or controller currently connected to VATSIM."""

    cid: str
    name: str
    callsign: str
    kind: str
    frequency: str | None = None
    departure: str | None = None
    destination: str | None = None
    aircraft: str | None = None
    altitude: str | int | float | None = None
    groundspeed: str | int | float | None = None
    facility: str | int | None = None
    position: str | None = None


class VatsimRadarApiClient:
    """Small asynchronous client; the access token is never included in errors."""

    def __init__(self, session: aiohttp.ClientSession, access_token: str) -> None:
        self._session = session
        self._access_token = normalize_access_token(access_token)

    async def async_get_favorite_lists(self) -> tuple[FavoriteList, ...]:
        """Return the authenticated user's favorite lists."""
        payload = await self._async_get_json(RADAR_LISTS_URL, authenticated=True)
        return parse_favorite_lists(payload)

    async def async_get_authenticated_user(self) -> AuthenticatedUser:
        """Return the VATSIM identity associated with the Radar access token."""
        payload = await self._async_get_json(RADAR_USER_URL, authenticated=True)
        return parse_authenticated_user(payload)

    async def async_get_live_activity(self) -> dict[str, Activity]:
        """Return currently connected pilots and controllers, indexed by CID."""
        payload = await self._async_get_json(VATSIM_DATA_URL, authenticated=False)
        return parse_live_activity(payload)

    async def _async_get_json(self, url: str, *, authenticated: bool) -> Any:
        """Fetch and decode JSON without exposing request credentials."""
        headers = (
            {
                "Accept": "application/json",
                "Cookie": f"access-token={self._access_token}",
                "User-Agent": "HomeAssistantRuntime",
            }
            if authenticated
            else None
        )
        async with self._session.get(
            url,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as response:
            if authenticated and response.status in (401, 403):
                raise VatsimRadarAuthenticationError(
                    "VATSIM Radar rejected the access token"
                )
            if response.status == 429:
                raise VatsimRadarRateLimitError(
                    "VATSIM Radar or VATSIM data feed rate limited a request"
                )
            if response.status >= 400:
                raise VatsimRadarApiError(
                    f"VATSIM Radar or VATSIM data feed returned HTTP {response.status}"
                )
            try:
                return await response.json(content_type=None)
            except (aiohttp.ClientError, ValueError) as err:
                raise VatsimRadarApiError(
                    "VATSIM Radar or VATSIM data feed returned invalid JSON"
                ) from err


def normalize_access_token(access_token: str) -> str:
    """Trim pasted whitespace and validate a cookie-safe token value."""
    token = access_token.strip()
    if not token:
        raise VatsimRadarInvalidTokenError("Access token is empty")

    starts_quoted = token[0] in {"'", '"'}
    ends_quoted = token[-1] in {"'", '"'}
    if starts_quoted or ends_quoted:
        if not starts_quoted or token[0] != token[-1]:
            raise VatsimRadarInvalidTokenError(
                "Access token has unmatched quotation marks"
            )
        token = token[1:-1].strip()
        if not token or token[0] in {"'", '"'} or token[-1] in {"'", '"'}:
            raise VatsimRadarInvalidTokenError(
                "Access token has invalid surrounding quotation marks"
            )
    if any(
        not character.isascii()
        or not 0x21 <= ord(character) <= 0x7E
        or character in {'"', ",", ";", "\\"}
        for character in token
    ):
        raise VatsimRadarInvalidTokenError(
            "Access token contains characters that are not valid in a cookie value"
        )
    return token


def parse_favorite_lists(payload: Any) -> tuple[FavoriteList, ...]:
    """Parse Radar's list response while retaining list and user metadata."""
    if not isinstance(payload, list):
        raise VatsimRadarApiError("Favorite-list response was not a list")

    favorite_lists: list[FavoriteList] = []
    for raw_list in payload:
        if not isinstance(raw_list, dict):
            raise VatsimRadarApiError(
                "Favorite-list response contained an invalid list"
            )
        list_id = _required_text(raw_list, "id", "favorite list")
        name = _required_text(raw_list, "name", "favorite list")
        raw_user_id = raw_list.get("userId")
        user_id = (
            raw_user_id
            if isinstance(raw_user_id, (str, int)) and not isinstance(raw_user_id, bool)
            else None
        )
        raw_users = raw_list.get("users", [])
        if not isinstance(raw_users, list):
            raise VatsimRadarApiError("Favorite-list users were not a list")

        users: list[Favorite] = []
        for raw_user in raw_users:
            if not isinstance(raw_user, dict):
                raise VatsimRadarApiError(
                    "Favorite-list response contained an invalid user"
                )
            cid = _required_text(raw_user, "cid", "favorite")
            user_name = _required_text(raw_user, "name", "favorite")
            comment = raw_user.get("comment")
            users.append(
                Favorite(
                    cid=cid,
                    name=user_name,
                    comment=None if comment is None else str(comment),
                )
            )

        list_type = raw_list.get("type")
        color = raw_list.get("color")
        show_in_menu = raw_list.get("showInMenu")
        favorite_lists.append(
            FavoriteList(
                list_id=list_id,
                name=name,
                user_id=user_id,
                color=None if color is None else str(color),
                list_type=None if list_type is None else str(list_type),
                show_in_menu=(show_in_menu if isinstance(show_in_menu, bool) else None),
                users=tuple(users),
            )
        )

    return tuple(favorite_lists)


def parse_authenticated_user(payload: Any) -> AuthenticatedUser:
    """Parse the authenticated profile returned by the Radar user endpoint."""
    if not isinstance(payload, dict):
        raise VatsimRadarApiError("Authenticated-user response was not an object")

    cid = _optional_text(payload.get("cid"))
    full_name = _optional_text(payload.get("fullName")) or _optional_text(
        payload.get("name")
    )
    return AuthenticatedUser(cid=cid, full_name=full_name)


def parse_live_activity(payload: Any) -> dict[str, Activity]:
    """Parse the official VATSIM public data feed."""
    if not isinstance(payload, dict):
        raise VatsimRadarApiError("VATSIM data-feed response was not an object")

    activity: dict[str, Activity] = {}
    for kind, key in (("pilot", "pilots"), ("controller", "controllers")):
        records = payload.get(key, [])
        if not isinstance(records, list):
            raise VatsimRadarApiError(f"VATSIM data-feed {key} were not a list")
        for record in records:
            if not isinstance(record, dict):
                raise VatsimRadarApiError(
                    f"VATSIM data-feed {key} contained an invalid record"
                )
            cid = _optional_text(record.get("cid"))
            if cid is None:
                continue
            flight_plan = record.get("flight_plan")
            if not isinstance(flight_plan, dict):
                flight_plan = {}
            callsign = _optional_text(record.get("callsign")) or ""
            position = _optional_text(record.get("position")) or callsign
            activity[cid] = Activity(
                cid=cid,
                name=_optional_text(record.get("name")) or "",
                callsign=callsign,
                kind=kind,
                frequency=_optional_text(record.get("frequency")),
                departure=_optional_text(flight_plan.get("departure")),
                destination=_optional_text(flight_plan.get("arrival")),
                aircraft=(
                    _optional_text(flight_plan.get("aircraft_short"))
                    or _optional_text(flight_plan.get("aircraft"))
                ),
                altitude=_optional_number(record.get("altitude")),
                groundspeed=_optional_number(record.get("groundspeed")),
                facility=_optional_number(record.get("facility")),
                position=position if kind == "controller" else None,
            )
    return activity


def _required_text(value: dict[str, Any], key: str, context: str) -> str:
    """Return a required scalar as text."""
    result = _optional_text(value.get(key))
    if result is None:
        raise VatsimRadarApiError(f"{context} was missing {key}")
    return result


def _optional_text(value: Any) -> str | None:
    """Normalize scalar API values to text."""
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return str(value)
    return None


def _optional_number(value: Any) -> str | int | float | None:
    """Retain numeric feed values, including values encoded as numeric strings."""
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return value
    return None
