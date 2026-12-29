"""Devices deleted while something is off, empty or useless input, a charger offline and very long outages."""

from __future__ import annotations

import copy

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ezdis import async_remove_config_entry_device
from custom_components.ezdis.config_flow import site_meter_from
from custom_components.ezdis.const import CONF_ACCOUNT, CONF_TOKEN, DOMAIN

from .conftest import ACCOUNT, TOKEN, URL
from .test_energy import CHARGER_ENERGY_COST, ENERGY


async def setup(hass: HomeAssistant, aioclient_mock, entry, live) -> None:
    aioclient_mock.get(URL, json=live)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def poll(hass: HomeAssistant, aioclient_mock, entry, **answer) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, **answer)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_a_device_can_be_deleted_while_the_account_does_not_load(
    hass: HomeAssistant, aioclient_mock, mock_entry
) -> None:
    aioclient_mock.get(URL, status=503)
    mock_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=mock_entry.entry_id, identifiers={(DOMAIN, f"{ACCOUNT}_9")}
    )
    assert await async_remove_config_entry_device(hass, mock_entry, device)


async def test_the_account_device_comes_back_with_the_energy_cost(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    on = copy.deepcopy(live)
    on["account"]["energy"] = ENERGY
    on["chargers"][0]["energyCost"] = CHARGER_ENERGY_COST
    await setup(hass, aioclient_mock, mock_entry, on)
    registry, devices = er.async_get(hass), dr.async_get(hass)

    def unique_ids() -> set[str]:
        return {
            entity.unique_id
            for entity in er.async_entries_for_config_entry(
                registry, mock_entry.entry_id
            )
        }

    before = unique_ids()
    await poll(hass, aioclient_mock, mock_entry, json=live)
    device = next(
        device
        for device in dr.async_entries_for_config_entry(devices, mock_entry.entry_id)
        if (DOMAIN, ACCOUNT) in device.identifiers
    )
    assert await async_remove_config_entry_device(hass, mock_entry, device)
    devices.async_remove_device(device.id)
    await hass.async_block_till_done()
    assert unique_ids() < before
    await poll(hass, aioclient_mock, mock_entry, json=live)
    await poll(hass, aioclient_mock, mock_entry, json=on)
    assert unique_ids() == before


@pytest.mark.parametrize(
    ("account", "token", "error"),
    [
        ("https:///", TOKEN, "invalid_account"),
        ("   ", TOKEN, "invalid_account"),
        (ACCOUNT, " \n ", "invalid_auth"),
    ],
)
async def test_empty_input_never_reaches_the_server(
    hass: HomeAssistant, aioclient_mock, account: str, token: str, error: str
) -> None:
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_ACCOUNT: account, CONF_TOKEN: token}
    )
    assert flow["type"] is FlowResultType.FORM
    assert flow["errors"] == {"base": error}
    assert aioclient_mock.call_count == 0


def test_the_export_alone_is_not_enough() -> None:
    for only in ("grid_export_power", "grid_export_energy"):
        assert site_meter_from({only: "sensor.out"}) == (None, "site_meter_only_export")
    for grid in ("grid_power", "grid_import_power", "grid_import_energy"):
        meter, error = site_meter_from({grid: "sensor.in"})
        assert meter is not None
        assert error is None


@pytest.mark.parametrize("case", [(False, "unknown"), (True, "0.0")])
async def test_power_without_a_charge(
    hass: HomeAssistant, aioclient_mock, mock_entry, live, case: tuple[bool, str]
) -> None:
    online, power = case
    live["chargers"][0]["online"] = online
    live["chargers"][0]["connectors"][0]["session"] = None
    await setup(hass, aioclient_mock, mock_entry, live)
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{ACCOUNT}_7_1_power"
    )
    assert entity_id is not None
    assert hass.states.get(entity_id).state == power


async def test_an_outage_of_days_still_waits_five_minutes(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    mock_entry.runtime_data.failures = 5000
    await poll(hass, aioclient_mock, mock_entry, status=500)
    assert mock_entry.runtime_data.last_exception.retry_after == 300


async def test_a_removed_sensor_leaves_a_warning(
    hass: HomeAssistant, aioclient_mock, live, caplog
) -> None:
    registry = er.async_get(hass)
    grid = registry.async_get_or_create(
        "sensor", "meter", "grid", suggested_object_id="grid"
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT,
        data={CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN},
        options={"site_meter": {"grid_power": grid.entity_id}},
    )
    await setup(hass, aioclient_mock, entry, live)
    registry.async_remove(grid.entity_id)
    await hass.async_block_till_done()
    assert "sensor.grid was removed" in caplog.text
