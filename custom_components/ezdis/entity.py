"""Base entities: one device per charger, and one for the account (energy prices)."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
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
        """Initialize the unique id, the name and the device of the charger."""
        super().__init__(coordinator)
        self.charger_id = charger_id
        self.connector_id = connector_id
        account = coordinator.config_entry.unique_id or coordinator.api.account
        suffix = f"_{connector_id}" if connector_id is not None else ""
        self._attr_unique_id = f"{account}_{charger_id}{suffix}_{key}"
        # One connector: «Plugged in»; several: «Connector 2 plugged in».
        self._attr_translation_key = (
            f"{key}_connector" if connector_id is not None and multi else key
        )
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
        """Return this charger in the last poll."""
        return self.coordinator.data.chargers.get(self.charger_id)

    @property
    def connector(self) -> dict[str, Any] | None:
        """Return this connector in the last poll."""
        charger = self.charger
        if charger is None or self.connector_id is None:
            return None
        connectors: list[dict[str, Any]] = charger.get("connectors") or []
        for connector in connectors:
            if int(connector.get("connectorId", 0)) == self.connector_id:
                return connector
        return None

    @property
    def session(self) -> dict[str, Any] | None:
        """Return the charge in progress on this connector, if any."""
        connector = self.connector
        return (connector or {}).get("session") or None

    @property
    def available(self) -> bool:
        """Return true while the charger (and the connector) comes in the answer."""
        if not super().available or self.charger is None:
            return False
        return self.connector_id is None or self.connector is not None


class EzdisAccountEntity(CoordinatorEntity[EzdisCoordinator]):
    """An entity of the account: the energy cost block («energy»), on a device of the account."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EzdisCoordinator, key: str) -> None:
        """Initialize the unique id, the name and the device of the account."""
        super().__init__(coordinator)
        account = coordinator.config_entry.unique_id or coordinator.api.account
        self._attr_unique_id = f"{account}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, account)},
            name=coordinator.api.account,
            manufacturer="EzDIS",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=f"https://{coordinator.api.account}/evChargers",
        )

    @property
    def energy(self) -> dict[str, Any] | None:
        """Return the energy cost block of the account in the last poll (None when the server does not send it)."""
        return account_energy(self.coordinator)

    @property
    def available(self) -> bool:
        """Return true while the server sends the energy cost block."""
        return super().available and self.energy is not None


def account_energy(coordinator: EzdisCoordinator) -> dict[str, Any] | None:
    """Return the energy cost block of the account, if the server sends it (feature on and a new enough server)."""
    data = coordinator.data
    energy = data.account.get("energy") if data else None
    return energy if isinstance(energy, dict) else None


def connector_ids(charger: dict[str, Any]) -> list[int]:
    """Connector ids of a charger in the poll."""
    return [
        int(c["connectorId"])
        for c in charger.get("connectors") or []
        if "connectorId" in c
    ]


def _device_identifiers(coordinator: EzdisCoordinator) -> set[str]:
    """Return the identifiers of our devices that are still in Home Assistant."""
    return {
        identifier
        for device in dr.async_entries_for_config_entry(
            dr.async_get(coordinator.hass), coordinator.config_entry.entry_id
        )
        for domain, identifier in device.identifiers
        if domain == DOMAIN
    }


def deleted_chargers(coordinator: EzdisCoordinator, known: set[int]) -> set[int]:
    """Return the known chargers that left the account and whose device was deleted in Home Assistant.

    They are forgotten, so that a charger restored in the account gets its entities again.
    """
    missing = known - set(coordinator.data.chargers)
    if not missing:
        return set()
    account = coordinator.config_entry.unique_id or coordinator.api.account
    identifiers = _device_identifiers(coordinator)
    return {
        charger_id
        for charger_id in missing
        if f"{account}_{charger_id}" not in identifiers
    }


def account_device_deleted(coordinator: EzdisCoordinator) -> bool:
    """Return true if the energy cost is off and the device of the account was deleted: it is added again if it returns."""
    if account_energy(coordinator) is not None:
        return False
    account = coordinator.config_entry.unique_id or coordinator.api.account
    return account not in _device_identifiers(coordinator)
