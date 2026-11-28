"""Tests for the Longwire API client."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.longwire.api import (
    LongwireAuthError,
    LongwireClient,
    LongwireConnectionError,
    LongwireError,
    LongwireResponseError,
    LongwireScopeError,
)
from custom_components.longwire.const import SSE_READ_TIMEOUT
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .conftest import TOKEN_FULL, TOKEN_READ, TOKEN_RECORD, FakeLongwire


def make_client(hass: HomeAssistant, fake: FakeLongwire, token: str = TOKEN_FULL) -> LongwireClient:
    """Build a client for a fake server."""
    return LongwireClient(async_get_clientsession(hass), fake.host, fake.port, token)


async def test_summary_is_parsed(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """The summary becomes typed values."""
    summary = await make_client(hass, fake_longwire).async_get_summary()

    assert summary.version == "0.10.0"
    assert summary.server_id == fake_longwire.server_id
    assert summary.scopes == ("read", "record")
    assert summary.health == "ok"
    assert [item.title for item in summary.recording_now] == ["Evening News", "Nature Hour"]
    assert summary.recording_now[0].channel == "KQED"
    assert summary.recording_now[0].ends_at == datetime(2026, 10, 22, 1, 30, tzinfo=UTC)
    assert summary.next_recording is not None
    assert summary.next_recording.title == "Late Show"
    assert summary.next_recording.starts_at == datetime(2026, 10, 22, 3, 30, tzinfo=UTC)
    assert summary.disk.free_bytes == 512_000_000_000
    assert summary.disk.total_bytes == 2_000_000_000_000
    assert summary.disk.hours_left == 36.5
    assert summary.tuners.total == 4
    assert summary.tuners.in_use == 2


async def test_summary_with_nothing_scheduled(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A null next recording and an empty list are fine."""
    fake_longwire.summary["next"] = None
    fake_longwire.summary["recordingNow"] = []
    fake_longwire.summary["serverId"] = ""
    fake_longwire.summary["tuners"] = {"total": 0, "inUse": 0}

    summary = await make_client(hass, fake_longwire).async_get_summary()

    assert summary.server_id is None
    assert summary.next_recording is None
    assert summary.recording_now == []
    assert summary.tuners.total == 0
    assert summary.tuners.in_use == 0


async def test_summary_with_unread_disk(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """Before the first drive check all three disk fields are null."""
    fake_longwire.summary["disk"] = {"freeBytes": None, "totalBytes": None, "hoursLeft": None}

    summary = await make_client(hass, fake_longwire).async_get_summary()

    assert summary.disk.free_bytes is None
    assert summary.disk.total_bytes is None
    assert summary.disk.hours_left is None


async def test_summary_reports_the_token_scopes(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """The scopes of the calling token come back as a tuple; a missing field means unknown."""
    assert (await make_client(hass, fake_longwire).async_get_summary()).scopes == (
        "read",
        "record",
    )
    read_only = make_client(hass, fake_longwire, TOKEN_READ)
    assert (await read_only.async_get_summary()).scopes == ("read",)

    fake_longwire.summary_raw = '{"version": "0.9.9"}'
    assert (await read_only.async_get_summary()).scopes is None


async def test_summary_ignores_unknown_and_bad_values(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """Extra fields are dropped and a bad time becomes None instead of an error."""
    fake_longwire.summary["streamUrl"] = "http://example.invalid/live.m3u8"
    fake_longwire.summary["recordingNow"][0]["endsAt"] = "not a time"
    fake_longwire.summary["recordingNow"][1].pop("title")

    summary = await make_client(hass, fake_longwire).async_get_summary()

    assert summary.recording_now[0].ends_at is None
    assert summary.recording_now[1].title == ""
    assert not hasattr(summary, "streamUrl")


async def test_bad_token_is_an_auth_error(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """A 401 becomes LongwireAuthError carrying Longwire's sentence."""
    with pytest.raises(LongwireAuthError, match="That token is not valid"):
        await make_client(hass, fake_longwire, "lw_wrong").async_get_summary()


async def test_missing_scope_is_a_scope_error(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A 403 becomes LongwireScopeError."""
    with pytest.raises(LongwireScopeError, match="needs the read scope"):
        await make_client(hass, fake_longwire, TOKEN_RECORD).async_get_summary()


async def test_connection_refused(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """A closed port becomes LongwireConnectionError."""
    client = LongwireClient(async_get_clientsession(hass), "127.0.0.1", 1, TOKEN_FULL)
    with pytest.raises(LongwireConnectionError):
        await client.async_get_summary()


async def test_server_error_without_a_sentence(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A 5xx becomes LongwireResponseError with the server's sentence."""
    fake_longwire.summary_status = 503
    with pytest.raises(LongwireResponseError, match="Longwire is busy"):
        await make_client(hass, fake_longwire).async_get_summary()


@pytest.mark.parametrize("body", ["this is not json", "[1, 2]", '{"version": 3}'])
async def test_unreadable_body(hass: HomeAssistant, fake_longwire: FakeLongwire, body: str) -> None:
    """A body that is not the expected JSON becomes LongwireResponseError."""
    fake_longwire.summary_raw = body
    with pytest.raises(LongwireResponseError):
        await make_client(hass, fake_longwire).async_get_summary()


def test_errors_share_a_base() -> None:
    """Every typed error can be caught as LongwireError."""
    for error in (
        LongwireAuthError,
        LongwireScopeError,
        LongwireConnectionError,
        LongwireResponseError,
    ):
        assert issubclass(error, LongwireError)


async def test_recordings_and_channels(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """Recordings can be filtered by state and limited, and channels listed."""
    client = make_client(hass, fake_longwire)

    everything = await client.async_get_recordings()
    scheduled = await client.async_get_recordings(state="scheduled", limit=5)
    channels = await client.async_get_channels()

    assert [row["id"] for row in everything] == ["rec_1", "rec_3"]
    assert [row["id"] for row in scheduled] == ["rec_3"]
    assert [row["name"] for row in channels] == ["KQED", "PBS"]
    assert ("GET", "/api/control/recordings?state=scheduled&limit=5", None) in (
        fake_longwire.requests
    )


async def test_record_sends_the_contract_body(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """Record posts channelId and minutes, or programId, with dryRun."""
    client = make_client(hass, fake_longwire)

    by_channel = await client.async_record(channel_id="ch_1", minutes=30, dry_run=False)
    by_program = await client.async_record(program_id="pr_1")

    assert by_channel["id"] == "rec_new"
    assert by_program["ok"] is True
    posts = [body for method, path, body in fake_longwire.requests if method == "POST"]
    assert posts == [
        {"channelId": "ch_1", "minutes": 30, "dryRun": False},
        {"programId": "pr_1", "dryRun": True},
    ]


async def test_guide(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """The guide lists programs of one channel, with channelId|startISO ids."""
    client = make_client(hass, fake_longwire)

    programs = await client.async_get_guide("ch_1", limit=1)
    nothing = await client.async_get_guide("ch_2")

    assert [row["id"] for row in programs] == ["ch_1|2026-10-22T19:30:00.000Z"]
    assert nothing == []
    assert ("GET", "/api/control/guide?channelId=ch_1&limit=1", None) in fake_longwire.requests


async def test_record_conflict_is_an_answer(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A conflict is HTTP 200 with ok false, conflicts and reasons, not an error."""
    fake_longwire.record_response = {
        "ok": False,
        "conflicts": [{"id": "rec_1", "title": "Soon Match", "start": "s", "end": "e"}],
        "wouldStart": False,
        "reasons": ["That is 2 playlist streams at once and the limit is 1."],
        "dryRun": True,
    }

    reply = await make_client(hass, fake_longwire).async_record(program_id="ch_1|x")

    assert reply == fake_longwire.record_response


async def test_record_that_could_not_start_is_an_answer(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A due-now recording that could not start (409) still returns its ok:false body."""
    fake_longwire.record_status = 409
    fake_longwire.record_response = {
        "ok": False,
        "id": "rec_9",
        "conflicts": [],
        "wouldStart": False,
        "reasons": ["The drive is full."],
    }

    reply = await make_client(hass, fake_longwire).async_record(
        channel_id="ch_1", minutes=5, dry_run=False
    )

    assert reply["id"] == "rec_9"
    assert reply["reasons"] == ["The drive is full."]


async def test_record_409_without_an_answer_is_an_error(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A 409 with just an error sentence is raised."""
    fake_longwire.record_status = 409
    fake_longwire.record_response = {"error": "Something else is going on."}

    with pytest.raises(LongwireResponseError, match="Something else"):
        await make_client(hass, fake_longwire).async_record(program_id="ch_1|x")


async def test_unknown_recording_is_a_404_sentence(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """Keep on an unknown id raises with Longwire's sentence."""
    fake_longwire.action_status = 404
    with pytest.raises(LongwireResponseError, match="no such recording"):
        await make_client(hass, fake_longwire).async_keep_recording("nope")


def test_stream_timeout_allows_three_missed_keep_alives() -> None:
    """Longwire sends a keep-alive every 25 s; the client waits for more than two of them."""
    assert SSE_READ_TIMEOUT >= 75


async def test_record_needs_a_target(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """The client refuses to send a record request with no target."""
    with pytest.raises(ValueError):
        await make_client(hass, fake_longwire).async_record()


async def test_record_without_scope(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """A read-only token cannot record."""
    with pytest.raises(LongwireScopeError):
        await make_client(hass, fake_longwire, TOKEN_READ).async_record(program_id="pr_1")


async def test_stop_and_keep(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """Stop and keep post to the recording's path."""
    client = make_client(hass, fake_longwire)

    await client.async_stop_recording("rec_1")
    await client.async_keep_recording("rec_1")

    assert ("POST", "/api/control/recordings/rec_1/stop", None) in fake_longwire.requests
    assert ("POST", "/api/control/recordings/rec_1/keep", None) in fake_longwire.requests


async def test_action_error_sentence(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """An error body on stop is surfaced as the exception message."""
    fake_longwire.action_status = 404
    with pytest.raises(LongwireResponseError, match="no such recording"):
        await make_client(hass, fake_longwire).async_stop_recording("rec_9")


async def test_stream_events(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """The SSE stream yields named events with JSON data, skipping comments."""
    client = make_client(hass, fake_longwire)
    fake_longwire.push_event("recording.started", {"id": "rec_1", "title": "News", "at": "t"})
    fake_longwire.push_raw(": keep-alive\n\n")
    fake_longwire.push_raw('event: disk.low\ndata: {"at":\ndata: "t2"}\n\n')
    fake_longwire.push_raw("event: health.changed\ndata: not json\n\n")
    fake_longwire.push_raw('data: {"at": "t3"}\n\n')
    fake_longwire.push_raw("event: tuner.lost\n\n")
    fake_longwire.push_raw('event: recording.failed\r\ndata: {"id": "x"}\r\n\r\n')
    fake_longwire.close_stream()

    events = [event async for event in client.stream_events()]

    assert [(event.name, event.data) for event in events] == [
        ("recording.started", {"id": "rec_1", "title": "News", "at": "t"}),
        ("disk.low", {"at": "t2"}),
        ("health.changed", {}),
        ("message", {"at": "t3"}),
        ("tuner.lost", {}),
        ("recording.failed", {"id": "x"}),
    ]


@pytest.mark.parametrize(
    ("token", "sse_status", "error"),
    [
        ("lw_wrong", 200, LongwireAuthError),
        (TOKEN_RECORD, 200, LongwireScopeError),
        (TOKEN_FULL, 503, LongwireResponseError),
    ],
)
async def test_stream_refused(
    hass: HomeAssistant,
    fake_longwire: FakeLongwire,
    token: str,
    sse_status: int,
    error: type[LongwireError],
) -> None:
    """A refused event stream raises the matching typed error."""
    fake_longwire.sse_status = sse_status
    with pytest.raises(error):
        async for _ in make_client(hass, fake_longwire, token).stream_events():
            pytest.fail("no event expected")


async def test_stream_connection_refused(hass: HomeAssistant, socket_enabled: None) -> None:
    """A closed port on the event stream raises LongwireConnectionError."""
    client = LongwireClient(async_get_clientsession(hass), "127.0.0.1", 1, TOKEN_FULL)
    with pytest.raises(LongwireConnectionError):
        async for _ in client.stream_events():
            pytest.fail("no event expected")
