"""Tests for VATSIM Radar credential configuration."""

from __future__ import annotations

from unittest.mock import ANY, AsyncMock, patch

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntry
from homeassistant.data_entry_flow import FlowResultType

from custom_components.vatsim_radar.api import (
    VatsimRadarAuthenticationError,
    VatsimRadarRateLimitError,
)
from custom_components.vatsim_radar.const import (
    CONF_ACCESS_TOKEN,
    CONF_LIST_REFRESH_INTERVAL,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)


@pytest.mark.asyncio
async def test_valid_token_creates_entry_with_normalized_value(
    hass, enable_custom_integrations
) -> None:
    """Validate a normalized token and store the same value in the entry."""
    with (
        patch(
            "custom_components.vatsim_radar.config_flow.async_get_clientsession",
            return_value=object(),
        ),
        patch(
            "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
        ) as api_client,
    ):
        api_client.return_value.async_get_favorite_lists = AsyncMock(return_value=())
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_ACCESS_TOKEN: '  "valid-token"  '},
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ACCESS_TOKEN: "valid-token"}
    assert result["result"].unique_id == DOMAIN
    api_client.assert_called_once_with(ANY, "valid-token")
    api_client.return_value.async_get_favorite_lists.assert_awaited_once()

    duplicate = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    duplicate = await hass.config_entries.flow.async_configure(
        duplicate["flow_id"], user_input={CONF_ACCESS_TOKEN: "another-token"}
    )
    assert duplicate["type"] is FlowResultType.ABORT
    assert duplicate["reason"] == "already_configured"


@pytest.mark.asyncio
async def test_invalid_token_shows_auth_error_without_exposing_value(
    hass, caplog, enable_custom_integrations
) -> None:
    """Rejected credentials show a useful form error and are not logged."""
    secret = "rejected-token-do-not-log"
    with (
        patch(
            "custom_components.vatsim_radar.config_flow.async_get_clientsession",
            return_value=object(),
        ),
        patch(
            "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
        ) as api_client,
    ):
        api_client.return_value.async_get_favorite_lists = AsyncMock(
            side_effect=[
                VatsimRadarAuthenticationError(
                    "VATSIM Radar rejected the access token"
                ),
                (),
            ]
        )
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_ACCESS_TOKEN: secret},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"]["base"] == "invalid_auth"
        assert secret not in caplog.text
        assert secret not in str(result)

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_ACCESS_TOKEN: "working-token"}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.asyncio
async def test_malformed_token_is_rejected_before_request(
    hass, enable_custom_integrations
) -> None:
    """Malformed quoted input is reported locally without contacting Radar."""
    with patch(
        "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
    ) as api_client:
        api_client.return_value.async_get_favorite_lists = AsyncMock(return_value=())
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_ACCESS_TOKEN: '"unfinished'},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"]["base"] == "invalid_token"
        api_client.assert_not_called()

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_ACCESS_TOKEN: "working-token"}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("failure", "expected_error"),
    [
        (VatsimRadarRateLimitError(), "rate_limited"),
        (aiohttp.ClientConnectionError(), "cannot_connect"),
    ],
)
@pytest.mark.asyncio
async def test_rate_limit_and_connectivity_errors_are_distinct(
    hass, failure, expected_error, enable_custom_integrations
) -> None:
    """Show different config-flow errors for throttling and connectivity."""
    with (
        patch(
            "custom_components.vatsim_radar.config_flow.async_get_clientsession",
            return_value=object(),
        ),
        patch(
            "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
        ) as api_client,
    ):
        api_client.return_value.async_get_favorite_lists = AsyncMock(
            side_effect=[failure, ()]
        )
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_ACCESS_TOKEN: "test-token"},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"]["base"] == expected_error

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_ACCESS_TOKEN: "working-token"}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.asyncio
async def test_options_flow_replaces_token_and_updates_interval(
    hass, enable_custom_integrations
) -> None:
    """Validate a replacement token and persist it with the polling interval."""
    entry = await _create_config_entry(hass)
    hass.config_entries.async_update_entry(entry, options={CONF_SCAN_INTERVAL: 120})
    with (
        patch(
            "custom_components.vatsim_radar.config_flow.async_get_clientsession",
            return_value=object(),
        ),
        patch(
            "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
        ) as api_client,
        patch.object(hass.config_entries, "async_schedule_reload") as schedule_reload,
    ):
        api_client.return_value.async_get_favorite_lists = AsyncMock(return_value=())
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_ACCESS_TOKEN: "  replacement-token  ",
                CONF_SCAN_INTERVAL: 120,
                CONF_LIST_REFRESH_INTERVAL: 1800,
            },
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_ACCESS_TOKEN] == "replacement-token"
    assert entry.options[CONF_SCAN_INTERVAL] == 120
    assert entry.options[CONF_LIST_REFRESH_INTERVAL] == 1800
    api_client.assert_called_once_with(ANY, "replacement-token")
    api_client.return_value.async_get_favorite_lists.assert_awaited_once()
    schedule_reload.assert_called_once_with(entry.entry_id)


@pytest.mark.asyncio
async def test_options_flow_keeps_token_when_replacement_is_blank(
    hass, enable_custom_integrations
) -> None:
    """Allow changing polling without resubmitting the saved token."""
    entry = await _create_config_entry(hass)
    with patch(
        "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
    ) as api_client:
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_ACCESS_TOKEN: "",
                CONF_SCAN_INTERVAL: 180,
                CONF_LIST_REFRESH_INTERVAL: 900,
            },
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_ACCESS_TOKEN] == "valid-token"
    assert entry.options[CONF_SCAN_INTERVAL] == 180
    assert entry.options[CONF_LIST_REFRESH_INTERVAL] == 900
    api_client.assert_not_called()


@pytest.mark.asyncio
async def test_options_flow_does_not_save_rejected_token(
    hass, enable_custom_integrations
) -> None:
    """Keep the saved token and show an auth error for rejected replacements."""
    entry = await _create_config_entry(hass)
    with (
        patch(
            "custom_components.vatsim_radar.config_flow.async_get_clientsession",
            return_value=object(),
        ),
        patch(
            "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
        ) as api_client,
    ):
        api_client.return_value.async_get_favorite_lists = AsyncMock(
            side_effect=[
                VatsimRadarAuthenticationError(
                    "VATSIM Radar rejected the access token"
                ),
                (),
            ]
        )
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_ACCESS_TOKEN: "rejected-token",
                CONF_SCAN_INTERVAL: 90,
                CONF_LIST_REFRESH_INTERVAL: 3600,
            },
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"]["base"] == "invalid_auth"
        assert entry.data[CONF_ACCESS_TOKEN] == "valid-token"
        assert entry.options == {}

        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input={
                CONF_ACCESS_TOKEN: "replacement-token",
                CONF_SCAN_INTERVAL: 90,
                CONF_LIST_REFRESH_INTERVAL: 3600,
            },
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_ACCESS_TOKEN] == "replacement-token"


@pytest.mark.asyncio
async def test_reauth_flow_replaces_rejected_token(
    hass, enable_custom_integrations
) -> None:
    """Allow the user to recover by replacing an expired token."""
    entry = await _create_config_entry(hass)
    with (
        patch(
            "custom_components.vatsim_radar.config_flow.async_get_clientsession",
            return_value=object(),
        ),
        patch(
            "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
        ) as api_client,
    ):
        api_client.return_value.async_get_favorite_lists = AsyncMock(
            side_effect=[
                VatsimRadarAuthenticationError(
                    "VATSIM Radar rejected the access token"
                ),
                (),
            ]
        )
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id},
            data=entry.data,
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_ACCESS_TOKEN: "refreshed-token"}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"]["base"] == "invalid_auth"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_ACCESS_TOKEN: "refreshed-token"}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_ACCESS_TOKEN] == "refreshed-token"


async def _create_config_entry(hass) -> ConfigEntry:
    """Create an entry with a mocked, valid access token for options-flow tests."""
    with (
        patch(
            "custom_components.vatsim_radar.config_flow.async_get_clientsession",
            return_value=object(),
        ),
        patch(
            "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
        ) as api_client,
    ):
        api_client.return_value.async_get_favorite_lists = AsyncMock(return_value=())
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_ACCESS_TOKEN: "valid-token"},
        )

    return result["result"]
