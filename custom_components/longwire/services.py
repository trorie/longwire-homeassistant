"""Service actions for Longwire: record, stop_recording and keep_recording."""

from __future__ import annotations

from collections.abc import Awaitable
import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .api import (
    LongwireAuthError,
    LongwireConnectionError,
    LongwireError,
    LongwireResponseError,
    LongwireScopeError,
)
from .const import (
    ATTR_CHANNEL_ID,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DRY_RUN,
    ATTR_MINUTES,
    ATTR_PROGRAM_ID,
    ATTR_RECORDING_ID,
    DOMAIN,
    SERVICE_KEEP_RECORDING,
    SERVICE_RECORD,
    SERVICE_STOP_RECORDING,
)
from .coordinator import LongwireConfigEntry

RECORD_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_CHANNEL_ID): cv.string,
        vol.Optional(ATTR_MINUTES): vol.All(vol.Coerce(int), vol.Range(min=1, max=480)),
        vol.Optional(ATTR_PROGRAM_ID): cv.string,
        vol.Optional(ATTR_DRY_RUN, default=False): cv.boolean,
    }
)

RECORDING_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_RECORDING_ID): cv.string,
    }
)


def _error(kind: type[HomeAssistantError], key: str, **placeholders: str) -> HomeAssistantError:
    return kind(
        translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders
    )


def _get_entry(hass: HomeAssistant, entry_id: str | None) -> LongwireConfigEntry:
    """Pick the Longwire server a service call is for."""
    entries = hass.config_entries.async_entries(DOMAIN)
    if entry_id is not None:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise _error(ServiceValidationError, "entry_not_found")
        if entry.state is not ConfigEntryState.LOADED:
            raise _error(ServiceValidationError, "entry_not_loaded")
        return entry
    loaded = [entry for entry in entries if entry.state is ConfigEntryState.LOADED]
    if len(loaded) == 1:
        return loaded[0]
    if len(loaded) > 1:
        raise _error(ServiceValidationError, "entry_required")
    raise _error(ServiceValidationError, "entry_not_loaded" if entries else "entry_not_found")


async def _run[T](hass: HomeAssistant, entry: LongwireConfigEntry, call: Awaitable[T]) -> T:
    """Await an API call and turn its typed errors into translated ones."""
    try:
        return await call
    except LongwireScopeError as err:
        raise _error(ServiceValidationError, "missing_record_scope") from err
    except LongwireAuthError as err:
        entry.async_start_reauth(hass)
        raise _error(HomeAssistantError, "invalid_auth") from err
    except LongwireConnectionError as err:
        raise _error(HomeAssistantError, "cannot_connect") from err
    except LongwireResponseError as err:
        raise _error(HomeAssistantError, "request_failed", error=str(err)) from err
    except LongwireError as err:  # pragma: no cover - every subclass is handled above
        raise _error(HomeAssistantError, "request_failed", error=str(err)) from err


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the Longwire service actions."""

    async def handle_record(call: ServiceCall) -> ServiceResponse:
        entry = _get_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        program_id = call.data.get(ATTR_PROGRAM_ID)
        channel_id = call.data.get(ATTR_CHANNEL_ID)
        minutes = call.data.get(ATTR_MINUTES)
        by_program = bool(program_id) and not channel_id and minutes is None
        by_channel = not program_id and bool(channel_id) and minutes is not None
        if not (by_program or by_channel):
            raise _error(ServiceValidationError, "record_target_required")
        dry_run = call.data[ATTR_DRY_RUN]
        response = await _run(
            hass,
            entry,
            entry.runtime_data.client.async_record(
                channel_id=channel_id, minutes=minutes, program_id=program_id, dry_run=dry_run
            ),
        )
        if not dry_run:
            await entry.runtime_data.coordinator.async_request_refresh()
        return response

    async def handle_stop(call: ServiceCall) -> None:
        entry = _get_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        recording_id = call.data[ATTR_RECORDING_ID]
        await _run(hass, entry, entry.runtime_data.client.async_stop_recording(recording_id))
        await entry.runtime_data.coordinator.async_request_refresh()

    async def handle_keep(call: ServiceCall) -> None:
        entry = _get_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        recording_id = call.data[ATTR_RECORDING_ID]
        await _run(hass, entry, entry.runtime_data.client.async_keep_recording(recording_id))
        await entry.runtime_data.coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN,
        SERVICE_RECORD,
        handle_record,
        schema=RECORD_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_STOP_RECORDING, handle_stop, schema=RECORDING_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_KEEP_RECORDING, handle_keep, schema=RECORDING_SCHEMA
    )
