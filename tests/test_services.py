"""Tests for the longwire.record, stop_recording and keep_recording services."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from custom_components.longwire.api import LongwireConnectionError
from custom_components.longwire.const import (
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
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .conftest import TOKEN_FULL, TOKEN_READ, FakeFactory, FakeLongwire, make_entry


def posts(fake: FakeLongwire) -> list[Any]:
    """Return the bodies (or None) of the POSTs the fake has seen."""
    return [(path, body) for method, path, body in fake.requests if method == "POST"]


async def call_record(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Call longwire.record and return its response."""
    return await hass.services.async_call(
        DOMAIN, SERVICE_RECORD, data, blocking=True, return_response=True
    )


async def test_record_by_channel_returns_the_response(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """Channel plus minutes records for real (dry_run defaults to false)."""
    response = await call_record(hass, {ATTR_CHANNEL_ID: "ch_1", ATTR_MINUTES: 30})

    assert response == fake_longwire.record_response
    assert response["id"] == "rec_new"
    assert posts(fake_longwire) == [
        ("/api/control/record", {"channelId": "ch_1", "minutes": 30, "dryRun": False})
    ]


async def test_record_by_program_dry_run(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """A program ID with dry_run true is sent as a dry run."""
    fake_longwire.record_response = {
        "ok": True,
        "conflicts": [],
        "wouldStart": True,
        "reasons": [],
        "dryRun": True,
    }

    response = await call_record(
        hass, {ATTR_PROGRAM_ID: "ch_1|2026-10-22T19:30:00.000Z", ATTR_DRY_RUN: True}
    )

    assert response["ok"] is True
    assert "id" not in response
    assert posts(fake_longwire) == [
        (
            "/api/control/record",
            {"programId": "ch_1|2026-10-22T19:30:00.000Z", "dryRun": True},
        )
    ]


async def test_record_conflict_is_returned_not_raised(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """A conflict answer comes back to the caller so an automation can react."""
    conflicts = [{"id": "rec_1", "title": "Soon Match", "start": "s", "end": "e"}]
    fake_longwire.record_response = {
        "ok": False,
        "conflicts": conflicts,
        "wouldStart": False,
        "reasons": ["That is 2 playlist streams at once and the limit is 1."],
        "dryRun": False,
    }

    response = await call_record(hass, {ATTR_CHANNEL_ID: "ch_2", ATTR_MINUTES: 60})

    assert response == fake_longwire.record_response


async def test_record_that_could_not_start_is_returned(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """A 409 (due now, but no drive space or tuner) comes back with its reasons."""
    fake_longwire.record_status = 409
    fake_longwire.record_response = {
        "ok": False,
        "id": "rec_9",
        "conflicts": [],
        "wouldStart": False,
        "reasons": ["The drive is full."],
    }

    response = await call_record(hass, {ATTR_CHANNEL_ID: "ch_1", ATTR_MINUTES: 5})

    assert response["id"] == "rec_9"
    assert response["reasons"] == ["The drive is full."]


@pytest.mark.parametrize("minutes", [0, 481])
async def test_record_minutes_are_limited(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_longwire: FakeLongwire,
    minutes: int,
) -> None:
    """Longwire accepts 1 to 480 minutes; the service refuses anything else up front."""
    with pytest.raises(vol.Invalid):
        await call_record(hass, {ATTR_CHANNEL_ID: "ch_1", ATTR_MINUTES: minutes})

    assert posts(fake_longwire) == []


@pytest.mark.parametrize(
    "data",
    [
        {},
        {ATTR_CHANNEL_ID: "ch_1"},
        {ATTR_MINUTES: 30},
        {ATTR_PROGRAM_ID: "pr_1", ATTR_CHANNEL_ID: "ch_1", ATTR_MINUTES: 30},
    ],
)
async def test_record_needs_exactly_one_target(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_longwire: FakeLongwire,
    data: dict[str, Any],
) -> None:
    """A program, or a channel with minutes, is required, and not both."""
    with pytest.raises(ServiceValidationError) as error:
        await call_record(hass, data)

    assert error.value.translation_key == "record_target_required"
    assert posts(fake_longwire) == []


async def test_stop_and_keep(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """Stop and keep post to the recording and then refresh the summary."""
    before = fake_longwire.summary_requests

    await hass.services.async_call(
        DOMAIN, SERVICE_STOP_RECORDING, {ATTR_RECORDING_ID: "rec_1"}, blocking=True
    )
    await hass.services.async_call(
        DOMAIN, SERVICE_KEEP_RECORDING, {ATTR_RECORDING_ID: "rec_1"}, blocking=True
    )

    assert posts(fake_longwire) == [
        ("/api/control/recordings/rec_1/stop", None),
        ("/api/control/recordings/rec_1/keep", None),
    ]
    assert fake_longwire.summary_requests > before


@pytest.mark.parametrize(
    ("service", "data"),
    [
        (SERVICE_RECORD, {ATTR_CHANNEL_ID: "ch_1", ATTR_MINUTES: 30}),
        (SERVICE_STOP_RECORDING, {ATTR_RECORDING_ID: "rec_1"}),
        (SERVICE_KEEP_RECORDING, {ATTR_RECORDING_ID: "rec_1"}),
    ],
)
async def test_missing_record_scope(
    hass: HomeAssistant,
    fake_longwire: FakeLongwire,
    service: str,
    data: dict[str, Any],
) -> None:
    """A read-only token gets a translated validation error from every service."""
    entry = make_entry(fake_longwire, token=TOKEN_READ)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(
            DOMAIN, service, data, blocking=True, return_response=service == SERVICE_RECORD
        )

    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == "missing_record_scope"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_server_error_sentence_is_passed_on(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """When Longwire refuses, its one-sentence reason reaches the user."""
    fake_longwire.action_status = 404

    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            DOMAIN, SERVICE_STOP_RECORDING, {ATTR_RECORDING_ID: "rec_404"}, blocking=True
        )

    assert error.value.translation_key == "request_failed"
    assert error.value.translation_placeholders == {"error": "There is no such recording."}


async def test_unreachable_server(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """A connection failure becomes a translated error."""
    with (
        patch(
            "custom_components.longwire.api.LongwireClient.async_stop_recording",
            side_effect=LongwireConnectionError("down"),
        ),
        pytest.raises(HomeAssistantError) as error,
    ):
        await hass.services.async_call(
            DOMAIN, SERVICE_STOP_RECORDING, {ATTR_RECORDING_ID: "rec_1"}, blocking=True
        )

    assert error.value.translation_key == "cannot_connect"


async def test_token_revoked_mid_session(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """A rejected token during a call starts reauth and tells the user."""
    del fake_longwire.tokens[TOKEN_FULL]

    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            DOMAIN, SERVICE_KEEP_RECORDING, {ATTR_RECORDING_ID: "rec_1"}, blocking=True
        )
    await hass.async_block_till_done()

    assert error.value.translation_key == "invalid_auth"
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_choosing_between_servers(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    fake_longwire: FakeLongwire,
    fake_factory: FakeFactory,
) -> None:
    """With two servers set up, config_entry_id says which one."""
    other_fake = await fake_factory()
    other = make_entry(other_fake)
    other.add_to_hass(hass)
    await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()
    data = {ATTR_RECORDING_ID: "rec_1"}

    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(DOMAIN, SERVICE_KEEP_RECORDING, data, blocking=True)
    assert error.value.translation_key == "entry_required"

    await hass.services.async_call(
        DOMAIN,
        SERVICE_KEEP_RECORDING,
        {**data, ATTR_CONFIG_ENTRY_ID: other.entry_id},
        blocking=True,
    )
    assert posts(other_fake) == [("/api/control/recordings/rec_1/keep", None)]
    assert posts(fake_longwire) == []

    await hass.config_entries.async_unload(other.entry_id)


async def test_unknown_or_unloaded_server(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """A made-up entry ID, or an entry that is not loaded, is refused."""
    data = {ATTR_RECORDING_ID: "rec_1"}

    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(
            DOMAIN, SERVICE_KEEP_RECORDING, {**data, ATTR_CONFIG_ENTRY_ID: "nope"}, blocking=True
        )
    assert error.value.translation_key == "entry_not_found"

    await hass.config_entries.async_unload(init_integration.entry_id)
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_KEEP_RECORDING,
            {**data, ATTR_CONFIG_ENTRY_ID: init_integration.entry_id},
            blocking=True,
        )
    assert error.value.translation_key == "entry_not_loaded"

    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(DOMAIN, SERVICE_KEEP_RECORDING, data, blocking=True)
    assert error.value.translation_key == "entry_not_loaded"
