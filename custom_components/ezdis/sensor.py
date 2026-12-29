"""Sensors of the chargers and of their connectors.

Per charger: status, energy and money of this month and of last month, and the real cost of the energy of the charges.
Per connector: status, charge kWh, cost, power and who is charging. Per account (when the energy cost is on): the price of
the energy now, the spot price, the cheapest window and the last reading of the home meter.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, tzinfo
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
from .entity import (
    EzdisAccountEntity,
    EzdisChargerEntity,
    account_device_deleted,
    account_energy,
    connector_ids,
    deleted_chargers,
)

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


def _month_start(month: Any, zone: tzinfo) -> datetime | None:
    """Midnight of the 1st of a «YYYY-MM» month in the account's time zone."""
    try:
        year, number = (int(part) for part in str(month).split("-", 1))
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

# Real cost of the energy of the charges (contract with dynamic, fixed or time-of-use prices, and solar panels): only
# when the account sends the «energy» block (the feature is on and the server is new enough). The values of each charger
# come in its «energyCost» block (also read, as a fallback, on the charger itself or inside its «energy» block).
ENERGY_COST_FIELDS: dict[str, str] = {
    "last_session_energy_cost": "lastSessionEnergyCost",
    "last_session_solar_energy": "lastSessionSolarKwh",
    "month_energy_cost": "monthEnergyCost",
    "month_energy_cost_net": "monthEnergyCostNet",
    "month_solar_energy": "monthSolarKwh",
}
ENERGY_COST_MONEY_KEYS = frozenset(
    {"last_session_energy_cost", "month_energy_cost", "month_energy_cost_net"}
)
# Start again at 0 on the 1st (last_reset), like the money of the month.
ENERGY_COST_MONTH_KEYS = frozenset(
    {"month_energy_cost", "month_energy_cost_net", "month_solar_energy"}
)


def _energy_cost(charger: dict[str, Any], field: str) -> float | None:
    for block in (charger.get("energyCost"), charger, charger.get("energy")):
        if isinstance(block, dict):
            value = block.get(field)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
    return None


def _energy_cost_of(field: str) -> Callable[[dict[str, Any]], float | None]:
    """Read one value of the real energy cost of the charger."""
    return lambda charger: _energy_cost(charger, field)


ENERGY_COST_SENSORS: tuple[ChargerSensorDescription, ...] = tuple(
    ChargerSensorDescription(
        key=key,
        device_class=(
            SensorDeviceClass.MONETARY
            if key in ENERGY_COST_MONEY_KEYS
            else SensorDeviceClass.ENERGY
        ),
        state_class=SensorStateClass.TOTAL if key in ENERGY_COST_MONTH_KEYS else None,
        native_unit_of_measurement=(
            None if key in ENERGY_COST_MONEY_KEYS else UnitOfEnergy.KILO_WATT_HOUR
        ),
        suggested_display_precision=2,
        value=_energy_cost_of(field),
    )
    for key, field in ENERGY_COST_FIELDS.items()
)


def _number(value: Any) -> float | None:
    return (
        float(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool)
        else None
    )


def _timestamp(value: Any) -> datetime | None:
    """Parse an ISO 8601 time of the server (a time without offset is read in the time zone of Home Assistant)."""
    if not isinstance(value, str):
        return None
    parsed = dt_util.parse_datetime(value)
    return dt_util.as_utc(parsed) if parsed else None


def _window(energy: dict[str, Any]) -> dict[str, Any]:
    window = energy.get("cheapestWindow")
    return window if isinstance(window, dict) else {}


def _next_prices(energy: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the coming prices as the server sends them (only the known keys, at most two days of quarter hours)."""
    prices = energy.get("nextPrices")
    if not isinstance(prices, list):
        return []
    return [
        {
            "start": price.get("start"),
            "end": price.get("end"),
            "price_per_kwh": _number(price.get("pricePerKwh")),
        }
        for price in prices[:192]
        if isinstance(price, dict)
    ]


def _cheapest_window_attribute(energy: dict[str, Any]) -> dict[str, Any] | None:
    window = _window(energy)
    if not window:
        return None
    return {
        "start": window.get("start"),
        "end": window.get("end"),
        "avg_price_per_kwh": _number(window.get("avgPricePerKwh")),
    }


@dataclass(frozen=True, kw_only=True)
class AccountSensorDescription(SensorEntityDescription):
    """A value of the energy cost block of the account."""

    value: Callable[[dict[str, Any]], Any]
    attributes: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    # Price per kWh: the unit is «<currency>/kWh».
    price: bool = False


ACCOUNT_SENSORS: tuple[AccountSensorDescription, ...] = (
    # A price, not an amount: no monetary device class (Home Assistant only takes a currency, with state class total,
    # for it). «EUR/kWh» with measurement is what the Energy dashboard takes as «entity with the current price».
    AccountSensorDescription(
        key="energy_price",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        price=True,
        value=lambda e: _number(e.get("currentPricePerKwh")),
        attributes=lambda e: {
            "contract_type": e.get("contractType"),
            "zone": e.get("zone"),
            "next_prices": _next_prices(e),
            "cheapest_window": _cheapest_window_attribute(e),
        },
    ),
    AccountSensorDescription(
        key="spot_price",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        price=True,
        value=lambda e: _number(e.get("currentSpotPerKwh")),
        attributes=lambda e: {"zone": e.get("zone")},
    ),
    AccountSensorDescription(
        key="cheapest_window",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda e: _timestamp(_window(e).get("start")),
        attributes=lambda e: {
            "end": _window(e).get("end"),
            "avg_price_per_kwh": _number(_window(e).get("avgPricePerKwh")),
        },
    ),
    AccountSensorDescription(
        key="site_meter_last_reading",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda e: _timestamp((e.get("siteMeter") or {}).get("lastReadingAt")),
        attributes=lambda e: {"enabled": (e.get("siteMeter") or {}).get("enabled")},
    ),
)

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
            # Offline, nobody knows; online and without a charge, 0.
            else (None if s or c.get("online") is False else 0.0)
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
    known_energy_cost: set[int] = set()
    account_added = False

    @callback
    def add_new() -> None:
        nonlocal account_added
        entities: list[SensorEntity] = []
        deleted = deleted_chargers(coordinator, {charger_id for charger_id, _ in known})
        known.difference_update([key for key in known if key[0] in deleted])
        known_last_month.difference_update(deleted)
        known_energy_cost.difference_update(deleted)
        if account_added and account_device_deleted(coordinator):
            account_added = False
        has_energy = account_energy(coordinator) is not None
        if has_energy and not account_added:
            account_added = True
            entities.extend(AccountSensor(coordinator, d) for d in ACCOUNT_SENSORS)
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
            if has_energy and charger_id not in known_energy_cost:
                known_energy_cost.add(charger_id)
                entities.extend(
                    ChargerSensor(coordinator, charger_id, d)
                    for d in ENERGY_COST_SENSORS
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
        key = self.entity_description.key
        if key in ENERGY_COST_FIELDS:
            # The energy cost was switched off (or the server is older again).
            return account_energy(self.coordinator) is not None
        return key not in LAST_MONTH_KEYS or isinstance(
            (self.charger or {}).get("lastMonth"), dict
        )

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit (the currency for the money sensors)."""
        key = self.entity_description.key
        if key in MONEY_KEYS:
            currency = ((self.charger or {}).get("money") or {}).get("currency")
        elif key in LAST_MONTH_MONEY_KEYS:
            currency = ((self.charger or {}).get("lastMonth") or {}).get("currency")
        elif key in ENERGY_COST_MONEY_KEYS:
            currency = (account_energy(self.coordinator) or {}).get("currency")
        else:
            return self.entity_description.native_unit_of_measurement
        # The account's currency (charges in another one are converted by the server).
        if currency:
            self._currency = str(currency).upper()
        return self._currency

    @property
    def last_reset(self) -> datetime | None:
        """Midnight of the 1st of the month in the account's time zone: the monthly totals start again from there."""
        key = self.entity_description.key
        if (
            key not in MONEY_KEYS
            and key not in LAST_MONTH_KEYS
            and key not in ENERGY_COST_MONTH_KEYS
        ):
            return None
        # Before the first poll (or after a failed one) there is no data yet.
        data = self.coordinator.data
        if not data:
            return None
        account = data.account
        if key in MONEY_KEYS or key in ENERGY_COST_MONTH_KEYS:
            return _month_start(account.get("month"), self.coordinator.time_zone)
        if key in LAST_MONTH_KEYS:
            month = ((self.charger or {}).get("lastMonth") or {}).get("month")
            return _month_start(month, self.coordinator.time_zone)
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
        if key in ENERGY_COST_MONTH_KEYS:
            return {"month": account.get("month")}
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


class AccountSensor(EzdisAccountEntity, SensorEntity):
    """A sensor of the account's energy cost block."""

    entity_description: AccountSensorDescription
    # The coming prices change every poll and are long: not stored in the history (they are still on the state).
    _unrecorded_attributes = frozenset({"next_prices", "cheapest_window"})

    def __init__(
        self, coordinator: EzdisCoordinator, description: AccountSensorDescription
    ) -> None:
        """Initialize the sensor of the account."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._currency: str | None = None

    @property
    def native_value(self) -> Any:
        """Return the state of the sensor."""
        energy = self.energy
        return None if energy is None else self.entity_description.value(energy)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return «<currency>/kWh» for the prices."""
        if not self.entity_description.price:
            return self.entity_description.native_unit_of_measurement
        currency = (self.energy or {}).get("currency")
        if currency:
            self._currency = str(currency).upper()
        return f"{self._currency}/kWh" if self._currency else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the extra attributes of the state."""
        energy = self.energy
        attributes = self.entity_description.attributes
        if energy is None or attributes is None:
            return None
        return attributes(energy)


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
