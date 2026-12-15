"""Fixtures for FunFile tests."""

import hashlib
import hmac
import json

import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

from custom_components.funfile.const import IPV4_SERVICES

pytest_plugins = "pytest_homeassistant_custom_component"

API = "https://www.funfile.org/api/v1/seedbox-ips"
SECRET = "s3cret"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


class FakeFunFile:
    """A stateful stand-in for FunFile and the IP lookup services."""

    def __init__(self, aioclient_mock):
        self.mock = aioclient_mock
        self.ips = ["94.142.241.7"]
        self.public_ip = "81.2.69.10"
        self.status = 200
        self.refuse_add = False  # accept "add" but keep the list as it is (e.g. full)
        self.posts = []
        aioclient_mock.get(API, side_effect=self._handle)
        for path in ("add", "remove", "replace"):
            aioclient_mock.post(f"{API}/{path}", side_effect=self._handle)
        # Per-service overrides, e.g. to make one lookup service lie.
        self.lookup_overrides = {}
        for url in IPV4_SERVICES:
            aioclient_mock.get(url, side_effect=self._ip)

    async def _ip(self, method, url, data):
        ip = self.lookup_overrides.get(str(url), self.public_ip)
        return AiohttpClientMockResponse(method, url, text=ip + "\n")

    async def _handle(self, method, url, data):
        if self.status != 200:
            return AiohttpClientMockResponse(method, url, status=self.status, json={"error": "no"})
        path = str(url).removeprefix(API).lstrip("/")
        if method.upper() == "POST":
            ips = json.loads(data)["seedbox_ips"]
            self.posts.append((path, ips))
            if path == "add" and self.refuse_add:
                pass
            elif path == "add":
                self.ips += [ip for ip in ips if ip not in self.ips]
            elif path == "remove":
                self.ips = [ip for ip in self.ips if ip not in ips]
            elif path == "replace":
                self.ips = list(ips)
        return AiohttpClientMockResponse(method, url, json={"seedbox_ips": self.ips})

    def check_signatures(self):
        """Every FunFile request carries a valid HMAC of timestamp + body."""
        checked = 0
        for method, url, data, headers in self.mock.mock_calls:
            if not str(url).startswith(API):
                continue
            body = data.decode() if isinstance(data, bytes) else (data or "")
            expected = hmac.new(
                SECRET.encode(), (headers["X-Timestamp"] + body).encode(), hashlib.sha256
            ).hexdigest()
            assert headers["X-Signature"] == expected
            assert headers["X-API-Key"] == "key123"
            checked += 1
        assert checked


@pytest.fixture
def funfile(aioclient_mock):
    return FakeFunFile(aioclient_mock)
