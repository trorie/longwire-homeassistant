"""Client for the Longwire control API, version 1.

Only the fields Home Assistant needs are read. Anything else a server sends,
including anything that looks like a stream or playlist address, is dropped
here and never reaches an entity.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import json
from typing import Any
from urllib.parse import quote

import aiohttp

from homeassistant.util import dt as dt_util

from .const import SSE_READ_TIMEOUT

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)
STREAM_TIMEOUT = aiohttp.ClientTimeout(total=None, connect=15, sock_read=SSE_READ_TIMEOUT)


class LongwireError(Exception):
    """Base class for every error the Longwire client raises."""


class LongwireConnectionError(LongwireError):
    """Longwire could not be reached."""


class LongwireAuthError(LongwireError):
    """Longwire did not accept the token (HTTP 401)."""


class LongwireScopeError(LongwireError):
    """The token is valid but lacks a scope for this call (HTTP 403)."""


class LongwireResponseError(LongwireError):
    """Longwire answered, but with an error or with something unreadable."""


@dataclass(frozen=True, slots=True)
class RecordingNow:
    """A recording that is running now."""

    id: str
    title: str
    channel: str
    started_at: datetime | None
    ends_at: datetime | None


@dataclass(frozen=True, slots=True)
class NextRecording:
    """The next scheduled recording."""

    id: str
    title: str
    channel: str
    starts_at: datetime | None


@dataclass(frozen=True, slots=True)
class DiskInfo:
    """Space on the recording disk."""

    free_bytes: int | None
    total_bytes: int | None
    hours_left: float | None


@dataclass(frozen=True, slots=True)
class TunerInfo:
    """Tuner usage."""

    total: int
    in_use: int


@dataclass(frozen=True, slots=True)
class LongwireSummary:
    """The answer from GET /api/control/summary."""

    version: str
    server_id: str | None
    scopes: tuple[str, ...] | None
    health: str
    recording_now: list[RecordingNow]
    next_recording: NextRecording | None
    disk: DiskInfo
    tuners: TunerInfo


@dataclass(frozen=True, slots=True)
class LongwireEvent:
    """One server-sent event."""

    name: str
    data: dict[str, Any]


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _int_or_none(value: Any) -> int | None:
    """Return an integer, or None for null (the disk before its first check)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _scopes(value: Any) -> tuple[str, ...] | None:
    """Return the token's scopes, or None when the server did not say (an older Longwire)."""
    if not isinstance(value, list):
        return None
    return tuple(item for item in value if isinstance(item, str))


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _time(value: Any) -> datetime | None:
    """Parse an ISO 8601 time. Longwire sends UTC, so a bare time is taken as UTC."""
    if not isinstance(value, str):
        return None
    try:
        parsed = dt_util.parse_datetime(value)
    except ValueError:
        return None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def parse_summary(body: Any) -> LongwireSummary:
    """Turn the summary JSON into typed values, or raise LongwireResponseError."""
    if not isinstance(body, dict) or not isinstance(body.get("version"), str):
        raise LongwireResponseError("Longwire sent a summary that Home Assistant cannot read.")

    recording_now = [
        RecordingNow(
            id=_text(item.get("id")),
            title=_text(item.get("title")),
            channel=_text(item.get("channel")),
            started_at=_time(item.get("startedAt")),
            ends_at=_time(item.get("endsAt")),
        )
        for item in body.get("recordingNow") or []
        if isinstance(item, dict)
    ]

    next_raw = body.get("next")
    next_recording = None
    if isinstance(next_raw, dict):
        next_recording = NextRecording(
            id=_text(next_raw.get("id")),
            title=_text(next_raw.get("title")),
            channel=_text(next_raw.get("channel")),
            starts_at=_time(next_raw.get("startsAt")),
        )

    disk = _dict(body.get("disk"))
    tuners = _dict(body.get("tuners"))
    return LongwireSummary(
        version=body["version"],
        server_id=_text(body.get("serverId")) or None,
        scopes=_scopes(body.get("scopes")),
        health=_text(body.get("health")) or "ok",
        recording_now=recording_now,
        next_recording=next_recording,
        disk=DiskInfo(
            free_bytes=_int_or_none(disk.get("freeBytes")),
            total_bytes=_int_or_none(disk.get("totalBytes")),
            hours_left=_number(disk.get("hoursLeft")),
        ),
        tuners=TunerInfo(total=_int(tuners.get("total")), in_use=_int(tuners.get("inUse"))),
    )


def _error_for(status: int, text: str) -> LongwireError:
    """Build the typed error for a non-success HTTP status."""
    message = ""
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    if isinstance(body, dict) and isinstance(body.get("error"), str):
        message = body["error"]
    if not message:
        message = f"Longwire answered with status {status}."
    if status == 401:
        return LongwireAuthError(message)
    if status == 403:
        return LongwireScopeError(message)
    return LongwireResponseError(message)


class LongwireClient:
    """Talks to one Longwire server using Home Assistant's shared session."""

    def __init__(
        self, session: aiohttp.ClientSession, host: str, port: int, token: str
    ) -> None:
        """Remember where the server is and which token to use."""
        self._session = session
        self.host = host
        self.port = port
        shown_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
        self.base_url = f"http://{shown_host}:{port}"
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        answer_statuses: frozenset[int] = frozenset(),
    ) -> Any:
        """Send a request and return the decoded JSON body.

        A status in answer_statuses whose body is an object with an "ok" field is an
        answer, not an error (Longwire's 409 for a recording that was due now but
        could not start).
        """
        try:
            async with self._session.request(
                method,
                f"{self.base_url}{path}",
                headers=self._headers,
                params=params,
                json=body,
                timeout=REQUEST_TIMEOUT,
            ) as response:
                text = await response.text()
                status = response.status
        except (aiohttp.ClientError, TimeoutError) as err:
            raise LongwireConnectionError(f"Could not reach Longwire: {err}") from err

        if status >= 400 and status not in answer_statuses:
            raise _error_for(status, text)
        try:
            decoded = json.loads(text)
        except ValueError as err:
            if status >= 400:
                raise _error_for(status, text) from err
            raise LongwireResponseError("Longwire sent a reply that is not JSON.") from err
        if status >= 400 and not (isinstance(decoded, dict) and "ok" in decoded):
            raise _error_for(status, text)
        return decoded

    async def async_get_summary(self) -> LongwireSummary:
        """Fetch GET /api/control/summary."""
        return parse_summary(await self._request("GET", "/api/control/summary"))

    async def async_get_recordings(
        self, state: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Fetch GET /api/control/recordings, optionally filtered by state."""
        params: dict[str, Any] = {"limit": limit}
        if state:
            params = {"state": state, "limit": limit}
        body = await self._request("GET", "/api/control/recordings", params=params)
        rows = body.get("recordings") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise LongwireResponseError("Longwire sent a recordings list that cannot be read.")
        return [row for row in rows if isinstance(row, dict)]

    async def async_get_channels(self) -> list[dict[str, Any]]:
        """Fetch GET /api/control/channels."""
        body = await self._request("GET", "/api/control/channels")
        rows = body.get("channels") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise LongwireResponseError("Longwire sent a channel list that cannot be read.")
        return [row for row in rows if isinstance(row, dict)]

    async def async_get_guide(self, channel_id: str, limit: int = 25) -> list[dict[str, Any]]:
        """Fetch GET /api/control/guide: upcoming programs of one channel.

        A program id is "channelId|startISO", and can be passed to async_record.
        """
        body = await self._request(
            "GET", "/api/control/guide", params={"channelId": channel_id, "limit": limit}
        )
        rows = body.get("programs") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise LongwireResponseError("Longwire sent a guide that cannot be read.")
        return [row for row in rows if isinstance(row, dict)]

    async def async_record(
        self,
        *,
        channel_id: str | None = None,
        minutes: int | None = None,
        program_id: str | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Start (or with dry_run, check) a recording. Needs the record scope."""
        if program_id:
            body: dict[str, Any] = {"programId": program_id}
        elif channel_id and minutes:
            body = {"channelId": channel_id, "minutes": minutes}
        else:
            raise ValueError("Give a program_id, or a channel_id together with minutes.")
        body["dryRun"] = dry_run
        reply = await self._request(
            "POST", "/api/control/record", body=body, answer_statuses=frozenset({409})
        )
        if not isinstance(reply, dict):
            raise LongwireResponseError("Longwire sent a record reply that cannot be read.")
        return reply

    async def async_stop_recording(self, recording_id: str) -> None:
        """Stop a recording. Needs the record scope."""
        await self._request("POST", f"/api/control/recordings/{quote(recording_id, safe='')}/stop")

    async def async_keep_recording(self, recording_id: str) -> None:
        """Mark a recording to keep. Needs the record scope."""
        await self._request("POST", f"/api/control/recordings/{quote(recording_id, safe='')}/keep")

    async def stream_events(
        self, on_open: Callable[[], None] | None = None
    ) -> AsyncIterator[LongwireEvent]:
        """Yield server-sent events from GET /api/events until the stream ends.

        on_open is called once the server has accepted the connection, before
        the first event, so a caller can tell "connected" from "quiet".
        """
        try:
            async with self._session.get(
                f"{self.base_url}/api/events",
                headers={**self._headers, "Accept": "text/event-stream"},
                timeout=STREAM_TIMEOUT,
            ) as response:
                if response.status != 200:
                    raise _error_for(response.status, await response.text())
                if on_open is not None:
                    on_open()
                name: str | None = None
                data_lines: list[str] = []
                async for raw in response.content:
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if line == "":
                        if name is not None or data_lines:
                            yield LongwireEvent(name or "message", _event_data(data_lines))
                        name, data_lines = None, []
                    elif line.startswith(":"):
                        continue
                    else:
                        field, _, value = line.partition(":")
                        value = value.removeprefix(" ")
                        if field == "event":
                            name = value
                        elif field == "data":
                            data_lines.append(value)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise LongwireConnectionError(f"The Longwire event stream broke: {err}") from err


def _event_data(lines: list[str]) -> dict[str, Any]:
    """Decode the data lines of one event; anything that is not a JSON object becomes {}."""
    try:
        decoded = json.loads("\n".join(lines))
    except ValueError:
        return {}
    return decoded if isinstance(decoded, dict) else {}
