"""VATSIM Radar integration."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import VatsimRadarApiClient
from .const import CONF_ACCESS_TOKEN, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN
from .coordinator import VatsimRadarCoordinator

PLATFORMS = ["sensor"]

type VatsimRadarConfigEntry = ConfigEntry[VatsimRadarCoordinator]


async def async_setup_entry(
    hass: HomeAssistant, entry: VatsimRadarConfigEntry
) -> bool:
    """Set up VATSIM Radar from a config entry."""
    api = VatsimRadarApiClient(
        async_get_clientsession(hass), entry.data[CONF_ACCESS_TOKEN]
    )
    coordinator = VatsimRadarCoordinator(
        hass,
        entry,
        api,
        timedelta(
            seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        ),
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_reload_entry(
    hass: HomeAssistant, entry: VatsimRadarConfigEntry
) -> None:
    """Reload the integration after its options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: VatsimRadarConfigEntry
) -> bool:
    """Unload a VATSIM Radar config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
