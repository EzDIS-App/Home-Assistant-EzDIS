"""Setup and unload, translated errors, removing old chargers, diagnostics and the API client."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.ezdis.api import parse_retry_after
from custom_components.ezdis.const import DOMAIN
from custom_components.ezdis.diagnostics import async_get_config_entry_diagnostics

from .conftest import ACCOUNT, TOKEN, URL


async def _setup(hass: HomeAssistant, aioclient_mock, mock_entry, live) -> None:
    aioclient_mock.get(URL, json=live)
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_and_unload(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await _setup(hass, aioclient_mock, mock_entry, live)
    assert mock_entry.state is ConfigEntryState.LOADED
    assert hass.states.async_entity_ids("sensor")

    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize(
    ("kwargs", "state", "message"),
    [
        (
            {"status": 503},
            ConfigEntryState.SETUP_RETRY,
            "Could not read the chargers: HTTP 503",
        ),
        (
            {"status": 403, "json": {"type": "FORBIDDEN"}},
            ConfigEntryState.SETUP_RETRY,
            f"The account {ACCOUNT} is suspended or not available right now.",
        ),
        (
            {"status": 401},
            ConfigEntryState.SETUP_ERROR,
            f"The token of {ACCOUNT} was revoked or its user can no longer view the chargers.",
        ),
    ],
)
async def test_setup_errors_are_translated(  # noqa: PLR0917
    hass: HomeAssistant, aioclient_mock, mock_entry, kwargs, state, message
) -> None:
    aioclient_mock.get(URL, **kwargs)
    mock_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is state
    # Home Assistant drops the final period of the reason.
    assert mock_entry.reason == message.rstrip(".")


async def test_an_account_that_disappears_is_reported(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    # A configured server is used as is (no retry on the main site): its 404 means «no such account».
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={**mock_entry.data, "api_url": "https://api.example.test"},
    )
    aioclient_mock.get(
        "https://api.example.test/api/integrations/ev-chargers/live", status=404
    )
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY
    assert mock_entry.reason == f"The account {ACCOUNT} does not exist"


async def test_only_chargers_that_left_the_account_can_be_removed(
    hass: HomeAssistant,
    aioclient_mock,
    mock_entry,
    live,
    hass_ws_client,
) -> None:
    assert await async_setup_component(hass, "config", {})
    await _setup(hass, aioclient_mock, mock_entry, live)
    registry = dr.async_get(hass)
    identifier = (DOMAIN, f"{ACCOUNT}_7")
    # async_get_device is deprecated on new Home Assistant versions; the identifier lookup does not exist on 2026.2.
    find = getattr(registry, "async_get_device_by_identifier", None)
    current = (
        find(identifier, mock_entry.entry_id)
        if find
        else registry.async_get_device(identifiers={identifier})
    )
    old = registry.async_get_or_create(
        config_entry_id=mock_entry.entry_id,
        identifiers={(DOMAIN, f"{ACCOUNT}_99")},
        name="Removed charger",
    )
    client = await hass_ws_client(hass)

    async def remove(device_id: str) -> dict[str, Any]:
        await client.send_json_auto_id(
            {
                "type": "config/device_registry/remove_config_entry",
                "config_entry_id": mock_entry.entry_id,
                "device_id": device_id,
            }
        )
        return await client.receive_json()

    assert current is not None
    assert (await remove(current.id))["success"] is False
    assert (await remove(old.id))["success"] is True
    assert registry.async_get(old.id) is None


async def test_diagnostics_hide_the_token_the_account_and_people(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    await _setup(hass, aioclient_mock, mock_entry, live)

    diagnostics = await async_get_config_entry_diagnostics(hass, mock_entry)

    text = str(diagnostics)
    for secret in (TOKEN, ACCOUNT, "Anna Stahl", "B-AS 123", "Garage KEBA"):
        assert secret not in text, secret
    assert diagnostics["entry"]["data"] == {
        "account": "**REDACTED**",
        "token": "**REDACTED**",
    }
    assert diagnostics["polling"] == {
        "api_url_is_default": True,
        "update_interval_seconds": 15.0,
        "last_update_success": True,
        "consecutive_failures": 0,
    }
    # The block «account» of the answer helps to find a problem: only its domain is hidden.
    assert diagnostics["data"]["account"]["domain"] == "**REDACTED**"
    assert diagnostics["data"]["account"]["month"] == live["account"]["month"]
    charger = diagnostics["data"]["chargers"][7]
    assert charger["model"] == "KC-P30"
    assert charger["connectors"][0]["session"]["holder"]["type"] == "client"


async def test_diagnostics_through_the_api(
    hass: HomeAssistant,
    aioclient_mock,
    mock_entry,
    live,
    hass_client: ClientSessionGenerator,
) -> None:
    from pytest_homeassistant_custom_component.components.diagnostics import (
        get_diagnostics_for_config_entry,
    )

    assert await async_setup_component(hass, "diagnostics", {})
    await _setup(hass, aioclient_mock, mock_entry, live)
    result = await get_diagnostics_for_config_entry(hass, hass_client, mock_entry)
    assert result["entry"]["data"]["token"] == "**REDACTED**"


def test_retry_after_in_seconds_or_as_a_date() -> None:
    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after(" 30 ") == 30.0
    assert parse_retry_after("soon") is None
    later = datetime.now(UTC) + timedelta(seconds=120)
    assert 100 < (parse_retry_after(format_datetime(later, usegmt=True)) or 0) <= 120
    # A date without a time zone is read as UTC; one in the past means «now».
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00") == 0.0
