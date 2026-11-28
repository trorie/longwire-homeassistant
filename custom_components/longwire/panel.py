"""The Longwire sidebar panel.

Normally the panel is Home Assistant's own iframe panel pointed at Longwire's web
interface. Two things stop an iframe from working, and in both cases the panel becomes a
small built-in page that says why and offers a button that opens Longwire in a new tab:

* Home Assistant is served over https and Longwire over http. Browsers refuse to show an
  insecure page inside a secure one (mixed content), so the iframe would stay blank.
* Longwire answers with X-Frame-Options or a Content-Security-Policy frame-ancestors rule
  that does not allow Home Assistant to frame it.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.hass_dict import HassKey

from .const import (
    CONF_PANEL,
    CONF_PANEL_ADMIN_ONLY,
    DEFAULT_PANEL,
    DOMAIN,
    LOGGER,
    PANEL_ELEMENT,
    PANEL_ICON,
    PANEL_COMMUNICATIONS,
    PANEL_LONGWIRE,
    PANEL_MODULE_FILE,
    PANEL_OFF,
    PANEL_REASON_FRAMING,
    PANEL_REASON_MIXED_CONTENT,
    PANEL_STATIC_URL,
    PANEL_TELECOM,
    PANEL_URL_PATH,
)
from .coordinator import LongwireConfigEntry

PANEL_TITLES: dict[str, str] = {
    PANEL_COMMUNICATIONS: "Communications",
    PANEL_TELECOM: "Telecom",
    PANEL_LONGWIRE: "Longwire",
}

FRAMING_CHECK_TIMEOUT = aiohttp.ClientTimeout(total=5)
DEFAULT_PORTS = {"http": 80, "https": 443}
PANEL_DIR = Path(__file__).parent / "www"

# entry_id -> what is registered for it, so paths can be renamed when servers come and go.
DATA_PANELS: HassKey[dict[str, _Registered]] = HassKey("longwire_panels")


class _Registered:
    """What one entry has put in the sidebar."""

    __slots__ = ("admin_only", "reason", "title", "url", "url_path")

    def __init__(
        self, title: str, url: str, admin_only: bool, reason: str | None, url_path: str
    ) -> None:
        """Remember the panel's settings and the path it was registered under."""
        self.title = title
        self.url = url
        self.admin_only = admin_only
        self.reason = reason
        self.url_path = url_path


# --------------------------------------------------------------- pure decisions


def _origin(url: str) -> str | None:
    """Return scheme://host[:port] for a URL, or None when it is not a web address."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in DEFAULT_PORTS or not parts.hostname:
        return None
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def _split_origin(origin: str) -> tuple[str, str, int]:
    """Return (scheme, host, port) of an origin made by _origin."""
    parts = urlsplit(origin)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or DEFAULT_PORTS[parts.scheme]


def is_mixed_content(home_assistant_urls: Iterable[str], longwire_url: str) -> bool:
    """Return True when an https Home Assistant would have to show an http Longwire."""
    if urlsplit(longwire_url).scheme != "http":
        return False
    return any(
        (origin := _origin(url)) is not None and origin.startswith("https://")
        for url in home_assistant_urls
    )


def _source_matches(source: str, origin: str) -> bool:
    """Return True when one CSP source expression allows the origin."""
    scheme, host, port = _split_origin(origin)
    source = source.strip().lower()
    if source == "*":
        return True
    if source.endswith(":") and "/" not in source:
        return source[:-1] == scheme
    if "://" in source:
        source_scheme, _, rest = source.partition("://")
    else:
        source_scheme, rest = "", source
    rest = rest.split("/", 1)[0]
    if source_scheme and source_scheme != scheme:
        return False
    source_host, _, source_port = rest.rpartition(":") if ":" in rest else (rest, "", "")
    source_host = source_host.strip("[]")
    if source_port not in ("", "*") and not source_port.isdigit():
        return False
    if source_port != "*" and int(source_port or DEFAULT_PORTS[source_scheme or scheme]) != port:
        return False
    if source_host.startswith("*."):
        return host.endswith(source_host[1:])
    return source_host == host


def frame_ancestors_block(sources: list[str], home_assistant_origins: list[str]) -> bool:
    """Return True when a frame-ancestors source list does not allow Home Assistant."""
    wanted = [s.strip() for s in sources if s.strip().lower() != "'none'"]
    if "*" in wanted:
        return False
    return not any(_source_matches(s, o) for s in wanted for o in home_assistant_origins)


def _frame_ancestors(policies: Iterable[str]) -> list[list[str]]:
    """Return the frame-ancestors source list of every policy that has the directive."""
    found: list[list[str]] = []
    for header in policies:
        for policy in header.split(","):
            for directive in policy.split(";"):
                name, *sources = directive.split()
                if name.lower() == "frame-ancestors":
                    found.append(sources)
                    break
    return found


def framing_blocked(
    x_frame_options: Iterable[str],
    content_security_policies: Iterable[str],
    home_assistant_origins: list[str],
) -> bool:
    """Return True when Longwire's headers stop Home Assistant from framing it.

    A frame-ancestors rule wins over X-Frame-Options, as it does in browsers. The obsolete
    ALLOW-FROM value is ignored by current browsers, so it does not block.
    """
    if rules := _frame_ancestors(content_security_policies):
        return any(frame_ancestors_block(sources, home_assistant_origins) for sources in rules)
    return any(
        token.strip().lower() in ("deny", "sameorigin")
        for value in x_frame_options
        for token in value.split(",")
    )


def home_assistant_urls(hass: HomeAssistant) -> list[str]:
    """Return the internal and external addresses the owner has set for Home Assistant."""
    return [url for url in (hass.config.internal_url, hass.config.external_url) if url]


# ------------------------------------------------------------------- the checks


async def _fetch_framing_headers(
    hass: HomeAssistant, url: str
) -> tuple[list[str], list[str]]:
    """GET Longwire's home page and return its X-Frame-Options and CSP header values."""
    session = async_get_clientsession(hass)
    async with session.get(f"{url}/", timeout=FRAMING_CHECK_TIMEOUT) as response:
        return (
            response.headers.getall("X-Frame-Options", []),
            response.headers.getall("Content-Security-Policy", []),
        )


async def _longwire_refuses_framing(hass: HomeAssistant, url: str) -> bool:
    """Look at Longwire's headers. If they cannot be read, assume framing works."""
    try:
        x_frame_options, policies = await _fetch_framing_headers(hass, url)
    except (aiohttp.ClientError, TimeoutError) as err:
        LOGGER.debug("Could not check Longwire's framing headers: %s", err)
        return False
    origins = [o for u in home_assistant_urls(hass) if (o := _origin(u)) is not None]
    return framing_blocked(x_frame_options, policies, origins)


# -------------------------------------------------------------- registration


async def async_setup_panel_files(hass: HomeAssistant) -> None:
    """Serve the built-in page's script from the integration's folder."""
    await hass.http.async_register_static_paths(
        [StaticPathConfig(PANEL_STATIC_URL, str(PANEL_DIR), cache_headers=False)]
    )


def _url_path(hass: HomeAssistant, entry: LongwireConfigEntry) -> str:
    """Return /longwire for a single server, and /longwire-<suffix> when there are several."""
    several = (
        sum(1 for other in hass.config_entries.async_entries(DOMAIN) if other.disabled_by is None)
        > 1
    )
    return f"{PANEL_URL_PATH}-{entry.entry_id[-6:].lower()}" if several else PANEL_URL_PATH


async def _register(hass: HomeAssistant, panel: _Registered) -> None:
    """Put one panel in the sidebar."""
    if panel.reason is None:
        frontend.async_register_built_in_panel(
            hass,
            "iframe",
            sidebar_title=panel.title,
            sidebar_icon=PANEL_ICON,
            frontend_url_path=panel.url_path,
            config={"url": panel.url},
            require_admin=panel.admin_only,
        )
    else:
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=panel.url_path,
            webcomponent_name=PANEL_ELEMENT,
            sidebar_title=panel.title,
            sidebar_icon=PANEL_ICON,
            module_url=f"{PANEL_STATIC_URL}/{PANEL_MODULE_FILE}",
            config={"url": panel.url, "reason": panel.reason},
            require_admin=panel.admin_only,
        )


def _forget(hass: HomeAssistant, entry_id: str) -> None:
    """Take one entry's panel out of the sidebar, if it has one."""
    panel = hass.data.get(DATA_PANELS, {}).pop(entry_id, None)
    if panel is not None:
        frontend.async_remove_panel(hass, panel.url_path, warn_if_unknown=False)


async def async_update_panel(
    hass: HomeAssistant, entry: LongwireConfigEntry, base_url: str
) -> None:
    """Register (or turn off) the sidebar panel for an entry, from its options."""
    _forget(hass, entry.entry_id)
    choice = entry.options.get(CONF_PANEL, DEFAULT_PANEL)
    if choice == PANEL_OFF or choice not in PANEL_TITLES:
        await async_rename_panels(hass)
        return

    reason: str | None = None
    if is_mixed_content(home_assistant_urls(hass), base_url):
        reason = PANEL_REASON_MIXED_CONTENT
    elif await _longwire_refuses_framing(hass, base_url):
        reason = PANEL_REASON_FRAMING

    panel = _Registered(
        PANEL_TITLES[choice],
        base_url,
        bool(entry.options.get(CONF_PANEL_ADMIN_ONLY, False)),
        reason,
        _url_path(hass, entry),
    )
    hass.data.setdefault(DATA_PANELS, {})[entry.entry_id] = panel
    await _register(hass, panel)
    await async_rename_panels(hass)


@callback
def async_remove_panel(hass: HomeAssistant, entry: LongwireConfigEntry) -> None:
    """Remove an entry's panel (on unload)."""
    _forget(hass, entry.entry_id)


async def async_rename_panels(hass: HomeAssistant) -> None:
    """Give every registered panel the path it should have for the current server count."""
    for entry_id, panel in list(hass.data.get(DATA_PANELS, {}).items()):
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None:
            _forget(hass, entry_id)
            continue
        wanted = _url_path(hass, entry)
        if wanted != panel.url_path:
            frontend.async_remove_panel(hass, panel.url_path, warn_if_unknown=False)
            panel.url_path = wanted
            await _register(hass, panel)
