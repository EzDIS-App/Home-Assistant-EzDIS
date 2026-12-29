"""Small async client for the EzDIS charger API (live data and the home meter)."""

from __future__ import annotations

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
import ipaddress
import re
from typing import Any, Final
from urllib.parse import SplitResult, urlsplit

import aiohttp

from .const import LIVE_PATH, SITE_METER_PATH

TIMEOUT: Final = aiohttp.ClientTimeout(total=20)


class EzdisError(Exception):
    """Base error."""


class EzdisAuthError(EzdisError):
    """The token is missing or revoked (401), or its user lost the permission (403 with reason «forbidden»)."""


class EzdisAccountError(EzdisError):
    """The account address does not exist (404)."""


class EzdisConnectionError(EzdisError):
    """The service could not be reached or answered with an error (429, 5xx, timeout).

    503 is also the answer when the live API is switched off on the server: wait (Retry-After), never ask for a token.
    """

    def __init__(
        self, message: str, retry_after: float | None = None, *, backoff: bool = True
    ) -> None:
        """Keep how long to wait (Retry-After) and whether to back off."""
        super().__init__(message)
        self.retry_after = retry_after
        # False for answers that are not about load (a suspended account): no exponential backoff.
        self.backoff = backoff


class EzdisRejectedError(EzdisError):
    """The server refused the values (422): sending them again as they are does not help."""


class EzdisAccountUnavailableError(EzdisConnectionError):
    """403 that is not about the token (for example, a suspended account): no new token is needed."""

    def __init__(self, message: str) -> None:
        """Never back off for a suspended account."""
        super().__init__(message, backoff=False)


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After in seconds or as an HTTP date."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _split_url(url: str) -> SplitResult | None:
    """Split a typed address; None when it is malformed («https://[::1», a port out of range)."""
    try:
        parts = urlsplit(url.strip())
        _ = parts.port  # Only checked when it is read.
    except ValueError:
        return None
    return parts


def is_secure_api_url(url: str) -> bool:
    """https://, or http:// only to localhost or a literal loopback/private IP address (a test server at home).

    A name like «nas.local» or «proxy-dev» can resolve anywhere, so plain http to it needs the explicit
    «accept unencrypted http» box (allows_plain_http).
    """
    parts = _split_url(url)
    if parts is None:
        return False
    if parts.scheme == "https" and parts.hostname:
        return True
    if parts.scheme != "http" or not parts.hostname:
        return False
    host = parts.hostname.lower()
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback


def allows_plain_http(url: str) -> bool:
    """With «accept unencrypted http» any http:// address with a host is allowed."""
    parts = _split_url(url)
    return parts is not None and parts.scheme == "http" and bool(parts.hostname)


def normalize_account(value: str) -> str:
    """«https://Empresa.ezdis.net/evChargers» → «empresa.ezdis.net»."""
    value = value.strip().lower()
    value = re.sub(r"^[a-z][a-z0-9+.-]*://", "", value)
    return value.split("/")[0].split("?")[0].split("#")[0].rstrip(".")


# Names of the platform itself on the brand domains: never an account (App\Support\ReservedSubdomains::PLATFORM).
# Kept on a few long lines: a test of the EzDIS backend reads this exact literal and compares it with its own list.
# fmt: off
RESERVED_LABELS = frozenset({
    "www", "api", "apidev", "apiprod", "apidis", "apidistribuidora", "apitest", "apiwhatsapp", "acceso", "ocpp",
    "charger", "gps", "traccar", "signature", "ws", "devices", "iclock", "mqtt", "sensors", "lora", "blog", "dev",
    "testing", "git", "gitea", "bolt", "passbolt", "mail", "smtp", "status", "docs", "static", "cdn", "ia", "iagw",
    "ai", "mcp",
})
# fmt: on
BRAND_SUBDOMAIN = re.compile(
    r"^([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)\.(?:ezdis|ezgym)\.net$"
)


def brand_site_url(account: str) -> str:
    """Return the brand's main site, where the API also answers with the account in the tenant-domain header."""
    if normalize_account(account).endswith("ezgym.net"):
        return "https://www.ezgym.net"
    return "https://www.ezdis.net"


def default_api_url(account: str) -> str:
    """Return the account's own subdomain when it is one of the brand, otherwise the main site."""
    account = normalize_account(account)
    match = BRAND_SUBDOMAIN.match(account)
    if match and match.group(1) not in RESERVED_LABELS:
        return f"https://{account}"
    return brand_site_url(account)


class _WrongHostError(Exception):
    """The account subdomain answered with HTML or 404 (not serving the API yet): retry on the main site."""


class EzdisApi:
    """Reads every charger of one account in a single request."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        account: str,
        token: str,
        api_url: str | None = None,
        language: str | None = None,
    ) -> None:
        """Prepare the client of one account."""
        self._session = session
        self.account = normalize_account(account)
        self._token = token.strip()
        self.api_url = (api_url or default_api_url(self.account)).rstrip("/")
        self._language = language
        # ETag of the last good answer: the server answers 304 when nothing changed.
        self._etag: str | None = None
        self._last: dict[str, Any] | None = None
        # Only for the default address (a configured API URL is respected as is): one retry on the main site if the
        # account subdomain does not serve the API.
        fallback = None if api_url else brand_site_url(self.account)
        self._fallback_url = fallback if fallback != self.api_url else None

    async def async_get_live(self) -> dict[str, Any]:
        """GET /api/integrations/ev-chargers/live (on the account subdomain, once more on the main site if needed)."""
        try:
            return await self._get_live(self._fallback_url is not None)
        except _WrongHostError:
            self.api_url, self._fallback_url = self._fallback_url or self.api_url, None
            return await self._get_live(False)

    async def _get_live(self, can_fall_back: bool) -> dict[str, Any]:
        """One request; with can_fall_back, an HTML or 404 answer means «try the main site»."""
        headers = {
            "Authorization": f"Bearer {self._token}",
            "tenant-domain": self.account,
            "Accept": "application/json",
        }
        if self._language:
            headers["Accept-Language"] = self._language
        if self._etag and self._last is not None:
            headers["If-None-Match"] = self._etag
        try:
            async with self._session.get(
                f"{self.api_url}{LIVE_PATH}", headers=headers, timeout=TIMEOUT
            ) as response:
                if response.status == 304 and self._last is not None:
                    return self._last
                if response.status == 401:
                    raise EzdisAuthError("HTTP 401")
                if response.status == 403:
                    # Only a 403 about the token asks for a new one; a suspended account answers without that reason.
                    if await self._reason(response) == "forbidden":
                        raise EzdisAuthError("HTTP 403")
                    raise EzdisAccountUnavailableError("HTTP 403")
                if response.status == 404:
                    if can_fall_back:
                        raise _WrongHostError
                    raise EzdisAccountError("account not found")
                if (
                    can_fall_back
                    and "html" in response.headers.get("Content-Type", "").lower()
                ):
                    raise _WrongHostError
                if response.status != 200:
                    raise EzdisConnectionError(
                        f"HTTP {response.status}",
                        retry_after=parse_retry_after(
                            response.headers.get("Retry-After")
                        ),
                    )
                data = await response.json(content_type=None)
                etag = response.headers.get("ETag")
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise EzdisConnectionError(str(err) or type(err).__name__) from err
        if not isinstance(data, dict) or not isinstance(data.get("chargers"), list):
            raise EzdisConnectionError("unexpected response")
        self._etag, self._last = etag, data
        return data

    async def async_post_site_meter(self, payload: dict[str, Any]) -> None:
        """POST /api/integrations/ev-chargers/site-meter: the last reading of the home meter (204)."""
        headers = {
            "Authorization": f"Bearer {self._token}",
            "tenant-domain": self.account,
            "Accept": "application/json",
        }
        try:
            async with self._session.post(
                f"{self.api_url}{SITE_METER_PATH}",
                json=payload,
                headers=headers,
                timeout=TIMEOUT,
            ) as response:
                if response.status in (200, 201, 202, 204):
                    return
                if response.status == 401:
                    raise EzdisAuthError("HTTP 401")
                if response.status == 403:
                    if await self._reason(response) == "forbidden":
                        raise EzdisAuthError("HTTP 403")
                    raise EzdisAccountUnavailableError("HTTP 403")
                if response.status == 404:
                    # A server without the home meter (older than the energy cost) or an account that is gone.
                    raise EzdisAccountError("HTTP 404")
                if response.status == 422:
                    raise EzdisRejectedError("HTTP 422")
                raise EzdisConnectionError(
                    f"HTTP {response.status}",
                    retry_after=parse_retry_after(response.headers.get("Retry-After")),
                )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise EzdisConnectionError(str(err) or type(err).__name__) from err

    @staticmethod
    async def _reason(response: aiohttp.ClientResponse) -> str | None:
        """Return the «reason» of an error body, if it is JSON."""
        try:
            body = await response.json(content_type=None)
        except (aiohttp.ClientError, ValueError):
            return None
        reason = body.get("reason") if isinstance(body, dict) else None
        return reason if isinstance(reason, str) else None
