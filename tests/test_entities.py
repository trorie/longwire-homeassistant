"""Tests for the Longwire entities, built from a fixture summary."""

from __future__ import annotations

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.longwire.const import DOMAIN
from homeassistant.components.button import SERVICE_PRESS
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .conftest import FakeLongwire

RECORDING = "binary_sensor.longwire_recording"
IN_PROGRESS = "sensor.longwire_recordings_in_progress"
NEXT = "sensor.longwire_next_recording"
DISK = "sensor.longwire_disk_free"
HOURS = "sensor.longwire_recording_time_left"
TUNERS = "sensor.longwire_tuners_in_use"
REFRESH = "button.longwire_refresh"


async def test_states_from_fixture_summary(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Every entity shows the value from the summary."""
    recording = hass.states.get(RECORDING)
    assert recording is not None
    assert recording.state == STATE_ON
    assert recording.attributes["titles"] == ["Evening News", "Nature Hour"]
    assert recording.attributes["device_class"] == "running"

    assert hass.states.get(IN_PROGRESS).state == "2"

    next_recording = hass.states.get(NEXT)
    assert next_recording.state == "2026-10-22T03:30:00+00:00"
    assert next_recording.attributes["device_class"] == "timestamp"
    assert next_recording.attributes["title"] == "Late Show"
    assert next_recording.attributes["channel"] == "CBS"

    disk = hass.states.get(DISK)
    assert float(disk.state) == 512.0
    assert disk.attributes["unit_of_measurement"] == "GB"
    assert disk.attributes["device_class"] == "data_size"

    hours = hass.states.get(HOURS)
    assert float(hours.state) == 36.5
    assert hours.attributes["unit_of_measurement"] == "h"
    assert hours.attributes["device_class"] == "duration"

    tuners = hass.states.get(TUNERS)
    assert tuners.state == "2"
    assert tuners.attributes["total"] == 4

    assert hass.states.get(REFRESH).state == STATE_UNKNOWN


async def test_one_device_with_version(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """All entities hang off one device named Longwire with the server version."""
    device_registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(device_registry, init_integration.entry_id)

    assert len(devices) == 1
    device = devices[0]
    assert device.name == "Longwire"
    assert device.manufacturer == "Future Maven"
    assert device.sw_version == "0.10.0"
    assert device.configuration_url == f"http://{fake_longwire.host}:{fake_longwire.port}"

    entities = er.async_entries_for_config_entry(er.async_get(hass), init_integration.entry_id)
    assert len(entities) == 7
    assert {entity.device_id for entity in entities} == {device.id}
    assert all(entity.platform == DOMAIN for entity in entities)


async def test_idle_server(
    hass: HomeAssistant, fake_longwire: FakeLongwire, mock_config_entry: MockConfigEntry
) -> None:
    """With nothing recording and nothing scheduled the states are quiet."""
    fake_longwire.summary["recordingNow"] = []
    fake_longwire.summary["next"] = None
    fake_longwire.summary["disk"]["hoursLeft"] = None
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(RECORDING).state == STATE_OFF
    assert hass.states.get(RECORDING).attributes["titles"] == []
    assert hass.states.get(IN_PROGRESS).state == "0"
    assert hass.states.get(NEXT).state == STATE_UNKNOWN
    assert "title" not in hass.states.get(NEXT).attributes
    assert hass.states.get(HOURS).state == STATE_UNKNOWN

    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_unread_disk_and_no_tuners(
    hass: HomeAssistant, fake_longwire: FakeLongwire, mock_config_entry: MockConfigEntry
) -> None:
    """Null disk fields are unknown; 0 of 0 tuners (no HDHomeRun) is a normal 0."""
    fake_longwire.summary["disk"] = {"freeBytes": None, "totalBytes": None, "hoursLeft": None}
    fake_longwire.summary["tuners"] = {"total": 0, "inUse": 0}
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(DISK).state == STATE_UNKNOWN
    assert hass.states.get(HOURS).state == STATE_UNKNOWN
    assert hass.states.get(TUNERS).state == "0"
    assert hass.states.get(TUNERS).attributes["total"] == 0

    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_refresh_button_pulls_fresh_numbers(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """Pressing Refresh asks Longwire again and the states follow."""
    fake_longwire.summary["recordingNow"] = []
    fake_longwire.summary["tuners"]["inUse"] = 0
    before = fake_longwire.summary_requests

    await hass.services.async_call(
        "button", SERVICE_PRESS, {ATTR_ENTITY_ID: REFRESH}, blocking=True
    )
    await hass.async_block_till_done()

    assert fake_longwire.summary_requests > before
    assert hass.states.get(RECORDING).state == STATE_OFF
    assert hass.states.get(TUNERS).state == "0"


async def test_device_version_follows_server_upgrades(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """When Longwire is upgraded the device's software version follows."""
    fake_longwire.summary["version"] = "0.11.0"

    await init_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()

    device = dr.async_entries_for_config_entry(dr.async_get(hass), init_integration.entry_id)[0]
    assert device.sw_version == "0.11.0"
