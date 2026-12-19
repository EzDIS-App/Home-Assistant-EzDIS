"""Base entity: one device per charger."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EzdisCoordinator


class EzdisChargerEntity(CoordinatorEntity[EzdisCoordinator]):
    """An entity of one charger (and optionally one of its connectors)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: EzdisCoordinator,
        charger_id: int,
        key: str,
        connector_id: int | None = None,
        multi: bool = False,
    ) -> None:
        super().__init__(coordinator)
        self.charger_id = charger_id
        self.connector_id = connector_id
        account = coordinator.config_entry.unique_id or coordinator.api.account
        suffix = f"_{connector_id}" if connector_id is not None else ""
        self._attr_unique_id = f"{account}_{charger_id}{suffix}_{key}"
        # One connector: «Plugged in»; several: «Connector 2 plugged in».
        self._attr_translation_key = f"{key}_connector" if connector_id is not None and multi else key
        if connector_id is not None and multi:
            self._attr_translation_placeholders = {"connector": str(connector_id)}
        charger = self.charger or {}
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{account}_{charger_id}")},
            name=charger.get("name") or f"Charger {charger_id}",
            manufacturer=charger.get("vendor") or "EzDIS",
            model=charger.get("model"),
            sw_version=charger.get("firmware"),
            suggested_area=charger.get("location"),
            configuration_url=f"https://{coordinator.api.account}/evChargers/{charger_id}",
        )

    @property
    def charger(self) -> dict[str, Any] | None:
        """This charger in the last poll."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.chargers.get(self.charger_id)

    @property
    def connector(self) -> dict[str, Any] | None:
        """This connector in the last poll."""
        charger = self.charger
        if charger is None or self.connector_id is None:
            return None
        for connector in charger.get("connectors") or []:
            if int(connector.get("connectorId", 0)) == self.connector_id:
                return connector
        return None

    @property
    def session(self) -> dict[str, Any] | None:
        """The charge in progress on this connector, if any."""
        connector = self.connector
        return (connector or {}).get("session") or None

    @property
    def available(self) -> bool:
        if not super().available or self.charger is None:
            return False
        return self.connector_id is None or self.connector is not None


def connector_ids(charger: dict[str, Any]) -> list[int]:
    """Connector ids of a charger in the poll."""
    return [int(c["connectorId"]) for c in charger.get("connectors") or [] if "connectorId" in c]
