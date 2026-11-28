"""Base entity for Longwire."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import LongwireCoordinator


class LongwireEntity(CoordinatorEntity[LongwireCoordinator]):
    """An entity that belongs to the one Longwire device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: LongwireCoordinator, key: str) -> None:
        """Attach the entity to the Longwire device."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="Future Maven",
            model=NAME,
            sw_version=coordinator.data.version,
            configuration_url=coordinator.client.base_url,
        )
