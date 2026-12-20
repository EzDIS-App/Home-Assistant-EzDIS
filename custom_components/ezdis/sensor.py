"""Sensors of the chargers and of their connectors.

Per charger: status, energy and money of this month and of last month. Per connector: status, charge kWh, cost, power and who is charging.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CHARGER_STATUSES, CONNECTOR_STATUSES, NOBODY
from .coordinator import EzdisConfigEntry, EzdisCoordinator
from .entity import EzdisChargerEntity, connector_ids

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class ChargerSensorDescription(SensorEntityDescription):
    """A value of the charger."""

    value: Callable[[dict[str, Any]], Any]


@dataclass(frozen=True, kw_only=True)
class ConnectorSensorDescription(SensorEntityDescription):
    """A value of one connector (connector dict, charge or None, charger)."""

    value: Callable[[dict[str, Any], dict[str, Any] | None, dict[str, Any]], Any]


def _energy(charger: dict[str, Any], key: str) -> float | None:
    value = (charger.get("energy") or {}).get(key)
    return float(value) if value is not None else None


def _money(charger: dict[str, Any], key: str) -> float | None:
    value = (charger.get("money") or {}).get(key)
    return float(value) if isinstance(value, (int, float)) else None


def _money_of(key: str) -> Callable[[dict[str, Any]], float | None]:
    """Read one amount of the «money» block of the charger."""
    return lambda charger: _money(charger, key)


def _last_month(charger: dict[str, Any], key: str) -> float | None:
    value = (charger.get("lastMonth") or {}).get(key)
    return float(value) if isinstance(value, (int, float)) else None


def _last_month_of(key: str) -> Callable[[dict[str, Any]], float | None]:
    """Read one value of the «lastMonth» block of the charger."""
    return lambda charger: _last_month(charger, key)


def _month_start(month: Any, timezone: Any) -> datetime | None:
    """Midnight of the 1st of a «YYYY-MM» month in the account's time zone."""
    try:
        year, number = (int(part) for part in str(month).split("-", 1))
        zone = dt_util.get_time_zone(str(timezone or "")) or dt_util.UTC
        return datetime(year, number, 1, tzinfo=zone)
    except (TypeError, ValueError):
        return None


# Money of the month (charges that started this month in the account's time zone, in the account's currency): what they
# cost and how much of it was already collected, with and without VAT. `total` with last_reset at the start of the month:
# it starts again at 0 every month and may go down (a refund, a corrected charge), so never `total_increasing`.
MONEY_KEYS: dict[str, str] = {
    "month_cost": "monthCost",
    "month_cost_net": "monthCostNet",
    "month_collected": "monthCollected",
    "month_collected_net": "monthCollectedNet",
}


# Last calendar month in the account's time zone (the German THG quota is declared early in the month with the kWh of
# the month before): the same kWh and money as this month's entities, with the same rules. `total` with last_reset at
# the 1st of that month, never `total_increasing`: it changes to a new month every month. Servers older than 0.6.0 do
# not send «lastMonth»: these entities are only created once the server sends it.
LAST_MONTH_MONEY_KEYS: dict[str, str] = {
    "last_month_cost": "cost",
    "last_month_cost_net": "costNet",
    "last_month_collected": "collected",
    "last_month_collected_net": "collectedNet",
}

LAST_MONTH_SENSORS: tuple[ChargerSensorDescription, ...] = (
    ChargerSensorDescription(
        key="last_month_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value=_last_month_of("energyKwh"),
    ),
    *(
        ChargerSensorDescription(
            key=key,
            device_class=SensorDeviceClass.MONETARY,
            state_class=SensorStateClass.TOTAL,
            suggested_display_precision=2,
            value=_last_month_of(field),
        )
        for key, field in LAST_MONTH_MONEY_KEYS.items()
    ),
)

LAST_MONTH_KEYS = frozenset(d.key for d in LAST_MONTH_SENSORS)

CHARGER_SENSORS: tuple[ChargerSensorDescription, ...] = (
    ChargerSensorDescription(
        key="status",
        device_class=SensorDeviceClass.ENUM,
        options=CHARGER_STATUSES,
        value=lambda c: (
            c.get("status") if c.get("status") in CHARGER_STATUSES else None
        ),
    ),
    # Sum of every charge of the charger: always grows and never changes source. This is the one for the Energy dashboard.
    ChargerSensorDescription(
        key="total_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value=lambda c: _energy(c, "totalKwh"),
    ),
    # The charger's own meter register (single-connector chargers that report it). Diagnostic only: a replaced meter
    # lowers it, so it has no state class and never feeds statistics.
    ChargerSensorDescription(
        key="meter_reading",
        device_class=SensorDeviceClass.ENERGY,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value=lambda c: _energy(c, "meterKwh"),
    ),
    # This month in the account's time zone (German THG quota); starts again at 0 every month.
    ChargerSensorDescription(
        key="month_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value=lambda c: _energy(c, "monthKwh"),
    ),
    *(
        ChargerSensorDescription(
            key=key,
            device_class=SensorDeviceClass.MONETARY,
            state_class=SensorStateClass.TOTAL,
            suggested_display_precision=2,
            value=_money_of(field),
        )
        for key, field in MONEY_KEYS.items()
    ),
)

CONNECTOR_SENSORS: tuple[ConnectorSensorDescription, ...] = (
    ConnectorSensorDescription(
        key="connector_status",
        device_class=SensorDeviceClass.ENUM,
        options=CONNECTOR_STATUSES,
        value=lambda conn, s, c: (
            conn.get("status")
            if conn.get("status") in CONNECTOR_STATUSES
            else "unknown"
        ),
    ),
    ConnectorSensorDescription(
        key="session_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value=lambda conn, s, c: float(s.get("energyKwh") or 0) if s else 0.0,
    ),
    ConnectorSensorDescription(
        key="session_cost",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        value=lambda conn, s, c: (
            float(s["cost"])
            if s and s.get("cost") is not None
            else (None if s else 0.0)
        ),
    ),
    ConnectorSensorDescription(
        key="power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        value=lambda conn, s, c: (
            float(s["powerKw"])
            if s and s.get("powerKw") is not None
            else (None if s else 0.0)
        ),
    ),
    ConnectorSensorDescription(
        key="charging_by",
        value=lambda conn, s, c: (
            ((s.get("holder") or {}).get("display") or NOBODY) if s else NOBODY
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EzdisConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of every charger, and of new chargers or connectors as they appear."""
    coordinator = entry.runtime_data
    known: set[tuple[int, int | None]] = set()
    known_last_month: set[int] = set()

    @callback
    def add_new() -> None:
        entities: list[SensorEntity] = []
        for charger_id, charger in (
            coordinator.data.chargers if coordinator.data else {}
        ).items():
            if (charger_id, None) not in known:
                known.add((charger_id, None))
                entities.extend(
                    ChargerSensor(coordinator, charger_id, d) for d in CHARGER_SENSORS
                )
            if charger_id not in known_last_month and isinstance(
                charger.get("lastMonth"), dict
            ):
                known_last_month.add(charger_id)
                entities.extend(
                    ChargerSensor(coordinator, charger_id, d)
                    for d in LAST_MONTH_SENSORS
                )
            ids = connector_ids(charger)
            for connector_id in ids:
                if (charger_id, connector_id) not in known:
                    known.add((charger_id, connector_id))
                    entities.extend(
                        ConnectorSensor(
                            coordinator, charger_id, connector_id, len(ids) > 1, d
                        )
                        for d in CONNECTOR_SENSORS
                    )
        if entities:
            async_add_entities(entities)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class ChargerSensor(EzdisChargerEntity, RestoreSensor):
    """A sensor of the charger.

    The totals remember their last value and month across restarts (RestoreSensor): without it, the first answer
    after a restart could step back a little and the never-step-back guard would not know.
    """

    entity_description: ChargerSensorDescription

    def __init__(
        self,
        coordinator: EzdisCoordinator,
        charger_id: int,
        description: ChargerSensorDescription,
    ) -> None:
        """Initialize the sensor of the charger."""
        super().__init__(coordinator, charger_id, description.key)
        self.entity_description = description
        self._last: float | None = None
        self._last_month: str | None = None
        self._currency: str | None = None

    async def async_added_to_hass(self) -> None:
        """Restore the guard of the totals (value and, for the month, which month it belongs to)."""
        key = self.entity_description.key
        if key in ("total_energy", "month_energy"):
            restored = await self.async_get_last_sensor_data()
            native = restored.native_value if restored else None
            try:
                self._last = (
                    float(native) if isinstance(native, (int, float, str)) else None
                )
            except ValueError:
                self._last = None
            if key == "month_energy":
                last_state = await self.async_get_last_state()
                month = last_state.attributes.get("month") if last_state else None
                self._last_month = month if isinstance(month, str) else None
        await super().async_added_to_hass()

    @property
    def native_value(self) -> Any:
        """Return the state of the sensor."""
        charger = self.charger
        if charger is None:
            return None
        value = self.entity_description.value(charger)
        key = self.entity_description.key
        if key not in ("total_energy", "month_energy") or value is None:
            return value
        # Both feed statistics as total_increasing: a corrected charge can lower them a little for a while. Keep them
        # from going back (less than 10 % is never a reset). The month starts again at 0 only when the month changes in
        # the account's time zone.
        month = (self.coordinator.data.account if self.coordinator.data else {}).get(
            "month"
        )
        if key == "month_energy" and month != self._last_month:
            self._last_month = month
            self._last = value
            return value
        if self._last is not None and self._last * 0.9 <= value < self._last:
            return self._last
        self._last = value
        return value

    @property
    def available(self) -> bool:
        """Last month's entities are unavailable while the server does not send it (a server older than 0.6.0)."""
        if not super().available:
            return False
        return self.entity_description.key not in LAST_MONTH_KEYS or isinstance(
            (self.charger or {}).get("lastMonth"), dict
        )

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit (the currency for the money sensors)."""
        key = self.entity_description.key
        if key in MONEY_KEYS:
            block = "money"
        elif key in LAST_MONTH_MONEY_KEYS:
            block = "lastMonth"
        else:
            return self.entity_description.native_unit_of_measurement
        # The account's currency (charges in another one are converted by the server).
        currency = ((self.charger or {}).get(block) or {}).get("currency")
        if currency:
            self._currency = str(currency).upper()
        return self._currency

    @property
    def last_reset(self) -> datetime | None:
        """Midnight of the 1st of the month in the account's time zone: the monthly totals start again from there."""
        key = self.entity_description.key
        if key not in MONEY_KEYS and key not in LAST_MONTH_KEYS:
            return None
        # Before the first poll (or after a failed one) there is no data yet.
        data = self.coordinator.data
        if not data:
            return None
        account = data.account
        if key in MONEY_KEYS:
            return _month_start(account.get("month"), account.get("timezone"))
        if key in LAST_MONTH_KEYS:
            month = ((self.charger or {}).get("lastMonth") or {}).get("month")
            return _month_start(month, account.get("timezone"))
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the extra attributes of the state."""
        charger = self.charger or {}
        key = self.entity_description.key
        if key == "status":
            return {
                "online": charger.get("online"),
                "last_seen": charger.get("lastSeenAt"),
            }
        account = self.coordinator.data.account if self.coordinator.data else {}
        if key == "month_energy":
            return {"month": account.get("month"), "time_zone": account.get("timezone")}
        if key in MONEY_KEYS:
            money = charger.get("money") or {}
            # Charges in a currency without an exchange rate are left out (never added as if 1:1): listed here.
            return {
                "month": account.get("month"),
                "left_out_currencies": money.get("unconvertedCurrencies") or [],
            }
        if key in LAST_MONTH_KEYS:
            last_month = charger.get("lastMonth") or {}
            if key == "last_month_energy":
                return {
                    "month": last_month.get("month"),
                    "time_zone": account.get("timezone"),
                }
            return {
                "month": last_month.get("month"),
                "left_out_currencies": last_month.get("unconvertedCurrencies") or [],
            }
        return None


class ConnectorSensor(EzdisChargerEntity, SensorEntity):
    """A sensor of one connector."""

    entity_description: ConnectorSensorDescription

    def __init__(
        self,
        coordinator: EzdisCoordinator,
        charger_id: int,
        connector_id: int,
        multi: bool,
        description: ConnectorSensorDescription,
    ) -> None:
        """Initialize the sensor of one connector."""
        super().__init__(coordinator, charger_id, description.key, connector_id, multi)
        self.entity_description = description
        self._currency: str | None = None

    @property
    def native_value(self) -> Any:
        """Return the state of the sensor."""
        connector = self.connector
        if connector is None or self.charger is None:
            return None
        return self.entity_description.value(connector, self.session, self.charger)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit (the currency for the money sensors)."""
        if self.entity_description.key != "session_cost":
            return self.entity_description.native_unit_of_measurement
        # The currency of the charge in progress; between charges, the charger's.
        currency = (self.session or {}).get("currency") or (self.charger or {}).get(
            "currency"
        )
        if currency:
            self._currency = str(currency).upper()
        return self._currency

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the extra attributes of the state."""
        session = self.session
        key = self.entity_description.key
        if key == "charging_by" and session:
            holder = session.get("holder") or {}
            return {
                "type": holder.get("type"),
                "name": holder.get("name"),
                "vehicle": holder.get("vehicle"),
            }
        if key == "session_cost" and session:
            return {"billable": session.get("billable"), "provisional": True}
        if key == "session_energy" and session:
            return {"started_at": session.get("startedAt"), "soc": session.get("soc")}
        return None
