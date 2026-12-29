"""Diagnostics: what the integration received, without the token or anything that identifies a person."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import (
    CONF_ACCOUNT,
    CONF_API_URL,
    CONF_CHARGERS,
    CONF_INVERT_SIGN,
    CONF_SITE_METER,
    CONF_TOKEN,
)
from .coordinator import EzdisConfigEntry
from .site_meter import FIELDS as SITE_METER_FIELDS

# The token, the account address (it names the company) and who is charging (customer names, vehicles). Diagnostics
# end up pasted in public GitHub issues.
TO_REDACT = {
    CONF_TOKEN,
    CONF_ACCOUNT,
    CONF_API_URL,
    "domain",
    "name",
    "display",
    "vehicle",
    "location",
}

# In the answer of the server «account» is a block (time zone, month, energy cost): its domain is hidden by «domain».
DATA_TO_REDACT = TO_REDACT - {CONF_ACCOUNT}


def _site_meter(entry: EzdisConfigEntry) -> dict[str, Any] | None:
    """Return the home meter options without the entity ids (they often name the house or a person)."""
    meter = entry.options.get(CONF_SITE_METER)
    if not isinstance(meter, dict):
        return None
    return {
        "sensors": {key: bool(meter.get(key)) for key in SITE_METER_FIELDS},
        CONF_INVERT_SIGN: bool(meter.get(CONF_INVERT_SIGN)),
        CONF_CHARGERS: list(meter.get(CONF_CHARGERS) or []),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: EzdisConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of one account."""
    coordinator = entry.runtime_data
    interval = coordinator.update_interval
    options = {
        key: value for key, value in entry.options.items() if key != CONF_SITE_METER
    }
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": options,
        },
        "site_meter": {
            "options": _site_meter(entry),
            "sender": coordinator.site_meter.diagnostics()
            if coordinator.site_meter
            else None,
        },
        "polling": {
            "api_url_is_default": CONF_API_URL not in entry.data,
            "update_interval_seconds": interval.total_seconds() if interval else None,
            "last_update_success": coordinator.last_update_success,
            "consecutive_failures": coordinator.failures,
        },
        "data": async_redact_data(asdict(coordinator.data), DATA_TO_REDACT)
        if coordinator.data
        else None,
    }
