"""Tests for the coordinator: polling, the event stream, backoff and fallback."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator
from datetime import timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.longwire.const import (
    BUS_EVENT,
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    SSE_SAFETY_POLL_INTERVAL,
)
from custom_components.longwire.coordinator import LongwireCoordinator
from homeassistant.config_entries import ConfigEntryState, SOURCE_REAUTH
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .conftest import TOKEN_FULL, FakeLongwire, make_entry

RECORDING = "binary_sensor.longwire_recording"
TUNERS = "sensor.longwire_tuners_in_use"


async def eventually(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    """Wait (in real time) until a condition is true."""
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.02)


@pytest.fixture
def sleeps() -> Generator[list[float]]:
    """Make the reconnect backoff fast and record the delays it asked for."""
    delays: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)
        await real_sleep(0.01)

    with patch("custom_components.longwire.coordinator._sleep", fake_sleep):
        yield delays


def coordinator_of(entry: MockConfigEntry) -> LongwireCoordinator:
    """Return the coordinator of a loaded entry."""
    return entry.runtime_data.coordinator


async def test_refresh_picks_up_changes(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """A manual refresh reads the new summary."""
    assert hass.states.get(RECORDING).state == STATE_ON
    fake_longwire.summary["recordingNow"] = []

    await coordinator_of(init_integration).async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(RECORDING).state == STATE_OFF


async def test_server_trouble_makes_entities_unavailable_then_back(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """A failed poll marks entities unavailable, and the next good poll restores them."""
    coordinator = coordinator_of(init_integration)
    fake_longwire.summary_status = 503

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(RECORDING).state == STATE_UNAVAILABLE

    fake_longwire.summary_status = 200
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(RECORDING).state == STATE_ON


async def test_token_revoked_later_starts_reauth(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """If the token stops working after setup, reauth starts."""
    del fake_longwire.tokens[TOKEN_FULL]

    await coordinator_of(init_integration).async_refresh()
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_sse_event_triggers_refresh(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """Any server-sent event makes the coordinator read a fresh summary at once."""
    await fake_longwire.wait_for(lambda: fake_longwire.sse_open == 1)
    assert hass.states.get(TUNERS).state == "2"

    fake_longwire.summary["tuners"]["inUse"] = 3
    fake_longwire.push_event("recording.started", {"id": "rec_9", "title": "Game", "at": "t"})

    await eventually(lambda: hass.states.get(TUNERS).state == "3")


async def test_sse_event_with_unreadable_data_still_refreshes(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """An event whose data is not JSON is not allowed to break the listener."""
    await fake_longwire.wait_for(lambda: fake_longwire.sse_open == 1)
    fake_longwire.summary["tuners"]["inUse"] = 1
    fake_longwire.push_event("health.changed", "this is not json")

    await eventually(lambda: hass.states.get(TUNERS).state == "1")


async def test_events_are_fired_on_the_bus_without_urls(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """Each event is fired on the bus, with URL-like and secret-like fields removed."""
    events = async_capture_events(hass, BUS_EVENT)
    await fake_longwire.wait_for(lambda: fake_longwire.sse_open == 1)

    fake_longwire.push_event(
        "recording.failed",
        {
            "id": "rec_1",
            "title": "News",
            "at": "2026-10-22T01:00:00Z",
            "streamUrl": "http://example.invalid/live.m3u8",
            "note": "see https://example.invalid/x",
            "providerLogin": "someone",
            "nested": {"playlist": "https://example.invalid/p.m3u8"},
            "tags": ["a", "ftp://example.invalid/b", 3],
        },
    )

    await eventually(lambda: len(events) == 1)
    assert events[0].data == {
        "event": "recording.failed",
        "id": "rec_1",
        "title": "News",
        "at": "2026-10-22T01:00:00Z",
        "tags": ["a", 3],
    }


async def test_poll_is_relaxed_while_events_flow(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """With a live event stream the poll is a slow safety net."""
    coordinator = coordinator_of(init_integration)
    assert coordinator.configured_interval == timedelta(seconds=DEFAULT_POLL_INTERVAL)

    await eventually(lambda: coordinator.sse_connected)

    assert coordinator.update_interval == SSE_SAFETY_POLL_INTERVAL


async def test_polling_takes_over_when_events_fail(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_longwire: FakeLongwire,
    sleeps: list[float],
) -> None:
    """If the event stream cannot connect, the timer poll keeps entities current."""
    fake_longwire.sse_status = 503
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = coordinator_of(mock_config_entry)

    await fake_longwire.wait_for(lambda: fake_longwire.sse_connections >= 2)
    assert not coordinator.sse_connected
    assert coordinator.update_interval == timedelta(seconds=DEFAULT_POLL_INTERVAL)

    fake_longwire.summary["tuners"]["inUse"] = 4
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=DEFAULT_POLL_INTERVAL + 5)
    )
    await eventually(lambda: hass.states.get(TUNERS).state == "4")

    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_reconnect_backoff_grows_and_is_capped(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_longwire: FakeLongwire,
    sleeps: list[float],
) -> None:
    """Failed connects wait 1, 2, 4 ... seconds, never more than 60."""
    fake_longwire.sse_status = 503
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)

    await eventually(lambda: len(sleeps) >= 9)

    assert sleeps[:9] == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0, 60.0]
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_reconnects_after_the_stream_drops(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_longwire: FakeLongwire,
    sleeps: list[float],
) -> None:
    """When a good stream ends, polling resumes, the stream reconnects, backoff resets."""
    fake_longwire.sse_status = 503
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    coordinator = coordinator_of(mock_config_entry)
    await eventually(lambda: len(sleeps) >= 3)

    fake_longwire.sse_status = 200
    await eventually(lambda: coordinator.sse_connected)
    assert coordinator.update_interval == SSE_SAFETY_POLL_INTERVAL

    seen = len(sleeps)
    summary_polls = fake_longwire.summary_requests
    fake_longwire.summary["tuners"]["inUse"] = 0
    fake_longwire.close_stream()

    await eventually(lambda: len(sleeps) > seen)
    assert sleeps[seen] == 1.0
    await eventually(lambda: coordinator.sse_connected)
    assert fake_longwire.summary_requests > summary_polls
    await eventually(lambda: hass.states.get(TUNERS).state == "0")

    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_listener_survives_an_unexpected_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_longwire: FakeLongwire,
    sleeps: list[float],
) -> None:
    """A bug in event handling is logged and the listener keeps retrying."""
    mock_config_entry.add_to_hass(hass)
    with patch(
        "custom_components.longwire.api.LongwireClient.stream_events",
        side_effect=RuntimeError("boom"),
    ):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await eventually(lambda: len(sleeps) >= 2)

    assert sleeps[:2] == [1.0, 2.0]
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_unload_stops_the_listener(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """Unloading closes the event stream and ends the task."""
    coordinator = coordinator_of(init_integration)
    await eventually(lambda: coordinator.sse_connected)

    await hass.config_entries.async_unload(init_integration.entry_id)

    assert init_integration.state is ConfigEntryState.NOT_LOADED
    assert not coordinator.sse_connected
    await fake_longwire.wait_for(lambda: fake_longwire.sse_open == 0)


async def test_poll_interval_option_is_used(
    hass: HomeAssistant, fake_longwire: FakeLongwire, sleeps: list[float]
) -> None:
    """The poll interval option sets the coordinator's fallback interval."""
    fake_longwire.sse_status = 503
    entry = make_entry(fake_longwire, options={CONF_POLL_INTERVAL: 300})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = coordinator_of(entry)

    await eventually(lambda: len(sleeps) >= 1)

    assert coordinator.configured_interval == timedelta(seconds=300)
    assert coordinator.update_interval == timedelta(seconds=300)
    await hass.config_entries.async_unload(entry.entry_id)
