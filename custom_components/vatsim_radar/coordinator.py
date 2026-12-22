"""Coordinator and normalized snapshot for VATSIM Radar."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .api import (
    Activity,
    AuthenticatedUser,
    Favorite,
    FavoriteList,
    RadarApi,
    VatsimRadarApiError,
    VatsimRadarAuthenticationError,
    VatsimRadarRateLimitError,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FavoriteStatus:
    """A favorite's list memberships and current network activity."""

    memberships: tuple[tuple[str, Favorite], ...]
    activity: Activity | None

    @property
    def online(self) -> bool:
        """Whether the favorite is present in the live VATSIM feed."""
        return self.activity is not None

    @property
    def name(self) -> str:
        """Return the favorite name, preferring the live record."""
        if self.activity is not None and self.activity.name:
            return self.activity.name
        return self.memberships[0][1].name


@dataclass(frozen=True, slots=True)
class RadarSnapshot:
    """One consistent snapshot of favorite lists and live network activity."""

    lists: tuple[FavoriteList, ...]
    favorites: dict[str, FavoriteStatus]
    authenticated_user: AuthenticatedUser | None = None
    account_owner_online: bool | None = None

    @property
    def total_favorites(self) -> int:
        """Number of distinct CIDs across all lists."""
        return len(self.favorites)

    @property
    def online_favorites(self) -> int:
        """Number of distinct favorites currently online."""
        return sum(favorite.online for favorite in self.favorites.values())

    @property
    def offline_favorites(self) -> int:
        """Number of distinct favorites currently offline."""
        return self.total_favorites - self.online_favorites

    @property
    def online_pilots(self) -> int:
        """Number of online favorite pilots."""
        return sum(
            favorite.activity is not None and favorite.activity.kind == "pilot"
            for favorite in self.favorites.values()
        )

    @property
    def online_controllers(self) -> int:
        """Number of online favorite controllers."""
        return sum(
            favorite.activity is not None and favorite.activity.kind == "controller"
            for favorite in self.favorites.values()
        )


def build_snapshot(
    lists: tuple[FavoriteList, ...],
    activity: dict[str, Activity],
    authenticated_user: AuthenticatedUser | None = None,
) -> RadarSnapshot:
    """Cross-reference favorites with the live feed without dropping offline users."""
    memberships: dict[str, list[tuple[str, Favorite]]] = {}
    for favorite_list in lists:
        for favorite in favorite_list.users:
            memberships.setdefault(favorite.cid, []).append(
                (favorite_list.list_id, favorite)
            )

    return RadarSnapshot(
        lists=lists,
        favorites={
            cid: FavoriteStatus(
                memberships=tuple(favorite_memberships),
                activity=activity.get(cid),
            )
            for cid, favorite_memberships in memberships.items()
        },
        authenticated_user=authenticated_user,
        account_owner_online=(
            authenticated_user.cid in activity
            if authenticated_user and authenticated_user.cid
            else None
        ),
    )


class VatsimRadarCoordinator(DataUpdateCoordinator[RadarSnapshot]):
    """Fetch Radar lists and public VATSIM activity on a shared schedule."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        api: RadarApi,
        update_interval: timedelta,
    ) -> None:
        """Initialize the coordinator."""
        self.api = api
        self._authenticated_user: AuthenticatedUser | None = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=update_interval,
        )

    async def _async_update_data(self) -> RadarSnapshot:
        """Fetch list/activity data and load the account profile once per setup."""
        try:
            if self._authenticated_user is None:
                lists, authenticated_user, activity = await asyncio.gather(
                    self.api.async_get_favorite_lists(),
                    self.api.async_get_authenticated_user(),
                    self.api.async_get_live_activity(),
                )
                self._authenticated_user = authenticated_user
            else:
                lists, activity = await asyncio.gather(
                    self.api.async_get_favorite_lists(),
                    self.api.async_get_live_activity(),
                )
        except VatsimRadarAuthenticationError as err:
            raise ConfigEntryAuthFailed(
                "The VATSIM Radar access token was rejected"
            ) from err
        except VatsimRadarRateLimitError as err:
            raise UpdateFailed(
                "VATSIM Radar or the VATSIM feed rate limited a request"
            ) from err
        except (VatsimRadarApiError, aiohttp.ClientError, TimeoutError) as err:
            raise UpdateFailed("Unable to retrieve VATSIM Radar data") from err
        return build_snapshot(lists, activity, self._authenticated_user)
