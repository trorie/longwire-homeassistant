"""Build translations/en.json from strings.json.

Home Assistant core resolves ``[%key:...%]`` references while building its own
translations. A custom integration ships the resolved text itself, so this
script does the same job for the few references this integration uses.

Run from the repository root:  python scripts/sync_translations.py
Use --check to fail when translations/en.json is out of date.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any

PACKAGE = Path(__file__).resolve().parent.parent / "custom_components" / "longwire"
STRINGS = PACKAGE / "strings.json"
TARGET = PACKAGE / "translations" / "en.json"

# The handful of shared Home Assistant strings this integration points at.
COMMON: dict[str, str] = {
    "common::config_flow::data::host": "Host",
    "common::config_flow::data::port": "Port",
    "common::config_flow::error::unknown": "Unexpected error",
    "common::config_flow::abort::already_configured_device": "Device is already configured",
    "common::config_flow::abort::reauth_successful": "Re-authentication was successful",
}

REFERENCE = re.compile(r"^\[%key:(?P<path>[^%]+)%\]$")


def lookup(root: dict[str, Any], path: str) -> str:
    """Resolve a ``component::longwire::...`` or ``common::...`` reference."""
    if path in COMMON:
        return COMMON[path]
    parts = path.split("::")
    if parts[:2] != ["component", "longwire"]:
        raise KeyError(f"Unknown reference: {path}")
    node: Any = root
    for part in parts[2:]:
        node = node[part]
    return resolve(root, node)


def resolve(root: dict[str, Any], node: Any) -> Any:
    """Return node with every key reference replaced by its text."""
    if isinstance(node, dict):
        return {key: resolve(root, value) for key, value in node.items()}
    if isinstance(node, str):
        match = REFERENCE.match(node)
        if match:
            return lookup(root, match.group("path"))
    return node


def build() -> str:
    """Return the text that translations/en.json should contain."""
    strings = json.loads(STRINGS.read_text(encoding="utf-8"))
    return json.dumps(resolve(strings, strings), indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    """Write, or with --check verify, translations/en.json."""
    expected = build()
    if "--check" in sys.argv:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != expected:
            print("translations/en.json is out of date; run scripts/sync_translations.py")
            return 1
        return 0
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(expected, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
