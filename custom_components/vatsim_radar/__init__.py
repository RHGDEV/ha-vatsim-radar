"""VATSIM Radar integration."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import VatsimRadarApiClient
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_LIST_REFRESH_INTERVAL,
    CONF_SCAN_INTERVAL,
    DEFAULT_LIST_REFRESH_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
)
from .coordinator import VatsimRadarCoordinator

PLATFORMS = ["sensor", "button"]

type VatsimRadarConfigEntry = ConfigEntry[VatsimRadarCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: VatsimRadarConfigEntry) -> bool:
    """Set up VATSIM Radar from a config entry."""
    api = VatsimRadarApiClient(
        async_get_clientsession(hass), entry.data[CONF_ACCESS_TOKEN]
    )
    coordinator = VatsimRadarCoordinator(
        hass,
        entry,
        api,
        timedelta(seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
        timedelta(
            seconds=entry.options.get(
                CONF_LIST_REFRESH_INTERVAL, DEFAULT_LIST_REFRESH_INTERVAL
            )
        ),
    )
    await coordinator.async_config_entry_first_refresh()
    if (
        (profile := coordinator.data.authenticated_user)
        and profile.display_name
        and entry.title != profile.display_name
    ):
        hass.config_entries.async_update_entry(entry, title=profile.display_name)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: VatsimRadarConfigEntry
) -> bool:
    """Unload a VATSIM Radar config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
