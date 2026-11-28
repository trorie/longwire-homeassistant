"""Constants for the Longwire integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Final

DOMAIN: Final = "longwire"
NAME: Final = "Longwire"
LOGGER = logging.getLogger(__package__)

CONF_API_TOKEN: Final = "token"
CONF_POLL_INTERVAL: Final = "poll_interval"

DEFAULT_PORT: Final = 8420
DEFAULT_POLL_INTERVAL: Final = 60
MIN_POLL_INTERVAL: Final = 15
MAX_POLL_INTERVAL: Final = 3600

# While the SSE stream is connected, polling only acts as a safety net, because
# disk space and hours left change continuously and have no event of their own.
SSE_SAFETY_POLL_INTERVAL: Final = timedelta(minutes=10)
SSE_BACKOFF_START: Final = 1.0
SSE_BACKOFF_MAX: Final = 60.0
SSE_READ_TIMEOUT: Final = 75.0  # Longwire sends ": keep-alive" every 25 s

SSDP_DEVICE_TYPE: Final = "urn:futuremaven-com:service:longwire:1"

# Fired on the Home Assistant event bus for every Longwire server-sent event.
BUS_EVENT: Final = "longwire_event"

SERVICE_RECORD: Final = "record"
SERVICE_STOP_RECORDING: Final = "stop_recording"
SERVICE_KEEP_RECORDING: Final = "keep_recording"

ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_CHANNEL_ID: Final = "channel_id"
ATTR_MINUTES: Final = "minutes"
ATTR_PROGRAM_ID: Final = "program_id"
ATTR_DRY_RUN: Final = "dry_run"
ATTR_RECORDING_ID: Final = "recording_id"

# The sidebar panel.
CONF_PANEL: Final = "panel"
CONF_PANEL_ADMIN_ONLY: Final = "panel_admin_only"

PANEL_COMMUNICATIONS: Final = "communications"
PANEL_TELECOM: Final = "telecom"
PANEL_LONGWIRE: Final = "longwire"
PANEL_OFF: Final = "off"
DEFAULT_PANEL: Final = PANEL_COMMUNICATIONS

PANEL_ICON: Final = "mdi:radio-tower"
PANEL_URL_PATH: Final = "longwire"
PANEL_STATIC_URL: Final = "/longwire_panel"
PANEL_MODULE_FILE: Final = "longwire-panel.js"
PANEL_ELEMENT: Final = "longwire-panel"

PANEL_REASON_MIXED_CONTENT: Final = "mixed_content"
PANEL_REASON_FRAMING: Final = "framing"
