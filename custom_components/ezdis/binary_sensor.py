"""Binary sensor: is a vehicle plugged into the connector."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EzdisConfigEntry, EzdisCoordinator
from .entity import EzdisChargerEntity, connector_ids

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EzdisConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """One per connector, also for connectors that appear later."""
    coordinator = entry.runtime_data
    known: set[tuple[int, int]] = set()

    @callback
    def add_new() -> None:
        entities: list[PluggedSensor] = []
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
