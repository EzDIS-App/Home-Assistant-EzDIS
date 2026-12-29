"""How long the integration waits after a refusal, and a home meter sensor that gets a new entity id."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.ezdis.const import DOMAIN

from .conftest import ACCOUNT, URL

POST = URL.replace("/live", "/site-meter")


async def setup(hass: HomeAssistant, aioclient_mock, entry, live) -> None:
    aioclient_mock.get(URL, json=live)
    aioclient_mock.post(POST, status=204)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    "case",
    [
        ({"status": 429, "headers": {"Retry-After": "0"}}, 15),
        (
            {
                "status": 429,
                "headers": {"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"},
            },
            15,
        ),
        ({"status": 429, "headers": {"Retry-After": "120"}}, 120),
        ({"status": 403, "json": {}}, 900),
    ],
)
async def test_it_never_asks_again_without_a_pause(
    hass: HomeAssistant,
    aioclient_mock,
    mock_entry,
    live,
    case: tuple[dict[str, Any], int],
) -> None:
    answer, seconds = case
    await setup(hass, aioclient_mock, mock_entry, live)
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, **answer)
    coordinator = mock_entry.runtime_data
    await coordinator.async_refresh()
    assert aioclient_mock.call_count == 1

    # Not before (Home Assistant adds less than a second of its own)...
    now = dt_util.utcnow()
    async_fire_time_changed(hass, now + timedelta(seconds=seconds - 2))
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 1
    # ...and yes afterwards.
    async_fire_time_changed(hass, now + timedelta(seconds=seconds + 12))
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 2


async def test_the_home_meter_follows_its_renamed_sensors(
    hass: HomeAssistant, aioclient_mock, live, freezer: FrozenDateTimeFactory
) -> None:
    registry = er.async_get(hass)
    power = {"unit_of_measurement": "W", "device_class": "power"}
    grid, solar = (
        registry.async_get_or_create("sensor", "meter", name, suggested_object_id=name)
        for name in ("grid", "solar")
    )
    hass.states.async_set(grid.entity_id, "1000", power)
    hass.states.async_set(solar.entity_id, "500", power)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT,
        data={"account": ACCOUNT, "token": "t"},
        options={
            "site_meter": {
                "grid_power": grid.entity_id,
                "solar_power": solar.entity_id,
            }
        },
    )
    await setup(hass, aioclient_mock, entry, live)

    def sent() -> int:
        return sum(call[0].lower() == "post" for call in aioclient_mock.mock_calls)

    assert sent() == 1
    # Both at once: the second one must not undo the first.
    for old, new, value in (
        (grid.entity_id, "sensor.grid_new", "1200"),
        (solar.entity_id, "sensor.solar_new", "600"),
    ):
        hass.states.async_remove(old)
        registry.async_update_entity(old, new_entity_id=new)
        hass.states.async_set(new, value, power)
    await hass.async_block_till_done()
    assert entry.options["site_meter"] == {
        "grid_power": "sensor.grid_new",
        "solar_power": "sensor.solar_new",
    }
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert sent() >= 2
    last = [call[2] for call in aioclient_mock.mock_calls if call[0].lower() == "post"]
    assert (last[-1]["gridW"], last[-1]["solarW"]) == (1200.0, 600.0)
