"""Tests for setting the integration up and tearing it down."""

from __future__ import annotations

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.longwire.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState, SOURCE_REAUTH
from homeassistant.core import HomeAssistant

from .conftest import TOKEN_RECORD, FakeLongwire, make_entry


async def test_setup_and_unload(
    hass: HomeAssistant, init_integration: MockConfigEntry, fake_longwire: FakeLongwire
) -> None:
    """The entry loads, connects the event stream, and unloads cleanly."""
    assert init_integration.state is ConfigEntryState.LOADED
    await fake_longwire.wait_for(lambda: fake_longwire.sse_open == 1)

    await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.NOT_LOADED
    await fake_longwire.wait_for(lambda: fake_longwire.sse_open == 0)


async def test_host_port_unique_id_moves_to_server_id(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """An entry keyed by host:port is re-keyed once the server reports its serverId."""
    entry = make_entry(fake_longwire, unique_id=f"{fake_longwire.host}:{fake_longwire.port}")
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == fake_longwire.server_id
    await hass.config_entries.async_unload(entry.entry_id)


async def test_unreachable_server_retries(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """If Longwire is down at startup the entry waits and retries."""
    fake_longwire.summary_status = 503
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_bad_token_starts_reauth(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """A rejected token fails setup and asks the user for a new one."""
    entry = make_entry(fake_longwire, token="lw_revoked")
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_token_without_read_scope_starts_reauth(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A token that cannot read the summary is treated like a bad token."""
    entry = make_entry(fake_longwire, token=TOKEN_RECORD)
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN)
