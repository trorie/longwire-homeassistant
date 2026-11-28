"""Tests for the sidebar panel: registration, options, unload, mixed content and framing."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator, WebSocketGenerator

from custom_components.longwire.const import (
    CONF_PANEL,
    CONF_PANEL_ADMIN_ONLY,
    CONF_POLL_INTERVAL,
    PANEL_ICON,
    PANEL_STATIC_URL,
)
from custom_components.longwire.panel import (
    frame_ancestors_block,
    framing_blocked,
    is_mixed_content,
)
from homeassistant.components import frontend
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import FakeFactory, FakeLongwire, make_entry

DASHES = ("—", "–")


def longwire_panels(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """Return what the frontend would be told about every Longwire panel."""
    panels = hass.data.get(frontend.DATA_PANELS, {})
    return {
        path: panel.to_response()
        for path, panel in panels.items()
        if path.startswith("longwire")
    }


async def set_options(hass: HomeAssistant, entry: MockConfigEntry, **values: Any) -> None:
    """Submit the options form with the given values, then wait for the reload."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_POLL_INTERVAL: 60, **values}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


def suffix_path(entry: MockConfigEntry) -> str:
    """Return the URL path a panel gets when there are several servers."""
    return f"longwire-{entry.entry_id[-6:].lower()}"


# ---------------------------------------------------------------- registration


async def test_panel_is_registered_on_setup(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """One server gives one iframe panel named Communications at /longwire."""
    panels = longwire_panels(hass)

    assert list(panels) == ["longwire"]
    panel = panels["longwire"]
    assert panel["component_name"] == "iframe"
    assert panel["title"] == "Communications"
    assert panel["icon"] == "mdi:radio-tower" == PANEL_ICON
    assert panel["url_path"] == "longwire"
    assert panel["config"] == {"url": f"http://{fake_longwire.host}:{fake_longwire.port}"}
    assert panel["require_admin"] is False
    assert panel["show_in_sidebar"] is True
    assert panel["default_visible"] is True


async def test_frontend_websocket_lists_the_panel(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """The panel is in the get_panels answer the browser receives."""
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "get_panels"})
    reply = await client.receive_json()

    assert reply["success"]
    assert reply["result"]["longwire"]["title"] == "Communications"
    assert reply["result"]["longwire"]["component_name"] == "iframe"


# --------------------------------------------------------------------- options


@pytest.mark.parametrize(
    ("choice", "title"),
    [("communications", "Communications"), ("telecom", "Telecom"), ("longwire", "Longwire")],
)
async def test_options_change_the_title(
    hass: HomeAssistant, init_integration: MockConfigEntry, choice: str, title: str
) -> None:
    """The owner picks one of three sidebar titles."""
    await set_options(hass, init_integration, **{CONF_PANEL: choice})

    assert init_integration.state is ConfigEntryState.LOADED
    assert longwire_panels(hass)["longwire"]["title"] == title


async def test_options_turn_the_panel_off_and_on(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Turning the panel off removes it, and turning it on brings it back."""
    await set_options(hass, init_integration, **{CONF_PANEL: "off"})
    assert longwire_panels(hass) == {}
    assert init_integration.state is ConfigEntryState.LOADED

    await set_options(hass, init_integration, **{CONF_PANEL: "communications"})
    assert list(longwire_panels(hass)) == ["longwire"]


async def test_options_admins_only(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """The admins only option marks the panel admin only."""
    await set_options(hass, init_integration, **{CONF_PANEL_ADMIN_ONLY: True})
    assert longwire_panels(hass)["longwire"]["require_admin"] is True

    await set_options(hass, init_integration, **{CONF_PANEL_ADMIN_ONLY: False})
    assert longwire_panels(hass)["longwire"]["require_admin"] is False


async def test_options_form_defaults(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """The saved options hold the poll interval, the panel choice and the admin flag."""
    await set_options(hass, init_integration)

    assert init_integration.options == {
        CONF_POLL_INTERVAL: 60,
        CONF_PANEL: "communications",
        CONF_PANEL_ADMIN_ONLY: False,
    }


# ---------------------------------------------------------------------- unload


async def test_unload_removes_the_panel(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Unloading the entry takes the panel out of the sidebar."""
    assert longwire_panels(hass)

    await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()

    assert longwire_panels(hass) == {}


async def test_removing_the_entry_removes_the_panel(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Deleting the entry leaves no panel behind."""
    await hass.config_entries.async_remove(init_integration.entry_id)
    await hass.async_block_till_done()

    assert longwire_panels(hass) == {}


async def test_failed_setup_leaves_no_panel(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A server that is down never gets a panel."""
    fake_longwire.summary_status = 503
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert longwire_panels(hass) == {}


# ------------------------------------------------------------- several servers


async def test_two_entries_give_two_panels(
    hass: HomeAssistant,
    fake_longwire: FakeLongwire,
    fake_factory: FakeFactory,
) -> None:
    """With two servers each panel gets the entry suffix on its URL path."""
    other = await fake_factory()
    first, second = make_entry(fake_longwire), make_entry(other)
    for entry in (first, second):
        entry.add_to_hass(hass)
    await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()

    panels = longwire_panels(hass)
    assert set(panels) == {suffix_path(first), suffix_path(second)}
    assert panels[suffix_path(first)]["config"]["url"] == f"http://127.0.0.1:{fake_longwire.port}"
    assert panels[suffix_path(second)]["config"]["url"] == f"http://127.0.0.1:{other.port}"
    assert {panel["title"] for panel in panels.values()} == {"Communications"}

    await hass.config_entries.async_unload(first.entry_id)
    await hass.config_entries.async_unload(second.entry_id)


async def test_adding_and_removing_a_server_renames_the_first_path(
    hass: HomeAssistant,
    fake_longwire: FakeLongwire,
    fake_factory: FakeFactory,
) -> None:
    """The plain /longwire path is used only while there is a single server."""
    first = make_entry(fake_longwire)
    first.add_to_hass(hass)
    await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    assert list(longwire_panels(hass)) == ["longwire"]

    other = await fake_factory()
    second = make_entry(other)
    second.add_to_hass(hass)
    await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    assert set(longwire_panels(hass)) == {suffix_path(first), suffix_path(second)}

    await hass.config_entries.async_remove(second.entry_id)
    await hass.async_block_till_done()
    assert list(longwire_panels(hass)) == ["longwire"]

    await hass.config_entries.async_unload(first.entry_id)


async def test_one_panel_off_keeps_the_other(
    hass: HomeAssistant,
    fake_longwire: FakeLongwire,
    fake_factory: FakeFactory,
) -> None:
    """Each server has its own panel setting."""
    other = await fake_factory()
    first = make_entry(fake_longwire, options={CONF_PANEL: "off"})
    second = make_entry(other, options={CONF_PANEL: "telecom"})
    for entry in (first, second):
        entry.add_to_hass(hass)
    await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()

    panels = longwire_panels(hass)
    assert set(panels) == {suffix_path(second)}
    assert panels[suffix_path(second)]["title"] == "Telecom"

    await hass.config_entries.async_unload(first.entry_id)
    await hass.config_entries.async_unload(second.entry_id)


# ----------------------------------------------------------------- mixed content


@pytest.mark.parametrize(
    ("internal", "external"),
    [
        (None, "https://ha.example.com"),
        ("https://ha.local:8123", None),
        ("http://ha.local:8123", "https://ha.example.com"),
    ],
)
async def test_https_home_assistant_with_http_longwire_shows_the_explanation(
    hass: HomeAssistant,
    fake_longwire: FakeLongwire,
    internal: str | None,
    external: str | None,
) -> None:
    """The iframe would be blocked, so the panel is the explanation page instead."""
    hass.config.internal_url = internal
    hass.config.external_url = external
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    panel = longwire_panels(hass)["longwire"]
    assert panel["component_name"] == "custom"
    assert panel["title"] == "Communications"
    assert panel["icon"] == PANEL_ICON
    config = panel["config"]
    assert config["reason"] == "mixed_content"
    assert config["url"] == f"http://{fake_longwire.host}:{fake_longwire.port}"
    assert config["_panel_custom"]["name"] == "longwire-panel"
    assert config["_panel_custom"]["module_url"].startswith(PANEL_STATIC_URL + "/")
    assert fake_longwire.index_requests == 0  # no need to look at the headers

    await hass.config_entries.async_unload(entry.entry_id)
    assert longwire_panels(hass) == {}


async def test_http_home_assistant_with_http_longwire_uses_the_iframe(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """Both on http is fine."""
    hass.config.internal_url = "http://ha.local:8123"
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert longwire_panels(hass)["longwire"]["component_name"] == "iframe"
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("ha_urls", "longwire_url", "expected"),
    [
        (["https://ha.example.com"], "http://192.168.1.5:8420", True),
        (["http://ha.local:8123", "https://ha.example.com"], "http://192.168.1.5:8420", True),
        (["https://ha.example.com"], "https://longwire.example.com", False),
        (["http://ha.local:8123"], "http://192.168.1.5:8420", False),
        (["http://ha.local:8123"], "https://longwire.example.com", False),
        ([], "http://192.168.1.5:8420", False),
        (["not a url"], "http://192.168.1.5:8420", False),
    ],
)
def test_is_mixed_content(ha_urls: list[str], longwire_url: str, expected: bool) -> None:
    """Only an http Longwire inside an https Home Assistant is blocked."""
    assert is_mixed_content(ha_urls, longwire_url) is expected


# ------------------------------------------------------------------------ framing


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Frame-Options": "DENY"},
        {"X-Frame-Options": "sameorigin"},
        {"X-Frame-Options": "SAMEORIGIN, DENY"},
        {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'"},
        {"Content-Security-Policy": "frame-ancestors 'self'"},
        {"Content-Security-Policy": "frame-ancestors https://other.example.com"},
    ],
)
async def test_longwire_refusing_to_be_framed_shows_the_explanation(
    hass: HomeAssistant, fake_longwire: FakeLongwire, headers: dict[str, str]
) -> None:
    """Headers that forbid framing turn the panel into the explanation page."""
    fake_longwire.index_headers = headers
    hass.config.internal_url = "http://ha.local:8123"
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    panel = longwire_panels(hass)["longwire"]
    assert panel["component_name"] == "custom"
    assert panel["config"]["reason"] == "framing"
    assert fake_longwire.index_requests == 1
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Frame-Options": "ALLOW-FROM http://ha.local:8123"},
        {"Content-Security-Policy": "default-src 'self'"},
        {"Content-Security-Policy": "frame-ancestors http://ha.local:8123"},
        {"Content-Security-Policy": "frame-ancestors 'self' http://ha.local:8123"},
        {"Content-Security-Policy": "frame-ancestors *"},
    ],
)
async def test_longwire_allowing_framing_uses_the_iframe(
    hass: HomeAssistant, fake_longwire: FakeLongwire, headers: dict[str, str]
) -> None:
    """No framing header, or one that names Home Assistant, keeps the iframe."""
    fake_longwire.index_headers = headers
    hass.config.internal_url = "http://ha.local:8123"
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert longwire_panels(hass)["longwire"]["component_name"] == "iframe"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_framing_headers_count_whatever_the_status(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """The headers of the page decide, even when the page itself answers with an error."""
    fake_longwire.index_status = 500
    fake_longwire.index_headers = {"X-Frame-Options": "DENY"}
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert longwire_panels(hass)["longwire"]["config"].get("reason") == "framing"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_unreachable_home_page_keeps_the_iframe(
    hass: HomeAssistant, fake_longwire: FakeLongwire, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A network error while checking the headers does not remove the panel."""
    import aiohttp

    from custom_components.longwire import panel as panel_module

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise aiohttp.ClientConnectionError

    monkeypatch.setattr(panel_module, "_fetch_framing_headers", boom)
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert longwire_panels(hass)["longwire"]["component_name"] == "iframe"
    await hass.config_entries.async_unload(entry.entry_id)


def test_content_security_policy_wins_over_x_frame_options() -> None:
    """Browsers ignore X-Frame-Options when frame-ancestors is present."""
    origins = ["http://ha.local:8123"]
    assert framing_blocked(["DENY"], ["frame-ancestors http://ha.local:8123"], origins) is False
    assert framing_blocked(["SAMEORIGIN"], ["frame-ancestors 'none'"], origins) is True


def test_every_policy_must_allow_framing() -> None:
    """Two policies in one header are both enforced."""
    origins = ["http://ha.local:8123"]
    both = ["frame-ancestors http://ha.local:8123, frame-ancestors 'none'"]
    assert framing_blocked([], both, origins) is True


def test_framing_blocked_without_any_header() -> None:
    """Nothing to refuse means nothing is blocked."""
    assert framing_blocked([], [], ["http://ha.local:8123"]) is False


def test_framing_blocked_ignores_a_policy_without_frame_ancestors() -> None:
    """A policy about scripts says nothing about framing."""
    assert framing_blocked([], ["script-src 'self'"], ["http://ha.local:8123"]) is False


@pytest.mark.parametrize(
    ("sources", "origins", "expected"),
    [
        (["'none'"], ["http://ha.local:8123"], True),
        (["'self'"], ["http://ha.local:8123"], True),
        (["*"], ["http://ha.local:8123"], False),
        (["*"], [], False),
        (["http:"], ["http://ha.local:8123"], False),
        (["https:"], ["http://ha.local:8123"], True),
        (["http://ha.local:8123"], ["http://ha.local:8123"], False),
        (["http://ha.local:8123"], ["http://ha.local:9000"], True),
        (["http://ha.local"], ["http://ha.local:80"], False),
        (["ha.local:8123"], ["http://ha.local:8123"], False),
        (["ha.local:8123"], ["https://ha.local:8123"], False),
        (["ha.local"], ["https://ha.local"], False),
        (["http://ha.local:*"], ["http://ha.local:8123"], False),
        (["*.example.com"], ["https://ha.example.com"], False),
        (["*.example.com"], ["https://example.com"], True),
        (["https://*.example.com"], ["http://ha.example.com"], True),
        (["https://ha.example.com"], ["http://ha.example.com"], True),
        (["https://ha.example.com"], ["http://ha.local:8123", "https://ha.example.com"], False),
        (["https://ha.example.com"], [], True),
        (["http://ha.local:8123/path"], ["http://ha.local:8123"], False),
        (["'none'", "http://ha.local:8123"], ["http://ha.local:8123"], False),
        ([], ["http://ha.local:8123"], True),
    ],
)
def test_frame_ancestors_block(sources: list[str], origins: list[str], expected: bool) -> None:
    """frame-ancestors is matched against every address Home Assistant is known by."""
    assert frame_ancestors_block(sources, origins) is expected


# ------------------------------------------------------------------ built-in page


async def test_built_in_page_is_served(
    hass: HomeAssistant, init_integration: MockConfigEntry, hass_client: ClientSessionGenerator
) -> None:
    """The explanation panel script is served through a static path."""
    client = await hass_client()
    response = await client.get(f"{PANEL_STATIC_URL}/longwire-panel.js")

    assert response.status == 200
    text = await response.text()
    assert 'customElements.define("longwire-panel"' in text
    assert "Open Longwire in a new tab" in text


def test_no_dashes_in_the_built_in_page_or_titles() -> None:
    """No em or en dashes anywhere a person can read."""
    from pathlib import Path

    from custom_components.longwire import panel as panel_module

    root = Path(panel_module.__file__).parent
    for path in (root / "www" / "longwire-panel.js", root / "panel.py", root / "const.py"):
        text = path.read_text(encoding="utf-8")
        for dash in DASHES:
            assert dash not in text, f"{path.name} contains a dash character"
    for title in panel_module.PANEL_TITLES.values():
        assert not any(dash in title for dash in DASHES)
