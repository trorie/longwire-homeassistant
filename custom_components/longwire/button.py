"""Button: ask Longwire for fresh numbers now."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import LongwireConfigEntry, LongwireCoordinator
from .entity import LongwireEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LongwireConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the refresh button."""
    async_add_entities([LongwireRefreshButton(entry.runtime_data.coordinator)])


class LongwireRefreshButton(LongwireEntity, ButtonEntity):
    """Refreshes the summary on demand."""

    _attr_translation_key = "refresh"

    def __init__(self, coordinator: LongwireCoordinator) -> None:
        """Set up the button."""
        super().__init__(coordinator, "refresh")

    async def async_press(self) -> None:
        """Read the summary again, right now."""
        await self.coordinator.async_refresh()
