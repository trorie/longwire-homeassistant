"""Binary sensor: is Longwire recording right now?"""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import LongwireConfigEntry, LongwireCoordinator
from .entity import LongwireEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LongwireConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the recording binary sensor."""
    async_add_entities([LongwireRecordingSensor(entry.runtime_data.coordinator)])


class LongwireRecordingSensor(LongwireEntity, BinarySensorEntity):
    """On while at least one recording is running."""

    _attr_translation_key = "recording"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator: LongwireCoordinator) -> None:
        """Set up the sensor."""
        super().__init__(coordinator, "recording")

    @property
    def is_on(self) -> bool:
        """Return True when something is recording."""
        return bool(self.coordinator.data.recording_now)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """List the titles that are recording."""
        return {"titles": [item.title for item in self.coordinator.data.recording_now]}
