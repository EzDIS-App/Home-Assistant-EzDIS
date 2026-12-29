"""EzDIS EV chargers: live data of the chargers of an EzDIS/EzGYM account, and the readings of the home meter."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntry

from .api import EzdisApi
from .const import CONF_ACCOUNT, CONF_API_URL, CONF_SITE_METER, CONF_TOKEN, DOMAIN
from .coordinator import EzdisConfigEntry, EzdisCoordinator
from .site_meter import SiteMeterPusher, site_meter_entities

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: EzdisConfigEntry) -> bool:
    """Set up one account."""
    api = EzdisApi(
        async_get_clientsession(hass),
        entry.data[CONF_ACCOUNT],
        entry.data[CONF_TOKEN],
        entry.data.get(CONF_API_URL),
        hass.config.language,
    )
    coordinator = EzdisCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    meter = entry.options.get(CONF_SITE_METER)
    if isinstance(meter, dict) and site_meter_entities(meter):
        # The server's energy.siteMeter.enabled does not stop it: whoever chose a sensor wants to send (a 4xx answer
        # backs off).
        pusher = SiteMeterPusher(hass, entry, api, meter)
        coordinator.site_meter = pusher
        pusher.async_start()
        entry.async_on_unload(pusher.async_stop)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EzdisConfigEntry) -> bool:
    """Unload one account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: EzdisConfigEntry, device: DeviceEntry
) -> bool:
    """Let the user delete the device of a charger that is no longer in the account.

    A charger that still comes in the answer cannot be deleted: it would come back at the next poll.
    """
    if entry.state is not ConfigEntryState.LOADED:
        # Nothing was read (revoked token, suspended account): a charger still in the account comes back once it loads.
        return True
    coordinator = entry.runtime_data
    account = entry.unique_id or coordinator.api.account
    current = {f"{account}_{charger_id}" for charger_id in coordinator.data.chargers}
    # The device of the account (energy prices) stays while the server sends them.
    if isinstance(coordinator.data.account.get("energy"), dict):
        current.add(account)
    return not any(
        domain == DOMAIN and identifier in current
        for domain, identifier in device.identifiers
    )
