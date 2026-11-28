"""Sensors for Longwire."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfInformation, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .api import LongwireSummary
from .coordinator import LongwireConfigEntry, LongwireCoordinator
from .entity import LongwireEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LongwireSensorDescription(SensorEntityDescription):
    """Describes a Longwire sensor and how to read it from the summary."""

    value_fn: Callable[[LongwireSummary], StateType | datetime]
    attributes_fn: Callable[[LongwireSummary], dict[str, Any]] | None = None


def _next_attributes(summary: LongwireSummary) -> dict[str, Any]:
    if summary.next_recording is None:
        return {}
    return {"title": summary.next_recording.title, "channel": summary.next_recording.channel}


SENSORS: tuple[LongwireSensorDescription, ...] = (
    LongwireSensorDescription(
        key="recordings_in_progress",
        translation_key="recordings_in_progress",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda summary: len(summary.recording_now),
    ),
    LongwireSensorDescription(
        key="next_recording",
        translation_key="next_recording",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda summary: (
            summary.next_recording.starts_at if summary.next_recording else None
        ),
        attributes_fn=_next_attributes,
    ),
    LongwireSensorDescription(
        key="disk_free",
        translation_key="disk_free",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda summary: summary.disk.free_bytes,
    ),
    LongwireSensorDescription(
        key="hours_left",
        translation_key="hours_left",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda summary: summary.disk.hours_left,
    ),
    LongwireSensorDescription(
        key="tuners_in_use",
        translation_key="tuners_in_use",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda summary: summary.tuners.in_use,
        attributes_fn=lambda summary: {"total": summary.tuners.total},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LongwireConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Longwire sensors."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(LongwireSensor(coordinator, description) for description in SENSORS)


class LongwireSensor(LongwireEntity, SensorEntity):
    """A sensor read from the Longwire summary."""

    entity_description: LongwireSensorDescription

    def __init__(
        self, coordinator: LongwireCoordinator, description: LongwireSensorDescription
    ) -> None:
        """Set up the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> StateType | datetime:
        """Return the value from the latest summary."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes, if the sensor has any."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)
