"""Sensors for FunFile."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FunFileConfigEntry, FunFileData
from .entity import FunFileEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class FunFileSensorDescription(SensorEntityDescription):
    value_fn: Callable[[FunFileData], str | int | datetime | None]
    attrs_fn: Callable[[FunFileData], dict[str, Any]] = lambda _: {}


SENSORS = (
    FunFileSensorDescription(
        key="public_ip",
        value_fn=lambda d: d.public_ips[0] if d.public_ips else None,
        attrs_fn=lambda d: {"ip_addresses": d.public_ips},
    ),
    FunFileSensorDescription(
        key="seedbox_ips",
        value_fn=lambda d: len(d.seedbox_ips),
        attrs_fn=lambda d: {
            "ip_addresses": d.seedbox_ips,
            "managed_ips": d.managed_ips,
            "keep_ips": d.keep_ips,
        },
    ),
    FunFileSensorDescription(
        key="last_ip_change",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: d.last_change,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FunFileConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(FunFileSensor(coordinator, desc) for desc in SENSORS)


class FunFileSensor(FunFileEntity, SensorEntity):
    entity_description: FunFileSensorDescription

    def __init__(self, coordinator, description: FunFileSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self):
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.entity_description.attrs_fn(self.coordinator.data)
