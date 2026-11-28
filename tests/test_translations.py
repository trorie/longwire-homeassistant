"""Checks on the user-facing strings."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "custom_components" / "longwire"
DASHES = ("—", "–")


def _load_sync_script() -> Any:
    spec = importlib.util.spec_from_file_location(
        "sync_translations", ROOT / "scripts" / "sync_translations.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _strings(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [text for value in node.values() for text in _strings(value)]
    if isinstance(node, list):
        return [text for value in node for text in _strings(value)]
    return [node] if isinstance(node, str) else []


def test_en_json_is_in_sync_with_strings_json() -> None:
    """translations/en.json is exactly strings.json with references resolved."""
    sync = _load_sync_script()
    assert (PACKAGE / "translations" / "en.json").read_text(encoding="utf-8") == sync.build()


def test_no_unresolved_references_or_dashes() -> None:
    """Shipped translations have no [%key%] leftovers and no em or en dashes."""
    for name in ("strings.json", "translations/en.json"):
        text = (PACKAGE / name).read_text(encoding="utf-8")
        for dash in DASHES:
            assert dash not in text, f"{name} contains a dash character"
    panel_js = PACKAGE / "www" / "longwire-panel.js"
    for dash in DASHES:
        assert dash not in panel_js.read_text(encoding="utf-8")
    shipped = json.loads((PACKAGE / "translations" / "en.json").read_text(encoding="utf-8"))
    assert not [text for text in _strings(shipped) if "[%key" in text]


def test_every_service_is_described() -> None:
    """services.yaml and strings.json describe the same services and fields."""
    services = yaml.safe_load((PACKAGE / "services.yaml").read_text(encoding="utf-8"))
    strings = json.loads((PACKAGE / "strings.json").read_text(encoding="utf-8"))["services"]

    assert set(services) == set(strings)
    for name, definition in services.items():
        assert set(definition["fields"]) == set(strings[name]["fields"])


def test_exception_keys_used_in_code_exist() -> None:
    """Every translation_key in the code has an entry under exceptions."""
    strings = json.loads((PACKAGE / "strings.json").read_text(encoding="utf-8"))["exceptions"]
    used: set[str] = set()
    for name in ("services.py", "coordinator.py"):
        text = (PACKAGE / name).read_text(encoding="utf-8")
        used |= set(re.findall(r'translation_key="([a-z_]+)"', text))
        used |= set(re.findall(r'_error\(\s*\w+,\s*"([a-z_]+)"', text))

    assert used
    assert used <= set(strings)
