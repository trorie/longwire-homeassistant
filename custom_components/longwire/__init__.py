"""The Longwire integration: TV and DVR server status and controls."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import LongwireClient
from .const import CONF_API_TOKEN, DOMAIN, LOGGER
from .coordinator import LongwireConfigEntry, LongwireCoordinator, LongwireData
from .panel import (
    async_remove_panel,
    async_rename_panels,
    async_setup_panel_files,
    async_update_panel,
)
from .services import async_setup_services

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the service actions once, for every Longwire server."""
    async_setup_services(hass)
    await async_setup_panel_files(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: LongwireConfigEntry) -> bool:
    """Connect to Longwire and start the entities and the event stream."""
    client = LongwireClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data[CONF_API_TOKEN],
    )
    coordinator = LongwireCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    _adopt_server_id(hass, entry, coordinator.data.server_id)

    entry.runtime_data = LongwireData(client=client, coordinator=coordinator)
    entry.async_on_unload(coordinator.async_shutdown)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start_events()

    await async_update_panel(hass, entry, client.base_url)
    entry.async_on_unload(lambda: async_remove_panel(hass, entry))
    return True


def _adopt_server_id(
    hass: HomeAssistant, entry: LongwireConfigEntry, server_id: str | None
) -> None:
    """Re-key an entry made from host:port once the server reports its serverId."""
    if not server_id or entry.unique_id == server_id:
        return
    if any(
        other.unique_id == server_id
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
    ):
        LOGGER.warning("Another Longwire entry already uses server ID %s", server_id)
        return
    hass.config_entries.async_update_entry(entry, unique_id=server_id)


async def async_unload_entry(hass: HomeAssistant, entry: LongwireConfigEntry) -> bool:
    """Unload the entities. The coordinator shuts down through async_on_unload."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: LongwireConfigEntry) -> None:
    """After a server is deleted, the panels left over may drop their entry suffix."""
    await async_rename_panels(hass)
