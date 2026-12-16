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
    VatsimRadarCountSensor,
    VatsimRadarFavoriteSensor,
    VatsimRadarListSensor,
    _build_device_info,
    _list_device_identifier,
    _remove_orphaned_list_devices,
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
    ("lists", "expected_name"),
    [
        (_favorite_list(), "1234"),
        ((), "VATSIM Radar"),
        (
            (
                _favorite_list()[0],
                FavoriteList(
                    list_id="other",
                    name="Other",
                    user_id=5678,
                    color=None,
                    list_type=None,
                    show_in_menu=None,
                    users=(),
                ),
            ),
            "VATSIM Radar",
        ),
    ],
)
def test_device_info_uses_account_identifier_and_installed_version(
    hass: Any, lists: tuple[FavoriteList, ...], expected_name: str
) -> None:
    """Use one unambiguous owner ID and the version from the loaded manifest."""
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "device-entry"

    with patch(
        "custom_components.vatsim_radar.sensor.async_get_loaded_integration",
        return_value=Mock(version="0.1.0"),
    ):
        device_info = _build_device_info(hass, entry, lists)

    assert device_info["name"] == expected_name
    assert device_info["manufacturer"] == "0.1.0"
    assert device_info["identifiers"] == {(DOMAIN, "device-entry")}


def test_empty_list_devices_are_removed_without_touching_user_devices(
    hass: Any,
) -> None:
    """Clean up empty list devices but preserve devices with entities or user names."""
    entry = Mock(spec=ConfigEntry)
    entry.entry_id = "cleanup-entry"
    devices = (
        SimpleNamespace(
            id="orphan",
            name=None,
            name_by_user=None,
            identifiers={_list_device_identifier(entry, "16413")},
        ),
        SimpleNamespace(
            id="legacy-orphan",
            name=None,
            name_by_user=None,
            identifiers={(DOMAIN, "16413")},
        ),
        SimpleNamespace(
            id="blank-name-orphan",
            name="",
            name_by_user=None,
            identifiers={_list_device_identifier(entry, "blank")},
        ),
        SimpleNamespace(
            id="account-device",
            name=None,
            name_by_user=None,
            identifiers={(DOMAIN, entry.entry_id)},
        ),
        SimpleNamespace(
            id="has-entity",
            name=None,
            name_by_user=None,
            identifiers={_list_device_identifier(entry, "19311")},
        ),
        SimpleNamespace(
            id="user-named",
            name=None,
            name_by_user="My list",
            identifiers={_list_device_identifier(entry, "other")},
        ),
        SimpleNamespace(
            id="named-orphan",
            name="Friends",
            name_by_user=None,
            identifiers={_list_device_identifier(entry, "named")},
        ),
    )
    device_registry = SimpleNamespace(
        async_get_devices=Mock(return_value=devices), async_remove_device=Mock()
    )
    entity_registry = Mock()

    def get_entity_entries(
        registry: Any, device_id: str, include_disabled_entities: bool
    ) -> list[Any]:
        assert registry is entity_registry
        assert include_disabled_entities
        return (
            []
            if device_id in {"orphan", "legacy-orphan", "blank-name-orphan"}
            else [Mock()]
        )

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
            "custom_components.vatsim_radar.sensor.er.async_entries_for_device",
            side_effect=get_entity_entries,
        ),
    ):
        _remove_orphaned_list_devices(hass, entry)

    assert {
        call.args[0] for call in device_registry.async_remove_device.call_args_list
    } == {"orphan", "legacy-orphan", "blank-name-orphan"}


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

    async def async_get_favorite_lists(self) -> tuple[FavoriteList, ...]:
        self.list_calls += 1
        if self.failure:
            raise self.failure
        return _favorite_list()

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
async def test_coordinator_update_fetches_both_sources(hass: Any) -> None:
    """One refresh retrieves lists and live data and returns a combined snapshot."""
    api = MockApi()
    coordinator = _coordinator(hass, api)

    snapshot = await coordinator._async_update_data()

    assert api.list_calls == 1
    assert api.activity_calls == 1
    assert snapshot.total_favorites == 3
    assert snapshot.online_favorites == 1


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
