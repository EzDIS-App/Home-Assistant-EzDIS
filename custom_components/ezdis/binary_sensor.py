"""Binary sensors: is a vehicle plugged into the connector, and is now the cheapest window of the energy price."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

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


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EzdisConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One per connector, also for connectors that appear later."""
    coordinator = entry.runtime_data
    known: set[tuple[int, int]] = set()
    account_added = False

    @callback
    def add_new() -> None:
        nonlocal account_added
        entities: list[BinarySensorEntity] = []
        deleted = deleted_chargers(coordinator, {charger_id for charger_id, _ in known})
        known.difference_update([key for key in known if key[0] in deleted])
        if account_added and account_device_deleted(coordinator):
            account_added = False
        if not account_added and account_energy(coordinator) is not None:
            account_added = True
            entities.append(CheapNowSensor(coordinator))
        for charger_id, charger in (
            coordinator.data.chargers if coordinator.data else {}
        ).items():
            ids = connector_ids(charger)
            for connector_id in ids:
                if (charger_id, connector_id) not in known:
                    known.add((charger_id, connector_id))
                    entities.append(
                        PluggedSensor(
                            coordinator, charger_id, connector_id, len(ids) > 1
                        )
                    )
        if entities:
            async_add_entities(entities)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class PluggedSensor(EzdisChargerEntity, BinarySensorEntity):
    """On when a vehicle is plugged in; unknown when the charger is offline."""

    _attr_device_class = BinarySensorDeviceClass.PLUG

    def __init__(
        self,
        coordinator: EzdisCoordinator,
        charger_id: int,
        connector_id: int,
        multi: bool,
    ) -> None:
        """Initialize the sensor of one connector."""
        super().__init__(coordinator, charger_id, "plugged", connector_id, multi)

    @property
    def is_on(self) -> bool | None:
        """Return true when a vehicle is plugged in."""
        connector = self.connector
        if connector is None:
            return None
        plugged = connector.get("plugged")
        return None if plugged is None else bool(plugged)


class CheapNowSensor(EzdisAccountEntity, BinarySensorEntity):
    """On inside the cheapest window of the energy price; it switches at the start and at the end, between polls too."""

    def __init__(self, coordinator: EzdisCoordinator) -> None:
        """Initialize the sensor of the account."""
        super().__init__(coordinator, "cheap_now")
        self._unsub_boundary: CALLBACK_TYPE | None = None

    def _window(self) -> tuple[datetime, datetime] | None:
        window = (self.energy or {}).get("cheapestWindow")
        if not isinstance(window, dict):
            return None
        start, end = window.get("start"), window.get("end")
        if not isinstance(start, str) or not isinstance(end, str):
            return None
        start_at, end_at = dt_util.parse_datetime(start), dt_util.parse_datetime(end)
        if start_at is None or end_at is None:
            return None
        return dt_util.as_utc(start_at), dt_util.as_utc(end_at)

    @property
    def is_on(self) -> bool | None:
        """Return true between the start and the end of the cheapest window."""
        window = self._window()
        if window is None:
            return None
        return window[0] <= dt_util.utcnow() < window[1]

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the window."""
        window = (self.energy or {}).get("cheapestWindow")
        if not isinstance(window, dict):
            return None
        return {"start": window.get("start"), "end": window.get("end")}

    @callback
    def _schedule_boundary(self) -> None:
        """Wake up at the next start or end of the window."""
        if self._unsub_boundary is not None:
            self._unsub_boundary()
            self._unsub_boundary = None
        window = self._window()
        if window is None:
            return
        now = dt_util.utcnow()
        boundary = next((at for at in window if at > now), None)
        if boundary is not None:
            self._unsub_boundary = async_track_point_in_utc_time(
                self.hass, self._async_boundary, boundary
            )

    @callback
    def _async_boundary(self, now: datetime) -> None:
        self._unsub_boundary = None
        self._schedule_boundary()
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """Schedule the first switch."""
        await super().async_added_to_hass()
        self._schedule_boundary()

    async def async_will_remove_from_hass(self) -> None:
        """Cancel the pending switch."""
        if self._unsub_boundary is not None:
            self._unsub_boundary()
            self._unsub_boundary = None
        await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._schedule_boundary()
        super()._handle_coordinator_update()
