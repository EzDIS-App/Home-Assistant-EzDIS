"""Config flow: account address + integration token, reauth, reconfigure, polling interval and the home meter."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from homeassistant.components.sensor import SensorDeviceClass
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
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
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
    CONF_CHARGERS,
    CONF_CHARGERS_SENT,
    CONF_GRID_EXPORT_ENERGY,
    CONF_GRID_EXPORT_POWER,
    CONF_GRID_IMPORT_ENERGY,
    CONF_GRID_IMPORT_POWER,
    CONF_GRID_POWER,
    CONF_IDLE_SCAN_INTERVAL,
    CONF_INVERT_SIGN,
    CONF_SCAN_INTERVAL,
    CONF_SITE_METER,
    CONF_SOLAR_POWER,
    CONF_TOKEN,
    DEFAULT_IDLE_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_IDLE_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .site_meter import FIELDS as SITE_METER_FIELDS, GRID_OPTIONS

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

# «API URL» and «Accept unencrypted http» live in a collapsed section (show_advanced_options is deprecated and, on new
# Home Assistant versions, always true): almost nobody needs them, but they are there for a test server at home.
ADVANCED = "advanced"


def _advanced_section(api_url: str | None = None, allow_http: bool = False) -> section:
    """Build the «own server» section: collapsed when empty, open and prefilled when there is an address."""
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


def _clean_token(value: str | None) -> str:
    """Return the token without the spaces and line breaks that a copy can bring."""
    return "".join((value or "").split())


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
            # «base»: the field is inside a section, where the form does not show errors of its own.
            return {"base": "insecure_url"}
        api = EzdisApi(
            async_get_clientsession(self.hass),
            account,
            token,
            api_url,
            self.hass.config.language,
        )
        if not token:
            return {"base": "invalid_auth"}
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
        api_url: str | None = None
        allow_http = False
        if user_input is not None:
            account = normalize_account(user_input[CONF_ACCOUNT])
            token = _clean_token(user_input[CONF_TOKEN])
            api_url, allow_http = _api_url_from(user_input)
            if account:
                # A form left open in another tab must not block this one.
                await self.async_set_unique_id(account, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                errors = await self._async_validate(
                    account, token, api_url, allow_http=allow_http
                )
            else:
                errors = {"base": "invalid_account"}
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
                    vol.Optional(ADVANCED): _advanced_section(api_url, allow_http),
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
            token = _clean_token(user_input[CONF_TOKEN])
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
            token = _clean_token(user_input.get(CONF_TOKEN)) or entry.data[CONF_TOKEN]
            api_url, allow_http = _api_url_from(user_input)
            errors = await self._async_validate(
                account, token, api_url, allow_http=allow_http
            )
            if not errors:
                data = {CONF_ACCOUNT: account, CONF_TOKEN: token}
                if api_url:
                    data[CONF_API_URL] = api_url
                # What the home meter last told the server about its chargers.
                if CONF_CHARGERS_SENT in entry.data:
                    data[CONF_CHARGERS_SENT] = entry.data[CONF_CHARGERS_SENT]
                return self.async_update_reload_and_abort(entry, data=data)

        if user_input is None:
            api_url = entry.data.get(CONF_API_URL)
            allow_http = api_url is not None and not is_secure_api_url(api_url)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_TOKEN): TOKEN_SELECTOR,
                    vol.Optional(ADVANCED): _advanced_section(api_url, allow_http),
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


POWER_SELECTOR = EntitySelector(
    EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.POWER)
)
ENERGY_SELECTOR = EntitySelector(
    EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.ENERGY)
)
SITE_METER_SELECTORS: dict[str, EntitySelector] = {
    CONF_GRID_POWER: POWER_SELECTOR,
    CONF_GRID_IMPORT_POWER: POWER_SELECTOR,
    CONF_GRID_EXPORT_POWER: POWER_SELECTOR,
    CONF_GRID_IMPORT_ENERGY: ENERGY_SELECTOR,
    CONF_GRID_EXPORT_ENERGY: ENERGY_SELECTOR,
    CONF_SOLAR_POWER: POWER_SELECTOR,
}


# The cost needs what the house takes from the grid; what it feeds in is not enough.
IMPORT_OPTIONS: Final = frozenset(
    {CONF_GRID_POWER, CONF_GRID_IMPORT_POWER, CONF_GRID_IMPORT_ENERGY}
)


def _suggested(key: str, value: Any) -> vol.Optional:
    """Return an optional field prefilled with value (a suggested value, so it can be emptied)."""
    if value in (None, "", []):
        return vol.Optional(key)
    return vol.Optional(key, description={"suggested_value": value})


def site_meter_from(
    values: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """Return the home meter options of the form (None: not used) and the error, if any."""
    sensors = {
        key: str(values[key]).strip()
        for key in SITE_METER_FIELDS
        if isinstance(values.get(key), str) and values[key].strip()
    }
    if not sensors:
        return None, None
    if sensors.keys().isdisjoint(GRID_OPTIONS):
        # The solar production alone does not tell what the chargers take from the grid.
        return None, "site_meter_no_grid"
    if CONF_GRID_POWER in sensors and (
        CONF_GRID_IMPORT_POWER in sensors or CONF_GRID_EXPORT_POWER in sensors
    ):
        return None, "site_meter_grid_twice"
    if sensors.keys().isdisjoint(IMPORT_OPTIONS):
        return None, "site_meter_only_export"
    chargers = sorted({int(charger) for charger in values.get(CONF_CHARGERS) or []})
    return {
        **sensors,
        CONF_INVERT_SIGN: bool(values.get(CONF_INVERT_SIGN, False)),
        CONF_CHARGERS: chargers,
    }, None


class EzdisOptionsFlow(OptionsFlowWithReload):
    """How often to ask (seconds): the minimum, automatic adjustment and the interval when nothing is plugged in.

    A collapsed section sets up the home meter: the grid power of the house (one sensor with sign or one for import
    and one for export, or energy counters instead), the solar production, «invert sign» and the chargers it applies
    to (none chosen: all). Saving reloads the entry, so the new options apply at once.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save the polling and home meter options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            meter_input = user_input.get(CONF_SITE_METER) or {}
            meter, error = site_meter_from(meter_input)
            if error:
                errors["base"] = error
            else:
                data: dict[str, Any] = {
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                    CONF_ADAPTIVE: bool(user_input.get(CONF_ADAPTIVE, True)),
                    CONF_IDLE_SCAN_INTERVAL: int(
                        user_input.get(
                            CONF_IDLE_SCAN_INTERVAL, DEFAULT_IDLE_SCAN_INTERVAL
                        )
                    ),
                }
                if meter:
                    data[CONF_SITE_METER] = meter
                return self.async_create_entry(data=data)
        options = dict(self.config_entry.options)
        if user_input is not None:
            options.update(user_input)
        meter_values: Mapping[str, Any] = options.get(CONF_SITE_METER) or {}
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
                    vol.Optional(CONF_SITE_METER): self._site_meter_section(
                        meter_values, expanded=bool(errors)
                    ),
                }
            ),
            errors=errors,
        )

    def _site_meter_section(
        self, values: Mapping[str, Any], *, expanded: bool
    ) -> section:
        """Build the collapsed «home meter» section, prefilled with the saved sensors."""
        fields: dict[Any, Any] = {
            _suggested(key, values.get(key)): selector
            for key, selector in SITE_METER_SELECTORS.items()
        }
        fields[
            vol.Optional(
                CONF_INVERT_SIGN, default=bool(values.get(CONF_INVERT_SIGN, False))
            )
        ] = BooleanSelector()
        chargers = self._charger_options(values.get(CONF_CHARGERS) or [])
        if chargers:
            fields[
                _suggested(
                    CONF_CHARGERS,
                    [str(charger) for charger in values.get(CONF_CHARGERS) or []],
                )
            ] = SelectSelector(
                SelectSelectorConfig(
                    options=chargers, multiple=True, mode=SelectSelectorMode.DROPDOWN
                )
            )
        configured = any(values.get(key) for key in SITE_METER_FIELDS)
        return section(vol.Schema(fields), {"collapsed": not (configured or expanded)})

    def _charger_options(self, saved: list[Any]) -> list[SelectOptionDict]:
        """Return the chargers of the last poll (and those already chosen, if they are not in it anymore)."""
        names: dict[str, str] = {}
        coordinator = getattr(self.config_entry, "runtime_data", None)
        data = getattr(coordinator, "data", None)
        for charger_id, charger in (data.chargers if data else {}).items():
            names[str(charger_id)] = str(charger.get("name") or f"#{charger_id}")
        for charger_id in saved:
            names.setdefault(str(charger_id), f"#{charger_id}")
        return [
            SelectOptionDict(value=value, label=label) for value, label in names.items()
        ]
