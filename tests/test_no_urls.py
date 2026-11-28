"""Longwire promises never to send stream URLs; Home Assistant must never show one."""

from __future__ import annotations

import re
from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import FakeLongwire

URL_LIKE = re.compile(r"[a-z][a-z0-9+.-]*://|\.m3u8|\.ts\b", re.IGNORECASE)


def walk(value: Any) -> list[str]:
    """Return every string inside a nested value, keys included."""
    if isinstance(value, dict):
        found: list[str] = []
        for key, item in value.items():
            found.append(str(key))
            found.extend(walk(item))
        return found
    if isinstance(value, (list, tuple, set)):
        return [text for item in value for text in walk(item)]
    return [str(value)]


async def test_no_entity_state_or_attribute_contains_a_url(
    hass: HomeAssistant, fake_longwire: FakeLongwire, mock_config_entry: MockConfigEntry
) -> None:
    """Even if a server wrongly sent URLs, none reaches a state or attribute."""
    bad = "http://192.168.1.5:8420/stream/abc.m3u8"
    fake_longwire.summary["streamUrl"] = bad
    fake_longwire.summary["playlistUrl"] = "https://provider.example/list.m3u8"
    fake_longwire.summary["providerLogin"] = {"user": "x", "url": bad}
    for item in fake_longwire.summary["recordingNow"]:
        item["streamUrl"] = bad
        item["url"] = bad
    fake_longwire.summary["next"]["playlistUrl"] = bad
    fake_longwire.summary["disk"]["path"] = "rtsp://nas/recordings"
    fake_longwire.summary["tuners"]["streamUrl"] = bad

    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    entity_ids = [
        entity.entity_id
        for entity in er.async_entries_for_config_entry(registry, mock_config_entry.entry_id)
    ]
    assert len(entity_ids) == 7
    for entity_id in entity_ids:
        state = hass.states.get(entity_id)
        assert state is not None
        for text in walk([state.state, dict(state.attributes)]):
            assert not URL_LIKE.search(text), f"{entity_id} exposes {text!r}"
            assert "provider" not in text.lower()

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
