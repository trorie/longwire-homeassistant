"""Config flow for Longwire: SSDP discovery, manual setup, reauth and options."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo

from .api import (
    LongwireAuthError,
    LongwireClient,
    LongwireConnectionError,
    LongwireResponseError,
    LongwireScopeError,
    LongwireSummary,
)
from .const import (
    CONF_API_TOKEN,
    CONF_PANEL,
    CONF_PANEL_ADMIN_ONLY,
    CONF_POLL_INTERVAL,
    DEFAULT_PANEL,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_PORT,
    DOMAIN,
    LOGGER,
    MAX_POLL_INTERVAL,
    MIN_POLL_INTERVAL,
    NAME,
    PANEL_COMMUNICATIONS,
    PANEL_LONGWIRE,
    PANEL_OFF,
    PANEL_TELECOM,
)

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

TOKEN_SCHEMA = vol.Schema({vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR})

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=65535)
        ),
        vol.Required(CONF_API_TOKEN): TOKEN_SELECTOR,
    }
)

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_POLL_INTERVAL, default=DEFAULT_POLL_INTERVAL): NumberSelector(
            NumberSelectorConfig(
                min=MIN_POLL_INTERVAL,
                max=MAX_POLL_INTERVAL,
                step=1,
                unit_of_measurement="s",
                mode=NumberSelectorMode.BOX,
            )
        ),
        vol.Required(CONF_PANEL, default=DEFAULT_PANEL): SelectSelector(
            SelectSelectorConfig(
                options=[PANEL_COMMUNICATIONS, PANEL_TELECOM, PANEL_LONGWIRE, PANEL_OFF],
                mode=SelectSelectorMode.DROPDOWN,
                translation_key=CONF_PANEL,
            )
        ),
        vol.Required(CONF_PANEL_ADMIN_ONLY, default=False): BooleanSelector(),
    }
)


def clean_token(raw: str) -> str:
    """Trim a pasted token, and drop a leading 'Bearer ' if it came along."""
    token = raw.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


def address_id(host: str, port: int) -> str:
    """Return host:port, the stand-in unique ID for a server that reports no serverId."""
    return f"{host.lower()}:{port}"


def unique_id_for(summary: LongwireSummary, host: str, port: int) -> str:
    """Return the unique ID for a server: its serverId, or host:port if it has none."""
    return summary.server_id or address_id(host, port)


class LongwireConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Longwire."""

    VERSION = 1

    def __init__(self) -> None:
        """Start with nothing discovered."""
        self._host: str | None = None
        self._port: int = DEFAULT_PORT
        self._pending_data: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> LongwireOptionsFlow:
        """Return the options flow."""
        return LongwireOptionsFlow()

    async def _async_validate(
        self, host: str, port: int, token: str
    ) -> tuple[str | None, LongwireSummary | None]:
        """Try the token against the summary. Return (error key, None) or (None, summary)."""
        client = LongwireClient(async_get_clientsession(self.hass), host, port, token)
        try:
            summary = await client.async_get_summary()
        except LongwireAuthError:
            return "invalid_auth", None
        except LongwireScopeError:
            return "insufficient_scope", None
        except (LongwireConnectionError, LongwireResponseError):
            return "cannot_connect", None
        except Exception:
            LOGGER.exception("Unexpected error while checking the Longwire token")
            return "unknown", None
        return None, summary

    async def _async_create(
        self, summary: LongwireSummary, host: str, port: int, token: str
    ) -> ConfigFlowResult:
        """Key the entry by serverId (or host:port), then create it unless it exists."""
        await self.async_set_unique_id(unique_id_for(summary, host, port))
        # A known server that is added again keeps its entry, with the new address and token.
        data = {CONF_HOST: host, CONF_PORT: port, CONF_API_TOKEN: token}
        self._abort_if_unique_id_configured(updates=data)
        self._pending_data = data
        if summary.scopes is not None and "record" not in summary.scopes:
            return await self.async_step_record_scope_warning()
        return self.async_create_entry(title=NAME, data=data)

    async def async_step_record_scope_warning(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Warn that the token cannot record, then let the user add Longwire anyway."""
        if user_input is not None:
            return self.async_create_entry(title=NAME, data=self._pending_data)
        return self.async_show_form(step_id="record_scope_warning")

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for host, port and token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input[CONF_PORT]
            token = clean_token(user_input[CONF_API_TOKEN])
            error, summary = await self._async_validate(host, port, token)
            if summary is not None:
                return await self._async_create(summary, host, port, token)
            errors["base"] = error or "unknown"
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_ssdp(self, discovery_info: SsdpServiceInfo) -> ConfigFlowResult:
        """Handle a Longwire server announcing itself."""
        try:
            parsed = urlparse(discovery_info.ssdp_location or "")
            host = parsed.hostname
            port = parsed.port or DEFAULT_PORT
        except ValueError:
            host = None
        if not host:
            return self.async_abort(reason="no_host")
        self._host, self._port = host, port

        # Discovery has no token yet, so the serverId is not known. Skip servers that are
        # already set up at this address, whatever their entry is keyed by.
        for entry in self._async_current_entries(include_ignore=False):
            if (
                str(entry.data.get(CONF_HOST, "")).lower() == host.lower()
                and entry.data.get(CONF_PORT) == port
            ):
                raise AbortFlow("already_configured")
        await self.async_set_unique_id(address_id(host, port))
        self._abort_if_unique_id_configured()
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask only for the token, because the address is already known."""
        assert self._host is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            token = clean_token(user_input[CONF_API_TOKEN])
            error, summary = await self._async_validate(self._host, self._port, token)
            if summary is not None:
                return await self._async_create(summary, self._host, self._port, token)
            errors["base"] = error or "unknown"
        return self.async_show_form(
            step_id="discovery_confirm",
            data_schema=TOKEN_SCHEMA,
            description_placeholders={"host": self._host, "port": str(self._port)},
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start re-entering the token."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new token for an existing server."""
        entry = self._get_reauth_entry()
        host, port = entry.data[CONF_HOST], entry.data[CONF_PORT]
        errors: dict[str, str] = {}
        if user_input is not None:
            token = clean_token(user_input[CONF_API_TOKEN])
            error, summary = await self._async_validate(host, port, token)
            if summary is not None:
                if summary.server_id and entry.unique_id not in (
                    summary.server_id,
                    address_id(host, port),
                ):
                    return self.async_abort(reason="wrong_server")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_API_TOKEN: token}
                )
            errors["base"] = error or "unknown"
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=TOKEN_SCHEMA,
            description_placeholders={"host": host, "port": str(port)},
            errors=errors,
        )


class LongwireOptionsFlow(OptionsFlowWithReload):
    """Options: how often to poll, and the sidebar panel."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the poll interval and the sidebar panel."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_POLL_INTERVAL: int(user_input[CONF_POLL_INTERVAL]),
                    CONF_PANEL: user_input[CONF_PANEL],
                    CONF_PANEL_ADMIN_ONLY: bool(user_input[CONF_PANEL_ADMIN_ONLY]),
                }
            )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
