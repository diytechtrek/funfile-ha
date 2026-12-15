"""Actions for FunFile."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
import voluptuous as vol

from .api import FunFileError, parse_public_ips
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_IPS,
    DOMAIN,
    MAX_IPS_PER_ACTION,
    SERVICE_ADD_IPS,
    SERVICE_REFRESH_LIST,
    SERVICE_REMOVE_IPS,
    SERVICE_REPLACE_IPS,
    SERVICE_UPDATE_IP,
)
from .coordinator import FunFileCoordinator

ENTRY_SCHEMA = {vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string}
UPDATE_SCHEMA = vol.Schema(ENTRY_SCHEMA)
IPS_SCHEMA = vol.Schema(
    {**ENTRY_SCHEMA, vol.Required(ATTR_IPS): vol.Any(cv.string, [cv.string])}
)
MANUAL_ACTIONS = {
    SERVICE_ADD_IPS: "add",
    SERVICE_REMOVE_IPS: "remove",
    SERVICE_REPLACE_IPS: "replace",
}


def _coordinators(hass: HomeAssistant, call: ServiceCall) -> list[FunFileCoordinator]:
    if entry_id := call.data.get(ATTR_CONFIG_ENTRY_ID):
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="entry_not_loaded"
            )
        return [entry.runtime_data]
    coordinators = [
        entry.runtime_data
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
    ]
    if not coordinators:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
    return coordinators


def _failed(err: Exception) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="update_failed",
        translation_placeholders={"error": str(err)},
    )


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the FunFile actions."""

    async def update_ip(call: ServiceCall) -> None:
        for coordinator in _coordinators(hass, call):
            try:
                await coordinator.async_push_now()
            except FunFileError as err:
                raise _failed(err) from err

    async def refresh_list(call: ServiceCall) -> None:
        for coordinator in _coordinators(hass, call):
            try:
                await coordinator.async_refresh_list_now()
            except FunFileError as err:
                raise _failed(err) from err

    async def manual(call: ServiceCall) -> None:
        ips, rejected = parse_public_ips(call.data[ATTR_IPS])
        if rejected or not ips:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_ips",
                translation_placeholders={"ips": ", ".join(rejected[:5]) or "(none)"},
            )
        if len(ips) > MAX_IPS_PER_ACTION:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="too_many_ips",
                translation_placeholders={"max": str(MAX_IPS_PER_ACTION)},
            )
        for coordinator in _coordinators(hass, call):
            try:
                await coordinator.async_manual(MANUAL_ACTIONS[call.service], ips)
            except FunFileError as err:
                raise _failed(err) from err

    hass.services.async_register(DOMAIN, SERVICE_UPDATE_IP, update_ip, schema=UPDATE_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_REFRESH_LIST, refresh_list, schema=UPDATE_SCHEMA
    )
    # Changing the list by hand is limited to administrators (automations and
    # scripts still work): other Home Assistant users must not be able to put
    # their own IP on your FunFile account.
    for service in MANUAL_ACTIONS:
        async_register_admin_service(hass, DOMAIN, service, manual, schema=IPS_SCHEMA)
