"""Config flow: account + token, errors, duplicates and reauth."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, section
import pytest

try:
    import probatio as vol
except ImportError:  # Home Assistant 2026.8 and older
    import voluptuous as vol

from custom_components.ezdis.api import default_api_url, is_secure_api_url
from custom_components.ezdis.config_flow import ADVANCED
from custom_components.ezdis.const import (
    CONF_ACCOUNT,
    CONF_ADAPTIVE,
    CONF_ALLOW_HTTP,
    CONF_API_URL,
    CONF_IDLE_SCAN_INTERVAL,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    DOMAIN,
)

from .conftest import ACCOUNT, TOKEN, URL, WWW_URL


async def test_user_flow_normalizes_the_address_and_checks_the_token(
    hass: HomeAssistant, aioclient_mock, live
) -> None:
    aioclient_mock.get(URL, json=live)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_ACCOUNT: "https://Firma.ezdis.net/evChargers", CONF_TOKEN: f" {TOKEN} "},
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == ACCOUNT
    assert result["data"] == {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN}
    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert str(url) == URL
    assert headers["tenant-domain"] == ACCOUNT
    assert headers["Authorization"] == f"Bearer {TOKEN}"


async def test_ezgym_accounts_use_the_ezgym_api_and_advanced_users_can_set_one(
    hass: HomeAssistant, aioclient_mock, live
) -> None:
    aioclient_mock.get(
        "https://gym.ezgym.net/api/integrations/ev-chargers/live", json=live
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCOUNT: "gym.ezgym.net", CONF_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    aioclient_mock.get("http://proxy-dev/api/integrations/ev-chargers/live", json=live)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    # A container name is not a literal private IP: plain http needs the explicit box.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_ACCOUNT: "localhost",
            CONF_TOKEN: TOKEN,
            ADVANCED: {CONF_API_URL: "http://proxy-dev/", CONF_ALLOW_HTTP: True},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_API_URL] == "http://proxy-dev/"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"status": 401}, "invalid_auth"),
        ({"status": 403, "json": {"reason": "forbidden"}}, "invalid_auth"),
        ({"status": 403, "json": {"type": "FORBIDDEN"}}, "account_unavailable"),
        ({"status": 404}, "invalid_account"),
        ({"status": 502}, "cannot_connect"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant, aioclient_mock, kwargs, error
) -> None:
    aioclient_mock.get(URL, **kwargs)
    # A 404 on the account subdomain is retried once on the main site, which answers the same.
    aioclient_mock.get(WWW_URL, **kwargs)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}


async def test_the_same_account_is_added_once(
    hass: HomeAssistant, aioclient_mock, mock_entry
) -> None:
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCOUNT: ACCOUNT.upper(), CONF_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert aioclient_mock.call_count == 0


async def test_reauth_replaces_the_token(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    mock_entry.add_to_hass(hass)
    aioclient_mock.get(URL, status=401)
    result = await mock_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TOKEN: "13|revoked"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, json=live)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TOKEN: "14|fresh"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_TOKEN] == "14|fresh"


async def test_options_set_the_polling_interval(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    aioclient_mock.get(URL, json=live)
    mock_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.runtime_data.update_interval.total_seconds() == 15

    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 10, CONF_ADAPTIVE: False}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # The idle interval keeps its default (120 s) when it is not touched.
    assert mock_entry.options == {
        CONF_SCAN_INTERVAL: 10,
        CONF_ADAPTIVE: False,
        CONF_IDLE_SCAN_INTERVAL: 120,
    }
    assert mock_entry.runtime_data.update_interval.total_seconds() == 10
    assert mock_entry.runtime_data.adaptive is False


async def test_options_accept_up_to_30_minutes_and_an_idle_interval(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    aioclient_mock.get(URL, json=live)
    mock_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SCAN_INTERVAL: 1800, CONF_ADAPTIVE: True, CONF_IDLE_SCAN_INTERVAL: 900},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options == {
        CONF_SCAN_INTERVAL: 1800,
        CONF_ADAPTIVE: True,
        CONF_IDLE_SCAN_INTERVAL: 900,
    }
    assert mock_entry.runtime_data.idle_interval == 900

    # The form shows the saved values; more than 30 minutes, or an idle interval under 2 minutes, is rejected.
    for bad in (
        {CONF_SCAN_INTERVAL: 1801, CONF_ADAPTIVE: True, CONF_IDLE_SCAN_INTERVAL: 900},
        {CONF_SCAN_INTERVAL: 15, CONF_ADAPTIVE: True, CONF_IDLE_SCAN_INTERVAL: 60},
    ):
        result = await hass.config_entries.options.async_init(mock_entry.entry_id)
        with pytest.raises(vol.Invalid):
            await hass.config_entries.options.async_configure(result["flow_id"], bad)


async def test_a_custom_api_url_must_be_https_unless_it_is_local(
    hass: HomeAssistant, aioclient_mock, live
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert ADVANCED in result["data_schema"].schema
    for url in (
        "http://api.example.com",
        "http://nas.local",
        "http://proxy-dev",
        "https://[::1",
        "https://api.example.com:99999",
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN, ADVANCED: {CONF_API_URL: url}},
        )
        assert result["errors"] == {"base": "insecure_url"}, url
        # The section stays open with what was typed.
        schema = result["data_schema"].schema
        advanced = schema[next(key for key in schema if key == ADVANCED)]
        assert advanced.options["collapsed"] is False
        typed = next(key for key in advanced.schema.schema if key == CONF_API_URL)
        assert typed.description == {"suggested_value": url}
    assert aioclient_mock.call_count == 0

    # «Accept unencrypted http» lets a home name through, never another scheme.
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_ACCOUNT: ACCOUNT,
            CONF_TOKEN: TOKEN,
            ADVANCED: {CONF_API_URL: "ftp://nas.local", CONF_ALLOW_HTTP: True},
        },
    )
    assert result["errors"] == {"base": "insecure_url"}
    aioclient_mock.get(
        "http://nas.local:8080/api/integrations/ev-chargers/live", json=live
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_ACCOUNT: ACCOUNT,
            CONF_TOKEN: TOKEN,
            ADVANCED: {CONF_API_URL: "http://nas.local:8080", CONF_ALLOW_HTTP: True},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_API_URL] == "http://nas.local:8080"

    for url in (
        "https://api.example.com",
        "http://localhost:8000",
        "http://127.0.0.1",
        "http://[::1]:8000",
        "http://192.168.1.20",
        "http://10.0.0.5:80",
    ):
        assert is_secure_api_url(url), url
    for url in (
        "http://proxy-dev",
        "http://nas.local",
        "http://ha.localhost",
        "http://api.example.com",
        "http://8.8.8.8",
        "ftp://api.example.com",
        "api.example.com",
        "https://[::1",
        "http://192.168.1.20:99999",
    ):
        assert not is_secure_api_url(url), url


async def test_without_advanced_mode_there_is_no_http_box(hass: HomeAssistant) -> None:
    # «API URL» and «Accept unencrypted http» are not on the form itself: they live in a collapsed section (the
    # deprecated show_advanced_options is always true on new Home Assistant versions).
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    schema = result["data_schema"].schema
    assert CONF_ALLOW_HTTP not in schema
    assert CONF_API_URL not in schema
    advanced = schema[next(key for key in schema if key == ADVANCED)]
    assert isinstance(advanced, section)
    assert advanced.options["collapsed"] is True
    assert {str(key) for key in advanced.schema.schema} == {
        CONF_API_URL,
        CONF_ALLOW_HTTP,
    }


def test_the_api_lives_on_the_account_subdomain_unless_it_is_not_one_of_the_brand() -> (
    None
):
    assert (
        default_api_url("https://Firma.ezdis.net/evChargers")
        == "https://firma.ezdis.net"
    )
    assert default_api_url("gym.ezgym.net") == "https://gym.ezgym.net"
    assert default_api_url("www.ezdis.net") == "https://www.ezdis.net"
    assert default_api_url("api.ezgym.net") == "https://www.ezgym.net"
    assert default_api_url("laden.example.de") == "https://www.ezdis.net"


@pytest.mark.parametrize(
    "subdomain_answer",
    [
        {"status": 404},
        {
            "status": 200,
            "text": "<!doctype html><html></html>",
            "headers": {"Content-Type": "text/html"},
        },
    ],
)
async def test_a_subdomain_that_does_not_serve_the_api_is_retried_once_on_the_main_site(
    hass: HomeAssistant, aioclient_mock, live, subdomain_answer
) -> None:
    aioclient_mock.get(URL, **subdomain_answer)
    aioclient_mock.get(WWW_URL, json=live)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    # The check of the form (the entry setup that follows asks again, the same way).
    assert [str(call[1]) for call in aioclient_mock.mock_calls][:2] == [URL, WWW_URL]
    # Same account header on both: the backend checks it against the host.
    assert all(
        call[3]["tenant-domain"] == ACCOUNT for call in aioclient_mock.mock_calls
    )


async def test_a_configured_api_url_is_used_as_is_without_a_fallback(
    hass: HomeAssistant, aioclient_mock
) -> None:
    aioclient_mock.get(
        "https://api.example.test/api/integrations/ev-chargers/live", status=404
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_ACCOUNT: ACCOUNT,
            CONF_TOKEN: TOKEN,
            ADVANCED: {CONF_API_URL: "https://api.example.test/"},
        },
    )
    assert result["errors"] == {"base": "invalid_account"}
    assert aioclient_mock.call_count == 1


async def test_reconfigure_changes_the_token_and_keeps_the_account(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    aioclient_mock.get(URL, json=live)
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    result = await mock_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["description_placeholders"] == {"account": ACCOUNT}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TOKEN: " 13|new-token "}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_entry.data == {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: "13|new-token"}
    assert aioclient_mock.mock_calls[-1][3]["Authorization"] == "Bearer 13|new-token"


async def test_reconfigure_sets_and_removes_an_own_server(
    hass: HomeAssistant, aioclient_mock, mock_entry, live
) -> None:
    own = "http://192.168.1.20:8000"
    aioclient_mock.get(URL, json=live)
    aioclient_mock.get(f"{own}/api/integrations/ev-chargers/live", json=live)
    mock_entry.add_to_hass(hass)

    # An empty token keeps the current one.
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {ADVANCED: {CONF_API_URL: f"{own}/"}}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert mock_entry.data == {
        CONF_ACCOUNT: ACCOUNT,
        CONF_TOKEN: TOKEN,
        CONF_API_URL: f"{own}/",
    }

    # The section opens with the current server; emptying it goes back to the EzDIS servers.
    result = await mock_entry.start_reconfigure_flow(hass)
    schema = result["data_schema"].schema
    advanced = schema[next(key for key in schema if key == ADVANCED)]
    assert advanced.options["collapsed"] is False
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {ADVANCED: {CONF_API_URL: ""}}
    )
    await hass.async_block_till_done()
    assert mock_entry.data == {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN}


@pytest.mark.parametrize(
    ("advanced", "kwargs", "errors"),
    [
        ({CONF_API_URL: "http://nas.local"}, {}, {"base": "insecure_url"}),
        ({}, {"status": 401}, {"base": "invalid_auth"}),
    ],
)
async def test_reconfigure_errors_keep_the_form(  # noqa: PLR0917
    hass: HomeAssistant, aioclient_mock, mock_entry, advanced, kwargs, errors
) -> None:
    aioclient_mock.get(URL, **kwargs)
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_TOKEN: TOKEN, ADVANCED: advanced}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == errors
    assert mock_entry.data == {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN}


async def test_a_form_left_open_does_not_block_another_one(
    hass: HomeAssistant, aioclient_mock, live
) -> None:
    aioclient_mock.get(URL, status=401)
    first = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    first = await hass.config_entries.flow.async_configure(
        first["flow_id"], {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN}
    )
    assert first["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, json=live)
    second = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    # The token was copied with a line break in the middle.
    second = await hass.config_entries.flow.async_configure(
        second["flow_id"],
        {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: f" {TOKEN[:10]}\n{TOKEN[10:]} "},
    )
    assert second["type"] is FlowResultType.CREATE_ENTRY
    assert second["data"][CONF_TOKEN] == TOKEN


async def test_a_rejected_token_can_be_corrected_in_the_same_form(
    hass: HomeAssistant, aioclient_mock, live
) -> None:
    aioclient_mock.get(URL, status=401)
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: "wrong"}
    )
    assert flow["type"] is FlowResultType.FORM
    aioclient_mock.clear_requests()
    aioclient_mock.get(URL, json=live)
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_ACCOUNT: ACCOUNT, CONF_TOKEN: TOKEN}
    )
    assert flow["type"] is FlowResultType.CREATE_ENTRY
