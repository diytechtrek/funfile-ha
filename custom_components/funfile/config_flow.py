"""Config flow for FunFile."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import FunFileAuthError, FunFileClient, FunFileError, parse_public_ips
from .const import (
    CONF_AUTO_UPDATE,
    CONF_CHECK_INTERVAL,
    CONF_INCLUDE_IPV6,
    CONF_IP_ENTITY,
    CONF_IP_SOURCE,
    CONF_KEEP_IPS,
    CONF_LIST_REFRESH,
    CONF_REMOVE_PREVIOUS,
    CONF_SECRET,
    CONF_UPDATE_MODE,
    DEFAULT_OPTIONS,
    DOMAIN,
    LIST_REFRESH_CHOICES,
    MODE_ADD,
    MODE_REPLACE,
    SOURCE_AUTO,
    SOURCE_ENTITY,
)

_LOGGER = logging.getLogger(__name__)

CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): TextSelector(),
        vol.Required(CONF_SECRET): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_AUTO_UPDATE): BooleanSelector(),
        vol.Required(CONF_UPDATE_MODE): SelectSelector(
            SelectSelectorConfig(
                options=[MODE_ADD, MODE_REPLACE],
                translation_key=CONF_UPDATE_MODE,
                mode=SelectSelectorMode.LIST,
            )
        ),
        vol.Required(CONF_REMOVE_PREVIOUS): BooleanSelector(),
        vol.Optional(CONF_KEEP_IPS): TextSelector(),
        vol.Required(CONF_IP_SOURCE): SelectSelector(
            SelectSelectorConfig(
                options=[SOURCE_AUTO, SOURCE_ENTITY],
                translation_key=CONF_IP_SOURCE,
                mode=SelectSelectorMode.LIST,
            )
        ),
        vol.Optional(CONF_IP_ENTITY): EntitySelector(
            # Sensors only: input_text and text entities can be changed by any
            # Home Assistant user, who could then set your FunFile IP.
            EntitySelectorConfig(domain="sensor")
        ),
        vol.Required(CONF_INCLUDE_IPV6): BooleanSelector(),
        vol.Required(CONF_CHECK_INTERVAL): NumberSelector(
            NumberSelectorConfig(
                min=1, max=1440, step=1, mode=NumberSelectorMode.BOX,
                unit_of_measurement="min",
            )
        ),
        vol.Required(CONF_LIST_REFRESH): SelectSelector(
            SelectSelectorConfig(
                options=LIST_REFRESH_CHOICES,
                translation_key=CONF_LIST_REFRESH,
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
    }
)


def _account_id(api_key: str) -> str:
    """Identify the account without storing the API key as the entry's ID."""
    return hashlib.sha256(api_key.encode()).hexdigest()[:32]


async def _async_check_credentials(
    hass: HomeAssistant, api_key: str, secret: str
) -> dict[str, str]:
    client = FunFileClient(async_get_clientsession(hass), api_key, secret)
    try:
        await client.async_list()
    except FunFileAuthError:
        return {"base": "invalid_auth"}
    except FunFileError:
        return {"base": "cannot_connect"}
    except Exception:
        _LOGGER.exception("Unexpected error checking FunFile credentials")
        return {"base": "unknown"}
    return {}


class FunFileConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up FunFile with an API key and secret."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            secret = user_input[CONF_SECRET].strip()
            await self.async_set_unique_id(_account_id(api_key))
            self._abort_if_unique_id_configured()
            errors = await _async_check_credentials(self.hass, api_key, secret)
            if not errors:
                return self.async_create_entry(
                    title="FunFile",
                    data={CONF_API_KEY: api_key, CONF_SECRET: secret},
                    options=dict(DEFAULT_OPTIONS),
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(CREDENTIALS_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            secret = user_input[CONF_SECRET].strip()
            errors = await _async_check_credentials(self.hass, api_key, secret)
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=_account_id(api_key),
                    data_updates={CONF_API_KEY: api_key, CONF_SECRET: secret},
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA, user_input or {CONF_API_KEY: entry.data[CONF_API_KEY]}
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> FunFileOptionsFlow:
        return FunFileOptionsFlow()


class FunFileOptionsFlow(OptionsFlowWithReload):
    """Change how and when the IP is updated."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            _, rejected = parse_public_ips(user_input.get(CONF_KEEP_IPS, ""))
            if rejected:
                errors[CONF_KEEP_IPS] = "invalid_keep_ips"
            if user_input[CONF_IP_SOURCE] == SOURCE_ENTITY and not user_input.get(
                CONF_IP_ENTITY
            ):
                errors[CONF_IP_ENTITY] = "entity_required"
            if not errors:
                user_input[CONF_CHECK_INTERVAL] = int(user_input[CONF_CHECK_INTERVAL])
                return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA,
                user_input or {**DEFAULT_OPTIONS, **self.config_entry.options},
            ),
            errors=errors,
        )
