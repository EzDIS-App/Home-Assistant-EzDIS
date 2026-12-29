"""Entities of a charger: values, units, naming, new connectors and errors."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import (
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    mock_restore_cache_with_extra_data,
)

from custom_components.ezdis.const import DOMAIN

from .conftest import ACCOUNT, URL


def entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str:
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert found, unique_id
    return found


async def setup(
    hass: HomeAssistant, aioclient_mock, mock_entry, live: dict[str, Any]
) -> None:
    aioclient_mock.get(URL, json=live)
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()


async def refresh(hass: HomeAssistant, aioclient_mock, mock_entry, **kwargs) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, **kwargs)
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def state(hass: HomeAssistant, platform: str, key: str):
    return hass.states.get(entity_id(hass, platform, f"{ACCOUNT}_{key}"))


async def test_a_charging_keba(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)

    registry = dr.async_get(hass)
    # async_get_device is deprecated on new Home Assistant versions; the identifier lookup does not exist on 2026.2.
    find = getattr(registry, "async_get_device_by_identifier", None)
    identifier = (DOMAIN, f"{ACCOUNT}_7")
    device = (
        find(identifier, mock_entry.entry_id)
        if find
        else registry.async_get_device(identifiers={identifier})
    )
    assert (device.name, device.manufacturer, device.model, device.sw_version) == (
        "Garage KEBA",
        "KEBA AG",
        "KC-P30",
        "1.15.0",
    )

    assert state(hass, "binary_sensor", "7_1_plugged").state == STATE_ON
    assert state(hass, "sensor", "7_status").state == "charging"
    assert state(hass, "sensor", "7_1_connector_status").state == "charging"
    energy = state(hass, "sensor", "7_1_session_energy")
    assert (energy.state, energy.attributes["unit_of_measurement"]) == ("3.25", "kWh")
    cost = state(hass, "sensor", "7_1_session_cost")
    assert (
        cost.state,
        cost.attributes["unit_of_measurement"],
        cost.attributes["device_class"],
    ) == ("1.14", "EUR", "monetary")
    who = state(hass, "sensor", "7_1_charging_by")
    assert (who.state, who.attributes["vehicle"]) == (
        "Anna Stahl",
        "Tesla Model 3 B-AS 123",
    )
    total = state(hass, "sensor", "7_total_energy")
    assert (
        total.state,
        total.attributes["state_class"],
        total.attributes["device_class"],
    ) == ("315.75", "total_increasing", "energy")
    # The meter register is a separate diagnostic entity without a state class: it never feeds the Energy dashboard.
    meter = state(hass, "sensor", "7_meter_reading")
    assert meter.state == "1015.75"
    assert "state_class" not in meter.attributes
    entry = er.async_get(hass).async_get(meter.entity_id)
    assert entry.entity_category is EntityCategory.DIAGNOSTIC
    assert state(hass, "sensor", "7_month_energy").state == "10.75"
    assert state(hass, "sensor", "7_1_power").state == "10.8"
    # One connector: no number in the name.
    assert (
        hass.states.get(entity_id(hass, "binary_sensor", f"{ACCOUNT}_7_1_plugged")).name
        == "Garage KEBA Plugged in"
    )


async def test_unplugged_offline_and_back(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)

    connector = live["chargers"][0]["connectors"][0]
    connector.update({"status": "available", "plugged": False, "session": None})
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "binary_sensor", "7_1_plugged").state == STATE_OFF
    assert state(hass, "sensor", "7_1_session_energy").state == "0.0"
    assert (
        state(hass, "sensor", "7_1_session_cost").attributes["unit_of_measurement"]
        == "EUR"
    )
    assert state(hass, "sensor", "7_1_charging_by").state == "—"

    live["chargers"][0].update({"status": "offline", "online": False})
    connector.update({"status": "offline", "plugged": None})
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "sensor", "7_status").state == "offline"
    assert state(hass, "binary_sensor", "7_1_plugged").state == STATE_UNKNOWN


async def test_the_totals_do_not_step_back_and_the_month_restarts_only_with_the_month(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    energy = live["chargers"][0]["energy"]
    energy.update(totalKwh=312.5, monthKwh=10.25)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "sensor", "7_total_energy").state == "315.75"
    assert state(hass, "sensor", "7_month_energy").state == "10.75"
    energy.update(totalKwh=316.0, monthKwh=11.0)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert (
        state(hass, "sensor", "7_total_energy").state,
        state(hass, "sensor", "7_month_energy").state,
    ) == ("316.0", "11.0")

    # A new month in the account's time zone: the month starts again from 0.
    live["account"]["month"] = "2027-01"
    energy.update(monthKwh=0.0)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "sensor", "7_month_energy").state == "0.0"

    # The meter register is only diagnostic: a replaced meter shows its new value as is.
    energy.update(meterKwh=3.5)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "sensor", "7_meter_reading").state == "3.5"


async def test_new_chargers_and_two_connectors_appear_without_restart(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    live["chargers"].append(
        {
            "id": 8,
            "name": "Hof",
            "vendor": "ABL",
            "model": "eMH3",
            "firmware": None,
            "currency": "EUR",
            "status": "available",
            "online": True,
            "lastSeenAt": None,
            "powerKw": None,
            "energy": {"totalKwh": 50.0, "meterKwh": None, "monthKwh": 0},
            "connectors": [
                {
                    "connectorId": 1,
                    "status": "available",
                    "plugged": False,
                    "session": None,
                },
                {
                    "connectorId": 2,
                    "status": "preparing",
                    "plugged": True,
                    "session": None,
                },
            ],
        }
    )
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "binary_sensor", "8_2_plugged").state == STATE_ON
    assert (
        state(hass, "binary_sensor", "8_2_plugged").name == "Hof Connector 2 plugged in"
    )
    assert state(hass, "sensor", "8_total_energy").state == "50.0"


async def test_service_down_makes_entities_unavailable_until_it_answers(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    await refresh(hass, aioclient_mock, mock_entry, status=503)
    assert state(hass, "sensor", "7_status").state == STATE_UNAVAILABLE
    assert mock_entry.state is ConfigEntryState.LOADED
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "sensor", "7_status").state == "charging"


async def test_a_revoked_token_asks_for_a_new_one(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    await refresh(
        hass, aioclient_mock, mock_entry, status=401, json={"reason": "invalid_token"}
    )
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_a_user_without_permission_asks_for_a_new_token(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    await refresh(
        hass, aioclient_mock, mock_entry, status=403, json={"reason": "forbidden"}
    )
    assert [
        flow["context"]["source"]
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    ] == [SOURCE_REAUTH]


async def test_a_suspended_account_is_unavailable_without_asking_for_a_token(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    await refresh(
        hass,
        aioclient_mock,
        mock_entry,
        status=403,
        json={"message": "Account suspended", "type": "FORBIDDEN"},
    )
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []
    assert state(hass, "sensor", "7_status").state == STATE_UNAVAILABLE


async def test_the_interval_follows_the_account_and_the_user_choice(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    coordinator = mock_entry.runtime_data
    # Charging: 15 s (the default choice is also 15).
    assert coordinator.update_interval.total_seconds() == 15
    # Everything free: the server suggests 2 minutes.
    live.update(active=False, suggestedPollSeconds=120)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 120
    # Never slower than 30 minutes, whatever the server says.
    live.update(suggestedPollSeconds=7200)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 1800

    # The server's 15 s is a floor, not imposed: a user who chose 60 s keeps 60 s while charging.
    coordinator.user_interval = 60
    live.update(active=True, suggestedPollSeconds=15)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 60
    # One who chose 5 s gets the floor while charging and the server's 2 minutes when idle.
    coordinator.user_interval = 5
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 15
    live.update(active=False, suggestedPollSeconds=120)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 120
    # Fewer requests: 10 minutes chosen wins over the server's 2 minutes when idle.
    coordinator.user_interval = 600
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 600

    # Automatic adjustment off: always the chosen interval.
    coordinator.user_interval = 5
    coordinator.adaptive = False
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 5


async def test_busy_or_down_waits_retry_after_or_backs_off(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    coordinator = mock_entry.runtime_data
    await refresh(
        hass, aioclient_mock, mock_entry, status=429, headers={"Retry-After": "120"}
    )
    # HA schedules the next poll after retry_after (UpdateFailed.retry_after).
    assert coordinator.last_exception.retry_after == 120
    # A huge Retry-After never stops the polling for more than 30 minutes.
    await refresh(
        hass, aioclient_mock, mock_entry, status=429, headers={"Retry-After": "86400"}
    )
    assert coordinator.last_exception.retry_after == 1800
    await refresh(hass, aioclient_mock, mock_entry, json=live)

    # 5xx without Retry-After: twice the chosen interval (15 s) each time, up to 5 minutes.
    waits = []
    for _ in range(6):
        await refresh(hass, aioclient_mock, mock_entry, status=503)
        waits.append(coordinator.last_exception.retry_after)
    assert waits == [15, 30, 60, 120, 240, 300]
    # Back to normal after a good answer.
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.failures == 0
    assert coordinator.update_interval.total_seconds() == 15

    # Idle (2 minutes): the backoff never asks sooner than the interval already in use.
    live.update(active=False, suggestedPollSeconds=120)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    waits = []
    for _ in range(6):
        await refresh(hass, aioclient_mock, mock_entry, status=502)
        waits.append(coordinator.last_exception.retry_after)
    assert waits == [120, 120, 120, 120, 240, 300]


async def test_the_live_api_switched_off_waits_without_asking_for_a_token(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    # services.ev.home_assistant_live off: 503 without reason and a Retry-After.
    await refresh(
        hass,
        aioclient_mock,
        mock_entry,
        status=503,
        json={"message": "Paused"},
        headers={"Retry-After": "600"},
    )
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []
    assert state(hass, "sensor", "7_status").state == STATE_UNAVAILABLE
    assert mock_entry.runtime_data.last_exception.retry_after == 600


async def test_an_unchanged_answer_is_not_downloaded_again(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    aioclient_mock.get(URL, json=live, headers={"ETag": '"v1"'})
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    await refresh(
        hass, aioclient_mock, mock_entry, status=304, headers={"ETag": '"v1"'}
    )
    _, _, _, headers = aioclient_mock.mock_calls[0]
    assert headers["If-None-Match"] == '"v1"'
    assert mock_entry.runtime_data.last_update_success
    assert state(hass, "sensor", "7_total_energy").state == "315.75"
    assert state(hass, "sensor", "7_1_charging_by").state == "Anna Stahl"


async def test_the_totals_guard_survives_a_restart(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    registry = er.async_get(hass)
    mock_entry.add_to_hass(hass)
    for key in ("total_energy", "month_energy"):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{ACCOUNT}_7_{key}",
            suggested_object_id=f"keba_{key}",
            config_entry=mock_entry,
        )
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State("sensor.keba_total_energy", "320.0"),
                {"native_value": 320.0, "native_unit_of_measurement": "kWh"},
            ),
            (
                State("sensor.keba_month_energy", "10.9", {"month": "2026-12"}),
                {"native_value": 10.9, "native_unit_of_measurement": "kWh"},
            ),
        ],
    )
    aioclient_mock.get(URL, json=live)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    # The first answer after the restart is a little lower (a corrected charge): the totals do not step back.
    assert hass.states.get("sensor.keba_total_energy").state == "320.0"
    assert hass.states.get("sensor.keba_month_energy").state == "10.9"


async def test_a_restored_month_from_another_month_starts_again(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    registry = er.async_get(hass)
    mock_entry.add_to_hass(hass)
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{ACCOUNT}_7_month_energy",
        suggested_object_id="keba_month",
        config_entry=mock_entry,
    )
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State("sensor.keba_month", "10.9", {"month": "2026-11"}),
                {"native_value": 10.9, "native_unit_of_measurement": "kWh"},
            )
        ],
    )
    aioclient_mock.get(URL, json=live)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.keba_month").state == "10.75"


async def test_setup_retries_when_the_account_is_down(
    hass: HomeAssistant, aioclient_mock, mock_entry
) -> None:
    aioclient_mock.get(URL, status=502)
    mock_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY


async def test_the_money_of_the_month_with_and_without_vat(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    values = {
        key: state(hass, "sensor", f"7_{key}")
        for key in (
            "month_cost",
            "month_cost_net",
            "month_collected",
            "month_collected_net",
        )
    }
    assert {key: s.state for key, s in values.items()} == {
        "month_cost": "42.5",
        "month_cost_net": "35.71",
        "month_collected": "30.0",
        "month_collected_net": "25.21",
    }
    cost = values["month_cost"]
    # Monetary, in the account's currency, `total` (it can go down and starts again every month), enabled by default.
    assert (
        cost.attributes["unit_of_measurement"],
        cost.attributes["device_class"],
        cost.attributes["state_class"],
    ) == ("EUR", "monetary", "total")
    assert cost.attributes["last_reset"] == "2026-12-01T00:00:00+01:00"
    assert cost.attributes["month"] == "2026-12"
    assert cost.attributes["left_out_currencies"] == []
    assert cost.name == "Garage KEBA Cost this month"
    assert all(
        not er.async_get(hass).async_get(s.entity_id).disabled for s in values.values()
    )

    # A new month: the server sends 0 and last_reset moves to the 1st of the new month.
    live["account"]["month"] = "2027-01"
    live["chargers"][0]["money"].update(
        monthCost=0,
        monthCostNet=0,
        monthCollected=0,
        monthCollectedNet=0,
        unconvertedCurrencies=["USD"],
    )
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    cost = state(hass, "sensor", "7_month_cost")
    assert (
        cost.state,
        cost.attributes["last_reset"],
        cost.attributes["left_out_currencies"],
    ) == ("0.0", "2027-01-01T00:00:00+01:00", ["USD"])

    # A server without the money block (older version): unknown, not an error.
    del live["chargers"][0]["money"]
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "sensor", "7_month_collected").state == STATE_UNKNOWN


async def test_last_month_energy_and_money_for_the_thg_quota(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    energy = state(hass, "sensor", "7_last_month_energy")
    # `total`, not `total_increasing`: it moves to a new month every month (last_reset at the 1st of that month).
    assert (
        energy.state,
        energy.attributes["unit_of_measurement"],
        energy.attributes["device_class"],
        energy.attributes["state_class"],
        energy.attributes["last_reset"],
        energy.attributes["month"],
        energy.attributes["time_zone"],
    ) == (
        "182.4",
        "kWh",
        "energy",
        "total",
        "2026-11-01T00:00:00+01:00",
        "2026-11",
        "Europe/Berlin",
    )
    assert energy.name == "Garage KEBA Energy last month"
    values = {
        key: state(hass, "sensor", f"7_{key}").state
        for key in (
            "last_month_cost",
            "last_month_cost_net",
            "last_month_collected",
            "last_month_collected_net",
        )
    }
    assert values == {
        "last_month_cost": "61.0",
        "last_month_cost_net": "51.26",
        "last_month_collected": "48.8",
        "last_month_collected_net": "41.01",
    }
    cost = state(hass, "sensor", "7_last_month_cost")
    assert (
        cost.attributes["unit_of_measurement"],
        cost.attributes["device_class"],
        cost.attributes["state_class"],
        cost.attributes["last_reset"],
        cost.attributes["month"],
        cost.attributes["left_out_currencies"],
    ) == ("EUR", "monetary", "total", "2026-11-01T00:00:00+01:00", "2026-11", [])
    assert cost.name == "Garage KEBA Cost last month"

    # A new month: December becomes last month, with its own values and last_reset.
    live["account"].update(month="2027-01", lastMonth="2026-12")
    live["chargers"][0]["lastMonth"].update(
        month="2026-12", energyKwh=10.75, cost=42.5, unconvertedCurrencies=["USD"]
    )
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    energy = state(hass, "sensor", "7_last_month_energy")
    cost = state(hass, "sensor", "7_last_month_cost")
    assert (
        energy.state,
        energy.attributes["last_reset"],
        cost.state,
        cost.attributes["left_out_currencies"],
    ) == ("10.75", "2026-12-01T00:00:00+01:00", "42.5", ["USD"])

    # A month the integration cannot read: no last_reset rather than a wrong one.
    live["chargers"][0]["lastMonth"]["month"] = "soon"
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert "last_reset" not in state(hass, "sensor", "7_last_month_energy").attributes


async def test_last_month_waits_for_a_server_that_sends_it(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    # A server older than 0.6.0: no «lastMonth», no last month entities and nothing else breaks.
    del live["chargers"][0]["lastMonth"]
    del live["account"]["lastMonth"]
    await setup(hass, aioclient_mock, mock_entry, live)
    registry = er.async_get(hass)
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{ACCOUNT}_7_last_month_energy")
        is None
    )
    assert state(hass, "sensor", "7_month_energy").state == "10.75"

    # The server is updated: they appear without a restart.
    live["chargers"][0]["lastMonth"] = {
        "month": "2026-11",
        "energyKwh": 182.4,
        "currency": "EUR",
        "cost": 61.0,
        "costNet": 51.26,
        "collected": 48.8,
        "collectedNet": 41.01,
        "unconvertedCurrencies": [],
    }
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "sensor", "7_last_month_energy").state == "182.4"
    assert state(hass, "sensor", "7_last_month_collected_net").state == "41.01"

    # Back to an old server: unavailable, not a wrong 0.
    del live["chargers"][0]["lastMonth"]
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert state(hass, "sensor", "7_last_month_energy").state == STATE_UNAVAILABLE
    assert state(hass, "sensor", "7_last_month_cost").state == STATE_UNAVAILABLE


async def test_an_idle_interval_of_its_own(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    coordinator = mock_entry.runtime_data
    coordinator.idle_interval = 900
    # Charging: still 15 s.
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 15
    # Nothing plugged in: 15 minutes instead of the server's 2.
    live.update(active=False, suggestedPollSeconds=120)
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 900
    # The chosen minimum still wins when longer, and nothing goes past 30 minutes.
    coordinator.user_interval = 1800
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 1800
    # Without automatic adjustment the idle interval is not used: always the chosen one.
    coordinator.user_interval = 30
    coordinator.adaptive = False
    await refresh(hass, aioclient_mock, mock_entry, json=live)
    assert coordinator.update_interval.total_seconds() == 30


async def test_entities_bring_the_icons_of_the_example_dashboard(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    from homeassistant.helpers.icon import async_get_icons

    await setup(hass, aioclient_mock, mock_entry, live)
    icons = (await async_get_icons(hass, "entity", integrations=[DOMAIN]))[DOMAIN]
    sensor, binary = icons["sensor"], icons["binary_sensor"]
    assert sensor["status"]["default"] == "mdi:ev-station"
    assert binary["plugged"]["default"] == "mdi:ev-plug-type2"
    assert binary["plugged"]["state"]["off"] == "mdi:power-plug-off"
    assert sensor["power"]["default"] == "mdi:flash"
    assert {
        sensor[k]["default"] for k in ("total_energy", "month_energy", "session_energy")
    } == {"mdi:lightning-bolt"}
    # The status icon changes with the state: charging, paused, fault, offline.
    assert [
        sensor["status"]["state"][s]
        for s in ("charging", "suspended", "faulted", "offline")
    ] == [
        "mdi:battery-charging",
        "mdi:pause-circle",
        "mdi:alert-circle",
        "mdi:lan-disconnect",
    ]
    assert sensor["connector_status_connector"] == sensor["connector_status"]
    # Every entity has a translation key with an icon (multi-connector names included).
    registry = er.async_get(hass)
    for entry in er.async_entries_for_config_entry(registry, mock_entry.entry_id):
        assert entry.translation_key in icons[entry.domain], entry.translation_key


def test_every_language_has_the_same_texts() -> None:
    import json
    from pathlib import Path

    import custom_components.ezdis as integration

    root = Path(integration.__file__).parent

    def keys(value: Any, prefix: str = "") -> set[str]:
        if not isinstance(value, dict):
            return {prefix}
        return set().union(
            *(keys(child, f"{prefix}.{key}") for key, child in value.items())
        )

    strings = keys(json.loads((root / "strings.json").read_text()))
    languages = sorted(path.stem for path in (root / "translations").glob("*.json"))
    assert languages == ["de", "en", "es", "fr", "pl", "pt-BR"]
    for language in languages:
        assert (
            keys(json.loads((root / "translations" / f"{language}.json").read_text()))
            == strings
        ), language


@pytest.mark.parametrize(
    ("time_zone", "last_reset"),
    [
        ("America/Montevideo", "2026-12-01T00:00:00-03:00"),
        ("../etc/passwd", "2026-12-01T00:00:00+00:00"),
        ("Nowhere/City", "2026-12-01T00:00:00+00:00"),
        (None, "2026-12-01T00:00:00+00:00"),
    ],
)
async def test_the_month_starts_in_the_time_zone_of_the_account(  # noqa: PLR0917
    hass: HomeAssistant, aioclient_mock, mock_entry, live, time_zone, last_reset
) -> None:
    # Read in the executor (never in the event loop); an unknown time zone does not break the poll.
    live["account"].update(month="2026-12", timezone=time_zone)
    await setup(hass, aioclient_mock, mock_entry, live)
    assert state(hass, "sensor", "7_month_cost").attributes["last_reset"] == last_reset


async def test_a_charger_deleted_and_restored_gets_its_entities_back(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await setup(hass, aioclient_mock, mock_entry, live)
    entities, devices = er.async_get(hass), dr.async_get(hass)

    def unique_ids() -> set[str]:
        return {
            entity.unique_id
            for entity in er.async_entries_for_config_entry(
                entities, mock_entry.entry_id
            )
        }

    before = unique_ids()
    empty = {**live, "chargers": []}
    await refresh(hass, aioclient_mock, mock_entry, json=empty)
    for device in dr.async_entries_for_config_entry(devices, mock_entry.entry_id):
        if (DOMAIN, f"{ACCOUNT}_7") in device.identifiers:
            devices.async_remove_device(device.id)
    await hass.async_block_till_done()
    assert unique_ids() < before
    await refresh(hass, aioclient_mock, mock_entry, json=empty)
    await refresh(hass, aioclient_mock, mock_entry, json=live)

    assert unique_ids() == before
    assert state(hass, "sensor", "7_status").state == "charging"
