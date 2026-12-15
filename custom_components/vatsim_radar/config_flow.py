"""Config and options flows for VATSIM Radar."""

from __future__ import annotations

from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    VatsimRadarApiClient,
    VatsimRadarApiError,
    VatsimRadarAuthenticationError,
    VatsimRadarInvalidTokenError,
    VatsimRadarRateLimitError,
    normalize_access_token,
)
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)


class VatsimRadarConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure the integration with a user-supplied Radar access token."""

    VERSION = 1

    @staticmethod
    def _token_schema() -> vol.Schema:
        """Return a password-masked token field."""
        return vol.Schema(
            {
                vol.Required(CONF_ACCESS_TOKEN): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                )
            }
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate a token and create the single account entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(DOMAIN)
            self._abort_if_unique_id_configured()
            try:
                access_token = await self._async_validate_token(
                    user_input[CONF_ACCESS_TOKEN]
                )
            except VatsimRadarInvalidTokenError:
                errors["base"] = "invalid_token"
            except VatsimRadarAuthenticationError:
                errors["base"] = "invalid_auth"
            except VatsimRadarRateLimitError:
                errors["base"] = "rate_limited"
            except (VatsimRadarApiError, aiohttp.ClientError, TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title="VATSIM Radar",
                    data={CONF_ACCESS_TOKEN: access_token},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self._token_schema(),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Ask the user to replace an expired or rejected token."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate and save a replacement access token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                access_token = await self._async_validate_token(
                    user_input[CONF_ACCESS_TOKEN]
                )
            except VatsimRadarInvalidTokenError:
                errors["base"] = "invalid_token"
            except VatsimRadarAuthenticationError:
                errors["base"] = "invalid_auth"
            except VatsimRadarRateLimitError:
                errors["base"] = "rate_limited"
            except (VatsimRadarApiError, aiohttp.ClientError, TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                entry = self._get_reauth_entry()
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={CONF_ACCESS_TOKEN: access_token},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self._token_schema(),
            errors=errors,
        )

    async def _async_validate_token(self, access_token: str) -> str:
        """Normalize and validate credentials without exposing them."""
        access_token = normalize_access_token(access_token)
        api = VatsimRadarApiClient(async_get_clientsession(self.hass), access_token)
        await api.async_get_favorite_lists()
        return access_token

    @staticmethod
    @callback
    def async_get_options_flow(
        _config_entry: config_entries.ConfigEntry,
    ) -> VatsimRadarOptionsFlow:
        """Return the update-interval options flow."""
        return VatsimRadarOptionsFlow()


class VatsimRadarOptionsFlow(config_entries.OptionsFlowWithReload):
    """Configure polling frequency."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the update interval."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=DEFAULT_SCAN_INTERVAL,
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                    )
                }
            ),
        )
