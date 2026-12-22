"""Buttons for manually refreshing VATSIM Radar data."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import VatsimRadarCoordinator
from .entity import VatsimRadarEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[VatsimRadarCoordinator],
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the account's manual favorite-list refresh button."""
    async_add_entities(
        [VatsimRadarRefreshFavoriteListsButton(entry.runtime_data, entry)]
    )


class VatsimRadarRefreshFavoriteListsButton(VatsimRadarEntity, ButtonEntity):
    """Refresh favorite lists immediately when pressed."""

    _attr_has_entity_name = True
    _attr_name = "Refresh favorite lists"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: VatsimRadarCoordinator, entry: ConfigEntry) -> None:
        """Initialize the button on the account device."""
        super().__init__(coordinator, entry, "refresh_favorite_lists")

    async def async_press(self) -> None:
        """Fetch favorite lists and live activity now."""
        await self.coordinator.async_refresh_favorite_lists()
