# SmartDeck

> **New here and got `SmartDeckSetup.exe`?** Follow the simple guide: [package/README.md](package/README.md)

A desk panel for the **Guition JC8012P4A1** (10.1", ESP32-P4) that works as a **stream deck for your Windows PC**
and a **Home Assistant control panel**. It runs native ESPHome + LVGL firmware with no browser or kiosk, so it boots in
seconds and stays responsive.

- **PC page.** Up to 24 buttons that open apps, press shortcuts, type text, run commands, or mute the mic and
  speakers. You edit them in a drag-and-drop **editor on the PC**, and changes reach the panel live, without reflashing.
- **Widgets between the buttons.** PC stats (CPU, GPU, RAM, temperatures), now playing, or any Home Assistant value. A
  widget is 1 or 2 tiles wide. Tapping an HA widget on a switch or light toggles it.
- **Music screen.** Shows what is playing on the PC (any app that uses the Windows media controls). It has
  prev/play/next buttons, a volume slider and up to 6 playlist shortcuts.
- **Home Assistant screen.** Your dashboard imported as big touch tiles: lights with a dimmer, switches, locks (unlock
  needs a long-press), climate, media, alarm and a boiler timer.
- **Themes.** 4 light and several dark themes, chosen in the editor and applied live.
- **Header.** Clock and greeting, weather, brightness, Wi-Fi, plus HA and PC connection dots.
- **Hebrew labels.** Hebrew text displays correctly, and the Heebo font is bundled.

```
┌───────────────────────────────────────────────────────────────────┐
│ 16:32  Good afternoon, Alex           ☀ 21°   ☼  ᯤ  ● PC  ● Home  │
├─────────┬─────────┬─────────┬─────────┬───────────────────────────┤
│  </>    │   >_    │   🌐    │   📁    │ ▌ CPU 12%  GPU 4%         │
│ VS Code │Terminal │ Browser │Downloads│ ▌ RAM 41%  58°C           │
├─────────┼─────────┼─────────┼─────────┼─────────────┬─────────────┤
│   🎤    │   ✂     │   🔒    │   ⏯     │ ▌ On        │ ▌ 22.5°     │
│Mute mic │Snip     │Lock PC  │Play     │ Office light│ Living room │
├─────────┴─────────┴─────────┴─────────┴─────────────┴─────────────┤
│              [⌂ Home]        [▣ PC]        [♪ Music]              │
└───────────────────────────────────────────────────────────────────┘
```

## Hardware

| | |
|---|---|
| Board | Guition **JC8012P4A1C_I_W_Y**: 10.1" 800×1280 MIPI-DSI, ESP32-P4 + ESP32-C6 (Wi-Fi over SDIO), GSL3680 touch |
| Panel revision | Batch number **≥ 2624** on the sticker → `panel_model: JC8012P4A1-V2`. Older panels → `JC8012P4A1`. The wrong one gives horizontal lines |
| Power | A real **5 V / 2 A+ wall adapter**. A PC USB port causes brownouts and reboot loops when Wi-Fi starts |
| USB | Use the ESP32-P4 native USB port (USB Serial/JTAG) for logs. The other USB-C port is a silent CH340 bridge |

## Quick start

You need Python 3.11+ on Windows (macOS and Linux work for the firmware; the PC agent is Windows-only).

```powershell
git clone <this repo> smartdeck; cd smartdeck
python -m venv .venv; .venv\Scripts\activate
pip install -r requirements.txt

copy secrets.yaml.example secrets.yaml      # fill in Wi-Fi; generate the keys with the commands in the file
copy deck.example.yaml deck.yaml            # set pc.host to your PC's IP, adjust pages
python deckgen.py build                     # -> smartdeck.yaml (generated, don't edit it)
esphome run smartdeck.yaml                  # first flash over USB, later: --device smartdeck.local
```

> On Windows, run `esphome` from **PowerShell or cmd**. Git Bash/MSYS fails with "MSys/Mingw is not supported".
> If the first USB flash doesn't connect, hold **BOOT**, tap **RST**, then release BOOT.

### Add the panel to Home Assistant

1. HA finds the panel under *Settings → Devices & services → ESPHome*. Add it with your `api_encryption_key`.
2. Open the device's **Configure** and turn on **"Allow the device to perform Home Assistant actions"**.
   Without it, tiles show state but taps do nothing.

### Import your HA dashboard (optional)

```powershell
python deckgen.py import --url http://homeassistant.local:8123 --token <long-lived token>
#   --dashboard dashboard-home    for a non-default dashboard
python deckgen.py import --file my_dash.yaml   # or from the dashboard's raw configuration
python deckgen.py preview                      # mockups of each page in preview/
```

The import rewrites `pages`, `weather` and `media` in `deck.yaml`. Pages marked `keep: true`, like the PC page, are
left alone. Rebuild and reflash after any change to `deck.yaml`.

## The main screen

`layout: desk` (the default) puts everything on one screen, with no tabs:

- **Top bar:** status (Wi-Fi, Home Assistant, PC, job updates) on the left, the clock in the middle with the date and a
  greeting, and the weather on the right. Tap the status pill for the details shade.
- **PC section:** the PC agent's buttons, two rows (more rows scroll). **Default** shows everything: a row for the app
  in front of you (Work while you code, Game while you play), then a row of the other set, and so on. **Work** and
  **Game** pin that set until you tap Default again. The button on the right shows which computer you're controlling:
  tap it to switch once the panel finds two or more.
- **Bottom:** the latest Job updates (tap for the full list) and your Home Assistant devices, three per row (a device
  that is on several pages shows once). Swipe left for the Music screen.

`layout: tabs` brings back the older Home | PC | Music screens.

**Today's forecast** under the weather needs a Home Assistant template sensor (Home Assistant removed the forecast
attribute from weather entities). Add this to `configuration.yaml` (or a package), restart Home Assistant, then set
`weather_today: sensor.today_forecast` in `deck.yaml`:

```yaml
template:
  - trigger:
      - trigger: time_pattern
        minutes: /30
      - trigger: homeassistant
        event: start
    action:
      - action: weather.get_forecasts
        target:
          entity_id: weather.forecast_home
        data:
          type: daily
        response_variable: fc
    sensor:
      - name: Today forecast
        unique_id: smartdeck_today_forecast
        state: "{{ fc['weather.forecast_home'].forecast[0].condition }}"
        attributes:
          high: "{{ fc['weather.forecast_home'].forecast[0].temperature }}"
          low: "{{ fc['weather.forecast_home'].forecast[0].templow }}"
          rain: "{{ fc['weather.forecast_home'].forecast[0].precipitation_probability | default('') }}"   # % chance (if your weather has it)
          precip: "{{ fc['weather.forecast_home'].forecast[0].precipitation | default('') }}"            # mm (Met.no gives this one)
```

## Hezi, the desk buddy

Tap the small Ceramic Hezi on the dashboard to see him full screen with the clock and a message. He also appears after the idle delay (`idle: clock_after`). His eyes and ear lights follow your theme unless a status below changes them.

Waves beside his ears mean he is listening. A tilted head and three dots mean he is waiting for a reply. Animated bars appear on his visor when he speaks. To preview these states, open the [design gallery](http://127.0.0.1:8765/designs), tap Hezi and choose a state.

| Colour and face | When |
| --- | --- |
| Theme colour, blinking and looking around | all is calm |
| Smiling eyes and today's plan | first unlock or logon between 05:00 and 12:00, once a day for 2 minutes |
| Blue, focused | an interview starts within 30 minutes |
| Lavender, eyes shut | the PC is locked or off |
| Smiling eyes | a new interview invite came in |
| Smiling eyes and moving bars | music is playing |
| Orange lights | CPU 85%+ or GPU 82°+ |
| Amber, half-closed eyes | 2 hours at the PC without a 5 minute break, or after midnight |
| Red, angled eyes | Wi-Fi, Home Assistant or the PC is lost, JobMail needs you, or a door lock is open between 23:00 and 06:00 |

In Game mode the panel never goes idle: no dimming, no idle screen, no switching off. The Hezi button still brings him up.

A PC that stops answering without being locked first turns him red for 30 minutes, then he goes to sleep.

**Voice.** Open the editor (http://localhost:8765/edit), pick an output under "Hezi's voice" and press Test. He speaks only on that output, whatever Windows is
using; if it isn't connected he stays silent. He says good morning, announces an interview 15 minutes ahead, a new invite and a lost Home Assistant connection.
He keeps quiet during calls and interviews, while the PC is locked, and from 23:00 to 07:00 (except the good morning). The speaker button on his screen mutes him.
Next to the output you choose the voice: this computer's own (offline) or a natural one (online, `pip install edge-tts`). With a natural voice every sentence,
including event and company names, is sent to Microsoft to be spoken; without internet he falls back to the computer's voice. Natural voices include Hebrew.
With the offline voice, Hebrew events are read out only if a Hebrew voice is installed (Windows: Settings > Time & language > Speech > Add voices).

**Talk to Home.** Tap Hezi's face, or the house button on his screen, and he listens straight away. He sends what you say to Home Assistant's voice assistant (Assist), and Hezi shows and says the
answer. The agent records the PC's microphone and streams it to Home Assistant itself (`assist_pipeline/run`), so no window or key press is
involved. Home Assistant notices when you stop talking; **Send** ends it sooner, **Cancel** drops it. Start talking when the bubble turns
bright green. It is a conversation: he asks "anything else?" after each command, and when he didn't understand he tells you what he heard and asks
again (twice at most). Say "no" or "thanks", say nothing for 8 seconds, or tap Cancel to end it. He speaks the assistant's language (Hebrew or English). Set it up once:

1. In Home Assistant, **Settings > Voice assistants** needs an assistant with speech-to-text. Only the devices you *expose* there can be controlled.
2. Put `ha_url` and `ha_token` in `secrets.yaml`. They stay on the PC; the panel never gets them.
3. Try it without the panel: `python pc_agent.py --home`

Optional in `deck.yaml`: `assist: {mic: fifine, pipeline: Hebrew}` = part of the microphone's name (default: the computer's default microphone) and the
name of the assistant (default: the preferred one, or the first with speech-to-text). `--home` lists what Home Assistant has.

On the home screen a small Hezi always peeks over the tiles, in the same mood. He pops up about once a minute (never in Game mode) and holds still while you
touch the screen. `buddy_peek: off` replaces him with a button.

In `deck.yaml`, `idle: {buddy: Hezi}` renames him (`off` = plain clock) and `buddy_motion: off` stops the movement; flash again after changing them.
`python pc_agent.py --buddy` shows today's good morning, `--say "text"` tests the voice. His sentences and rules live in `hezi_state()` in `pc_agent.py`
(agent restart, no flash); how he looks is `deck_buddy.h`.

## Updating the panel

```powershell
python deckgen.py flash                  # over Wi-Fi
python deckgen.py flash --device COM5    # over USB (hold BOOT, tap RST, release BOOT first)
```

`flash` builds `deck.yaml`, compiles with the project's own ESPHome (`.venv`), asks the panel to show its "System
update" screen, and uploads. If the build or compile fails, nothing is sent to the panel.

## The PC agent

`pc_agent.py` is a small HTTP server on your computer (port 8765) that the panel talks to directly, not through Home
Assistant. It runs on **Windows 10/11** and **macOS 12+** (Apple Silicon or Intel). Every computer needs the same
`pc_token` as the panel (`secrets.yaml`); that is the only setting an agent needs.

### Install on Windows 10 / 11

Python 3.11 or newer from python.org (tick "Add python.exe to PATH"). In PowerShell, in the SmartDeck folder:

```powershell
pip install -r requirements.txt
python pc_agent.py               # try it in the foreground; allow "Private networks" in the firewall prompt
python pc_agent.py --install     # start at every logon + "SmartDeck Editor" in the Start menu
```

`--install` creates a Task Scheduler task (no admin needed: starts at logon, restarts the agent if it stops, no
battery or time limits) and falls back to the Startup folder if Task Scheduler refuses. It also starts the agent now.

- An extra PC that doesn't build the panel firmware only needs the agent packages:
  `pip install pyyaml pycaw psutil winrt-Windows.Media.Control sounddevice numpy miniaudio`
- Restart / update: `taskkill /IM pythonw.exe /F`, then `python pc_agent.py --install`
- Remove: `schtasks /Delete /TN "SmartDeck PC Agent" /F`
- Optional extras in `requirements.txt`: `pycaw` (mic/sound mute, volume), `psutil` (PC stats),
  `winrt-Windows.Media.Control` (now playing), `sounddevice` + `numpy` + `miniaudio` (soundboard).
  The agent runs without them; it prints which feature needs which package.

### Install on macOS 12+ (Apple Silicon or Intel)

Python 3 from python.org or Homebrew (`brew install python`). In Terminal, in the SmartDeck folder:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-mac.txt
python3 pc_agent.py              # try it; click Allow when macOS asks about incoming connections
python3 pc_agent.py --install    # start at login + ~/Applications/SmartDeck Editor
```

`--install` creates a LaunchAgent (`~/Library/LaunchAgents/com.smartdeck.agent.plist`: starts at login, restarts the
agent if it stops) and starts it now. The first key press makes macOS ask for **Accessibility** access (System
Settings > Privacy & Security > Accessibility): allow the Python that runs the agent (the path `--install` prints).

- Restart / update: `launchctl kickstart -k gui/$(id -u)/com.smartdeck.agent`
- Remove: `launchctl bootout gui/$(id -u)/com.smartdeck.agent && rm ~/Library/LaunchAgents/com.smartdeck.agent.plist`
- Log: `agent.log` in the SmartDeck folder
- PyObjC (in `requirements-mac.txt`) is optional but recommended: faster keys, Hebrew typing, media keys, lock state.

### Other commands (any OS)

```
python pc_agent.py --editor           # open the editor
python pc_agent.py --test "VS Code"   # run a button without the panel
python pc_agent.py --jobmail-fields   # which fields JobMail sends (names only)
```

The panel finds agents by itself: each agent broadcasts its address and name every 5 s (UDP 8766, signed with
`pc_token`), so a new DHCP address is picked up automatically. `pc.host` in `deck.yaml` is only the first-boot
default. Tap the header's **PC** chip to see the connection state, why it isn't connecting, and a **Reconnect** button.

### Several computers

Install the agent on each computer (Windows or Mac, see above). They must all use the **same `pc_token`** as the
panel (copy `secrets.yaml`, or just its `pc_token` line); an extra computer needs nothing else - no `deck.yaml`, no
ESPHome. Each agent keeps its own buttons in its own `pc_layout.json`, so every computer gets its own grid,
edited in its own SmartDeck Editor.

The panel lists every agent it hears (up to 4). Once it knows two or more, a **switch button** with the active
computer's name appears at the right end of the PC screen's mode bar: **tap** = next computer, **hold** = connection
details. The choice is kept across reboots. The name is the computer's name; to change it, put a name in
`pc_name.txt` next to `pc_agent.py` (or `pc: {name: ...}` in that computer's `deck.yaml`).

**On a Mac** (install steps above), a fresh agent starts with Mac buttons (Lock, Terminal, Finder, Screenshot,
Mission Control, media, volume, mic, Claude, ChatGPT, VS Code, Slack, Spotlight). Differences from Windows:

- **Open**: an app name (`Slack`, `Visual Studio Code`), a `.app` path, a file/folder or a URL. An app that is already
  open comes to the front.
- **Keys**: `cmd+shift+4`, `ctrl+up`, `cmd+space`, media keys. `ctrl` is the Control key and `alt` is Option, so
  Windows shortcuts usually need `cmd` instead of `ctrl`.
- **Run** uses zsh. PowerShell buttons are Windows-only.
- **Mic mute** sets the input volume to 0 and restores it on unmute (macOS has no mute switch for inputs).
- **Now playing** reads Spotify and Apple Music. Music playing in a browser isn't visible to macOS scripting.
- Windows-only: On Air (mic/camera in use), the Discord soundboard route and GPU stats. The soundboard plays on the
  Mac's speakers.

### SmartDeck Editor

Open the [local editor](http://127.0.0.1:8765/edit), choose **Panel layout** and **Theme**, then click **Save to panel**. The settings apply to every PC mode. Switching screens preserves the saved Desk grid, shortcut order and actions.

| Layout | Shortcuts in view | Other controls |
|---|---|---|
| Desk | Two rows using the saved grid | Original header, jobs and home controls |
| Orbit | Six columns, two rows | Orbital wallpaper, jobs and home controls |
| Relay | Four columns, three rows | Home and jobs on the right, music below |
| Pulse | Four columns, three rows | Hezi, clock, PC stats and music on the left |

Scroll the shortcut or home area to reach more buttons. Pulse includes Mint, Amethyst, Glacier, Ember, Sakura, Volt and Carbon. The original Mint and Ember themes are still available separately. The optional **Preview design** link opens the local browser mockup with sample data. The native LVGL versions simplify the artwork, lighting and typography.

Live layout changes require the desk firmware generated with `deck_designs.py`. Older firmware only applies the colors. The editor saves the selected layout as `design` in `pc_layout.json`. The agent sends it on a version change, and the panel reports the active layout on its next poll.

#### Colours from SignalRGB

Choose the **SignalRGB** theme and the panel follows the effect SignalRGB is showing: the strongest colour becomes the accent and tints the background. Moving effects are averaged, and the panel changes at most every 10 seconds.

To set it up, copy `device/signalrgb/SmartDeck.js` to `Documents\WhirlwindFX\Plugins\SmartDeck\` and restart SignalRGB. A device named SmartDeck appears in its Layouts page. The panel takes the colours under it, so move or resize it to follow only part of the canvas. SignalRGB Pro is not needed.

The editor runs at `http://localhost:8765/edit` and only answers on localhost. In it you can:
- Drag buttons around the grid (4×2 up to 8×3), pick an icon size (S/M/L), and choose a theme.
- Choose what each button does:

  | Action | Example |
  |---|---|
  | Open an app, file, folder or URL | `code`, `shell:Downloads`, `steam://open/main` (focuses an already-open window first) |
  | Browser | opens in your default browser, or switches to it |
  | Keys | `ctrl+shift+esc`, `win+d`, `play_pause`, `volume_up, volume_up` |
  | Type text | Hebrew works |
  | Run a command / PowerShell | `wt -d C:\code powershell ./deploy.ps1` |
  | Mic / speaker mute | system-wide; the tile turns red while muted |
  | Volume slider | opens a popup on the panel: slider, Mute, 25/50/75/100% presets; the tile shows the current volume |
  | Steps | several of the above, with waits in between |

- Add **widgets** (PC stats, now playing, an HA value) and **music playlists** (paste any YouTube Music `list=` link).

Clicking **Save** bumps the layout version, and the panel picks the change up within about 4 seconds.

### Security

- The panel can only press buttons you defined. It sends a button number, never a command.
- Every request carries `pc_token` from `secrets.yaml`, which the firmware and the agent share.
- The editor and its API only accept connections from localhost.

## Configuration (`deck.yaml`)

| Key | Meaning |
|---|---|
| `panel_model`, `rotation` | display model (see Hardware) and rotation (90 / 270) |
| `pc: {host, port}` | where the agent runs |
| `music` | `true` adds the Music screen |
| `greeting_name`, `start_page`, `weather` | header greeting, page shown at boot, weather entity |
| `idle: {dim_after, dim_brightness, off_after}` | seconds or `never`; a tap wakes the screen |
| `pages[].tiles[]` | `entity`, `name`, `icon` (`mdi:…`), `color`, `tap`, `hold`, `tap_when_on/off`, `detail_entity` + `detail_format`, `timer` |

An action is `"domain.service"`, `{action: domain.service, data: {...}}`, or a list of these.

## How it stays fast and stable

The ESP32-P4 can drive this panel well, but a few things had to be fixed along the way:

- **No blocking network calls on the UI loop.** `deck_net.h` runs all PC requests in a FreeRTOS task with
  `esp_http_client`. A stalled Wi-Fi link no longer freezes the screen, and a request stuck for more than 12 s gets a
  fresh worker.
- **Patched ESPHome components in `components/`.** They load through `external_components`:
  - `mipi_dsi`: the stock driver waited forever for a transfer-done signal, even when the draw had failed. The patched
    version waits at most 500 ms.
  - `lvgl`: the P4 PPA rotation was blocking and could hang. The patched version uses non-blocking PPA with a timeout,
    then falls back to CPU rotation.

  Both are copies of **ESPHome 2026.11.2** with small patches. When you upgrade ESPHome, diff them against the new
  version in `site-packages/esphome/components/` and carry the patches over.
- **A flat UI.** No gradients, shadows or animations; colours are opaque and pre-mixed; page swipes switch instantly.
- **Crash breadcrumb.** `deck_crumb.h` runs a watcher on the other core that records which component blocked the main
  loop. After a watchdog reboot, the log shows `Main loop was stuck before the last reboot in: …`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Boot loop, black screen, `Brownout detector was triggered` | Power supply. Use a 5 V / 2 A+ wall adapter, not a PC port |
| Horizontal lines on the screen | Wrong `panel_model` (V2 or not) |
| Guru Meditation right after the bootloader | `engineering_sample` in `device/jc8012p4a1.yaml`: `false` for current chips (ROM `esp32p4-eco7`) |
| No touch | The touch component must be espcontrol's `gsl3680`, which is already configured. ESPHome's built-in model loads the wrong firmware |
| PC buttons do nothing, PC dot red | The agent isn't running, the firewall blocks it, or the PC's IP changed. Check `agent.log` and `pc.host` |
| HA tiles show state but taps do nothing | Turn on "Allow the device to perform Home Assistant actions" (see above) |
| Wi-Fi never connects | Update the C6 firmware from the panel's *Wi-Fi Co-processor Firmware* entity in HA |
| No logs over USB | Use the P4 native USB port (VID 303A), not the CH340 one |

## Project layout

| Path | What |
|---|---|
| `deckgen.py` | dashboard importer, firmware generator (`build`), mockups (`preview`) |
| `deck.example.yaml` | starting config; copy it to `deck.yaml` |
| `device/jc8012p4a1.yaml` | board hardware: pins, display, Wi-Fi co-processor, touch, backlight |
| `deck_helpers.h`, `deck_lvgl.h` | C++ helpers: formatting, Hebrew reordering, label fitting, theme recolouring |
| `deck_net.h` | async HTTP worker for the PC agent |
| `deck_crumb.h` | hang breadcrumb + performance probe |
| `components/` | patched ESPHome `lvgl` and `mipi_dsi` (see above) |
| `pc_agent.py`, `deck_editor.html` | PC agent and its editor |
| `fonts/` | Heebo, Material Design Icons, Simple Icons |
| `example_dashboard.yaml` | sample HA dashboard for trying the importer |

Generated, and not committed: `smartdeck.yaml`, `pc_layout.json` (your live PC buttons), `pc_icons.json`,
`pc_brand_colors.json`, `preview/`.

## Credits and licenses

- [ESPHome](https://esphome.io) and [LVGL](https://lvgl.io). The files in `components/` are modified copies of ESPHome
  components and keep ESPHome's licenses (MIT for Python, GPLv3 for C++).
- GSL3680 touch driver: [jtenniswood/espcontrol](https://github.com/jtenniswood/espcontrol).
- Fonts: [Heebo](https://fonts.google.com/specimen/Heebo) (OFL), [Material Design Icons](https://pictogrammers.com)
  (Apache 2.0), [Simple Icons](https://simpleicons.org) (CC0, see `fonts/SimpleIcons-LICENSE.md`). Brand icons are
  trademarks of their owners.

## A version for other people

`package/out/SmartDeckSetup.exe` holds the PC agent, its own Python and a clean panel firmware. Nothing of yours is in it.
Whoever runs it plugs in a Guition JC8012P4A1, installs the firmware from the page that opens, picks a Wi-Fi network on the panel and
chooses features in the editor (**Features**): Home Assistant, Hezi and voice commands, each on or off.

- `deck.public.yaml` has `public: true`. `deck_public.py` then changes the generated firmware: no Wi-Fi, keys, Home Assistant API or
  network updates in it. It stops with an error when the code it changes is no longer there.
- The pairing key is made on the new owner's PC and written into the firmware file right before it is installed (`deck_setup.py`).
- Home devices come through the PC (`deck_features.py`), so they work while that PC is on. Up to 12. Choices are in `settings.json`.
- Not in it: weather, dimmer and boiler timer popups, JobMail, Mac, updates over Wi-Fi. A new firmware goes on over USB.

Build it (PowerShell for `esphome`), the first three steps once for each model:

```
python deckgen.py build --deck package/deck.public.yaml --model JC8012P4A1-V2     # and JC8012P4A1
esphome compile smartdeck-panel.yaml
python package/build.py firmware JC8012P4A1-V2
python package/build.py app
python package/build.py exe
```

The firmware contains ESPHome's GPLv3 code: whoever gets the installer may ask for the source of the firmware.
