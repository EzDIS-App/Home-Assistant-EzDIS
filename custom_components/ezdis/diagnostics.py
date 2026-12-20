"""Diagnostics: what the integration received, without the token or anything that identifies a person."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_ACCOUNT, CONF_API_URL, CONF_TOKEN
from .coordinator import EzdisConfigEntry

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


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: EzdisConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of one account."""
    coordinator = entry.runtime_data
    interval = coordinator.update_interval
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "polling": {
            "api_url_is_default": CONF_API_URL not in entry.data,
            "update_interval_seconds": interval.total_seconds() if interval else None,
            "last_update_success": coordinator.last_update_success,
            "consecutive_failures": coordinator.failures,
        },
        "data": async_redact_data(asdict(coordinator.data), TO_REDACT)
        if coordinator.data
        else None,
    }
