"""Tests for VATSIM Radar credential configuration."""

from __future__ import annotations

from unittest.mock import ANY, AsyncMock, patch

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.vatsim_radar.api import (
    VatsimRadarAuthenticationError,
    VatsimRadarRateLimitError,
)
from custom_components.vatsim_radar.const import CONF_ACCESS_TOKEN, DOMAIN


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
    api_client.assert_called_once_with(ANY, "valid-token")
    api_client.return_value.async_get_favorite_lists.assert_awaited_once()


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
            side_effect=VatsimRadarAuthenticationError(
                "VATSIM Radar rejected the access token"
            )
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


@pytest.mark.asyncio
async def test_malformed_token_is_rejected_before_request(
    hass, enable_custom_integrations
) -> None:
    """Malformed quoted input is reported locally without contacting Radar."""
    with patch(
        "custom_components.vatsim_radar.config_flow.VatsimRadarApiClient"
    ) as api_client:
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
            side_effect=failure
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
