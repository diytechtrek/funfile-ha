"""Tests for the FunFile integration, run inside Home Assistant."""

from datetime import timedelta

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.funfile.const import DEFAULT_OPTIONS, DOMAIN

from .conftest import SECRET

DATA = {"api_key": "key123", "secret": SECRET}


async def setup_entry(hass: HomeAssistant, expect_ok: bool = True, **options) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="FunFile", unique_id="key123", data=DATA,
        options={**DEFAULT_OPTIONS, **options},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id) is expect_ok
    await hass.async_block_till_done()
    return entry


async def test_config_flow(hass: HomeAssistant, funfile) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    funfile.status = 401
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["errors"] == {"base": "invalid_auth"}

    funfile.status = 500
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    assert result["errors"] == {"base": "cannot_connect"}

    funfile.status = 200
    result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == DATA
    assert result["options"]["update_mode"] == "add"


async def test_adds_ip_and_follows_changes(hass: HomeAssistant, funfile) -> None:
    events = async_capture_events(hass, "funfile_ip_updated")
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED

    assert funfile.ips == ["94.142.241.7", "81.2.69.10"]
    assert hass.states.get("sensor.funfile_public_ip").state == "81.2.69.10"
    assert hass.states.get("sensor.funfile_seedbox_ips").state == "2"
    assert hass.states.get("binary_sensor.funfile_public_ip_registered").state == "on"
    assert hass.states.get("sensor.funfile_last_ip_change").state not in ("unknown", "unavailable")
    assert len(events) == 1

    # Nothing changed: no further writes.
    posts = len(funfile.posts)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=11))
    await hass.async_block_till_done()
    assert len(funfile.posts) == posts

    # The IP changes: new one added, old one removed, the user's own IP left alone.
    funfile.public_ip = "81.2.69.20"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=22))
    await hass.async_block_till_done()
    assert funfile.ips == ["94.142.241.7", "81.2.69.20"]
    assert events[-1].data["old_ips"] == ["81.2.69.10"]
    assert events[-1].data["new_ips"] == ["81.2.69.20"]
    funfile.check_signatures()


async def test_replace_mode_with_keep_ips(hass: HomeAssistant, funfile) -> None:
    await setup_entry(hass, update_mode="replace", keep_ips="81.2.69.99")
    assert funfile.ips == ["81.2.69.10", "81.2.69.99"]


async def test_check_only_mode_and_button(hass: HomeAssistant, funfile) -> None:
    await setup_entry(hass, auto_update=False)
    assert funfile.posts == []
    assert hass.states.get("binary_sensor.funfile_public_ip_registered").state == "off"

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.funfile_update_ip_now"}, blocking=True
    )
    assert "81.2.69.10" in funfile.ips
    assert hass.states.get("binary_sensor.funfile_public_ip_registered").state == "on"


async def test_entity_source(hass: HomeAssistant, funfile) -> None:
    hass.states.async_set("sensor.wan_ip", "81.2.69.50")
    await setup_entry(hass, ip_source="entity", ip_entity="sensor.wan_ip")
    assert "81.2.69.50" in funfile.ips

    # A change of the watched entity triggers an update straight away.
    hass.states.async_set("sensor.wan_ip", "81.2.69.51")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=15))
    await hass.async_block_till_done()
    assert "81.2.69.51" in funfile.ips
    assert "81.2.69.50" not in funfile.ips


async def test_actions(hass: HomeAssistant, funfile) -> None:
    await setup_entry(hass)
    await hass.services.async_call(DOMAIN, "add_ips", {"ips": "81.2.69.77, 81.2.69.78"}, blocking=True)
    assert {"81.2.69.77", "81.2.69.78"} <= set(funfile.ips)
    assert hass.states.get("sensor.funfile_seedbox_ips").state == "4"

    await hass.services.async_call(DOMAIN, "remove_ips", {"ips": "81.2.69.77"}, blocking=True)
    assert "81.2.69.77" not in funfile.ips

    await hass.services.async_call(DOMAIN, "replace_ips", {"ips": ["81.2.69.10"]}, blocking=True)
    assert funfile.ips == ["81.2.69.10"]

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "add_ips", {"ips": "192.168.1.5"}, blocking=True)

    # Removed on the website: "update now" puts it straight back.
    funfile.ips = []
    await hass.services.async_call(DOMAIN, "update_ip", {}, blocking=True)
    assert funfile.ips == ["81.2.69.10"]
    assert hass.states.get("binary_sensor.funfile_public_ip_registered").state == "on"


async def test_bad_credentials_start_reauth(hass: HomeAssistant, funfile) -> None:
    funfile.status = 401
    entry = MockConfigEntry(domain=DOMAIN, unique_id="key123", data=DATA, options=DEFAULT_OPTIONS)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]

    funfile.status = 200
    result = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], DATA)
    assert result["reason"] == "reauth_successful"


async def test_options_flow(hass: HomeAssistant, funfile) -> None:
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    bad = {**DEFAULT_OPTIONS, "keep_ips": "10.0.0.1", "ip_source": "entity"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], bad)
    assert result["errors"] == {"keep_ips": "invalid_keep_ips", "ip_entity": "entity_required"}

    good = {**DEFAULT_OPTIONS, "update_mode": "replace", "check_interval": 30}
    result = await hass.config_entries.options.async_configure(result["flow_id"], good)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["update_mode"] == "replace"
    assert entry.runtime_data.update_interval == timedelta(minutes=30)  # reloaded


def funfile_reads(funfile) -> int:
    return sum(
        1 for method, url, *_ in funfile.mock.mock_calls
        if method.upper() == "GET" and str(url).startswith("https://www.funfile.org")
    )


async def test_list_refresh_never(hass: HomeAssistant, funfile, freezer) -> None:
    entry = await setup_entry(hass, list_refresh="0")
    after_setup = funfile_reads(funfile)

    # A day of checks with the same IP: FunFile is not contacted at all.
    for _ in range(6 * 24):
        freezer.tick(timedelta(minutes=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert funfile_reads(funfile) == after_setup

    # A restart uses the remembered list instead of reading it again.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert funfile_reads(funfile) == after_setup
    assert hass.states.get("sensor.funfile_seedbox_ips").state == "2"

    # An IP change still updates FunFile.
    funfile.public_ip = "81.2.69.20"
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert "81.2.69.20" in funfile.ips


async def test_list_refresh_hourly(hass: HomeAssistant, funfile, freezer) -> None:
    await setup_entry(hass, list_refresh="1")
    after_setup = funfile_reads(funfile)

    for _ in range(5):  # 50 minutes of checks
        freezer.tick(timedelta(minutes=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert funfile_reads(funfile) == after_setup

    # Edited on the website: noticed at the next hourly read.
    funfile.ips.append("81.2.69.88")
    for _ in range(2):  # past the hour
        freezer.tick(timedelta(minutes=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert funfile_reads(funfile) == after_setup + 1
    assert hass.states.get("sensor.funfile_seedbox_ips").state == "3"


async def test_refresh_list_only_reads(hass: HomeAssistant, funfile) -> None:
    await setup_entry(hass, list_refresh="0")
    reads = funfile_reads(funfile)
    posts = len(funfile.posts)

    # Edited on the website; not noticed yet with "Never".
    funfile.ips.append("81.2.69.88")
    assert hass.states.get("sensor.funfile_seedbox_ips").state == "2"

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.funfile_refresh_list"}, blocking=True
    )
    assert hass.states.get("sensor.funfile_seedbox_ips").state == "3"
    assert funfile_reads(funfile) == reads + 1

    funfile.ips.remove("81.2.69.88")
    await hass.services.async_call(DOMAIN, "refresh_list", {}, blocking=True)
    assert hass.states.get("sensor.funfile_seedbox_ips").state == "2"
    assert funfile_reads(funfile) == reads + 2
    assert len(funfile.posts) == posts  # nothing was written


async def test_refresh_list_bad_credentials(hass: HomeAssistant, funfile) -> None:
    from homeassistant.exceptions import HomeAssistantError

    await setup_entry(hass)
    funfile.status = 401
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "refresh_list", {}, blocking=True)
    await hass.async_block_till_done()
    assert [f["context"]["source"] for f in hass.config_entries.flow.async_progress()] == ["reauth"]


async def test_refused_ip_is_not_retried_every_check(
    hass: HomeAssistant, funfile, freezer, caplog
) -> None:
    # FunFile accepts the request but keeps the list as it is, e.g. because it is full.
    funfile.refuse_add = True
    await setup_entry(hass)
    assert funfile.posts == [("add", ["81.2.69.10"])]
    assert "81.2.69.10" not in funfile.ips

    # Within the hour after our own push: no read, add and read on every check.
    reads = funfile_reads(funfile)
    for _ in range(5):  # 50 minutes of checks
        freezer.tick(timedelta(minutes=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert len(funfile.posts) == 1
    assert funfile_reads(funfile) == reads
    assert "not retrying" in caplog.text

    # Once the hold is over it tries once more, then holds again.
    freezer.tick(timedelta(minutes=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(funfile.posts) == 2
    for _ in range(5):
        freezer.tick(timedelta(minutes=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert len(funfile.posts) == 2

    # The button always retries straight away.
    funfile.refuse_add = False
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.funfile_update_ip_now"}, blocking=True
    )
    assert "81.2.69.10" in funfile.ips
    assert len(funfile.posts) == 3


async def test_changed_ip_is_pushed_despite_hold(hass: HomeAssistant, funfile, freezer) -> None:
    await setup_entry(hass)
    funfile.public_ip = "81.2.69.20"
    freezer.tick(timedelta(minutes=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert "81.2.69.20" in funfile.ips


async def test_backs_off_while_funfile_fails(hass: HomeAssistant, funfile, freezer) -> None:
    entry = await setup_entry(hass)
    coordinator = entry.runtime_data
    assert coordinator.update_interval == timedelta(minutes=10)

    # FunFile is down while the IP changes, so every check needs FunFile.
    funfile.status = 500
    funfile.public_ip = "81.2.69.20"
    reads = funfile_reads(funfile)
    for n, expected in enumerate((20, 40, 60, 60, 60), start=1):
        freezer.tick(coordinator.update_interval)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert coordinator.update_interval == timedelta(minutes=expected)
        assert funfile_reads(funfile) == reads + n

    # Nothing is sent before the longer wait is over.
    freezer.tick(timedelta(minutes=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert funfile_reads(funfile) == reads + 5

    # FunFile is back: the IP is pushed and the normal interval returns.
    funfile.status = 200
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert "81.2.69.20" in funfile.ips
    assert coordinator.update_interval == timedelta(minutes=10)


async def test_backoff_never_shortens_a_long_interval(
    hass: HomeAssistant, funfile, freezer
) -> None:
    entry = await setup_entry(hass, check_interval=120)
    coordinator = entry.runtime_data
    funfile.status = 500
    funfile.public_ip = "81.2.69.20"
    freezer.tick(timedelta(minutes=121))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert coordinator.update_interval == timedelta(minutes=120)
