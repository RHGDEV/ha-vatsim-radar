"""Sensors for VATSIM Radar favorite lists and live activity."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import FavoriteList
from .const import DOMAIN
from .coordinator import FavoriteStatus, RadarSnapshot, VatsimRadarCoordinator

_COUNT_SENSORS: tuple[tuple[str, str, Callable[[RadarSnapshot], int]], ...] = (
    ("total_favorites", "Total favorites", lambda data: data.total_favorites),
    ("online_favorites", "Online favorites", lambda data: data.online_favorites),
    ("offline_favorites", "Offline favorites", lambda data: data.offline_favorites),
    ("online_pilots", "Online pilots", lambda data: data.online_pilots),
    (
        "online_controllers",
        "Online controllers",
        lambda data: data.online_controllers,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up overview sensors and dynamically track lists and favorites."""
    coordinator: VatsimRadarCoordinator = entry.runtime_data
    entities: dict[str, SensorEntity] = {}

    def add_entity(key: str, entity: SensorEntity) -> SensorEntity | None:
        if key in entities:
            return None
        entities[key] = entity
        return entity

    initial_entities: list[SensorEntity] = []
    for key, name, value in _COUNT_SENSORS:
        entity = VatsimRadarCountSensor(coordinator, entry, key, name, value)
        entities[key] = entity
        initial_entities.append(entity)

    def add_dynamic_entities() -> None:
        new_entities: list[SensorEntity] = []
        for favorite_list in coordinator.data.lists:
            entity = add_entity(
                f"list_{favorite_list.list_id}",
                VatsimRadarListSensor(coordinator, entry, favorite_list.list_id),
            )
            if entity is not None:
                new_entities.append(entity)

        for cid in coordinator.data.favorites:
            entity = add_entity(
                f"favorite_{cid}",
                VatsimRadarFavoriteSensor(coordinator, entry, cid),
            )
            if entity is not None:
                new_entities.append(entity)

        if new_entities:
            async_add_entities(new_entities)

    for favorite_list in coordinator.data.lists:
        entity = add_entity(
            f"list_{favorite_list.list_id}",
            VatsimRadarListSensor(coordinator, entry, favorite_list.list_id),
        )
        if entity is not None:
            initial_entities.append(entity)
    for cid in coordinator.data.favorites:
        entity = add_entity(
            f"favorite_{cid}",
            VatsimRadarFavoriteSensor(coordinator, entry, cid),
        )
        if entity is not None:
            initial_entities.append(entity)

    async_add_entities(initial_entities)
    entry.async_on_unload(coordinator.async_add_listener(add_dynamic_entities))


class VatsimRadarSensor(CoordinatorEntity[VatsimRadarCoordinator], SensorEntity):
    """Common device and coordinator behavior for integration sensors."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: VatsimRadarCoordinator, entry: ConfigEntry, key: str
    ) -> None:
        """Initialize a sensor with a stable unique ID."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="VATSIM Radar",
            manufacturer="VATSIM Radar",
        )


class VatsimRadarCountSensor(VatsimRadarSensor):
    """A total favorites, online, offline, pilot, or controller sensor."""

    def __init__(
        self,
        coordinator: VatsimRadarCoordinator,
        entry: ConfigEntry,
        key: str,
        name: str,
        value: Callable[[RadarSnapshot], int],
    ) -> None:
        """Initialize an overview counter."""
        super().__init__(coordinator, entry, key)
        self._attr_name = name
        self._value = value

    @property
    def native_value(self) -> int:
        """Return the current count."""
        return self._value(self.coordinator.data)


class VatsimRadarListSensor(VatsimRadarSensor):
    """A single favorite list and its member details."""

    def __init__(
        self, coordinator: VatsimRadarCoordinator, entry: ConfigEntry, list_id: str
    ) -> None:
        """Initialize a favorite-list counter."""
        super().__init__(coordinator, entry, f"list_{list_id}")
        self._list_id = list_id

    @property
    def _favorite_list(self) -> FavoriteList | None:
        return next(
            (
                favorite_list
                for favorite_list in self.coordinator.data.lists
                if favorite_list.list_id == self._list_id
            ),
            None,
        )

    @property
    def name(self) -> str:
        """Use the current list name so remote renames update the entity label."""
        favorite_list = self._favorite_list
        return (
            f"Favorites in {favorite_list.name}" if favorite_list else "Favorite list"
        )

    @property
    def available(self) -> bool:
        """Mark removed lists unavailable rather than showing a stale count."""
        return super().available and self._favorite_list is not None

    @property
    def native_value(self) -> int | None:
        """Return the number of users in this list."""
        favorite_list = self._favorite_list
        return len(favorite_list.users) if favorite_list else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose list metadata and every user's preserved comment."""
        favorite_list = self._favorite_list
        if favorite_list is None:
            return None
        return {
            "list_id": favorite_list.list_id,
            "user_id": favorite_list.user_id,
            "color": favorite_list.color,
            "type": favorite_list.list_type,
            "show_in_menu": favorite_list.show_in_menu,
            "users": [
                {
                    "cid": favorite.cid,
                    "name": favorite.name,
                    "comment": favorite.comment,
                }
                for favorite in favorite_list.users
            ],
        }


class VatsimRadarFavoriteSensor(VatsimRadarSensor):
    """An individual favorite's live online/offline status."""

    def __init__(
        self, coordinator: VatsimRadarCoordinator, entry: ConfigEntry, cid: str
    ) -> None:
        """Initialize a favorite status sensor."""
        super().__init__(coordinator, entry, f"favorite_{cid}")
        self._cid = cid

    @property
    def _favorite(self) -> FavoriteStatus | None:
        return self.coordinator.data.favorites.get(self._cid)

    @property
    def name(self) -> str:
        """Use the live/favorite name for a human-readable entity label."""
        favorite = self._favorite
        return favorite.name if favorite else f"Favorite {self._cid}"

    @property
    def available(self) -> bool:
        """Mark a removed favorite unavailable, distinct from offline."""
        return super().available and self._favorite is not None

    @property
    def native_value(self) -> str | None:
        """Return online/offline for an existing favorite."""
        favorite = self._favorite
        if favorite is None:
            return None
        return "online" if favorite.online else "offline"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose activity and all list memberships without exposing credentials."""
        favorite = self._favorite
        if favorite is None:
            return None
        activity = favorite.activity
        return {
            "cid": self._cid,
            "callsign": activity.callsign if activity else None,
            "status": "online" if favorite.online else "offline",
            "type": activity.kind if activity else None,
            "frequency": activity.frequency if activity else None,
            "departure": activity.departure if activity else None,
            "destination": activity.destination if activity else None,
            "aircraft": activity.aircraft if activity else None,
            "altitude": activity.altitude if activity else None,
            "groundspeed": activity.groundspeed if activity else None,
            "facility": activity.facility if activity else None,
            "position": activity.position if activity else None,
            "lists": [
                {
                    "list_id": list_id,
                    "name": self._list_name(list_id),
                    "comment": membership.comment,
                    "user_id": self._list_user_id(list_id),
                }
                for list_id, membership in favorite.memberships
            ],
        }

    def _list_name(self, list_id: str) -> str | None:
        """Resolve a current list name without hiding removed memberships."""
        return next(
            (
                favorite_list.name
                for favorite_list in self.coordinator.data.lists
                if favorite_list.list_id == list_id
            ),
            None,
        )

    def _list_user_id(self, list_id: str) -> str | int | None:
        """Return the owner ID stored on the list containing this favorite."""
        return next(
            (
                favorite_list.user_id
                for favorite_list in self.coordinator.data.lists
                if favorite_list.list_id == list_id
            ),
            None,
        )
