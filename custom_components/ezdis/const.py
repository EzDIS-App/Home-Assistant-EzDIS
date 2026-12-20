"""Constants for the EzDIS EV chargers integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "ezdis"

CONF_ACCOUNT: Final = "account"
CONF_TOKEN: Final = "token"  # noqa: S105 (the name of a field, not a secret)
CONF_API_URL: Final = "api_url"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_ADAPTIVE: Final = "adaptive_interval"
CONF_IDLE_SCAN_INTERVAL: Final = "idle_scan_interval"
CONF_ALLOW_HTTP: Final = "allow_insecure_http"

DEFAULT_SCAN_INTERVAL: Final = 15
MIN_SCAN_INTERVAL: Final = 5
MAX_SCAN_INTERVAL: Final = 1800
# With «adjust automatically», how often to ask when nothing is plugged in (the server's 2 minutes are the floor).
DEFAULT_IDLE_SCAN_INTERVAL: Final = 120
MIN_IDLE_SCAN_INTERVAL: Final = 120
# The server suggests how often to ask (suggestedPollSeconds): never slower than this, and no Retry-After waits longer.
MAX_SUGGESTED_INTERVAL: Final = 1800
# Backoff when the service is busy or down (429/5xx/timeouts) and sends no Retry-After.
MAX_BACKOFF: Final = 300

LIVE_PATH: Final = "/api/integrations/ev-chargers/live"

CHARGER_STATUSES: Final = [
    "waiting",
    "available",
    "preparing",
    "charging",
    "suspended",
    "finishing",
    "faulted",
    "offline",
    "unavailable",
]

CONNECTOR_STATUSES: Final = [
    "available",
    "preparing",
    "charging",
    "suspended_ev",
    "suspended_evse",
    "finishing",
    "reserved",
    "unavailable",
    "faulted",
    "occupied",
    "offline",
    "unknown",
]

NOBODY: Final = "—"
