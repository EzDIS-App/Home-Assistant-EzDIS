"""Energy cost: the home meter (options, units, sending, errors) and the entities of the «energy» block."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
import logging
from typing import Any

import aiohttp
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.ezdis.api import (
    EzdisAccountError,
    EzdisAccountUnavailableError,
    EzdisApi,
    EzdisAuthError,
    EzdisConnectionError,
    EzdisRejectedError,
)
from custom_components.ezdis.const import (
    CONF_ADAPTIVE,
    CONF_CHARGERS,
    CONF_CHARGERS_SENT,
    CONF_GRID_EXPORT_ENERGY,
    CONF_GRID_EXPORT_POWER,
    CONF_GRID_IMPORT_ENERGY,
    CONF_GRID_IMPORT_POWER,
    CONF_GRID_POWER,
    CONF_IDLE_SCAN_INTERVAL,
    CONF_INVERT_SIGN,
    CONF_SCAN_INTERVAL,
    CONF_SITE_METER,
    CONF_SOLAR_POWER,
    DOMAIN,
)
from custom_components.ezdis.diagnostics import async_get_config_entry_diagnostics
from custom_components.ezdis.site_meter import build_payload, grid_power

from .conftest import ACCOUNT, TOKEN, URL

SITE_URL = "https://firma.ezdis.net/api/integrations/ev-chargers/site-meter"
P1 = "sensor.p1_meter_active_power"
SOLAR = "sensor.inverter_power"
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)  # 10:00 in Berlin

ENERGY: dict[str, Any] = {
    "currency": "eur",
    "contractType": "dynamic",
    "zone": "DE-LU",
    "currentPricePerKwh": 0.2845,
    "currentSpotPerKwh": 0.0912,
    "nextPrices": [
        {
            "start": "2026-12-17T10:00:00+01:00",
            "end": "2026-12-17T10:15:00+01:00",
            "pricePerKwh": 0.2845,
        },
        {
            "start": "2026-12-17T10:15:00+01:00",
            "end": "2026-12-17T10:30:00+01:00",
            "pricePerKwh": 0.2711,
        },
    ],
    "cheapestWindow": {
        "start": "2026-12-17T13:00:00+01:00",
        "end": "2026-12-17T15:00:00+01:00",
        "avgPricePerKwh": 0.2101,
    },
    "siteMeter": {"enabled": True, "lastReadingAt": "2026-12-17T09:59:00+01:00"},
}
CHARGER_ENERGY_COST: dict[str, Any] = {
    "lastSessionEnergyCost": 4.18,
    "lastSessionSolarKwh": 6.5,
    "monthEnergyCost": 31.4,
    "monthEnergyCostNet": 26.39,
    "monthSolarKwh": 48.25,
}


def posts(aioclient_mock) -> list[dict[str, Any]]:
    return [call[2] for call in aioclient_mock.mock_calls if call[0] == "POST"]


def mock_api(aioclient_mock, live: dict[str, Any], **post: Any) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, json=live)
    aioclient_mock.post(SITE_URL, **(post or {"status": 204}))


async def setup(
    hass: HomeAssistant,
    aioclient_mock,
    live: dict[str, Any],
    meter: dict[str, Any] | None = None,
    **post: Any,
) -> MockConfigEntry:
    mock_api(aioclient_mock, live, **post)
    options: dict[str, Any] = {}
    if meter is not None:
        options[CONF_SITE_METER] = {CONF_INVERT_SIGN: False, CONF_CHARGERS: [], **meter}
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ACCOUNT,
        title=ACCOUNT,
        data={"account": ACCOUNT, "token": TOKEN},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def later(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float
) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def state(hass: HomeAssistant, platform: str, key: str) -> State:
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{ACCOUNT}_{key}")
    assert found, key
    result = hass.states.get(found)
    assert result is not None
    return result


def with_energy(live: dict[str, Any]) -> dict[str, Any]:
    live["account"]["energy"] = copy.deepcopy(ENERGY)
    live["chargers"][0]["energyCost"] = dict(CHARGER_ENERGY_COST)
    return live


# Options


async def test_options_choose_the_home_meter(
    hass: HomeAssistant, aioclient_mock, live
) -> None:
    entry = await setup(hass, aioclient_mock, live)
    assert entry.runtime_data.site_meter is None

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    meter_section = result["data_schema"].schema[CONF_SITE_METER]
    # Collapsed while nothing is chosen; the chargers of the account to choose from.
    assert meter_section.options == {"collapsed": True}
    chargers = next(
        selector
        for key, selector in meter_section.schema.schema.items()
        if key == CONF_CHARGERS
    )
    assert chargers.config["options"] == [{"value": "7", "label": "Garage KEBA"}]

    base = {CONF_SCAN_INTERVAL: 15, CONF_ADAPTIVE: True, CONF_IDLE_SCAN_INTERVAL: 120}
    # Only the solar production, or the grid twice: the form comes back with the error.
    for meter, error in (
        ({CONF_SOLAR_POWER: SOLAR}, "site_meter_no_grid"),
        (
            {CONF_GRID_POWER: P1, CONF_GRID_IMPORT_POWER: "sensor.import"},
            "site_meter_grid_twice",
        ),
    ):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**base, CONF_SITE_METER: meter}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": error}
        assert result["data_schema"].schema[CONF_SITE_METER].options == {
            "collapsed": False
        }

    hass.states.async_set(P1, "-850", {"unit_of_measurement": "W"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **base,
            CONF_SITE_METER: {
                CONF_GRID_POWER: P1,
                CONF_SOLAR_POWER: SOLAR,
                CONF_INVERT_SIGN: True,
                CONF_CHARGERS: ["7"],
            },
        },
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SITE_METER] == {
        CONF_GRID_POWER: P1,
        CONF_SOLAR_POWER: SOLAR,
        CONF_INVERT_SIGN: True,
        CONF_CHARGERS: [7],
    }
    # The entry reloads with the sender running; the solar sensor does not exist: sent without it.
    assert entry.runtime_data.site_meter is not None
    sent = posts(aioclient_mock)
    assert len(sent) == 1
    assert (sent[0]["gridW"], sent[0]["chargerIds"]) == (850.0, [7])
    assert "solarW" not in sent[0]

    # The form shows the saved sensors, expanded; emptying them switches the home meter off.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    meter_section = result["data_schema"].schema[CONF_SITE_METER]
    assert meter_section.options == {"collapsed": False}
    suggested = {
        str(key): key.description["suggested_value"]
        for key in meter_section.schema.schema
        if getattr(key, "description", None)
    }
    assert suggested == {
        CONF_GRID_POWER: P1,
        CONF_SOLAR_POWER: SOLAR,
        CONF_CHARGERS: ["7"],
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, CONF_SITE_METER: {CONF_INVERT_SIGN: True}}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert CONF_SITE_METER not in entry.options
    assert entry.runtime_data.site_meter is None


# Units and sign


async def test_units_and_sign_are_normalized(hass: HomeAssistant) -> None:
    hass.states.async_set(P1, "1.5", {"unit_of_measurement": "kW"})
    hass.states.async_set(SOLAR, "-2", {"unit_of_measurement": "W"})
    hass.states.async_set(
        "sensor.import_total", "1234567", {"unit_of_measurement": "Wh"}
    )
    hass.states.async_set("sensor.export_total", "89.5", {"unit_of_measurement": "kWh"})
    config = {
        CONF_GRID_POWER: P1,
        CONF_SOLAR_POWER: SOLAR,
        CONF_GRID_IMPORT_ENERGY: "sensor.import_total",
        CONF_GRID_EXPORT_ENERGY: "sensor.export_total",
        CONF_CHARGERS: [9, 7],
    }
    payload = build_payload(hass, config, NOW)
    assert payload == {
        "gridW": 1500.0,
        # An inverter on standby that reports a little below 0 sends 0.
        "solarW": 0.0,
        "gridImportKwh": 1234.567,
        "gridExportKwh": 89.5,
        "ts": "2026-12-17T09:00:00+00:00",
    }
    assert grid_power(payload) == 1500.0

    # «Invert sign»: a meter that counts import as negative.
    assert (
        build_payload(hass, {**config, CONF_INVERT_SIGN: True}, NOW)["gridW"] == -1500.0
    )

    # Without a unit: W (power) and kWh (energy), the units of the P1 meters.
    hass.states.async_set(P1, "-420")
    hass.states.async_set("sensor.import_total", "10")
    payload = build_payload(hass, config, NOW)
    assert (payload["gridW"], payload["gridImportKwh"]) == (-420.0, 10.0)

    # Import and export as two power sensors (never negative).
    hass.states.async_set("sensor.import", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.export", "2.1", {"unit_of_measurement": "kW"})
    payload = build_payload(
        hass,
        {
            CONF_GRID_IMPORT_POWER: "sensor.import",
            CONF_GRID_EXPORT_POWER: "sensor.export",
        },
        NOW,
    )
    assert (payload["gridImportW"], payload["gridExportW"]) == (0.0, 2100.0)
    assert "chargerIds" not in payload
    assert grid_power(payload) == -2100.0
    assert grid_power({"solarW": 3.0}) is None

    # A grid sensor unavailable, unknown, not a number or in a unit that is not power: nothing is sent.
    for value, attributes in (
        ("unavailable", {}),
        ("unknown", {}),
        ("nan", {}),
        ("soon", {}),
        ("12", {"unit_of_measurement": "°C"}),
    ):
        hass.states.async_set(P1, value, attributes)
        assert build_payload(hass, config, NOW) is None, value
    hass.states.async_set(P1, "100", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.import_total", "1", {"unit_of_measurement": "m³"})
    assert build_payload(hass, config, NOW) is None
    # Only the solar unavailable: sent without it.
    hass.states.async_set("sensor.import_total", "1", {"unit_of_measurement": "kWh"})
    hass.states.async_set(SOLAR, "unavailable")
    assert "solarW" not in build_payload(hass, config, NOW)
    # Nothing chosen: nothing to send.
    assert build_payload(hass, {CONF_INVERT_SIGN: True}, NOW) is None


# Sending


async def test_sends_every_minute_and_a_big_change_at_once(
    hass: HomeAssistant, aioclient_mock, live, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    hass.states.async_set(P1, "1200", {"unit_of_measurement": "W"})
    entry = await setup(hass, aioclient_mock, live, {CONF_GRID_POWER: P1})

    # A first reading at once, with the token of the integration.
    assert posts(aioclient_mock) == [
        {"gridW": 1200.0, "ts": "2026-12-17T09:00:00+00:00"}
    ]
    headers = next(c[3] for c in aioclient_mock.mock_calls if c[0] == "POST")
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["tenant-domain"] == ACCOUNT

    # Small changes wait for the minute.
    await later(hass, freezer, 20)
    hass.states.async_set(P1, "1350", {"unit_of_measurement": "W"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(posts(aioclient_mock)) == 1
    await later(hass, freezer, 40)
    assert [p["gridW"] for p in posts(aioclient_mock)] == [1200.0, 1350.0]

    # A big change goes out at once, but never sooner than 30 s after the last reading.
    await later(hass, freezer, 10)
    hass.states.async_set(P1, "4800", {"unit_of_measurement": "W"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(posts(aioclient_mock)) == 2
    await later(hass, freezer, 20)
    assert [p["gridW"] for p in posts(aioclient_mock)] == [1200.0, 1350.0, 4800.0]
    # The minute keeps its own timer: its tick 30 s later still sends (30 s is the floor).
    await later(hass, freezer, 30)
    assert len(posts(aioclient_mock)) == 4
    # A change of direction (the panels feed in) is a big change too.
    await later(hass, freezer, 35)
    hass.states.async_set(P1, "-300", {"unit_of_measurement": "W"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert posts(aioclient_mock)[-1]["gridW"] == -300.0

    sender = entry.runtime_data.site_meter
    assert sender is not None
    assert sender.last_sent_at == datetime(2026, 12, 17, 9, 2, 35, tzinfo=UTC)
    assert sender.failures == 0

    # Unloaded: nothing more.
    count = len(posts(aioclient_mock))
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    await later(hass, freezer, 300)
    hass.states.async_set(P1, "9000", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert len(posts(aioclient_mock)) == count


async def test_an_unavailable_sensor_sends_nothing(
    hass: HomeAssistant, aioclient_mock, live, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    hass.states.async_set(P1, "unavailable")
    await setup(hass, aioclient_mock, live, {CONF_GRID_POWER: P1})
    await later(hass, freezer, 60)
    await later(hass, freezer, 60)
    assert posts(aioclient_mock) == []
    hass.states.async_set(P1, "unknown")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert posts(aioclient_mock) == []

    # Back: sent at once.
    hass.states.async_set(P1, "640", {"unit_of_measurement": "W"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [p["gridW"] for p in posts(aioclient_mock)] == [640.0]
    # Unavailable again: the minute passes without a reading.
    hass.states.async_set(P1, "unavailable")
    await later(hass, freezer, 60)
    assert len(posts(aioclient_mock)) == 1


async def test_network_errors_back_off_and_log_once(
    hass: HomeAssistant,
    aioclient_mock,
    live,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    freezer.move_to(NOW)
    caplog.set_level(logging.INFO, logger="custom_components.ezdis.site_meter")
    hass.states.async_set(P1, "1200", {"unit_of_measurement": "W"})
    entry = await setup(
        hass, aioclient_mock, live, {CONF_GRID_POWER: P1}, exc=aiohttp.ClientError()
    )
    sender = entry.runtime_data.site_meter
    assert sender is not None
    assert (sender.failures, sender.error) == (1, "connection")

    # 30 s, then 60 s: the minute in between does not send.
    await later(hass, freezer, 30)
    assert len(posts(aioclient_mock)) == 2
    await later(hass, freezer, 30)
    assert len(posts(aioclient_mock)) == 2
    assert sender.failures == 2
    # The chargers are still read meanwhile.
    assert entry.runtime_data.last_update_success

    mock_api(aioclient_mock, live, status=204)
    await later(hass, freezer, 30)
    assert len(posts(aioclient_mock)) == 1
    assert (sender.failures, sender.error) == (0, None)

    ours = [r for r in caplog.records if r.name.endswith("site_meter")]
    warnings = [r for r in ours if r.levelno == logging.WARNING]
    infos = [r for r in ours if r.levelno == logging.INFO]
    assert len(warnings) == 1
    assert "connection" in warnings[0].getMessage()
    assert TOKEN not in caplog.text
    assert len(infos) == 1
    assert "again" in infos[0].getMessage()


@pytest.mark.parametrize(
    ("post", "error", "wait"),
    [
        ({"status": 401}, "auth", 900),
        ({"status": 404}, "not_found", 900),
        ({"status": 403, "json": {"reason": "suspended"}}, "account_unavailable", 900),
        ({"status": 429, "headers": {"Retry-After": "120"}}, "connection", 120),
        ({"status": 503}, "connection", 30),
    ],
)
async def test_errors_wait_before_the_next_try(  # noqa: PLR0917
    hass: HomeAssistant,
    aioclient_mock,
    live,
    freezer: FrozenDateTimeFactory,
    post: dict[str, Any],
    error: str,
    wait: int,
) -> None:
    freezer.move_to(NOW)
    hass.states.async_set(P1, "1200", {"unit_of_measurement": "W"})
    entry = await setup(hass, aioclient_mock, live, {CONF_GRID_POWER: P1}, **post)
    sender = entry.runtime_data.site_meter
    assert sender is not None
    assert sender.error == error
    assert (
        sender.diagnostics()["next_try"] == (NOW + timedelta(seconds=wait)).isoformat()
    )
    await later(hass, freezer, wait - 1)
    assert len(posts(aioclient_mock)) == 1
    await later(hass, freezer, 1)
    assert len(posts(aioclient_mock)) == 2


async def test_rejected_values_keep_the_minute(
    hass: HomeAssistant, aioclient_mock, live, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    hass.states.async_set(P1, "1200", {"unit_of_measurement": "W"})
    entry = await setup(hass, aioclient_mock, live, {CONF_GRID_POWER: P1}, status=422)
    sender = entry.runtime_data.site_meter
    assert sender is not None
    assert (sender.error, sender.diagnostics()["next_try"]) == ("rejected", None)
    await later(hass, freezer, 60)
    assert len(posts(aioclient_mock)) == 2


async def test_sends_even_if_the_server_says_the_home_meter_is_off(
    hass: HomeAssistant, aioclient_mock, live, freezer: FrozenDateTimeFactory
) -> None:
    # Whoever chose a sensor wants to send: only a 4xx answer of the server makes it wait.
    freezer.move_to(NOW)
    with_energy(live)
    live["account"]["energy"]["siteMeter"] = {"enabled": False, "lastReadingAt": None}
    hass.states.async_set(P1, "1200", {"unit_of_measurement": "W"})
    await setup(hass, aioclient_mock, live, {CONF_GRID_POWER: P1})
    assert len(posts(aioclient_mock)) == 1
    await later(hass, freezer, 60)
    assert len(posts(aioclient_mock)) == 2


async def test_charger_ids_only_after_a_change_of_the_chargers(
    hass: HomeAssistant, aioclient_mock, live, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    hass.states.async_set(P1, "1200", {"unit_of_measurement": "W"})
    # Chosen explicitly: in the first good reading, not in the next ones (a failed one keeps it for the retry).
    entry = await setup(
        hass,
        aioclient_mock,
        live,
        {CONF_GRID_POWER: P1, CONF_CHARGERS: [7]},
        status=503,
    )
    assert posts(aioclient_mock)[0]["chargerIds"] == [7]
    mock_api(aioclient_mock, live)
    await later(hass, freezer, 30)
    await later(hass, freezer, 60)
    assert [p.get("chargerIds") for p in posts(aioclient_mock)] == [[7], None]
    assert entry.data[CONF_CHARGERS_SENT] == [7]

    async def reload_with(chargers: list[int]) -> list[Any]:
        mock_api(aioclient_mock, live)
        hass.config_entries.async_update_entry(
            entry,
            options={
                CONF_SITE_METER: {
                    CONF_GRID_POWER: P1,
                    CONF_INVERT_SIGN: False,
                    CONF_CHARGERS: chargers,
                }
            },
        )
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        await later(hass, freezer, 60)
        return [p.get("chargerIds") for p in posts(aioclient_mock)]

    # Back to «all»: an empty list once, so the server applies the meter to every charger again.
    assert await reload_with([]) == [[], None]
    assert entry.data[CONF_CHARGERS_SENT] == []
    # «All» again after a restart: nothing to tell.
    assert await reload_with([]) == [None, None]
    # Chosen explicitly: once per start.
    assert await reload_with([7]) == [[7], None]


async def test_the_api_client_of_the_home_meter(
    hass: HomeAssistant, aioclient_mock
) -> None:
    api = EzdisApi(async_get_clientsession(hass), ACCOUNT, TOKEN)
    cases: list[tuple[dict[str, Any], type[Exception] | None]] = [
        ({"status": 204}, None),
        ({"status": 401}, EzdisAuthError),
        ({"status": 403, "json": {"reason": "forbidden"}}, EzdisAuthError),
        ({"status": 403, "text": "<html>"}, EzdisAccountUnavailableError),
        ({"status": 404}, EzdisAccountError),
        ({"status": 422}, EzdisRejectedError),
        ({"status": 500}, EzdisConnectionError),
        ({"exc": TimeoutError()}, EzdisConnectionError),
    ]
    for kwargs, error in cases:
        aioclient_mock.clear_requests()
        aioclient_mock.post(SITE_URL, **kwargs)
        if error is None:
            await api.async_post_site_meter({"gridW": 1.0})
        else:
            with pytest.raises(error):
                await api.async_post_site_meter({"gridW": 1.0})


# Entities


async def test_energy_entities_only_with_the_energy_block(
    hass: HomeAssistant, aioclient_mock, live, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    # An older server, or the energy cost switched off: none of the new entities, and nothing else breaks.
    entry = await setup(hass, aioclient_mock, live)
    registry = er.async_get(hass)
    for platform, key in (
        ("sensor", "energy_price"),
        ("binary_sensor", "cheap_now"),
        ("sensor", "7_month_energy_cost"),
    ):
        assert (
            registry.async_get_entity_id(platform, DOMAIN, f"{ACCOUNT}_{key}") is None
        )
    assert state(hass, "sensor", "7_month_cost").state == "42.5"

    # The server sends it: they appear without a restart.
    mock_api(aioclient_mock, with_energy(live))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    price = state(hass, "sensor", "energy_price")
    assert (price.state, price.attributes["unit_of_measurement"]) == (
        "0.2845",
        "EUR/kWh",
    )
    assert price.attributes["state_class"] == "measurement"
    assert price.attributes["contract_type"] == "dynamic"
    assert price.attributes["next_prices"][1] == {
        "start": "2026-12-17T10:15:00+01:00",
        "end": "2026-12-17T10:30:00+01:00",
        "price_per_kwh": 0.2711,
    }
    assert price.attributes["cheapest_window"] == {
        "start": "2026-12-17T13:00:00+01:00",
        "end": "2026-12-17T15:00:00+01:00",
        "avg_price_per_kwh": 0.2101,
    }
    assert price.name == f"{ACCOUNT} Energy price now"
    spot = state(hass, "sensor", "spot_price")
    assert (spot.state, spot.attributes["unit_of_measurement"]) == ("0.0912", "EUR/kWh")
    window = state(hass, "sensor", "cheapest_window")
    assert (
        window.state,
        window.attributes["end"],
        window.attributes["avg_price_per_kwh"],
    ) == (
        "2026-12-17T12:00:00+00:00",
        "2026-12-17T15:00:00+01:00",
        0.2101,
    )
    reading = state(hass, "sensor", "site_meter_last_reading")
    assert (reading.state, reading.attributes["enabled"]) == (
        "2026-12-17T08:59:00+00:00",
        True,
    )
    assert registry.async_get(reading.entity_id).entity_category == "diagnostic"

    month = state(hass, "sensor", "7_month_energy_cost")
    assert (
        month.state,
        month.attributes["unit_of_measurement"],
        month.attributes["device_class"],
        month.attributes["state_class"],
        month.attributes["last_reset"],
        month.attributes["month"],
    ) == ("31.4", "EUR", "monetary", "total", "2026-12-01T00:00:00+01:00", "2026-12")
    assert month.name == "Garage KEBA Energy cost this month"
    assert state(hass, "sensor", "7_month_energy_cost_net").state == "26.39"
    solar = state(hass, "sensor", "7_month_solar_energy")
    assert (
        solar.state,
        solar.attributes["unit_of_measurement"],
        solar.attributes["state_class"],
        solar.attributes["last_reset"],
    ) == ("48.25", "kWh", "total", "2026-12-01T00:00:00+01:00")
    last = state(hass, "sensor", "7_last_session_energy_cost")
    assert (last.state, last.attributes["unit_of_measurement"]) == ("4.18", "EUR")
    assert "last_reset" not in last.attributes
    assert state(hass, "sensor", "7_last_session_solar_energy").state == "6.5"

    # Fallback: the values on the charger itself, without «energyCost».
    del live["chargers"][0]["energyCost"]
    live["chargers"][0].update({**CHARGER_ENERGY_COST, "monthEnergyCost": 33.0})
    live["account"]["month"] = "2027-01"
    mock_api(aioclient_mock, live)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    month = state(hass, "sensor", "7_month_energy_cost")
    assert (month.state, month.attributes["last_reset"]) == (
        "33.0",
        "2027-01-01T00:00:00+01:00",
    )

    # Switched off again: unavailable, not a wrong value.
    del live["account"]["energy"]
    mock_api(aioclient_mock, live)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, "sensor", "energy_price").state == STATE_UNAVAILABLE
    assert state(hass, "binary_sensor", "cheap_now").state == STATE_UNAVAILABLE
    assert state(hass, "sensor", "7_month_energy_cost").state == STATE_UNAVAILABLE


async def test_cheap_hour_switches_at_the_window(
    hass: HomeAssistant, aioclient_mock, live, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    live = with_energy(live)
    # The block at the top of the answer (next to «account») works too.
    live["energy"] = live["account"].pop("energy")
    live.update(active=False, suggestedPollSeconds=1800)
    entry = await setup(hass, aioclient_mock, live)
    entry.runtime_data.user_interval = 1800
    cheap = state(hass, "binary_sensor", "cheap_now")
    assert (cheap.state, cheap.attributes["start"]) == (
        STATE_OFF,
        "2026-12-17T13:00:00+01:00",
    )
    assert cheap.name == f"{ACCOUNT} Cheap hour now"
    # It switches at the start and at the end of the window, between polls too.
    freezer.move_to(datetime(2026, 12, 17, 12, 0, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", "cheap_now").state == STATE_ON
    freezer.move_to(datetime(2026, 12, 17, 14, 0, tzinfo=UTC))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", "cheap_now").state == STATE_OFF

    # A window the integration cannot read: unknown.
    live["energy"]["cheapestWindow"] = {"start": "soon", "end": None}
    mock_api(aioclient_mock, live)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", "cheap_now").state == "unknown"
    assert state(hass, "sensor", "cheapest_window").state == "unknown"
    live["energy"]["cheapestWindow"] = {"start": "soon", "end": "later"}
    live["energy"]["nextPrices"] = None
    mock_api(aioclient_mock, live)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", "cheap_now").state == "unknown"
    assert state(hass, "sensor", "energy_price").attributes["next_prices"] == []
    del live["energy"]["cheapestWindow"]
    mock_api(aioclient_mock, live)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    cheap = state(hass, "binary_sensor", "cheap_now")
    assert (cheap.state, cheap.attributes.get("start")) == ("unknown", None)
    assert state(hass, "sensor", "energy_price").attributes["cheapest_window"] is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_the_account_device_stays_while_the_server_sends_energy(
    hass: HomeAssistant, aioclient_mock, live
) -> None:
    from homeassistant.helpers import device_registry as dr

    from custom_components.ezdis import async_remove_config_entry_device

    entry = await setup(hass, aioclient_mock, with_energy(live))
    registry = dr.async_get(hass)
    device = next(
        d
        for d in dr.async_entries_for_config_entry(registry, entry.entry_id)
        if (DOMAIN, ACCOUNT) in d.identifiers
    )
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    assert await async_remove_config_entry_device(hass, entry, device) is False


async def test_diagnostics_show_the_home_meter_without_entity_ids(
    hass: HomeAssistant, aioclient_mock, live, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(NOW)
    hass.states.async_set(P1, "1200", {"unit_of_measurement": "W"})
    entry = await setup(
        hass, aioclient_mock, live, {CONF_GRID_POWER: P1, CONF_CHARGERS: [7]}
    )
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert P1 not in str(diagnostics)
    assert CONF_SITE_METER not in diagnostics["entry"]["options"]
    meter = diagnostics["site_meter"]
    assert meter["options"]["sensors"][CONF_GRID_POWER] is True
    assert meter["options"]["sensors"][CONF_SOLAR_POWER] is False
    assert (meter["options"][CONF_INVERT_SIGN], meter["options"][CONF_CHARGERS]) == (
        False,
        [7],
    )
    assert meter["sender"] == {
        "last_sent_at": "2026-12-17T09:00:00+00:00",
        "consecutive_failures": 0,
        "error": None,
        "next_try": None,
    }
