"""EzDIS EV chargers: read-only live data of the chargers of an EzDIS/EzGYM account."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import EzdisApi
from .const import CONF_ACCOUNT, CONF_API_URL, CONF_TOKEN
from .coordinator import EzdisConfigEntry, EzdisCoordinator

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
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EzdisConfigEntry) -> bool:
    """Unload one account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: EzdisConfigEntry) -> None:
    """New polling interval: reload."""
    await hass.config_entries.async_reload(entry.entry_id)
