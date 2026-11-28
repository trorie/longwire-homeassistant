"""Tests for the Longwire config flow."""

from __future__ import annotations

import socket
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.longwire.const import (
    CONF_API_TOKEN,
    CONF_PANEL,
    CONF_PANEL_ADMIN_ONLY,
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    SSDP_DEVICE_TYPE,
)
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo

from .conftest import TOKEN_FULL, TOKEN_READ, TOKEN_RECORD, FakeLongwire, make_entry


def free_port() -> int:
    """Return a local port nothing is listening on."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def start_user_flow(hass: HomeAssistant) -> str:
    """Open the manual flow and return its id."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result["flow_id"]


def ssdp_info(fake: FakeLongwire, location: str | None = "") -> SsdpServiceInfo:
    """Build a discovery reply that points at a fake server."""
    if location == "":
        location = f"http://{fake.host}:{fake.port}/description.xml"
    return SsdpServiceInfo(
        ssdp_usn=f"uuid:longwire::{SSDP_DEVICE_TYPE}",
        ssdp_st=SSDP_DEVICE_TYPE,
        ssdp_location=location,
        upnp={"deviceType": SSDP_DEVICE_TYPE, "friendlyName": "Longwire"},
    )


async def test_user_flow_success(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """The manual path creates an entry keyed by host and port."""
    flow_id = await start_user_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {CONF_HOST: fake_longwire.host, CONF_PORT: fake_longwire.port, CONF_API_TOKEN: TOKEN_FULL},
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Longwire"
    assert result["data"] == {
        CONF_HOST: fake_longwire.host,
        CONF_PORT: fake_longwire.port,
        CONF_API_TOKEN: TOKEN_FULL,
    }
    entry = result["result"]
    assert entry.unique_id == fake_longwire.server_id
    assert entry.state is ConfigEntryState.LOADED
    await hass.config_entries.async_unload(entry.entry_id)


async def test_unique_id_falls_back_to_host_and_port(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A server that reports no serverId is keyed by host and port."""
    del fake_longwire.summary["serverId"]
    flow_id = await start_user_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {CONF_HOST: fake_longwire.host, CONF_PORT: fake_longwire.port, CONF_API_TOKEN: TOKEN_FULL},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == f"{fake_longwire.host}:{fake_longwire.port}"
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_known_server_at_a_new_address_updates_the_entry(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """Adding a server we already know by serverId aborts and keeps its new address."""
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_HOST: "10.9.9.9", CONF_PORT: 9999}
    )
    flow_id = await start_user_flow(hass)

    with patch("custom_components.longwire.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {
                CONF_HOST: fake_longwire.host,
                CONF_PORT: fake_longwire.port,
                CONF_API_TOKEN: TOKEN_FULL,
            },
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == fake_longwire.host
    assert entry.data[CONF_PORT] == fake_longwire.port


async def test_user_flow_default_port_is_8420(hass: HomeAssistant) -> None:
    """The port field defaults to 8420."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    schema = result["data_schema"].schema
    port_key = next(key for key in schema if key == CONF_PORT)
    assert port_key.default() == 8420


async def test_user_flow_tidies_input(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """Spaces and a pasted 'Bearer ' prefix are removed."""
    flow_id = await start_user_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {
            CONF_HOST: f"  {fake_longwire.host} ",
            CONF_PORT: fake_longwire.port,
            CONF_API_TOKEN: f" Bearer {TOKEN_FULL} ",
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == fake_longwire.host
    assert result["data"][CONF_API_TOKEN] == TOKEN_FULL
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_user_flow_warns_when_the_token_cannot_record(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A read-only token gets a warning step before the entry is created."""
    flow_id = await start_user_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {CONF_HOST: fake_longwire.host, CONF_PORT: fake_longwire.port, CONF_API_TOKEN: TOKEN_READ},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "record_scope_warning"
    assert not hass.config_entries.async_entries(DOMAIN)

    result = await hass.config_entries.flow.async_configure(flow_id, {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_API_TOKEN] == TOKEN_READ
    assert result["result"].unique_id == fake_longwire.server_id
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_ssdp_flow_warns_when_the_token_cannot_record(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """The discovery path shows the same warning."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_SSDP},
        data=ssdp_info(fake_longwire),
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: TOKEN_READ}
    )
    assert result["step_id"] == "record_scope_warning"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_no_warning_when_an_older_server_sends_no_scopes(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """If the summary has no scopes field there is nothing to warn about."""
    fake_longwire.summary_raw = '{"version": "0.9.9", "serverId": "srv_old"}'
    flow_id = await start_user_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {CONF_HOST: fake_longwire.host, CONF_PORT: fake_longwire.port, CONF_API_TOKEN: TOKEN_READ},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "srv_old"
    await hass.config_entries.async_unload(result["result"].entry_id)


@pytest.mark.parametrize(
    ("token", "port_offset", "error"),
    [
        ("lw_wrong", False, "invalid_auth"),
        (TOKEN_RECORD, False, "insufficient_scope"),
        (TOKEN_FULL, True, "cannot_connect"),
    ],
)
async def test_user_flow_errors_then_recovers(
    hass: HomeAssistant,
    fake_longwire: FakeLongwire,
    token: str,
    port_offset: bool,
    error: str,
) -> None:
    """Each failure shows its error, and the same form can then succeed."""
    flow_id = await start_user_flow(hass)
    port = free_port() if port_offset else fake_longwire.port

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_HOST: fake_longwire.host, CONF_PORT: port, CONF_API_TOKEN: token}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {CONF_HOST: fake_longwire.host, CONF_PORT: fake_longwire.port, CONF_API_TOKEN: TOKEN_FULL},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_user_flow_unexpected_error(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """Anything unexpected is shown as 'unknown'."""
    flow_id = await start_user_flow(hass)

    with patch(
        "custom_components.longwire.config_flow.LongwireClient.async_get_summary",
        side_effect=RuntimeError("boom"),
    ):
        result = await hass.config_entries.flow.async_configure(
            flow_id,
            {
                CONF_HOST: fake_longwire.host,
                CONF_PORT: fake_longwire.port,
                CONF_API_TOKEN: TOKEN_FULL,
            },
        )

    assert result["errors"] == {"base": "unknown"}


async def test_user_flow_server_error_is_cannot_connect(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A server that answers with an error is reported as cannot_connect."""
    fake_longwire.summary_status = 500
    flow_id = await start_user_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {CONF_HOST: fake_longwire.host, CONF_PORT: fake_longwire.port, CONF_API_TOKEN: TOKEN_FULL},
    )

    assert result["errors"] == {"base": "cannot_connect"}


async def test_duplicate_is_aborted(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """The same host and port cannot be added twice."""
    make_entry(fake_longwire).add_to_hass(hass)
    flow_id = await start_user_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {CONF_HOST: fake_longwire.host, CONF_PORT: fake_longwire.port, CONF_API_TOKEN: TOKEN_FULL},
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_ssdp_flow_asks_only_for_the_token(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """Discovery fills in host and port, then asks for the token only."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_SSDP},
        data=ssdp_info(fake_longwire),
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert list(result["data_schema"].schema) == [CONF_API_TOKEN]
    assert result["description_placeholders"] == {
        "host": fake_longwire.host,
        "port": str(fake_longwire.port),
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: TOKEN_FULL}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_HOST: fake_longwire.host,
        CONF_PORT: fake_longwire.port,
        CONF_API_TOKEN: TOKEN_FULL,
    }
    assert result["result"].unique_id == fake_longwire.server_id
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_ssdp_flow_for_a_known_server_at_a_new_address(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """Once the token shows the serverId is known, discovery aborts and updates the address."""
    entry = make_entry(fake_longwire)
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_HOST: "10.9.9.9", CONF_PORT: 9999}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_SSDP},
        data=ssdp_info(fake_longwire),
    )
    assert result["step_id"] == "discovery_confirm"

    with patch("custom_components.longwire.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_TOKEN: TOKEN_FULL}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == fake_longwire.host
    assert entry.data[CONF_PORT] == fake_longwire.port


async def test_ssdp_flow_bad_token_then_good(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A wrong token on the discovery form shows an error and allows a retry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_SSDP},
        data=ssdp_info(fake_longwire),
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "lw_wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert result["errors"] == {"base": "invalid_auth"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: TOKEN_FULL}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_ssdp_already_configured(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """Discovery of a server that is already set up is aborted."""
    make_entry(fake_longwire).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_SSDP},
        data=ssdp_info(fake_longwire),
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize("location", [None, "not a url"])
async def test_ssdp_without_usable_location(
    hass: HomeAssistant, fake_longwire: FakeLongwire, location: str | None
) -> None:
    """A discovery reply with no host is aborted."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_SSDP},
        data=ssdp_info(fake_longwire, location),
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_host"


async def test_ssdp_location_without_port_uses_default(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """If the location has no port the default 8420 is used."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_SSDP},
        data=ssdp_info(fake_longwire, "http://192.168.1.50/description.xml"),
    )

    assert result["description_placeholders"] == {"host": "192.168.1.50", "port": "8420"}


async def test_reauth_flow(hass: HomeAssistant, fake_longwire: FakeLongwire) -> None:
    """A new token replaces the old one and the entry reloads."""
    entry = make_entry(fake_longwire, token="lw_expired")
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"]["host"] == fake_longwire.host
    assert result["description_placeholders"]["port"] == str(fake_longwire.port)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: TOKEN_FULL}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_API_TOKEN] == TOKEN_FULL
    assert entry.state is ConfigEntryState.LOADED
    await hass.config_entries.async_unload(entry.entry_id)


async def test_reauth_flow_refuses_a_different_server(
    hass: HomeAssistant, fake_longwire: FakeLongwire
) -> None:
    """A token that works but belongs to another Longwire is not accepted."""
    entry = make_entry(fake_longwire, token="lw_expired", unique_id="srv_somebody_else")
    entry.add_to_hass(hass)

    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: TOKEN_FULL}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_server"
    assert entry.data[CONF_API_TOKEN] == "lw_expired"


@pytest.mark.parametrize(
    ("token", "closed", "error"),
    [
        ("lw_wrong", False, "invalid_auth"),
        (TOKEN_RECORD, False, "insufficient_scope"),
        (TOKEN_READ, True, "cannot_connect"),
    ],
)
async def test_reauth_flow_errors(
    hass: HomeAssistant,
    fake_longwire: FakeLongwire,
    token: str,
    closed: bool,
    error: str,
) -> None:
    """Reauth shows the same errors as setup and keeps the old token."""
    entry = make_entry(fake_longwire, token="lw_expired")
    entry.add_to_hass(hass)
    if closed:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_PORT: free_port()}
        )

    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: token}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert entry.data[CONF_API_TOKEN] == "lw_expired"


async def test_options_flow(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """The poll interval can be changed, and the entry reloads with it."""
    entry = init_integration
    assert entry.runtime_data.coordinator.configured_interval.total_seconds() == (
        DEFAULT_POLL_INTERVAL
    )

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_POLL_INTERVAL: 120}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        CONF_POLL_INTERVAL: 120,
        CONF_PANEL: "communications",
        CONF_PANEL_ADMIN_ONLY: False,
    }
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.coordinator.configured_interval.total_seconds() == 120


async def test_options_flow_rejects_too_small_interval(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """An interval below the minimum is refused by the form."""
    import voluptuous as vol

    result = await hass.config_entries.options.async_init(init_integration.entry_id)
    with pytest.raises(vol.Invalid):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_POLL_INTERVAL: 1}
        )
