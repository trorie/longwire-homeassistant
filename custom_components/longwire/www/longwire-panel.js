/* Longwire sidebar panel: shown instead of the web interface when a browser cannot frame it.
 *
 * Home Assistant gives this element a "panel" whose config holds:
 *   url    where Longwire's web interface lives
 *   reason "mixed_content" (Home Assistant is on https, Longwire on http)
 *          "framing" (Longwire asks not to be shown inside another page)
 */
const MENU_ICON = "M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z";

const MESSAGES = {
  mixed_content: {
    heading: "Longwire cannot be shown inside this page",
    body:
      "Home Assistant is opened over a secure address (https), but Longwire is on a plain " +
      "address (http). Your browser does not allow a secure page to show a plain one inside " +
      "it, so this panel would stay blank. Longwire works normally in its own tab.",
  },
  framing: {
    heading: "Longwire asks not to be shown inside another page",
    body:
      "Longwire tells browsers not to display it inside a frame, so this panel would stay " +
      "blank. Longwire works normally in its own tab.",
  },
};

function safeUrl(value) {
  try {
    const url = new URL(String(value));
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch (err) {
    return null;
  }
}

class LongwirePanel extends HTMLElement {
  constructor() {
    super();
    this._panel = null;
    this._narrow = false;
    this.attachShadow({ mode: "open" });
  }

  set panel(value) {
    this._panel = value;
    this._render();
  }

  set narrow(value) {
    this._narrow = Boolean(value);
    this._render();
  }

  set hass(value) {}

  set route(value) {}

  connectedCallback() {
    this._render();
  }

  _render() {
    const config = (this._panel && this._panel.config) || {};
    const title = (this._panel && this._panel.title) || "Longwire";
    const message = MESSAGES[config.reason] || MESSAGES.framing;
    const href = safeUrl(config.url);

    const root = this.shadowRoot;
    root.textContent = "";

    const style = document.createElement("style");
    style.textContent = `
      :host { display: block; min-height: 100vh; box-sizing: border-box;
        background: var(--primary-background-color, #fafafa);
        color: var(--primary-text-color, #212121);
        font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif); }
      header { display: flex; align-items: center; gap: 8px; height: 56px; padding: 0 12px;
        background: var(--app-header-background-color, var(--primary-color, #03a9f4));
        color: var(--app-header-text-color, var(--text-primary-color, #fff));
        font-size: 20px; }
      header button { display: none; background: none; border: 0; padding: 8px; cursor: pointer;
        color: inherit; border-radius: 50%; line-height: 0; }
      :host([narrow]) header button { display: block; }
      main { max-width: 560px; margin: 0 auto; padding: 32px 16px; }
      h1 { font-size: 22px; font-weight: 500; margin: 0 0 12px; }
      p { line-height: 1.5; margin: 0 0 16px; }
      .address { font-family: monospace; word-break: break-all;
        color: var(--secondary-text-color, #727272); }
      a.open { display: inline-block; padding: 10px 20px; border-radius: 4px;
        text-decoration: none; font-weight: 500;
        background: var(--primary-color, #03a9f4);
        color: var(--text-primary-color, #fff); }
      a.open:focus-visible { outline: 2px solid var(--primary-text-color, #212121);
        outline-offset: 2px; }
      a.open[aria-disabled="true"] { opacity: 0.5; pointer-events: none; }
    `;

    const header = document.createElement("header");
    const menu = document.createElement("button");
    menu.setAttribute("aria-label", "Open the sidebar");
    menu.innerHTML =
      '<svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor">' +
      `<path d="${MENU_ICON}"></path></svg>`;
    menu.addEventListener("click", () =>
      this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }))
    );
    const heading = document.createElement("span");
    heading.textContent = title;
    header.append(menu, heading);

    const main = document.createElement("main");
    const h1 = document.createElement("h1");
    h1.textContent = message.heading;
    const body = document.createElement("p");
    body.textContent = message.body;
    const open = document.createElement("a");
    open.className = "open";
    open.textContent = "Open Longwire in a new tab";
    open.target = "_blank";
    open.rel = "noopener noreferrer";
    if (href) {
      open.href = href;
    } else {
      open.setAttribute("aria-disabled", "true");
    }
    main.append(h1, body, open);
    if (href) {
      const address = document.createElement("p");
      address.className = "address";
      address.textContent = href;
      main.append(address);
    }

    this.toggleAttribute("narrow", this._narrow);
    root.append(style, header, main);
  }
}

if (!customElements.get("longwire-panel")) {
  customElements.define("longwire-panel", LongwirePanel);
}
