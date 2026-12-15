"""Binary sensor for FunFile: is the current public IP on the list?"""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FunFileConfigEntry
from .entity import FunFileEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FunFileConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([FunFileRegisteredSensor(entry.runtime_data, "ip_registered")])


class FunFileRegisteredSensor(FunFileEntity, BinarySensorEntity):
    """On when every current public IP is on the FunFile seedbox list."""

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.in_sync
