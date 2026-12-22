"""Config and options flows for VATSIM Radar."""

from __future__ import annotations

from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import HomeAssistant, callback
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
    CONF_LIST_REFRESH_INTERVAL,
    CONF_SCAN_INTERVAL,
    DEFAULT_LIST_REFRESH_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_LIST_REFRESH_INTERVAL,
    MAX_SCAN_INTERVAL,
    MIN_LIST_REFRESH_INTERVAL,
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
        return await _async_validate_access_token(self.hass, access_token)

    @staticmethod
    @callback
    def async_get_options_flow(
        _config_entry: config_entries.ConfigEntry,
    ) -> VatsimRadarOptionsFlow:
        """Return the update-interval options flow."""
        return VatsimRadarOptionsFlow()


class VatsimRadarOptionsFlow(config_entries.OptionsFlowWithReload):
    """Configure polling frequency and replace the saved token."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate an optional replacement token and save settings."""
        errors: dict[str, str] = {}
        if user_input is not None:
            access_token = user_input.get(CONF_ACCESS_TOKEN)
            options = {
                CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                CONF_LIST_REFRESH_INTERVAL: user_input.get(
                    CONF_LIST_REFRESH_INTERVAL,
                    self.config_entry.options.get(
                        CONF_LIST_REFRESH_INTERVAL, DEFAULT_LIST_REFRESH_INTERVAL
                    ),
                ),
            }
            if access_token:
                try:
                    access_token = await _async_validate_access_token(
                        self.hass, access_token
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
                    self.hass.config_entries.async_update_entry(
                        self.config_entry,
                        data={
                            **self.config_entry.data,
                            CONF_ACCESS_TOKEN: access_token,
                        },
                    )
                    if options == self.config_entry.options:
                        self.hass.config_entries.async_schedule_reload(
                            self.config_entry.entry_id
                        )

            if not errors:
                return self.async_create_entry(
                    title="",
                    data=options,
                )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_ACCESS_TOKEN): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    ),
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=self.config_entry.options.get(
                            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                        ),
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                    ),
                    vol.Required(
                        CONF_LIST_REFRESH_INTERVAL,
                        default=self.config_entry.options.get(
                            CONF_LIST_REFRESH_INTERVAL,
                            DEFAULT_LIST_REFRESH_INTERVAL,
                        ),
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(
                            min=MIN_LIST_REFRESH_INTERVAL,
                            max=MAX_LIST_REFRESH_INTERVAL,
                        ),
                    ),
                }
            ),
            errors=errors,
        )


async def _async_validate_access_token(hass: HomeAssistant, access_token: str) -> str:
    """Normalize and validate a token without exposing it."""
    access_token = normalize_access_token(access_token)
    api = VatsimRadarApiClient(async_get_clientsession(hass), access_token)
    await api.async_get_favorite_lists()
    return access_token
