"""Tests for the integration's security protections."""

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.config_entries import ConfigEntryState

from custom_components.funfile.api import parse_public_ips
from custom_components.funfile.const import DOMAIN, IPV4_SERVICES

from .test_integration import funfile_reads, setup_entry


def test_only_public_ips_accepted() -> None:
    ips, rejected = parse_public_ips(
        "81.2.69.10, 10.0.0.1, 192.168.1.1, 127.0.0.1, 100.64.1.1, 169.254.1.1, "
        "203.0.113.5, 224.0.0.1, 0.0.0.0, ::1, fe80::1, ::ffff:10.0.0.1, fd00::1, "
        "not-an-ip, 2a00:1450:4009::1"
    )
    assert ips == ["81.2.69.10", "2a00:1450:4009::1"]
    assert len(rejected) == 13


async def test_one_lying_lookup_service_is_outvoted(hass: HomeAssistant, funfile) -> None:
    funfile.lookup_overrides[IPV4_SERVICES[0]] = "94.142.241.66"  # attacker's IP
    await setup_entry(hass)
    assert "94.142.241.66" not in funfile.ips
    assert "81.2.69.10" in funfile.ips


async def test_lookup_services_that_disagree_change_nothing(hass: HomeAssistant, funfile) -> None:
    for n, url in enumerate(IPV4_SERVICES):
        funfile.lookup_overrides[url] = f"81.2.69.{100 + n}"
    entry = await setup_entry(hass, expect_ok=False)
    assert funfile.posts == []  # nothing written to FunFile
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_non_admin_cannot_change_the_list(
    hass: HomeAssistant, funfile, hass_read_only_user
) -> None:
    await setup_entry(hass)
    before = list(funfile.ips)
    for action in ("add_ips", "remove_ips", "replace_ips"):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN, action, {"ips": "94.142.241.66"}, blocking=True,
                context=Context(user_id=hass_read_only_user.id),
            )
    assert funfile.ips == before

    # Admins and automations (no user) still can.
    await hass.services.async_call(DOMAIN, "add_ips", {"ips": "94.142.241.66"}, blocking=True)
    assert "94.142.241.66" in funfile.ips


async def test_too_many_ips_rejected(hass: HomeAssistant, funfile) -> None:
    await setup_entry(hass)
    many = ", ".join(f"81.2.70.{n}" for n in range(1, 30))
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "add_ips", {"ips": many}, blocking=True)
    assert "81.2.70.1" not in funfile.ips


async def test_entity_with_many_ips_rejected(hass: HomeAssistant, funfile) -> None:
    hass.states.async_set("sensor.wan_ip", ", ".join(f"81.2.70.{n}" for n in range(1, 10)))
    entry = await setup_entry(hass, expect_ok=False, ip_source="entity", ip_entity="sensor.wan_ip")
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert funfile.posts == []


async def test_rate_limit_protects_funfile(hass: HomeAssistant, funfile) -> None:
    await setup_entry(hass)
    reads = funfile_reads(funfile)
    with pytest.raises(HomeAssistantError, match="try again shortly"):
        for _ in range(30):
            await hass.services.async_call(DOMAIN, "refresh_list", {}, blocking=True)
    assert funfile_reads(funfile) - reads < 20


async def test_redirects_are_not_followed(hass: HomeAssistant, funfile, aioclient_mock) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        "https://www.funfile.org/api/v1/seedbox-ips",
        status=302, headers={"Location": "https://evil.example/steal"},
    )
    for url in IPV4_SERVICES:
        aioclient_mock.get(url, text="81.2.69.10")
    entry = await setup_entry(hass, expect_ok=False)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not any("evil.example" in str(call[1]) for call in aioclient_mock.mock_calls)


async def test_stored_ips_are_validated(hass: HomeAssistant, funfile, hass_storage) -> None:
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.funfile.const import DEFAULT_OPTIONS

    from .test_integration import DATA

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="key123", data=DATA, options=DEFAULT_OPTIONS,
        entry_id="stored",
    )
    hass_storage[f"{DOMAIN}.stored"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{DOMAIN}.stored",
        "data": {
            # Private, malformed and non-string values must not be trusted.
            "managed_ips": ["10.0.0.1", "81.2.69.10\n", "not-an-ip", {"x": 1}],
            "last_change": "garbage",
            "seedbox_ips": ["81.2.69.10", "94.142.241.7\x1b[31m\nforged log line", "\u202e"],
            "listed_at": dt_util.utcnow().isoformat(),
        },
    }
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.data.managed_ips == ["81.2.69.10"]
    assert coordinator.data.seedbox_ips == ["81.2.69.10", "94.142.241.7[31mforged log line"]
    assert coordinator.data.last_change is None


async def test_stored_data_of_wrong_shape_is_ignored(
    hass: HomeAssistant, funfile, hass_storage
) -> None:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.funfile.const import DEFAULT_OPTIONS

    from .test_integration import DATA

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="key123", data=DATA, options=DEFAULT_OPTIONS,
        entry_id="stored",
    )
    hass_storage[f"{DOMAIN}.stored"] = {
        "version": 1, "minor_version": 1, "key": f"{DOMAIN}.stored",
        "data": {"managed_ips": "81.2.69.10", "seedbox_ips": "oops", "last_change": 5},
    }
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # Nothing usable was stored, so the list is read and the IP added as on a first run.
    assert "81.2.69.10" in funfile.ips


def test_list_entries_are_cleaned() -> None:
    from custom_components.funfile.api import clean_list_entries

    assert clean_list_entries(
        ["81.2.69.10", " 81.2.69.11\r\n", "a\x00b\x07c", "\u202e\u200b", "x" * 100, 42, ""]
    ) == ["81.2.69.10", "81.2.69.11", "abc", "x" * 64, "42"]


async def test_control_characters_stripped_from_funfile_list(
    hass: HomeAssistant, funfile
) -> None:
    funfile.ips = ["94.142.241.7\x1b[2J\nINFO fake entry", "\u202e01.96.2.18"]
    entry = await setup_entry(hass)
    seedbox = entry.runtime_data.data.seedbox_ips
    assert "94.142.241.7[2JINFO fake entry" in seedbox
    assert "01.96.2.18" in seedbox
    assert all(ch.isprintable() for ip in seedbox for ch in ip)
