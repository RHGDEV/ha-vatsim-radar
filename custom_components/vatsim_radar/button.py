"""Buttons for manually refreshing VATSIM Radar data."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import VatsimRadarCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[VatsimRadarCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the account's manual favorite-list refresh button."""
    async_add_entities(
        [VatsimRadarRefreshFavoriteListsButton(entry.runtime_data, entry)]
    )


class VatsimRadarRefreshFavoriteListsButton(
    CoordinatorEntity[VatsimRadarCoordinator], ButtonEntity
):
    """Refresh favorite lists immediately when pressed."""

    _attr_has_entity_name = True
    _attr_name = "Refresh favorite lists"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: VatsimRadarCoordinator, entry: ConfigEntry) -> None:
        """Initialize the button on the account device."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_refresh_favorite_lists"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
        )

    async def async_press(self) -> None:
        """Fetch favorite lists and live activity now."""
        await self.coordinator.async_refresh_favorite_lists()
