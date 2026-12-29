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
# How often to ask again for an account that is suspended or does not exist.
ACCOUNT_RETRY_INTERVAL: Final = 900

LIVE_PATH: Final = "/api/integrations/ev-chargers/live"
SITE_METER_PATH: Final = "/api/integrations/ev-chargers/site-meter"

# Home meter (options, section «site_meter»): sensors of the house whose last value is pushed to EzDIS every minute,
# for the cost of the energy of each charge with solar panels («measured» mode).
CONF_SITE_METER: Final = "site_meter"
CONF_GRID_POWER: Final = "grid_power"
CONF_GRID_IMPORT_POWER: Final = "grid_import_power"
CONF_GRID_EXPORT_POWER: Final = "grid_export_power"
CONF_SOLAR_POWER: Final = "solar_power"
CONF_GRID_IMPORT_ENERGY: Final = "grid_import_energy"
CONF_GRID_EXPORT_ENERGY: Final = "grid_export_energy"
CONF_INVERT_SIGN: Final = "invert_sign"
CONF_CHARGERS: Final = "chargers"
# In the entry data: the chargers last sent to the server (chargerIds), to send them again only when they change.
CONF_CHARGERS_SENT: Final = "site_meter_chargers_sent"
# Every minute, never more often than every 30 s (a big change of the grid power is sent at once, within that floor).
SITE_METER_INTERVAL: Final = 60
SITE_METER_MIN_INTERVAL: Final = 30
# A change of the grid power of at least this much (or a change of direction) is sent without waiting for the minute.
SITE_METER_CHANGE_W: Final = 500
# Backoff of the home meter after errors: 30 s, 60 s, 120 s... up to 15 minutes.
SITE_METER_MAX_BACKOFF: Final = 900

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
