"""Polls every charger of the account in one request, as often as the account needs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    EzdisAccountError,
    EzdisAccountUnavailableError,
    EzdisApi,
    EzdisAuthError,
    EzdisConnectionError,
    EzdisError,
)
from .const import (
    CONF_ADAPTIVE,
    CONF_IDLE_SCAN_INTERVAL,
    CONF_SCAN_INTERVAL,
    DEFAULT_IDLE_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_BACKOFF,
    MAX_SUGGESTED_INTERVAL,
)

if TYPE_CHECKING:
    from .site_meter import SiteMeterPusher

_LOGGER = logging.getLogger(__name__)

type EzdisConfigEntry = ConfigEntry[EzdisCoordinator]


@dataclass
class EzdisData:
    """One poll: the account and its chargers by id."""

    account: dict[str, Any]
    chargers: dict[int, dict[str, Any]]


class EzdisCoordinator(DataUpdateCoordinator[EzdisData]):
    """Fetches /api/integrations/ev-chargers/live.

    With «adjust the interval automatically» (default) it follows the server's suggestedPollSeconds: 15 s while a
    vehicle is plugged in or charging on a connected charger, 2 minutes when everything is free, offline or faulted.
    The interval chosen in the options is always the minimum (60 s stays 60 s while charging). When nothing is plugged
    in, the «interval when nothing is plugged in» option (120 to 1800 s, default 120) applies too: 900 asks every
    15 minutes while idle and keeps the short interval while charging. Without automatic adjustment, the chosen interval
    is used all the time (the idle option is ignored).
    """

    config_entry: EzdisConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: EzdisConfigEntry, api: EzdisApi
    ) -> None:
        """Read the polling options of the entry."""
        self.user_interval = int(
            entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        self.adaptive = bool(entry.options.get(CONF_ADAPTIVE, True))
        self.idle_interval = int(
            entry.options.get(CONF_IDLE_SCAN_INTERVAL, DEFAULT_IDLE_SCAN_INTERVAL)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {api.account}",
            update_interval=timedelta(seconds=self.user_interval),
        )
        self.api = api
        # Consecutive failed polls, for the backoff (also shown in the diagnostics).
        self.failures = 0
        # Sender of the home meter, when it is set up in the options (its own timer, see site_meter.py).
        self.site_meter: SiteMeterPusher | None = None

    def interval_for(self, data: dict[str, Any]) -> int:
        """Seconds until the next poll after a good answer.

        The server's suggestion is a floor, never something imposed: with activity it is 15 s, so a user who chose
        60 s keeps 60 s and one who chose 5 s gets 15 s; when idle it is 2 minutes, the idle interval or the user's
        interval, whichever is longest.
        """
        suggested = data.get("suggestedPollSeconds")
        if (
            not self.adaptive
            or not isinstance(suggested, (int, float))
            or suggested <= 0
        ):
            return self.user_interval
        interval = max(self.user_interval, min(int(suggested), MAX_SUGGESTED_INTERVAL))
        active = data.get("active")
        # The server says whether something is plugged in; an older one only through its 2-minute suggestion.
        idle = (
            active is False
            if isinstance(active, bool)
            else suggested >= DEFAULT_IDLE_SCAN_INTERVAL
        )
        return max(interval, self.idle_interval) if idle else interval

    async def _async_update_data(self) -> EzdisData:
        try:
            data = await self.api.async_get_live()
        except EzdisAuthError as err:
            # Revoked token (or its user lost access): Home Assistant asks for a new one.
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="invalid_auth",
                translation_placeholders={"account": self.api.account},
            ) from err
        except EzdisConnectionError as err:
            self.failures += 1
            retry_after = err.retry_after
            if retry_after is not None:
                # A broken or hostile Retry-After never stops the polling for more than 30 minutes.
                retry_after = min(retry_after, MAX_SUGGESTED_INTERVAL)
            elif err.backoff:
                # Busy or down without Retry-After: twice the chosen interval each time, up to MAX_BACKOFF, and never
                # sooner than the interval already in use (an idle account keeps its 2 minutes).
                current = (
                    self.update_interval.total_seconds()
                    if self.update_interval
                    else self.user_interval
                )
                retry_after = max(
                    current,
                    min(self.user_interval * 2 ** (self.failures - 1), MAX_BACKOFF),
                )
            if isinstance(err, EzdisAccountUnavailableError):
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="account_unavailable",
                    translation_placeholders={"account": self.api.account},
                    retry_after=retry_after,
                ) from err
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
                retry_after=retry_after,
            ) from err
        except EzdisAccountError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="account_not_found",
                translation_placeholders={"account": self.api.account},
            ) from err
        except EzdisError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        self.failures = 0
        self.update_interval = timedelta(seconds=self.interval_for(data))
        chargers = {
            int(charger["id"]): charger
            for charger in data.get("chargers", [])
            if isinstance(charger, dict) and "id" in charger
        }
        account = dict(data.get("account") or {})
        # The energy cost block belongs to the account; accept it next to «account» too.
        if not isinstance(account.get("energy"), dict) and isinstance(
            data.get("energy"), dict
        ):
            account["energy"] = data["energy"]
        return EzdisData(account=account, chargers=chargers)
