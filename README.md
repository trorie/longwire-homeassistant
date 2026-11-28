# Longwire for Home Assistant

A Home Assistant custom integration for Longwire, the household TV and DVR server. It shows what Longwire is recording, when the next recording starts and how much disk space is left. It also lets automations start, stop and keep recordings.

It talks to Longwire over your local network. This integration makes no cloud calls.

**Tested against a fake server and one live test run.** Most tests use a fake Longwire server. One test run also used a real Home Assistant 2026.10.2 and a real Longwire test instance (0.9.9 dev); it ran on the 0.1.0 code, and only this page and the help text changed after it. That run covered setup, the seven entities, the refresh button, refusals, reauthorization, the entities going unavailable and recovering, the `recording.failed` push event, and Home Assistant offering Longwire as a discovered device. **Not run live yet:** a recording that really starts, finishes, is stopped or is kept; recording by program ID; discovery all the way to a configured entry; and the sidebar panel in a browser.

## What you get

One device named **Longwire** with these entities:

| Entity | What it shows |
| --- | --- |
| Recording (binary sensor) | On while Longwire is recording. The attributes list the titles. |
| Recordings in progress (sensor) | How many recordings are running. |
| Next recording (sensor) | When the next scheduled recording starts. The attributes give the title and channel. |
| Disk free (sensor) | Free space on the recording disk. |
| Recording time left (sensor) | Hours of recording that fit in the free space. |
| Tuners in use (sensor) | How many tuners are busy. The attributes give the total. |
| Refresh (button) | Asks Longwire for fresh numbers right now. |

Longwire pushes events to Home Assistant, so the entities update as events arrive. Home Assistant also asks for a fresh summary on a timer as a safety net (every 60 seconds by default, and every 10 minutes while the live connection is healthy). Change the timer under the integration's **Configure** button.

This integration reads status only and does not pass on media addresses or sign-in details. Checked against a fake server and one live test run (see the top of this page).

## Install

Using the Home Assistant Marketplace (Home Assistant 2026.10.2 or newer, the version set in `hacs.json`). These Marketplace steps follow Home Assistant's documentation. We have not tried them yet.

1. In Home Assistant, open **Settings**, then **Marketplace**.
2. Add a custom repository from a link: `https://github.com/trorie/longwire-homeassistant`, category **Integration**.
3. Find **Longwire** in the Marketplace and download it.

Or copy by hand: put the `custom_components/longwire` folder from this repository into the `custom_components` folder of your Home Assistant configuration, then restart Home Assistant.

## Set up

1. In Longwire, open **Settings**, then **Connected apps**, and create a token. It starts with `lw_`. Give it the **read** scope. Also give it the **record** scope if you want to use the services below.
2. In Home Assistant, go to **Settings**, **Devices & services**. If Home Assistant found Longwire on your network it shows up as discovered: select it and paste the token. In a live test Home Assistant did offer Longwire as a discovered device, but we have not yet followed discovery all the way to a configured entry; you can always enter the host, port and token by hand.
3. If it was not found, select **Add integration**, choose **Longwire**, and enter the host, the port (8420 by default) and the token.

If you later create a new token in Longwire, Home Assistant asks you for it on the integration's card.

## Sidebar panel

Longwire shows up in the left sidebar of Home Assistant as **Communications** (icon `mdi:radio-tower`, address `/longwire`). The device page of Longwire also has a **Visit** link to the same address.

**On a stock Longwire the panel does not show Longwire inside Home Assistant.** It shows a short page with an **Open Longwire in a new tab** button. That is because Longwire does not let other sites put it in a frame: it sends `X-Frame-Options: SAMEORIGIN` and `Content-Security-Policy: frame-ancestors 'self'` on its pages. A live test against a real Longwire showed exactly this. Embedding works only if Longwire is set to allow framing by your Home Assistant address. Longwire has a list for this. In the Longwire version we checked it is in Settings, under Connected apps: the box **Let these Home Assistant addresses show Longwire in their sidebar**. Enter the address of your Home Assistant page there, one per line, such as `http://homeassistant.local:8123`, then choose Apply. We have not tried embedding with that list filled in, and we have not looked at the panel in a browser.

Under the integration's **Configure** button:

| Option | What it does |
| --- | --- |
| Sidebar panel | The name in the sidebar: **Communications** (the default), **Telecom** or **Longwire**. Choose **Off** to remove it. |
| Only show the panel to administrators | Hides the entry from people who are not administrators. Off by default, so everyone in the house sees it. |

Changing either option reloads the integration and updates the sidebar straight away. Removing or unloading the integration takes the entry out of the sidebar.

With more than one Longwire server each one gets its own entry, and the address gets a short suffix (`/longwire-3f9a1c`). With a single server the address stays `/longwire`. The multi-server suffix has not been run live yet.

### When the panel cannot show Longwire inside Home Assistant

A browser will not show a plain `http://` page inside a page served over `https://`, and Longwire serves plain http by default. So when Home Assistant has an internal or external URL that starts with `https://`, the panel shows a short explanation and an **Open Longwire in a new tab** button instead of a blank frame. (The check looks at the URLs set under **Settings**, **System**, **Network**. If you use https only when you are away, you will see the explanation page at home too, and the button always works.)

The panel does the same if Longwire sends an `X-Frame-Options` header, or a `Content-Security-Policy` with a `frame-ancestors` rule that does not list your Home Assistant address, which is what a stock Longwire does. Home Assistant looks at Longwire's home page headers whenever the integration loads. The fake Longwire server used in most tests sends neither header, so those tests do not show the stock behavior; the live test did.

The panel script is served from `/longwire_panel/longwire-panel.js` and only the explanation page uses it.

## Services

All three services need a token with the **record** scope. Without it they stop with a message saying so. If you have more than one Longwire server, choose one with `config_entry_id`.

| Service | Fields |
| --- | --- |
| `longwire.record` | `channel_id` and `minutes` (1 to 480), or `program_id` (from the Longwire guide: `channelId\|startISO`); optional `dry_run` (off by default). Returns Longwire's answer: `ok`, `conflicts`, `wouldStart` and the new `id`. |
| `longwire.stop_recording` | `recording_id` |
| `longwire.keep_recording` | `recording_id` |

Check for conflicts first with a dry run:

```yaml
action: longwire.record
data:
  channel_id: "ch_7"
  minutes: 30
  dry_run: true
response_variable: check
```

## Automation events

Every live event from Longwire is also fired on the Home Assistant event bus as `longwire_event`, so you can react to a failure or a full disk. The data holds `event` (one of `recording.started`, `recording.finished`, `recording.failed`, `recording.missed`, `disk.low`, `tuner.lost`, `health.changed`) plus Longwire's own fields such as `id`, `title` and `at`.

## Development

The tests need Python 3.14 or newer, because that is what `pytest-homeassistant-custom-component` requires. They run against a fake Longwire server. See the top of this page for what one live test run covered.

```
py -3.14 -m venv .venv
.venv\Scripts\python -m pip install -r requirements_test.txt
.venv\Scripts\python -m pytest
```

After editing `strings.json`, run `python scripts/sync_translations.py` to refresh `translations/en.json`.

CI runs Hassfest, the integration-registry validation and the tests, in `.github/workflows/validate.yml`.

## Not included yet

* A media player. It needs a later Longwire feature.
* A Home Assistant add-on, and MQTT.

## License

MIT. See `LICENSE`.
