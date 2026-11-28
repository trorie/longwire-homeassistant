"""Shared fixtures: a fake Longwire server that speaks control API version 1."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
import copy
import itertools
import json
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.longwire.const import CONF_API_TOKEN, DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant

HOST = "127.0.0.1"

TOKEN_FULL = "lw_fulltoken"  # read + record
TOKEN_READ = "lw_readtoken"  # read only
TOKEN_RECORD = "lw_recordtoken"  # record only (cannot read the summary)

SERVER_ID = "srv_7f3a91c2e4b8d605"

SUMMARY: dict[str, Any] = {
    "version": "0.10.0",
    "serverId": SERVER_ID,
    "health": "ok",
    "recordingNow": [
        {
            "id": "rec_1",
            "title": "Evening News",
            "channel": "KQED",
            "startedAt": "2026-10-22T01:00:00Z",
            "endsAt": "2026-10-22T01:30:00Z",
        },
        {
            "id": "rec_2",
            "title": "Nature Hour",
            "channel": "PBS",
            "startedAt": "2026-10-22T01:00:00Z",
            "endsAt": "2026-10-22T02:00:00Z",
        },
    ],
    "next": {
        "id": "rec_3",
        "title": "Late Show",
        "channel": "CBS",
        "startsAt": "2026-10-22T03:30:00Z",
    },
    "disk": {
        "freeBytes": 512_000_000_000,
        "totalBytes": 2_000_000_000_000,
        "hoursLeft": 36.5,
    },
    "tuners": {"total": 4, "inUse": 2},
}

RECORDINGS: list[dict[str, Any]] = [
    {
        "id": "rec_1",
        "title": "Evening News",
        "channel": "KQED",
        "status": "recording",
        "start": "2026-10-22T01:00:00Z",
        "end": "2026-10-22T01:30:00Z",
    },
    {
        "id": "rec_3",
        "title": "Late Show",
        "channel": "CBS",
        "status": "scheduled",
        "start": "2026-10-22T03:30:00Z",
        "end": "2026-10-22T04:30:00Z",
    },
]

CHANNELS: list[dict[str, Any]] = [
    {"id": "ch_1", "name": "KQED", "number": 1},
    {"id": "ch_2", "name": "PBS", "number": 2},
]

GUIDE: list[dict[str, Any]] = [
    {
        "id": "ch_1|2026-10-22T19:30:00.000Z",
        "title": "Evening News",
        "channel": "KQED",
        "start": "2026-10-22T19:30:00.000Z",
        "end": "2026-10-22T20:00:00.000Z",
    },
    {
        "id": "ch_1|2026-10-22T20:00:00.000Z",
        "title": "Late Show",
        "channel": "KQED",
        "start": "2026-10-22T20:00:00.000Z",
        "end": "2026-10-22T21:00:00.000Z",
    },
]

RECORD_OK: dict[str, Any] = {
    "ok": True,
    "conflicts": [],
    "wouldStart": True,
    "reasons": [],
    "dryRun": False,
    "id": "rec_new",
}


_SERVER_COUNTER = itertools.count(1)


class FakeLongwire:
    """A small stand-in for the Longwire control API."""

    def __init__(self) -> None:
        """Set up empty state and routes."""
        self.tokens: dict[str, set[str]] = {
            TOKEN_FULL: {"read", "record"},
            TOKEN_READ: {"read"},
            TOKEN_RECORD: {"record"},
        }
        self.summary: dict[str, Any] = copy.deepcopy(SUMMARY)
        self.summary["serverId"] = f"srv_{next(_SERVER_COUNTER):016x}"
        self.recordings: list[dict[str, Any]] = copy.deepcopy(RECORDINGS)
        self.channels: list[dict[str, Any]] = copy.deepcopy(CHANNELS)
        self.record_response: dict[str, Any] = copy.deepcopy(RECORD_OK)
        self.guide: list[dict[str, Any]] = copy.deepcopy(GUIDE)
        self.action_status = 200
        self.action_body: dict[str, Any] | None = None
        self.record_status = 200  # what POST /record answers with its record_response
        self.summary_status = 200
        self.summary_raw: str | None = None
        self.sse_status = 200
        self.sse_connections = 0
        self.index_status = 200
        self.index_headers: dict[str, str] = {}
        self.index_requests = 0
        self.sse_open = 0
        self.summary_requests = 0
        self.requests: list[tuple[str, str, Any]] = []
        self._events: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()
        self.server: TestServer | None = None

        self.app = web.Application()
        self.app.router.add_get("/", self._index)
        self.app.router.add_get("/api/control/summary", self._summary)
        self.app.router.add_get("/api/control/recordings", self._recordings)
        self.app.router.add_get("/api/control/channels", self._channels)
        self.app.router.add_get("/api/control/guide", self._guide)
        self.app.router.add_post("/api/control/record", self._record)
        self.app.router.add_post("/api/control/recordings/{rid}/stop", self._action)
        self.app.router.add_post("/api/control/recordings/{rid}/keep", self._action)
        self.app.router.add_get("/api/events", self._sse)

    @property
    def server_id(self) -> str:
        """Return the serverId this fake reports."""
        return self.summary["serverId"]

    @property
    def host(self) -> str:
        """Return the host the server listens on."""
        return HOST

    @property
    def port(self) -> int:
        """Return the port the server listens on."""
        assert self.server is not None
        return self.server.port

    def push_event(self, name: str, data: dict[str, Any] | str) -> None:
        """Queue a server-sent event for the connected client."""
        payload = data if isinstance(data, str) else json.dumps(data)
        self._events.put_nowait((name, payload))

    def push_raw(self, text: str) -> None:
        """Queue raw text for the event stream (comments, bad frames)."""
        self._events.put_nowait(("__raw__", text))

    def close_stream(self) -> None:
        """End the current event stream from the server side."""
        self._events.put_nowait(None)

    async def wait_for(self, predicate: Callable[[], bool], timeout: float = 5.0) -> None:
        """Wait for a condition on the fake, failing the test after a timeout."""
        async with asyncio.timeout(timeout):
            while not predicate():
                await asyncio.sleep(0.01)

    def _auth(self, request: web.Request, scope: str) -> web.Response | None:
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return web.json_response({"error": "Missing token."}, status=401)
        scopes = self.tokens.get(header.removeprefix("Bearer "))
        if scopes is None:
            return web.json_response({"error": "That token is not valid."}, status=401)
        if scope not in scopes:
            return web.json_response({"error": f"This token needs the {scope} scope."}, status=403)
        return None

    async def _index(self, request: web.Request) -> web.Response:
        """Serve Longwire's public web page, with whatever framing headers a test sets."""
        self.index_requests += 1
        self.requests.append(("GET", request.path, None))
        return web.Response(
            text="<!doctype html><title>Longwire</title><h1>Longwire</h1>",
            content_type="text/html",
            status=self.index_status,
            headers=self.index_headers,
        )

    async def _summary(self, request: web.Request) -> web.Response:
        self.summary_requests += 1
        self.requests.append(("GET", request.path, None))
        if (denied := self._auth(request, "read")) is not None:
            return denied
        if self.summary_raw is not None:
            return web.Response(text=self.summary_raw, content_type="application/json")
        if self.summary_status != 200:
            return web.json_response({"error": "Longwire is busy."}, status=self.summary_status)
        token = request.headers["Authorization"].removeprefix("Bearer ")
        return web.json_response({**self.summary, "scopes": sorted(self.tokens[token])})

    async def _guide(self, request: web.Request) -> web.Response:
        self.requests.append(("GET", request.path_qs, None))
        if (denied := self._auth(request, "read")) is not None:
            return denied
        rows = [
            row
            for row in self.guide
            if row["id"].startswith(f"{request.query.get('channelId', '')}|")
        ]
        return web.json_response({"programs": rows[: int(request.query.get("limit", "25"))]})

    async def _recordings(self, request: web.Request) -> web.Response:
        self.requests.append(("GET", request.path_qs, None))
        if (denied := self._auth(request, "read")) is not None:
            return denied
        rows = self.recordings
        if state := request.query.get("state"):
            wanted = {"scheduled": "scheduled", "recording": "recording", "done": "done"}[state]
            rows = [row for row in rows if row["status"] == wanted]
        return web.json_response({"recordings": rows[: int(request.query.get("limit", "50"))]})

    async def _channels(self, request: web.Request) -> web.Response:
        self.requests.append(("GET", request.path, None))
        if (denied := self._auth(request, "read")) is not None:
            return denied
        return web.json_response({"channels": self.channels})

    async def _record(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.requests.append(("POST", request.path, body))
        if (denied := self._auth(request, "record")) is not None:
            return denied
        if self.action_status != 200:
            return web.json_response(
                self.action_body or {"error": "Longwire could not record that."},
                status=self.action_status,
            )
        return web.json_response(self.record_response, status=self.record_status)

    async def _action(self, request: web.Request) -> web.Response:
        self.requests.append(("POST", request.path, None))
        if (denied := self._auth(request, "record")) is not None:
            return denied
        if self.action_status != 200:
            return web.json_response(
                self.action_body or {"error": "There is no such recording."},
                status=self.action_status,
            )
        return web.json_response({"ok": True})

    async def _sse(self, request: web.Request) -> web.StreamResponse:
        self.sse_connections += 1
        self.requests.append(("GET", request.path, None))
        if (denied := self._auth(request, "read")) is not None:
            return denied
        if self.sse_status != 200:
            return web.json_response({"error": "Events are down."}, status=self.sse_status)
        response = web.StreamResponse(
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"}
        )
        await response.prepare(request)
        await response.write(b": connected\n\n")
        self.sse_open += 1
        try:
            while True:
                item = await self._events.get()
                if item is None:
                    break
                name, payload = item
                if name == "__raw__":
                    await response.write(payload.encode())
                else:
                    await response.write(f"event: {name}\ndata: {payload}\n\n".encode())
        finally:
            self.sse_open -= 1
        return response


FakeFactory = Callable[[], Awaitable[FakeLongwire]]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load custom_components/longwire in every test."""


@pytest.fixture
def fake_factory(
    socket_enabled: None, aiohttp_server: Callable[..., Awaitable[TestServer]]
) -> FakeFactory:
    """Return a coroutine that starts another fake Longwire."""

    async def _make() -> FakeLongwire:
        fake = FakeLongwire()
        fake.server = await aiohttp_server(fake.app)
        return fake

    return _make


@pytest.fixture
async def fake_longwire(fake_factory: FakeFactory) -> FakeLongwire:
    """Start the fake Longwire server on a free local port."""
    return await fake_factory()


def make_entry(
    fake: FakeLongwire, token: str = TOKEN_FULL, unique_id: str | None = None, **extra: Any
) -> MockConfigEntry:
    """Build a config entry that points at a fake server (unique ID is its serverId)."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Longwire",
        unique_id=unique_id or fake.server_id,
        data={CONF_HOST: fake.host, CONF_PORT: fake.port, CONF_API_TOKEN: token},
        **extra,
    )


@pytest.fixture
def mock_config_entry(fake_longwire: FakeLongwire) -> MockConfigEntry:
    """Return a config entry with a full-access token."""
    return make_entry(fake_longwire)


@pytest.fixture
async def init_integration(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_longwire: FakeLongwire
) -> AsyncGenerator[MockConfigEntry]:
    """Set the integration up against the fake server, then unload it afterward."""
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    yield mock_config_entry
    if mock_config_entry.state is ConfigEntryState.LOADED:
        await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()
