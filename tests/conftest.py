"""Fixtures: an account with one KEBA charging and the API answer for it."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from custom_components.ezdis.const import CONF_ACCOUNT, CONF_TOKEN, DOMAIN

pytest_plugins = "pytest_homeassistant_custom_component"

ACCOUNT = "firma.ezdis.net"
TOKEN = "12|abcdefghijklmnopqrstuvwxyz0123456789ABCD"
# The account subdomain answers the API (App\Support\TenantHost); the main site is the fallback.
URL = "https://firma.ezdis.net/api/integrations/ev-chargers/live"
WWW_URL = "https://www.ezdis.net/api/integrations/ev-chargers/live"

LIVE: dict[str, Any] = {
    "account": {
        "domain": ACCOUNT,
        "timezone": "Europe/Berlin",
        "month": "2026-12",
        "lastMonth": "2026-11",
    },
    "generatedAt": "2026-12-17T10:00:00+01:00",
    "refreshSeconds": 10,
    "active": True,
    "suggestedPollSeconds": 15,
    "chargers": [
        {
            "id": 7,
            "name": "Garage KEBA",
            "location": None,
            "vendor": "KEBA AG",
            "model": "KC-P30",
            "firmware": "1.15.0",
            "currency": "EUR",
            "status": "charging",
            "online": True,
            "lastSeenAt": "2026-12-17T09:59:55+01:00",
            "powerKw": 10.8,
            "energy": {"totalKwh": 315.75, "meterKwh": 1015.75, "monthKwh": 10.75},
            "money": {
                "currency": "EUR",
                "monthCost": 42.5,
                "monthCostNet": 35.71,
                "monthCollected": 30.0,
                "monthCollectedNet": 25.21,
                "unconvertedCurrencies": [],
            },
            "lastMonth": {
                "month": "2026-11",
                "energyKwh": 182.4,
                "currency": "EUR",
                "cost": 61.0,
                "costNet": 51.26,
                "collected": 48.8,
                "collectedNet": 41.01,
                "unconvertedCurrencies": [],
            },
            "connectors": [
                {
                    "connectorId": 1,
                    "status": "charging",
                    "plugged": True,
                    "session": {
                        "id": 55,
                        "startedAt": "2026-12-17T09:00:00+01:00",
                        "energyKwh": 3.25,
                        "cost": 1.14,
                        "currency": "EUR",
                        "billable": False,
                        "powerKw": 10.8,
                        "soc": None,
                        "holder": {
                            "type": "client",
                            "name": "Anna Stahl",
                            "vehicle": "Tesla Model 3 B-AS 123",
                            "display": "Anna Stahl",
                        },
                    },
                }
            ],
        }
    ],
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ezdis."""
    return


@pytest.fixture
def live() -> dict[str, Any]:
    """A fresh copy of the API answer."""
    return copy.deepcopy(LIVE)


@pytest.fixture
def entry_data() -> dict[str, str]:
    return {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN}


@pytest.fixture
def mock_entry(entry_data):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    return MockConfigEntry(
        domain=DOMAIN, unique_id=ACCOUNT, title=ACCOUNT, data=entry_data
    )
