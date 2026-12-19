"""Config flow: account address + read-only token, reauth and polling interval."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    BooleanSelector,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    EzdisAccountError,
    EzdisAccountUnavailableError,
    EzdisApi,
    EzdisAuthError,
    EzdisError,
    allows_plain_http,
    is_secure_api_url,
    normalize_account,
)
from .const import (
    CONF_ACCOUNT,
    CONF_ADAPTIVE,
    CONF_ALLOW_HTTP,
    CONF_API_URL,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class EzdisConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add an EzDIS/EzGYM account."""

    VERSION = 1

    async def _async_check(self, account: str, token: str, api_url: str | None) -> dict[str, str]:
        api = EzdisApi(
            async_get_clientsession(self.hass), account, token, api_url, self.hass.config.language
        )
        try:
            await api.async_get_live()
        except EzdisAuthError:
            return {"base": "invalid_auth"}
        except EzdisAccountError:
            return {"base": "invalid_account"}
        except EzdisAccountUnavailableError:
            return {"base": "account_unavailable"}
        except EzdisError:
            return {"base": "cannot_connect"}
        return {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Account address and token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            account = normalize_account(user_input[CONF_ACCOUNT])
            api_url = (user_input.get(CONF_API_URL) or "").strip() or None
            await self.async_set_unique_id(account)
            self._abort_if_unique_id_configured()
            # http:// only to localhost or a literal private IP, unless the user ticks «accept unencrypted http».
            allow_http = bool(user_input.get(CONF_ALLOW_HTTP, False))
            if api_url and not (is_secure_api_url(api_url) or (allow_http and allows_plain_http(api_url))):
                errors = {CONF_API_URL: "insecure_url"}
            else:
                errors = await self._async_check(account, user_input[CONF_TOKEN], api_url)
            if not errors:
                data = {CONF_ACCOUNT: account, CONF_TOKEN: user_input[CONF_TOKEN].strip()}
                if api_url:
                    data[CONF_API_URL] = api_url
                return self.async_create_entry(title=account, data=data)

        fields: dict[Any, Any] = {
            vol.Required(CONF_ACCOUNT, default=(user_input or {}).get(CONF_ACCOUNT, "")): str,
            vol.Required(CONF_TOKEN): TOKEN_SELECTOR,
        }
        if self.show_advanced_options:
            fields[vol.Optional(CONF_API_URL)] = str
            fields[vol.Optional(CONF_ALLOW_HTTP, default=False)] = BooleanSelector()
        return self.async_show_form(step_id="user", data_schema=vol.Schema(fields), errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The token was revoked: ask for a new one."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """New token for the same account."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_check(
                entry.data[CONF_ACCOUNT], user_input[CONF_TOKEN], entry.data.get(CONF_API_URL)
            )
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_TOKEN: user_input[CONF_TOKEN].strip()}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): TOKEN_SELECTOR}),
            description_placeholders={"account": entry.data[CONF_ACCOUNT]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> EzdisOptionsFlow:
        """Polling interval."""
        return EzdisOptionsFlow()


class EzdisOptionsFlow(OptionsFlow):
    """How often to ask (seconds)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_ADAPTIVE: bool(user_input.get(CONF_ADAPTIVE, True)),
                }
            )
        current = self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        adaptive = self.config_entry.options.get(CONF_ADAPTIVE, True)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=MAX_SCAN_INTERVAL,
                            step=1,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(CONF_ADAPTIVE, default=adaptive): BooleanSelector(),
                }
            ),
        )
