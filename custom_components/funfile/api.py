"""FunFile API client and public IP helpers.

The request signing follows the FunFile API CLI
(https://github.com/FunFile-FF/funfile_api), licensed GPL-3.0.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import re
import time
import unicodedata
from urllib.parse import urlparse

import aiohttp

from .const import (
    ALLOWED_HOSTS,
    BASE_URL,
    LOOKUPS_THAT_MUST_AGREE,
    RATE_LIMIT_REQUESTS,
    RATE_LIMIT_WINDOW,
)

_LOGGER = logging.getLogger(__name__)
TIMEOUT = aiohttp.ClientTimeout(total=15)
MAX_LOOKUP_BYTES = 64          # an IP address is never longer than this
MAX_RESPONSE_BYTES = 256_000   # FunFile replies are small JSON documents


class FunFileError(Exception):
    """A FunFile request failed."""


class FunFileAuthError(FunFileError):
    """FunFile rejected the API key or secret."""


class FunFileRateLimitError(FunFileError):
    """Too many FunFile requests in a short time; refused locally."""


def validate_public_ip(value: str) -> str:
    """Return the normalised address, or raise ValueError if it is not public."""
    ip = ipaddress.ip_address(str(value).strip())
    # is_global also rejects private, loopback, link-local, reserved, carrier-grade
    # NAT and documentation ranges, including IPv4 addresses wrapped in IPv6.
    if not ip.is_global or ip.is_multicast:
        raise ValueError(f"{value} is not a public IP address")
    return str(ip)


def split_ips(value: str | list[str] | None) -> list[str]:
    """Split a comma/space separated string (or a list) into stripped parts."""
    if not value:
        return []
    parts = value if isinstance(value, list) else re.split(r"[,\s]+", str(value))
    return [str(part).strip() for part in parts if str(part).strip()]


def parse_public_ips(value: str | list[str] | None) -> tuple[list[str], list[str]]:
    """Return (valid public IPs without duplicates, rejected entries)."""
    valid: list[str] = []
    rejected: list[str] = []
    for part in split_ips(value):
        try:
            ip = validate_public_ip(part)
        except ValueError:
            rejected.append(part)
            continue
        if ip not in valid:
            valid.append(ip)
    return valid, rejected


MAX_ENTRY_LENGTH = 64


def clean_list_entries(entries: list) -> list[str]:
    """Make seedbox list entries safe to log and show.

    Removes control and format characters (newlines, escape codes, bidi overrides)
    so a list entry cannot forge log lines or disguise itself, caps the length and
    drops entries left empty.
    """
    cleaned: list[str] = []
    for entry in entries:
        text = "".join(
            ch for ch in str(entry) if not unicodedata.category(ch).startswith("C")
        ).strip()[:MAX_ENTRY_LENGTH]
        if text:
            cleaned.append(text)
    return cleaned


async def _lookup(session: aiohttp.ClientSession, url: str, version: int) -> str | None:
    try:
        async with session.get(
            url, timeout=aiohttp.ClientTimeout(total=10), allow_redirects=False
        ) as resp:
            resp.raise_for_status()
            raw = await resp.content.read(MAX_LOOKUP_BYTES + 1)
        if len(raw) > MAX_LOOKUP_BYTES:
            raise ValueError("reply too long")
        ip = validate_public_ip(raw.decode("ascii").strip())
        if ipaddress.ip_address(ip).version != version:
            raise ValueError(f"expected IPv{version}, got {ip}")
        return ip
    except (aiohttp.ClientError, TimeoutError, ValueError, UnicodeDecodeError) as err:
        _LOGGER.debug("IPv%s lookup via %s failed: %s", version, url, err)
        return None


async def detect_public_ip(
    session: aiohttp.ClientSession,
    services: tuple[str, ...],
    version: int,
    must_agree: int = LOOKUPS_THAT_MUST_AGREE,
) -> str | None:
    """Return this network's public IP once enough lookup services agree on it."""
    votes: dict[str, int] = {}
    for url in services:
        if (ip := await _lookup(session, url, version)) is None:
            continue
        votes[ip] = votes.get(ip, 0) + 1
        if votes[ip] >= must_agree:
            return ip
    if votes:
        _LOGGER.warning(
            "IPv%s lookup services did not agree on your public IP (%s); not using it",
            version,
            ", ".join(f"{ip} x{n}" for ip, n in votes.items()),
        )
    return None


class FunFileClient:
    """Signed client for the FunFile seedbox IP API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str,
        secret: str,
        base_url: str = BASE_URL,
    ) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
            raise ValueError(f"Refusing unapproved API URL: {base_url}")
        self._session = session
        self._api_key = api_key
        self._secret = secret
        self._endpoint = base_url.rstrip("/") + "/v1/seedbox-ips"
        self._recent: list[float] = []

    def _check_rate_limit(self) -> None:
        """Refuse to send more than RATE_LIMIT_REQUESTS per RATE_LIMIT_WINDOW seconds.

        Protects FunFile (and your account) from a looping automation, a button
        pressed over and over, or a bug.
        """
        now = time.monotonic()
        self._recent = [t for t in self._recent if now - t < RATE_LIMIT_WINDOW]
        if len(self._recent) >= RATE_LIMIT_REQUESTS:
            raise FunFileRateLimitError(
                f"More than {RATE_LIMIT_REQUESTS} FunFile requests in "
                f"{RATE_LIMIT_WINDOW} seconds; try again shortly"
            )
        self._recent.append(now)

    def sign(self, timestamp: str, body: str | None = None) -> str:
        """HMAC-SHA256 of timestamp (+ body for POST)."""
        payload = str(timestamp) + (body or "")
        return hmac.new(
            self._secret.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()

    async def _request(self, method: str, path: str = "", body: dict | None = None) -> dict:
        self._check_rate_limit()
        timestamp = str(int(time.time()))
        body_str = json.dumps(body) if body is not None else None  # sign what is sent
        headers = {
            "X-API-Key": self._api_key,
            "X-Timestamp": timestamp,
            "X-Signature": self.sign(timestamp, body_str),
            "Content-Type": "application/json",
        }
        try:
            async with self._session.request(
                method,
                self._endpoint + path,
                headers=headers,
                data=body_str.encode() if body_str is not None else None,
                timeout=TIMEOUT,
                # Never follow a redirect: the signed headers must only go to FunFile.
                allow_redirects=False,
            ) as resp:
                raw = await resp.content.read(MAX_RESPONSE_BYTES + 1)
                status = resp.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise FunFileError(f"Could not reach FunFile: {err}") from err

        if len(raw) > MAX_RESPONSE_BYTES:
            raise FunFileError("FunFile reply was unexpectedly large")
        text = raw.decode("utf-8", errors="replace")
        try:
            data = json.loads(text) if text else {}
        except ValueError:
            data = {"response_text": text[:300]}
        if status in (401, 403):
            raise FunFileAuthError(f"FunFile rejected the credentials (HTTP {status})")
        if not 200 <= status < 300:
            raise FunFileError(f"FunFile returned HTTP {status}: {json.dumps(data)[:300]}")
        _LOGGER.debug("%s %s -> %s %s", method, path or "/", status, data)
        return data if isinstance(data, dict) else {"response": data}

    async def async_list(self) -> list[str]:
        """Return the seedbox IPs on the account."""
        data = await self._request("GET")
        ips = data.get("seedbox_ips", [])
        if not isinstance(ips, list):
            raise FunFileError("FunFile returned an unexpected seedbox list")
        return clean_list_entries(ips)

    async def async_add(self, ips: list[str]) -> dict:
        return await self._request("POST", "/add", {"seedbox_ips": ips})

    async def async_remove(self, ips: list[str]) -> dict:
        return await self._request("POST", "/remove", {"seedbox_ips": ips})

    async def async_replace(self, ips: list[str]) -> dict:
        return await self._request("POST", "/replace", {"seedbox_ips": ips})
