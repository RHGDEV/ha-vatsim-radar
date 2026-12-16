"""Sensors for VATSIM Radar favorite lists and live activity."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.loader import async_get_loaded_integration

from .api import FavoriteList
from .const import DOMAIN
from .coordinator import FavoriteStatus, RadarSnapshot, VatsimRadarCoordinator

_COUNT_SENSORS: tuple[tuple[str, str, Callable[[RadarSnapshot], int], str], ...] = (
    (
        "total_favorites",
        "Total favorites",
        lambda data: data.total_favorites,
        "mdi:account-group",
    ),
    (
        "online_favorites",
        "Online favorites",
        lambda data: data.online_favorites,
        "mdi:account-check",
    ),
    (
        "offline_favorites",
        "Offline favorites",
        lambda data: data.offline_favorites,
        "mdi:account-off",
    ),
    ("online_pilots", "Online pilots", lambda data: data.online_pilots, "mdi:airplane"),
    (
        "online_controllers",
        "Online controllers",
        lambda data: data.online_controllers,
        "mdi:radio-tower",
    ),
)


def _build_device_info(
    hass: HomeAssistant, entry: ConfigEntry, lists: tuple[FavoriteList, ...]
) -> DeviceInfo:
    """Build shared device metadata from the account and installed integration."""
    user_ids = {
        str(favorite_list.user_id)
        for favorite_list in lists
        if favorite_list.user_id is not None and str(favorite_list.user_id)
    }
    device_name = user_ids.pop() if len(user_ids) == 1 else "VATSIM Radar"
    version = async_get_loaded_integration(hass, DOMAIN).version
    assert version is not None
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=device_name,
        manufacturer=version,
    )


def _list_device_identifier(entry: ConfigEntry, list_id: str) -> tuple[str, str]:
    """Return a stable device identifier for one favorite list."""
    return DOMAIN, f"{entry.entry_id}_list_{list_id}"


def _build_list_device_info(
    hass: HomeAssistant, entry: ConfigEntry, favorite_list: FavoriteList
) -> DeviceInfo:
    """Build device metadata for an individual favorite list."""
    version = async_get_loaded_integration(hass, DOMAIN).version
    assert version is not None
    return DeviceInfo(
        identifiers={_list_device_identifier(entry, favorite_list.list_id)},
        name=favorite_list.name,
        manufacturer=version,
    )


def _remove_orphaned_list_devices(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove empty, unnamed list devices left behind by earlier setup attempts."""
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    if hasattr(device_registry, "async_get_devices"):
        devices = device_registry.async_get_devices()
    else:
        devices = device_registry.devices.values()
    for device in devices:
        if (
            device.name is not None
            or device.name_by_user is not None
            or not any(
                domain == DOMAIN and identifier != entry.entry_id
                for domain, identifier in device.identifiers
            )
        ):
            continue
        if not er.async_entries_for_device(
            entity_registry, device.id, include_disabled_entities=True
        ):
            device_registry.async_remove_device(device.id)


def _update_list_device_names(
    hass: HomeAssistant, entry: ConfigEntry, lists: tuple[FavoriteList, ...]
) -> None:
    """Refresh registered list device names unless a user renamed the device."""
    device_registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    for favorite_list in lists:
        identifier = _list_device_identifier(entry, favorite_list.list_id)
        device = next(
            (device for device in devices if identifier in device.identifiers), None
        )
        if (
            device is not None
            and device.name_by_user is None
            and device.name != favorite_list.name
        ):
            device_registry.async_update_device(device.id, name=favorite_list.name)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up overview sensors and dynamically track lists and favorites."""
    coordinator: VatsimRadarCoordinator = entry.runtime_data
    device_info = _build_device_info(hass, entry, coordinator.data.lists)
    _remove_orphaned_list_devices(hass, entry)
    _update_list_device_names(hass, entry, coordinator.data.lists)
    entities: dict[str, SensorEntity] = {}

    def add_entity(key: str, entity: SensorEntity) -> SensorEntity | None:
        if key in entities:
            return None
        entities[key] = entity
        return entity

    async def async_remove_entity(entity: SensorEntity) -> None:
        """Remove an obsolete dynamic entity and its registry entry."""
        registry_entry = entity.registry_entry
        if registry_entry is None:
            return
        entity_id = registry_entry.entity_id
        if entity.hass is hass:
            await entity.async_remove(force_remove=True)
        er.async_get(hass).async_remove(entity_id)

    async def async_remove_entities(entities_to_remove: list[SensorEntity]) -> None:
        """Remove obsolete entities, then remove now-empty list devices."""
        list_device_ids = {
            entity.registry_entry.device_id
            for entity in entities_to_remove
            if isinstance(entity, VatsimRadarListSensor)
            and entity.registry_entry is not None
            and entity.registry_entry.device_id is not None
        }
        for entity in entities_to_remove:
            await async_remove_entity(entity)
        entity_registry = er.async_get(hass)
        device_registry = dr.async_get(hass)
        for device_id in list_device_ids:
            if not er.async_entries_for_device(
                entity_registry, device_id, include_disabled_entities=True
            ):
                device_registry.async_remove_device(device_id)

    initial_entities: list[SensorEntity] = []
    for key, name, value, icon in _COUNT_SENSORS:
        entity = VatsimRadarCountSensor(
            coordinator, entry, key, name, value, icon, device_info
        )
        entities[key] = entity
        initial_entities.append(entity)

    def update_dynamic_entities() -> None:
        """Reconcile dynamic entities with the latest favorite lists."""
        _update_list_device_names(hass, entry, coordinator.data.lists)

        desired_keys = {
            f"list_{favorite_list.list_id}" for favorite_list in coordinator.data.lists
        }
        desired_keys.update(
            f"favorite_{list_id}_{cid}"
            for cid, favorite in coordinator.data.favorites.items()
            for list_id, _membership in favorite.memberships
        )
        obsolete_entities: list[SensorEntity] = []
        for key, entity in tuple(entities.items()):
            if key.startswith(("list_", "favorite_")) and key not in desired_keys:
                del entities[key]
                obsolete_entities.append(entity)
        if obsolete_entities:
            hass.async_create_task(async_remove_entities(obsolete_entities))

        new_entities: list[SensorEntity] = []
        for favorite_list in coordinator.data.lists:
            entity = add_entity(
                f"list_{favorite_list.list_id}",
                VatsimRadarListSensor(
                    coordinator,
                    entry,
                    favorite_list.list_id,
                    _build_list_device_info(hass, entry, favorite_list),
                ),
            )
            if entity is not None:
                new_entities.append(entity)

        list_by_id = {
            favorite_list.list_id: favorite_list
            for favorite_list in coordinator.data.lists
        }
        for cid, favorite in coordinator.data.favorites.items():
            for list_id, _membership in favorite.memberships:
                favorite_list = list_by_id[list_id]
                entity = add_entity(
                    f"favorite_{list_id}_{cid}",
                    VatsimRadarFavoriteSensor(
                        coordinator,
                        entry,
                        cid,
                        list_id,
                        _build_list_device_info(hass, entry, favorite_list),
                    ),
                )
                if entity is not None:
                    new_entities.append(entity)

        if new_entities:
            async_add_entities(new_entities)

    for favorite_list in coordinator.data.lists:
        entity = add_entity(
            f"list_{favorite_list.list_id}",
            VatsimRadarListSensor(
                coordinator,
                entry,
                favorite_list.list_id,
                _build_list_device_info(hass, entry, favorite_list),
            ),
        )
        if entity is not None:
            initial_entities.append(entity)
    list_by_id = {
        favorite_list.list_id: favorite_list for favorite_list in coordinator.data.lists
    }
    for cid, favorite in coordinator.data.favorites.items():
        for list_id, _membership in favorite.memberships:
            favorite_list = list_by_id[list_id]
            entity = add_entity(
                f"favorite_{list_id}_{cid}",
                VatsimRadarFavoriteSensor(
                    coordinator,
                    entry,
                    cid,
                    list_id,
                    _build_list_device_info(hass, entry, favorite_list),
                ),
            )
            if entity is not None:
                initial_entities.append(entity)

    async_add_entities(initial_entities)
    entry.async_on_unload(coordinator.async_add_listener(update_dynamic_entities))


class VatsimRadarSensor(CoordinatorEntity[VatsimRadarCoordinator], SensorEntity):
    """Common device and coordinator behavior for integration sensors."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: VatsimRadarCoordinator,
        entry: ConfigEntry,
        key: str,
        device_info: DeviceInfo | None = None,
    ) -> None:
        """Initialize a sensor with a stable unique ID."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = device_info or DeviceInfo(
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
        icon: str,
        device_info: DeviceInfo | None = None,
    ) -> None:
        """Initialize an overview counter."""
        super().__init__(coordinator, entry, key, device_info)
        self._attr_name = name
        self._attr_icon = icon
        self._value = value

    @property
    def native_value(self) -> int:
        """Return the current count."""
        return self._value(self.coordinator.data)


class VatsimRadarListSensor(VatsimRadarSensor):
    """A single favorite list and its member details."""

    def __init__(
        self,
        coordinator: VatsimRadarCoordinator,
        entry: ConfigEntry,
        list_id: str,
        device_info: DeviceInfo | None = None,
    ) -> None:
        """Initialize a favorite-list counter."""
        super().__init__(coordinator, entry, f"list_{list_id}", device_info)
        self._list_id = list_id
        self._attr_icon = "mdi:format-list-bulleted"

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
        """Use the device name to distinguish this list's count sensor."""
        return "Favorites"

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
        self,
        coordinator: VatsimRadarCoordinator,
        entry: ConfigEntry,
        cid: str,
        list_id: str,
        device_info: DeviceInfo | None = None,
    ) -> None:
        """Initialize a list membership's favorite status sensor."""
        super().__init__(
            coordinator, entry, f"list_{list_id}_favorite_{cid}", device_info
        )
        self._cid = cid
        self._list_id = list_id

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
        favorite = self._favorite
        return (
            super().available
            and favorite is not None
            and any(list_id == self._list_id for list_id, _ in favorite.memberships)
        )

    @property
    def native_value(self) -> str | None:
        """Return online/offline for an existing favorite."""
        favorite = self._favorite
        if favorite is None:
            return None
        return "online" if favorite.online else "offline"

    @property
    def icon(self) -> str:
        """Show an aircraft or tower for online favorites."""
        favorite = self._favorite
        if favorite is None or not favorite.online or favorite.activity is None:
            return "mdi:account-off"
        if favorite.activity.kind == "pilot":
            return "mdi:airplane"
        if favorite.activity.kind == "controller":
            return "mdi:radio-tower"
        return "mdi:account-check"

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
