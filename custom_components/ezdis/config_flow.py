"""Config flow: account address + read-only token, reauth, reconfigure and polling interval."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

try:
    # Home Assistant 2026.9 replaced voluptuous with probatio (same API) and no longer depends on voluptuous.
    import probatio as vol
except ImportError:  # Home Assistant 2026.8 and older
    import voluptuous as vol  # type: ignore[no-redef]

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
    CONF_IDLE_SCAN_INTERVAL,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    DEFAULT_IDLE_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_IDLE_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

# «API URL» and «Accept unencrypted http» live in a collapsed section (show_advanced_options is deprecated and, on new
# Home Assistant versions, always true): almost nobody needs them, but they are there for a test server at home.
ADVANCED = "advanced"


def _advanced_section(api_url: str | None = None, allow_http: bool = False) -> section:
    """Build the collapsed «own server» section, prefilled when reconfiguring."""
    api_url_key = (
        vol.Optional(CONF_API_URL, description={"suggested_value": api_url})
        if api_url
        else vol.Optional(CONF_API_URL)
    )
    return section(
        vol.Schema(
            {
                api_url_key: str,
                vol.Optional(CONF_ALLOW_HTTP, default=allow_http): BooleanSelector(),
            }
        ),
        {"collapsed": not api_url},
    )


def _api_url_from(user_input: Mapping[str, Any]) -> tuple[str | None, bool]:
    """Return the API URL (None: the EzDIS servers) and the «accept unencrypted http» box."""
    advanced = user_input.get(ADVANCED) or {}
    api_url = (advanced.get(CONF_API_URL) or "").strip() or None
    return api_url, bool(advanced.get(CONF_ALLOW_HTTP, False))


class EzdisConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add an EzDIS/EzGYM account."""

    VERSION = 1

    async def _async_validate(
        self, account: str, token: str, api_url: str | None, *, allow_http: bool
    ) -> dict[str, str]:
        """Errors of the form, or {} when the token reads the account."""
        # http:// only to localhost or a literal private IP, unless the user ticks «accept unencrypted http».
        if api_url and not (
            is_secure_api_url(api_url) or (allow_http and allows_plain_http(api_url))
        ):
            return {CONF_API_URL: "insecure_url"}
        api = EzdisApi(
            async_get_clientsession(self.hass),
            account,
            token,
            api_url,
            self.hass.config.language,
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

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Account address and token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            account = normalize_account(user_input[CONF_ACCOUNT])
            token = user_input[CONF_TOKEN].strip()
            api_url, allow_http = _api_url_from(user_input)
            await self.async_set_unique_id(account)
            self._abort_if_unique_id_configured()
            errors = await self._async_validate(
                account, token, api_url, allow_http=allow_http
            )
            if not errors:
                data = {CONF_ACCOUNT: account, CONF_TOKEN: token}
                if api_url:
                    data[CONF_API_URL] = api_url
                return self.async_create_entry(title=account, data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ACCOUNT, default=(user_input or {}).get(CONF_ACCOUNT, "")
                    ): str,
                    vol.Required(CONF_TOKEN): TOKEN_SELECTOR,
                    vol.Optional(ADVANCED): _advanced_section(),
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Ask for a new token after it was revoked."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Check the new token of the same account."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            errors = await self._async_validate(
                entry.data[CONF_ACCOUNT],
                token,
                entry.data.get(CONF_API_URL),
                # The address was accepted when the entry was created.
                allow_http=True,
            )
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_TOKEN: token}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): TOKEN_SELECTOR}),
            description_placeholders={"account": entry.data[CONF_ACCOUNT]},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the token or the own server of the account (the address itself cannot change)."""
        entry = self._get_reconfigure_entry()
        account: str = entry.data[CONF_ACCOUNT]
        errors: dict[str, str] = {}
        if user_input is not None:
            # An empty token keeps the current one: a password field cannot show it.
            token = (user_input.get(CONF_TOKEN) or "").strip() or entry.data[CONF_TOKEN]
            api_url, allow_http = _api_url_from(user_input)
            errors = await self._async_validate(
                account, token, api_url, allow_http=allow_http
            )
            if not errors:
                data = {CONF_ACCOUNT: account, CONF_TOKEN: token}
                if api_url:
                    data[CONF_API_URL] = api_url
                return self.async_update_reload_and_abort(entry, data=data)

        current_url: str | None = entry.data.get(CONF_API_URL)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_TOKEN): TOKEN_SELECTOR,
                    vol.Optional(ADVANCED): _advanced_section(
                        current_url,
                        current_url is not None and not is_secure_api_url(current_url),
                    ),
                }
            ),
            description_placeholders={"account": account},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> EzdisOptionsFlow:
        """Return the options flow (polling interval)."""
        return EzdisOptionsFlow()


def _seconds(minimum: int) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=minimum,
            max=MAX_SCAN_INTERVAL,
            step=1,
            unit_of_measurement="s",
            mode=NumberSelectorMode.BOX,
        )
    )


class EzdisOptionsFlow(OptionsFlowWithReload):
    """How often to ask (seconds): the minimum, automatic adjustment and the interval when nothing is plugged in.

    Saving reloads the entry, so the new interval applies at once.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save the polling options."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_ADAPTIVE: bool(user_input.get(CONF_ADAPTIVE, True)),
                    CONF_IDLE_SCAN_INTERVAL: int(
                        user_input.get(
                            CONF_IDLE_SCAN_INTERVAL, DEFAULT_IDLE_SCAN_INTERVAL
                        )
                    ),
                }
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ): _seconds(MIN_SCAN_INTERVAL),
                    vol.Required(
                        CONF_ADAPTIVE, default=options.get(CONF_ADAPTIVE, True)
                    ): BooleanSelector(),
                    vol.Required(
                        CONF_IDLE_SCAN_INTERVAL,
                        default=options.get(
                            CONF_IDLE_SCAN_INTERVAL, DEFAULT_IDLE_SCAN_INTERVAL
                        ),
                    ): _seconds(MIN_IDLE_SCAN_INTERVAL),
                }
            ),
        )
