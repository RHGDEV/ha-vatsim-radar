"""Tests for coordinator refreshes and favorite/live-feed cross-references."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.vatsim_radar.api import (
    Activity,
    AuthenticatedUser,
    Favorite,
    FavoriteList,
    VatsimRadarAuthenticationError,
    VatsimRadarRateLimitError,
)
from custom_components.vatsim_radar.const import DOMAIN
from custom_components.vatsim_radar.coordinator import (
    VatsimRadarCoordinator,
    build_snapshot,
)
from custom_components.vatsim_radar.sensor import (
    VatsimRadarAccountOnlineSensor,
    VatsimRadarCountSensor,
    VatsimRadarFavoriteSensor,
    VatsimRadarListSensor,
    _build_device_info,
    _list_device_identifier,
    _reconcile_device_registry,
)
from custom_components.vatsim_radar.sensor import (
    async_setup_entry as async_setup_sensor_entry,
)


def _favorite_list() -> tuple[FavoriteList, ...]:
    """Return one list with online pilot/controller and offline favorite."""
    return (
        FavoriteList(
            list_id="watch",
            name="Watch",
            user_id=1234,
            color="red",
            list_type="private",
            show_in_menu=True,
            users=(
                Favorite("1001", "Pilot", "pilot note"),
                Favorite("2002", "Controller", None),
                Favorite("3003", "Offline", "offline note"),
            ),
        ),
    )


def test_offline_favorite_is_retained_and_counted() -> None:
    """A CID absent from live data is offline, not absent from favorites."""
    snapshot = build_snapshot(_favorite_list(), {})

    assert snapshot.total_favorites == 3
    assert snapshot.online_favorites == 0
    assert snapshot.offline_favorites == 3
    assert snapshot.favorites["3003"].online is False
    assert snapshot.favorites["3003"].memberships[0][1].comment == "offline note"
    assert snapshot.lists[0].user_id == 1234


def test_online_pilots_and_controllers_are_counted_separately() -> None:
    """Cross-reference activities and classify distinct online favorite CIDs."""
    snapshot = build_snapshot(
        _favorite_list(),
        {
            "1001": Activity(cid="1001", name="Pilot", callsign="UAL123", kind="pilot"),
            "2002": Activity(
                cid="2002",
                name="Controller",
                callsign="KSEA_TWR",
                kind="controller",
                frequency="119.900",
            ),
        },
    )

    assert snapshot.total_favorites == 3
    assert snapshot.online_favorites == 2
    assert snapshot.offline_favorites == 1
    assert snapshot.online_pilots == 1
    assert snapshot.online_controllers == 1
    assert snapshot.favorites["2002"].activity is not None
    assert snapshot.favorites["2002"].activity.frequency == "119.900"


def test_account_owner_online_status_uses_authenticated_cid() -> None:
    """Track the authenticated owner even when they are not a favorite."""
    owner = AuthenticatedUser(cid="37377", full_name="VATSIM User")
    online = build_snapshot(
        (),
        {
            "37377": Activity(
                cid="37377", name="VATSIM User", callsign="KSEA_TWR", kind="controller"
            )
        },
        owner,
    )
    offline = build_snapshot((), {}, owner)
    unknown = build_snapshot((), {}, AuthenticatedUser(cid=None, full_name="User"))

    assert online.account_owner_online is True
    assert offline.account_owner_online is False
    assert unknown.account_owner_online is None


def test_favorite_in_multiple_lists_has_one_status_and_all_comments() -> None:
    """Keep per-list comments while counting a repeated CID only once."""
    first_list = _favorite_list()[0]
    second_list = FavoriteList(
        list_id="second",
        name="Second",
        user_id="account-2",
        color=None,
        list_type=None,
        show_in_menu=None,
        users=(Favorite("1001", "Pilot", "second note"),),
    )

    snapshot = build_snapshot((first_list, second_list), {})

    assert snapshot.total_favorites == 3
    assert len(snapshot.favorites["1001"].memberships) == 2
    assert [item.comment for _, item in snapshot.favorites["1001"].memberships] == [
        "pilot note",
        "second note",
    ]


def test_sensors_keep_list_owner_and_membership_comments(hass: Any) -> None:
    """Expose the owner on list attributes and comments on their memberships."""
    coordinator = _coordinator(hass, MockApi())
    coordinator.data = build_snapshot(_favorite_list(), {})
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "sensor-entry"

    list_sensor = VatsimRadarListSensor(coordinator, entry, "watch")
    favorite_sensor = VatsimRadarFavoriteSensor(coordinator, entry, "1001", "watch")

    assert list_sensor.extra_state_attributes["user_id"] == 1234
    assert list_sensor.extra_state_attributes["users"][0] == {
        "cid": "1001",
        "name": "Pilot",
        "comment": "pilot note",
    }
    assert favorite_sensor.extra_state_attributes["lists"][0]["comment"] == "pilot note"
    assert favorite_sensor.extra_state_attributes["lists"][0]["user_id"] == 1234
    assert list_sensor.icon == "mdi:format-list-bulleted"
    assert favorite_sensor.icon == "mdi:account-off"


def test_account_owner_online_sensor_reports_live_status(hass: Any) -> None:
    """Expose owner status from the authenticated profile CID on account device."""
    owner = AuthenticatedUser(cid="37377", full_name="VATSIM User")
    coordinator = _coordinator(hass, MockApi())
    coordinator.data = build_snapshot(
        (),
        {
            "37377": Activity(
                cid="37377", name="VATSIM User", callsign="KSEA_TWR", kind="controller"
            )
        },
        owner,
    )
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "owner-status-entry"
    sensor = VatsimRadarAccountOnlineSensor(coordinator, entry)

    assert sensor.native_value == "online"
    assert sensor.unique_id == "owner-status-entry_account_owner_online"
    assert sensor.icon == "mdi:account-check"


@pytest.mark.asyncio
async def test_list_sensors_use_separate_devices(hass: Any) -> None:
    """Create one list device and place its favorite entities on that device."""
    favorite_lists = (
        FavoriteList(
            list_id="16413",
            name="Friends",
            user_id=37377,
            color="green500",
            list_type="FRIENDS",
            show_in_menu=True,
            users=(Favorite("1001", "Pilot", None),),
        ),
        FavoriteList(
            list_id="19311",
            name="Randoms",
            user_id=37377,
            color="yellow500",
            list_type="OTHER",
            show_in_menu=True,
            users=(Favorite("1001", "Pilot", "also in Randoms"),),
        ),
    )
    coordinator = _coordinator(hass, MockApi())
    coordinator.data = build_snapshot(favorite_lists, {})
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "sensor-entry"
    entry.runtime_data = coordinator
    add_entities = Mock()

    with (
        patch(
            "custom_components.vatsim_radar.sensor.async_get_loaded_integration",
            return_value=Mock(version="0.1.0"),
        ),
        patch("custom_components.vatsim_radar.sensor._reconcile_device_registry"),
        patch.object(coordinator, "async_add_listener", return_value=lambda: None),
    ):
        await async_setup_sensor_entry(hass, entry, add_entities)

    entities = add_entities.call_args.args[0]
    list_sensors = {
        entity._list_id: entity
        for entity in entities
        if isinstance(entity, VatsimRadarListSensor)
    }
    favorite_sensors = [
        entity for entity in entities if isinstance(entity, VatsimRadarFavoriteSensor)
    ]

    assert list_sensors["16413"]._attr_device_info["name"] == "Friends"
    assert list_sensors["16413"]._attr_device_info["identifiers"] == {
        _list_device_identifier(entry, "16413")
    }
    assert list_sensors["19311"]._attr_device_info["name"] == "Randoms"
    assert list_sensors["19311"]._attr_device_info["identifiers"] == {
        _list_device_identifier(entry, "19311")
    }
    assert list_sensors["16413"].name == "Favorites"
    assert len(favorite_sensors) == 2
    assert {
        next(iter(entity._attr_device_info["identifiers"]))
        for entity in favorite_sensors
    } == {
        _list_device_identifier(entry, "16413"),
        _list_device_identifier(entry, "19311"),
    }


@pytest.mark.parametrize(
    ("authenticated_user", "expected_name"),
    [
        (
            AuthenticatedUser(cid="1350969", full_name="Tim Mak"),
            "Tim Mak (CID 1350969)",
        ),
        (AuthenticatedUser(cid="1350969", full_name=None), "1350969"),
        (None, "VATSIM Radar"),
    ],
)
def test_device_info_uses_account_identifier_and_installed_version(
    hass: Any,
    authenticated_user: AuthenticatedUser | None,
    expected_name: str,
) -> None:
    """Name the device from the authenticated VATSIM profile, not list owner ID."""
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "device-entry"

    with patch(
        "custom_components.vatsim_radar.sensor.async_get_loaded_integration",
        return_value=Mock(version="0.1.0"),
    ):
        device_info = _build_device_info(hass, entry, authenticated_user)

    assert device_info["name"] == expected_name
    assert device_info["manufacturer"] == "VATSIM Radar"
    assert device_info["sw_version"] == "0.1.0"
    assert device_info["identifiers"] == {(DOMAIN, "device-entry")}


def test_device_registry_reconciles_to_one_device_per_list(hass: Any) -> None:
    """Move list entities onto named list devices and remove stale device records."""
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "reconcile-entry"
    lists = (
        FavoriteList(
            list_id="16413",
            name="Friends",
            user_id=37377,
            color=None,
            list_type=None,
            show_in_menu=True,
            users=(Favorite("1001", "Pilot", None),),
        ),
        FavoriteList(
            list_id="19311",
            name="Randoms",
            user_id=37377,
            color=None,
            list_type=None,
            show_in_menu=True,
            users=(Favorite("1001", "Pilot", "shared"),),
        ),
    )
    devices = [
        SimpleNamespace(
            id="stale-device",
            config_entry_id="old-entry",
            identifiers={(DOMAIN, "old-entry_list_1")},
            name="Unnamed device",
            name_by_user=None,
        ),
        # Earlier releases left blank devices linked to this config entry but
        # without an integration identifier or any entity references.
        SimpleNamespace(
            id="unidentified-orphan",
            config_entry_id=entry.entry_id,
            identifiers=set(),
            name="Unnamed device",
            name_by_user=None,
        ),
        # Older Home Assistant releases expose device ownership as a set and
        # may store the generic unnamed label as the user-facing name.
        SimpleNamespace(
            id="legacy-unidentified-orphan",
            config_entries={entry.entry_id},
            identifiers=set(),
            name=None,
            name_by_user="Unnamed device",
        ),
    ]

    def get_or_create(
        *,
        config_entry_id: str,
        identifiers: set[tuple[str, str]],
        name: str,
        manufacturer: str,
        sw_version: str,
    ) -> Any:
        device = next(
            (
                item
                for item in devices
                if getattr(item, "config_entry_id", None) == config_entry_id
                and item.identifiers.intersection(identifiers)
            ),
            None,
        )
        if device is None:
            device = SimpleNamespace(
                id=f"device-{len(devices)}",
                config_entry_id=config_entry_id,
                identifiers=identifiers,
                name=name,
                name_by_user=None,
                manufacturer=manufacturer,
                sw_version=sw_version,
            )
            devices.append(device)
        else:
            device.name = name
        return device

    device_registry = SimpleNamespace(
        async_get_or_create=Mock(side_effect=get_or_create),
        async_get_devices=lambda: list(devices),
        async_remove_device=lambda device_id: devices.remove(
            next(device for device in devices if device.id == device_id)
        ),
    )
    registry_entities = [
        SimpleNamespace(
            entity_id=f"sensor.entity_{index}",
            unique_id=unique_id,
            platform=DOMAIN,
            config_entry_id=entry.entry_id,
            device_id="stale-device",
            disabled_by=None,
        )
        for index, unique_id in enumerate(
            (
                f"{entry.entry_id}_total_favorites",
                f"{entry.entry_id}_list_16413",
                f"{entry.entry_id}_list_16413_favorite_1001",
                f"{entry.entry_id}_list_19311",
                f"{entry.entry_id}_list_19311_favorite_1001",
                f"{entry.entry_id}_favorite_1001",
            )
        )
    ]
    entity_registry = SimpleNamespace()

    def entries_for_device(
        registry: Any, device_id: str, include_disabled_entities: bool = False
    ) -> list[Any]:
        assert registry is entity_registry
        return [
            entity
            for entity in registry_entities
            if entity.device_id == device_id
            and (include_disabled_entities or entity.disabled_by is None)
        ]

    def update_entity(entity_id: str, *, device_id: str) -> Any:
        entity = next(item for item in registry_entities if item.entity_id == entity_id)
        entity.device_id = device_id
        return entity

    def remove_entity(entity_id: str) -> Any:
        registry_entities[:] = [
            item for item in registry_entities if item.entity_id != entity_id
        ]

    with (
        patch(
            "custom_components.vatsim_radar.sensor.dr.async_get",
            return_value=device_registry,
        ),
        patch(
            "custom_components.vatsim_radar.sensor.er.async_get",
            return_value=entity_registry,
        ),
        patch(
            "custom_components.vatsim_radar.sensor.er.async_entries_for_config_entry",
            return_value=registry_entities,
        ),
        patch(
            "custom_components.vatsim_radar.sensor.er.async_entries_for_device",
            side_effect=entries_for_device,
        ),
        patch.object(
            entity_registry,
            "async_update_entity",
            side_effect=update_entity,
            create=True,
        ),
        patch.object(
            entity_registry, "async_remove", side_effect=remove_entity, create=True
        ),
        patch(
            "custom_components.vatsim_radar.sensor.async_get_loaded_integration",
            return_value=Mock(version="0.1.0"),
        ),
    ):
        _reconcile_device_registry(
            hass, entry, lists, AuthenticatedUser(cid="1350969", full_name="Tim Mak")
        )

    assert len(devices) == 3
    assert {device.name for device in devices} == {
        "Tim Mak (CID 1350969)",
        "Friends",
        "Randoms",
    }
    assert len(registry_entities) == 5
    account_id = next(
        device.id for device in devices if device.name == "Tim Mak (CID 1350969)"
    )
    friends_id = next(device.id for device in devices if device.name == "Friends")
    randoms_id = next(device.id for device in devices if device.name == "Randoms")
    assert {entity.unique_id: entity.device_id for entity in registry_entities} == {
        f"{entry.entry_id}_total_favorites": account_id,
        f"{entry.entry_id}_list_16413": friends_id,
        f"{entry.entry_id}_list_16413_favorite_1001": friends_id,
        f"{entry.entry_id}_list_19311": randoms_id,
        f"{entry.entry_id}_list_19311_favorite_1001": randoms_id,
    }


def test_sensors_use_icons_for_counts_pilots_and_controllers(hass: Any) -> None:
    """Choose descriptive icons for summaries and online favorite types."""
    snapshot = build_snapshot(
        _favorite_list(),
        {
            "1001": Activity(cid="1001", name="Pilot", callsign="UAL123", kind="pilot"),
            "2002": Activity(
                cid="2002",
                name="Controller",
                callsign="KSEA_TWR",
                kind="controller",
            ),
        },
    )
    coordinator = _coordinator(hass, MockApi())
    coordinator.data = snapshot
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "icon-entry"

    pilot = VatsimRadarFavoriteSensor(coordinator, entry, "1001", "watch")
    controller = VatsimRadarFavoriteSensor(coordinator, entry, "2002", "watch")
    counts = (
        VatsimRadarCountSensor(
            coordinator,
            entry,
            "total_favorites",
            "Total favorites",
            lambda data: data.total_favorites,
            "mdi:account-group",
        ),
        VatsimRadarCountSensor(
            coordinator,
            entry,
            "online_favorites",
            "Online favorites",
            lambda data: data.online_favorites,
            "mdi:account-check",
        ),
        VatsimRadarCountSensor(
            coordinator,
            entry,
            "offline_favorites",
            "Offline favorites",
            lambda data: data.offline_favorites,
            "mdi:account-off",
        ),
        VatsimRadarCountSensor(
            coordinator,
            entry,
            "online_pilots",
            "Online pilots",
            lambda data: 1,
            "mdi:airplane",
        ),
        VatsimRadarCountSensor(
            coordinator,
            entry,
            "online_controllers",
            "Online controllers",
            lambda data: 1,
            "mdi:radio-tower",
        ),
    )

    assert pilot.icon == "mdi:airplane"
    assert controller.icon == "mdi:radio-tower"
    assert [sensor.icon for sensor in counts] == [
        "mdi:account-group",
        "mdi:account-check",
        "mdi:account-off",
        "mdi:airplane",
        "mdi:radio-tower",
    ]


@pytest.mark.asyncio
async def test_removed_favorite_sensor_is_removed_from_home_assistant(
    hass: Any,
) -> None:
    """Remove a favorite entity and registry entry when its list membership ends."""
    coordinator = _coordinator(hass, MockApi())
    coordinator.data = build_snapshot(_favorite_list(), {})
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "remove-entry"
    entry.runtime_data = coordinator
    add_entities = Mock()
    entity_registry = Mock()
    listeners: list[Callable[[], None]] = []

    with (
        patch(
            "custom_components.vatsim_radar.sensor.er.async_get",
            return_value=entity_registry,
        ),
        patch(
            "custom_components.vatsim_radar.sensor.dr.async_entries_for_config_entry",
            return_value=[],
        ),
        patch(
            "custom_components.vatsim_radar.sensor.er.async_entries_for_device",
            return_value=[],
        ),
        patch(
            "custom_components.vatsim_radar.sensor.dr.async_get",
            return_value=Mock(async_get_devices=Mock(return_value=[])),
        ),
        patch(
            "custom_components.vatsim_radar.sensor.async_get_loaded_integration",
            return_value=Mock(version="0.1.0"),
        ),
        patch("custom_components.vatsim_radar.sensor._reconcile_device_registry"),
        patch("custom_components.vatsim_radar.sensor._update_list_device_names"),
        patch.object(
            coordinator,
            "async_add_listener",
            side_effect=lambda listener: listeners.append(listener) or (lambda: None),
        ),
    ):
        await async_setup_sensor_entry(hass, entry, add_entities)

        favorite_sensor = next(
            entity
            for entity in add_entities.call_args.args[0]
            if isinstance(entity, VatsimRadarFavoriteSensor)
            and entity.unique_id.endswith("favorite_1001")
        )
        favorite_sensor.entity_id = "sensor.pilot"
        favorite_sensor.registry_entry = Mock(entity_id="sensor.pilot")
        favorite_sensor.hass = hass
        favorite_sensor.async_remove = AsyncMock()

        current_list = _favorite_list()[0]
        coordinator.data = build_snapshot(
            (
                FavoriteList(
                    list_id=current_list.list_id,
                    name=current_list.name,
                    user_id=current_list.user_id,
                    color=current_list.color,
                    list_type=current_list.list_type,
                    show_in_menu=current_list.show_in_menu,
                    users=tuple(
                        favorite
                        for favorite in current_list.users
                        if favorite.cid != "1001"
                    ),
                ),
            ),
            {},
        )
        listeners[0]()
        await hass.async_block_till_done()

    favorite_sensor.async_remove.assert_awaited_once_with(force_remove=True)
    entity_registry.async_remove.assert_called_once_with("sensor.pilot")


@pytest.mark.asyncio
async def test_removed_list_sensor_also_removes_its_device(hass: Any) -> None:
    """Remove the obsolete list device when its only entity disappears."""
    coordinator = _coordinator(hass, MockApi())
    coordinator.data = build_snapshot(_favorite_list(), {})
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "remove-list-entry"
    entry.runtime_data = coordinator
    add_entities = Mock()
    entity_registry = Mock()
    device_registry = Mock(async_get_devices=Mock(return_value=[]))
    listeners: list[Callable[[], None]] = []

    with (
        patch(
            "custom_components.vatsim_radar.sensor.er.async_get",
            return_value=entity_registry,
        ),
        patch(
            "custom_components.vatsim_radar.sensor.dr.async_entries_for_config_entry",
            return_value=[],
        ),
        patch(
            "custom_components.vatsim_radar.sensor.er.async_entries_for_device",
            return_value=[],
        ),
        patch(
            "custom_components.vatsim_radar.sensor.dr.async_get",
            return_value=device_registry,
        ),
        patch(
            "custom_components.vatsim_radar.sensor.async_get_loaded_integration",
            return_value=Mock(version="0.1.0"),
        ),
        patch("custom_components.vatsim_radar.sensor._reconcile_device_registry"),
        patch("custom_components.vatsim_radar.sensor._update_list_device_names"),
        patch.object(
            coordinator,
            "async_add_listener",
            side_effect=lambda listener: listeners.append(listener) or (lambda: None),
        ),
    ):
        await async_setup_sensor_entry(hass, entry, add_entities)

        list_sensor = next(
            entity
            for entity in add_entities.call_args.args[0]
            if isinstance(entity, VatsimRadarListSensor)
        )
        list_sensor.registry_entry = Mock(
            entity_id="sensor.watch_favorites", device_id="device-watch"
        )
        list_sensor.hass = hass
        list_sensor.async_remove = AsyncMock()

        coordinator.data = build_snapshot((), {})
        listeners[0]()
        await hass.async_block_till_done()

    list_sensor.async_remove.assert_awaited_once_with(force_remove=True)
    entity_registry.async_remove.assert_any_call("sensor.watch_favorites")
    device_registry.async_remove_device.assert_called_once_with("device-watch")


class MockApi:
    """Provide deterministic results to a coordinator refresh."""

    def __init__(self, failure: Exception | None = None) -> None:
        self.failure = failure
        self.list_calls = 0
        self.activity_calls = 0
        self.user_calls = 0

    async def async_get_favorite_lists(self) -> tuple[FavoriteList, ...]:
        self.list_calls += 1
        if self.failure:
            raise self.failure
        return _favorite_list()

    async def async_get_authenticated_user(self) -> AuthenticatedUser:
        self.user_calls += 1
        return AuthenticatedUser(cid="1234", full_name="VATSIM User")

    async def async_get_live_activity(self) -> dict[str, Activity]:
        self.activity_calls += 1
        return {
            "1001": Activity(cid="1001", name="Pilot", callsign="UAL123", kind="pilot")
        }


def _coordinator(hass: Any, api: MockApi) -> VatsimRadarCoordinator:
    """Build a coordinator for an isolated update test."""
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "test-entry"
    entry.domain = DOMAIN
    entry.pref_disable_polling = False
    return VatsimRadarCoordinator(hass, entry, api, timedelta(seconds=60))


@pytest.mark.asyncio
async def test_coordinator_update_fetches_sources_and_authenticated_user(
    hass: Any,
) -> None:
    """One refresh retrieves lists, live data, and the authenticated profile."""
    api = MockApi()
    coordinator = _coordinator(hass, api)

    snapshot = await coordinator._async_update_data()

    assert api.list_calls == 1
    assert api.activity_calls == 1
    assert api.user_calls == 1
    assert snapshot.authenticated_user == AuthenticatedUser(
        cid="1234", full_name="VATSIM User"
    )
    assert snapshot.total_favorites == 3
    assert snapshot.online_favorites == 1

    await coordinator._async_update_data()
    assert api.user_calls == 1
    assert api.list_calls == 1


@pytest.mark.asyncio
async def test_manual_refresh_fetches_favorite_lists_immediately(hass: Any) -> None:
    """Force a list request before the configured list interval expires."""
    api = MockApi()
    coordinator = _coordinator(hass, api)
    await coordinator._async_update_data()
    assert api.list_calls == 1

    with patch.object(
        coordinator,
        "async_request_refresh",
        new=AsyncMock(side_effect=coordinator._async_update_data),
    ) as request_refresh:
        await coordinator.async_refresh_favorite_lists()

    request_refresh.assert_awaited_once()
    assert api.list_calls == 2


@pytest.mark.asyncio
async def test_coordinator_auth_failure_requests_reauthentication(hass: Any) -> None:
    """Rejected credentials become Home Assistant's reauthentication signal."""
    coordinator = _coordinator(hass, MockApi(VatsimRadarAuthenticationError()))

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


@pytest.mark.asyncio
async def test_coordinator_rate_limit_is_recoverable(hass: Any) -> None:
    """Rate limiting is a recoverable update error, not an auth failure."""
    coordinator = _coordinator(hass, MockApi(VatsimRadarRateLimitError()))

    with pytest.raises(UpdateFailed, match="rate limited"):
        await coordinator._async_update_data()
