"""Coordinator: polls the summary and listens to Longwire's event stream."""

from __future__ import annotations

import asyncio
from asyncio import sleep as _sleep
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    LongwireAuthError,
    LongwireClient,
    LongwireError,
    LongwireEvent,
    LongwireScopeError,
    LongwireSummary,
)
from .const import (
    BUS_EVENT,
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    LOGGER,
    SSE_BACKOFF_MAX,
    SSE_BACKOFF_START,
    SSE_SAFETY_POLL_INTERVAL,
)

# Bursts of events (for example several recordings starting together) share one refresh.
REFRESH_COOLDOWN = 1.0

# Field names that must never be passed on to automations.
_SECRET_WORDS = ("url", "uri", "login", "password", "passwd", "token", "secret", "credential")


@dataclass
class LongwireData:
    """What a loaded config entry keeps."""

    client: LongwireClient
    coordinator: LongwireCoordinator


type LongwireConfigEntry = ConfigEntry[LongwireData]


_DROP = object()


def _scrub(value: Any) -> Any:
    """Copy event data without URL-like values or secret-looking fields.

    Longwire promises never to send these, so this is a second lock on the door.
    Containers that become empty because of the cleaning are dropped.
    """
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if any(word in str(key).lower() for word in _SECRET_WORDS):
                continue
            item = _scrub(item)
            if item is not _DROP:
                cleaned[key] = item
        return cleaned if cleaned or not value else _DROP
    if isinstance(value, list):
        items = [item for item in (_scrub(entry) for entry in value) if item is not _DROP]
        return items if items or not value else _DROP
    if isinstance(value, str) and "://" in value:
        return _DROP
    return value


class LongwireCoordinator(DataUpdateCoordinator[LongwireSummary]):
    """Keeps the Longwire summary fresh."""

    config_entry: LongwireConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: LongwireConfigEntry, client: LongwireClient
    ) -> None:
        """Set up polling at the configured interval."""
        self.configured_interval = timedelta(
            seconds=entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
        )
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=self.configured_interval,
            request_refresh_debouncer=Debouncer(
                hass, LOGGER, cooldown=REFRESH_COOLDOWN, immediate=True
            ),
        )
        self.client = client
        self._events_task: asyncio.Task[None] | None = None
        self._sse_connected = False
        self._needs_resync = False
        self._backoff = SSE_BACKOFF_START
        self._device_version: str | None = None

    @property
    def sse_connected(self) -> bool:
        """Return True while the event stream is connected."""
        return self._sse_connected

    async def _async_update_data(self) -> LongwireSummary:
        """Fetch the summary."""
        try:
            summary = await self.client.async_get_summary()
        except (LongwireAuthError, LongwireScopeError) as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except LongwireError as err:
            raise UpdateFailed(f"Could not read the Longwire summary: {err}") from err
        self._update_device_version(summary.version)
        return summary

    def _update_device_version(self, version: str) -> None:
        """Keep the device's software version in step with the server."""
        if version == self._device_version:
            return
        first = self._device_version is None
        self._device_version = version
        if first:
            return
        registry = dr.async_get(self.hass)
        if device := registry.async_get_device(identifiers={(DOMAIN, self.config_entry.entry_id)}):
            registry.async_update_device(device.id, sw_version=version)

    @callback
    def async_start_events(self) -> None:
        """Start listening to Longwire's event stream in the background."""
        if self._events_task is None:
            self._events_task = self.config_entry.async_create_background_task(
                self.hass, self._async_listen(), name=f"{DOMAIN} events {self.config_entry.title}"
            )

    async def async_shutdown(self) -> None:
        """Stop the event listener, then shut the coordinator down."""
        task, self._events_task = self._events_task, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait([task])
        self._sse_connected = False
        await super().async_shutdown()

    @callback
    def _set_connected(self, connected: bool) -> None:
        """Record the stream state and choose the matching polling interval."""
        if connected == self._sse_connected:
            return
        self._sse_connected = connected
        self.update_interval = SSE_SAFETY_POLL_INTERVAL if connected else self.configured_interval
        if connected:
            LOGGER.debug("Longwire event stream connected")
            if self._needs_resync:
                self._needs_resync = False
                self.config_entry.async_create_background_task(
                    self.hass, self.async_request_refresh(), name=f"{DOMAIN} resync"
                )
        else:
            self._needs_resync = True

    @callback
    def _stream_opened(self) -> None:
        """The server accepted the event stream: reset the backoff and relax polling."""
        self._backoff = SSE_BACKOFF_START
        self._set_connected(True)

    async def _async_listen(self) -> None:
        """Hold the event stream open, reconnecting with backoff, until cancelled."""
        while True:
            try:
                async for event in self.client.stream_events(on_open=self._stream_opened):
                    self._fire_bus_event(event)
                    await self.async_request_refresh()
                LOGGER.debug("Longwire closed the event stream")
            except LongwireError as err:
                LOGGER.debug("Longwire event stream failed: %s", err)
            except Exception:
                LOGGER.exception("Unexpected error in the Longwire event stream")
            was_connected = self._sse_connected
            self._set_connected(False)
            if was_connected:
                # Fall back to polling right away instead of waiting for the next timer.
                await self.async_request_refresh()
            await _sleep(self._backoff)
            self._backoff = min(self._backoff * 2, SSE_BACKOFF_MAX)

    @callback
    def _fire_bus_event(self, event: LongwireEvent) -> None:
        """Pass an event on to automations, without URLs or secrets."""
        data = _scrub(event.data)
        payload = data if isinstance(data, dict) else {}
        self.hass.bus.async_fire(BUS_EVENT, {**payload, "event": event.name})
