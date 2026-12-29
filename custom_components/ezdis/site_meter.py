"""Home meter: pushes the last reading of the house's meter to EzDIS (solar panels, «measured» mode).

A component of its own, apart from the coordinator that reads the chargers: it sends every minute, a big change of the
grid power at once (never more often than every 30 s), skips readings of unavailable sensors and backs off after
errors without ever blocking the polling. It stops when the entry is unloaded.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import datetime, timedelta
import logging
import math
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.entity_registry import EventEntityRegistryUpdatedData
from homeassistant.helpers.event import (
    async_call_later,
    async_track_entity_registry_updated_event,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter, PowerConverter

from .api import (
    EzdisAccountError,
    EzdisAccountUnavailableError,
    EzdisApi,
    EzdisAuthError,
    EzdisConnectionError,
    EzdisRejectedError,
)
from .const import (
    CONF_CHARGERS,
    CONF_CHARGERS_SENT,
    CONF_GRID_EXPORT_ENERGY,
    CONF_GRID_EXPORT_POWER,
    CONF_GRID_IMPORT_ENERGY,
    CONF_GRID_IMPORT_POWER,
    CONF_GRID_POWER,
    CONF_INVERT_SIGN,
    CONF_SITE_METER,
    CONF_SOLAR_POWER,
    SITE_METER_CHANGE_W,
    SITE_METER_INTERVAL,
    SITE_METER_MAX_BACKOFF,
    SITE_METER_MIN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

POWER: Final = "power"
ENERGY: Final = "energy"

# Option → (field of the API, kind). Power is sent in W, energy in kWh.
FIELDS: Final[dict[str, tuple[str, str]]] = {
    CONF_GRID_POWER: ("gridW", POWER),
    CONF_GRID_IMPORT_POWER: ("gridImportW", POWER),
    CONF_GRID_EXPORT_POWER: ("gridExportW", POWER),
    CONF_GRID_IMPORT_ENERGY: ("gridImportKwh", ENERGY),
    CONF_GRID_EXPORT_ENERGY: ("gridExportKwh", ENERGY),
    CONF_SOLAR_POWER: ("solarW", POWER),
}
# Without every grid sensor that was chosen, nothing is sent (a reading with only the solar would mislead).
GRID_OPTIONS: Final = frozenset(FIELDS) - {CONF_SOLAR_POWER}


def site_meter_entities(config: Mapping[str, Any]) -> list[str]:
    """Entity ids chosen in the options, in a stable order."""
    return [config[key] for key in FIELDS if config.get(key)]


def normalized_value(state: State | None, kind: str) -> float | None:
    """Return the value of a sensor in W (power) or kWh (energy); None if unavailable, not a number or in an unknown unit.

    A sensor without a unit is taken as W or kWh, the units of the P1 meters.
    """
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, ""):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if kind == POWER:
        unit = unit or UnitOfPower.WATT
        if unit not in PowerConverter.VALID_UNITS:
            return None
        return PowerConverter.convert(value, unit, UnitOfPower.WATT)
    unit = unit or UnitOfEnergy.KILO_WATT_HOUR
    if unit not in EnergyConverter.VALID_UNITS:
        return None
    return EnergyConverter.convert(value, unit, UnitOfEnergy.KILO_WATT_HOUR)


def build_payload(
    hass: HomeAssistant, config: Mapping[str, Any], now: datetime
) -> dict[str, Any] | None:
    """Return the body for the API with the last value of each sensor, or None when there is nothing to send.

    gridW keeps its sign (+ imports, - exports; «invert sign» flips it). The other values are never negative: an
    inverter on standby that reports -2 W sends 0.
    """
    payload: dict[str, Any] = {}
    for key, (field, kind) in FIELDS.items():
        entity_id = config.get(key)
        if not entity_id:
            continue
        value = normalized_value(hass.states.get(entity_id), kind)
        if value is None:
            if key in GRID_OPTIONS:
                return None
            continue
        if key == CONF_GRID_POWER:
            if config.get(CONF_INVERT_SIGN):
                value = -value
        else:
            value = max(value, 0.0)
        payload[field] = round(value, 1 if kind == POWER else 3) + 0.0
    if not payload:
        return None
    payload["ts"] = now.isoformat()
    return payload


def chosen_chargers(config: Mapping[str, Any]) -> list[int]:
    """Return the chargers chosen in the options (empty: all of them)."""
    return sorted({int(charger) for charger in config.get(CONF_CHARGERS) or []})


def grid_power(payload: Mapping[str, Any]) -> float | None:
    """Net grid power of a body (W, + imports), to tell a big change from noise."""
    if "gridW" in payload:
        return float(payload["gridW"])
    if "gridImportW" in payload or "gridExportW" in payload:
        return float(payload.get("gridImportW", 0.0)) - float(
            payload.get("gridExportW", 0.0)
        )
    return None


class SiteMeterPusher:
    """Sends the home meter to EzDIS, on its own timer."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        api: EzdisApi,
        config: Mapping[str, Any],
    ) -> None:
        """Keep the options; nothing runs until async_start."""
        self.hass = hass
        self.entry = entry
        self.api = api
        self.config = dict(config)
        # chargerIds goes only in the first good reading after a change of the chosen chargers (and once per start when
        # they were chosen explicitly), not in every reading: the server keeps the assignment.
        self._chargers_done = False
        self.last_sent_at: datetime | None = None
        self.last_attempt_at: datetime | None = None
        self.failures = 0
        # Kind of the current error (connection, auth, not_found, rejected, account_unavailable), for the log and the
        # diagnostics: one warning when it starts or changes, one info line when it ends.
        self.error: str | None = None
        self._next_try: datetime | None = None
        self._last_grid: float | None = None
        self._task: asyncio.Task[None] | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._sensor_unsubs: list[CALLBACK_TYPE] = []
        self._later: CALLBACK_TYPE | None = None

    @callback
    def async_start(self) -> None:
        """Start the timer and the listener of the sensors, and send a first reading."""
        self._unsubs.append(
            async_track_time_interval(
                self.hass,
                self._async_tick,
                timedelta(seconds=SITE_METER_INTERVAL),
                name="ezdis home meter",
            )
        )
        self._track_sensors()
        self._request_send()

    @callback
    def _track_sensors(self) -> None:
        """Listen to the values and the entity ids of the chosen sensors."""
        self._untrack_sensors()
        entities = site_meter_entities(self.config)
        self._sensor_unsubs = [
            async_track_state_change_event(self.hass, entities, self._async_changed),
            async_track_entity_registry_updated_event(
                self.hass, entities, self._async_renamed
            ),
        ]

    @callback
    def _untrack_sensors(self) -> None:
        for unsub in self._sensor_unsubs:
            unsub()
        self._sensor_unsubs = []

    @callback
    def _async_renamed(self, event: Event[EventEntityRegistryUpdatedData]) -> None:
        """Follow a sensor whose entity id changed (the options keep the entity id) and tell when it was removed."""
        data = event.data
        if data["action"] == "remove":
            _LOGGER.warning(
                "Home meter: the sensor %s was removed, so its readings are no longer sent; choose another one under"
                " Configure",
                data["entity_id"],
            )
            return
        if data["action"] != "update" or "entity_id" not in data["changes"]:
            return
        old, new = data["changes"]["entity_id"], data["entity_id"]
        meter = {
            key: new if value == old else value for key, value in self.config.items()
        }
        # Without reloading the entry: another sensor renamed meanwhile would be missed.
        self.config = meter
        self._track_sensors()
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, CONF_SITE_METER: meter}
        )

    @callback
    def async_stop(self) -> None:
        """Stop everything (the entry is unloaded)."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._untrack_sensors()
        self._cancel_later()
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    @callback
    def _async_tick(self, now: datetime) -> None:
        self._request_send()

    @callback
    def _async_changed(self, event: Event[EventStateChangedData]) -> None:
        """Send a big change of the grid power (or of direction) without waiting for the minute."""
        payload = build_payload(self.hass, self.config, dt_util.utcnow())
        grid = grid_power(payload) if payload else None
        if grid is None:
            return
        last = self._last_grid
        if (
            last is None
            or abs(grid - last) >= SITE_METER_CHANGE_W
            or (grid > 0) != (last > 0)
        ):
            self._request_send()

    @callback
    def _async_later(self, now: datetime) -> None:
        self._later = None
        self._request_send()

    @callback
    def _cancel_later(self) -> None:
        if self._later is not None:
            self._later()
            self._later = None

    @callback
    def _schedule(self, when: datetime) -> None:
        """Keep one pending retry at a time: the one already waiting stays."""
        if self._later is not None:
            return
        delay = max((when - dt_util.utcnow()).total_seconds(), 0.0)
        self._later = async_call_later(self.hass, delay, self._async_later)

    @callback
    def _request_send(self) -> None:
        """Send now if allowed: no request in flight, after the backoff and at least 30 s after the last one."""
        if self._task is not None and not self._task.done():
            return
        now = dt_util.utcnow()
        if self._next_try is not None and now < self._next_try:
            return
        if self.last_attempt_at is not None:
            allowed = self.last_attempt_at + timedelta(seconds=SITE_METER_MIN_INTERVAL)
            if now < allowed:
                self._schedule(allowed)
                return
        payload = build_payload(self.hass, self.config, now)
        if payload is None:
            _LOGGER.debug("Home meter: a sensor is unavailable, nothing sent")
            return
        chargers = chosen_chargers(self.config)
        if not self._chargers_done and (
            chargers or chargers != self.entry.data.get(CONF_CHARGERS_SENT, [])
        ):
            payload["chargerIds"] = chargers
        self.last_attempt_at = now
        self._task = self.entry.async_create_background_task(
            self.hass, self._async_send(payload), "ezdis home meter"
        )

    async def _async_send(self, payload: dict[str, Any]) -> None:
        try:
            await self.api.async_post_site_meter(payload)
        except EzdisAccountUnavailableError as err:
            self._failed("account_unavailable", err, SITE_METER_MAX_BACKOFF)
        except EzdisConnectionError as err:
            delay = err.retry_after
            if delay is None:
                delay = SITE_METER_MIN_INTERVAL * 2 ** min(self.failures, 10)
            self._failed("connection", err, delay)
        except EzdisAuthError as err:
            # The coordinator asks for a new token; here only wait.
            self._failed("auth", err, SITE_METER_MAX_BACKOFF)
        except EzdisAccountError as err:
            self._failed("not_found", err, SITE_METER_MAX_BACKOFF)
        except EzdisRejectedError as err:
            # The next reading may be fine: keep the normal minute.
            self._failed("rejected", err, None)
        else:
            if self.error is not None:
                _LOGGER.info(
                    "Home meter: sending to EzDIS again after %s failed attempt(s)",
                    self.failures,
                )
            self.error = None
            self.failures = 0
            self._next_try = None
            self.last_sent_at = dt_util.utcnow()
            self._last_grid = grid_power(payload)
            if "chargerIds" in payload:
                self._chargers_done = True
                if self.entry.data.get(CONF_CHARGERS_SENT) != payload["chargerIds"]:
                    self.hass.config_entries.async_update_entry(
                        self.entry,
                        data={
                            **self.entry.data,
                            CONF_CHARGERS_SENT: payload["chargerIds"],
                        },
                    )

    @callback
    def _failed(self, kind: str, err: Exception, delay: float | None) -> None:
        self.failures += 1
        if kind != self.error:
            _LOGGER.warning(
                "Home meter: could not send the reading to EzDIS (%s: %s); retrying quietly",
                kind,
                err,
            )
        else:
            _LOGGER.debug("Home meter: still failing (%s: %s)", kind, err)
        self.error = kind
        if delay is None:
            self._next_try = None
            return
        delay = min(max(delay, SITE_METER_MIN_INTERVAL), SITE_METER_MAX_BACKOFF)
        self._next_try = dt_util.utcnow() + timedelta(seconds=delay)
        self._cancel_later()
        self._schedule(self._next_try)

    def diagnostics(self) -> dict[str, Any]:
        """State of the sender, without the sensors' names or values."""
        return {
            "last_sent_at": self.last_sent_at.isoformat()
            if self.last_sent_at
            else None,
            "consecutive_failures": self.failures,
            "error": self.error,
            "next_try": self._next_try.isoformat() if self._next_try else None,
        }
