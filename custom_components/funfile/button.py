"""Buttons for FunFile: update the IP now, or just read the list."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import FunFileError
from .const import DOMAIN
from .coordinator import FunFileConfigEntry, FunFileCoordinator
from .entity import FunFileEntity

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class FunFileButtonDescription(ButtonEntityDescription):
    press_fn: Callable[[FunFileCoordinator], Awaitable[None]]


BUTTONS = (
    FunFileButtonDescription(key="update_ip", press_fn=lambda c: c.async_push_now()),
    FunFileButtonDescription(key="refresh_list", press_fn=lambda c: c.async_refresh_list_now()),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FunFileConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(FunFileButton(entry.runtime_data, desc) for desc in BUTTONS)


class FunFileButton(FunFileEntity, ButtonEntity):
    entity_description: FunFileButtonDescription

    def __init__(self, coordinator: FunFileCoordinator, description: FunFileButtonDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        try:
            await self.entity_description.press_fn(self.coordinator)
        except FunFileError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
