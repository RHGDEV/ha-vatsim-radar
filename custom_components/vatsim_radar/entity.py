"""Shared entities for VATSIM Radar platforms."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import VatsimRadarCoordinator


class VatsimRadarEntity(CoordinatorEntity[VatsimRadarCoordinator]):
    """Common coordinator and device behavior for integration entities."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: VatsimRadarCoordinator,
        entry: ConfigEntry,
        key: str,
        device_info: DeviceInfo | None = None,
    ) -> None:
        """Initialize an entity with a stable unique ID."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = device_info or DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="VATSIM Radar",
            manufacturer="VATSIM Radar",
        )
