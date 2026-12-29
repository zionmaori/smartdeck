#!/usr/bin/env python3
"""
SmartDeck generator - turns a Home Assistant dashboard into ESPHome/LVGL
firmware for the Guition JC8012P4A1 10.1" ESP32-P4 panel.

  # 1) pull your existing dashboard (live, over the HA websocket API)
  python3 deckgen.py import --url http://homeassistant.local:8123 --token <LONG_LIVED_TOKEN> [--dashboard dashboard-home]
  #    ...or from a file pasted from Dashboard > Edit > Raw configuration editor
  python3 deckgen.py import --file my_dashboard.yaml

  # 2) tweak deck.yaml (order, names, icons, pages), then generate the firmware
  python3 deckgen.py build            # writes smartdeck.yaml
  esphome run smartdeck.yaml          # first flash over USB-C, then OTA

Requires: pip install pyyaml websockets
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import urllib.request
from pathlib import Path

import yaml
import shutil
import deck_designs
import deck_public

HERE = Path(__file__).resolve().parent
CACHE = HERE / ".cache"
MDI_VERSION = "7.4.47"
MDI_META_URL = f"https://cdn.jsdelivr.net/npm/@mdi/svg@{MDI_VERSION}/meta.json"
MDI_TTF_URL = f"https://cdn.jsdelivr.net/npm/@mdi/font@{MDI_VERSION}/fonts/materialdesignicons-webfont.ttf"

# ----------------------------------------------------------------------------
# Domain knowledge
# ----------------------------------------------------------------------------
TOGGLE_DOMAINS = {"light", "switch", "fan", "input_boolean", "automation", "siren", "humidifier"}
ACTION_DOMAINS = {"scene", "script", "button", "input_button"}
DISPLAY_DOMAINS = {"sensor", "binary_sensor", "person", "device_tracker", "input_number", "input_select",
                   "select", "number", "sun", "climate", "water_heater", "alarm_control_panel", "vacuum"}
SPECIAL_DOMAINS = {"cover", "lock", "media_player"}
SKIP_DOMAINS = {"camera", "image", "zone", "update", "weather", "calendar", "todo", "event", "conversation",
                "tts", "stt", "assist_satellite", "device_tracker_none"}

DEFAULT_ICONS = {
    "light": "lightbulb", "switch": "toggle-switch-variant", "fan": "fan", "input_boolean": "toggle-switch-outline",
    "automation": "robot", "siren": "alarm-light", "humidifier": "air-humidifier",
    "scene": "palette", "script": "script-text-play", "button": "gesture-tap-button", "input_button": "gesture-tap-button",
    "sensor": "eye", "binary_sensor": "checkbox-blank-circle-outline", "person": "account", "device_tracker": "account",
    "input_number": "ray-vertex", "input_select": "format-list-bulleted", "select": "format-list-bulleted",
    "number": "ray-vertex", "sun": "white-balance-sunny", "climate": "thermostat", "water_heater": "water-boiler",
    "alarm_control_panel": "shield-home", "vacuum": "robot-vacuum", "cover": "window-shutter", "lock": "lock",
    "media_player": "speaker",
}
DEVICE_CLASS_ICONS = {
    "temperature": "thermometer", "humidity": "water-percent", "power": "flash", "energy": "lightning-bolt",
    "battery": "battery", "illuminance": "brightness-5", "pressure": "gauge", "carbon_dioxide": "molecule-co2",
    "pm25": "blur", "voltage": "sine-wave", "current": "current-ac",
    "door": "door", "window": "window-closed-variant", "motion": "motion-sensor", "occupancy": "home-account",
    "moisture": "water-alert", "smoke": "smoke-detector", "garage_door": "garage", "opening": "square-outline",
    "blind": "blinds", "curtain": "curtains", "shutter": "window-shutter", "garage": "garage", "gate": "gate",
}
ACCENT = {  # active colour per domain
    "light": "0xFBBF24", "switch": "0x2DD4BF", "input_boolean": "0x2DD4BF", "fan": "0x38BDF8",
    "automation": "0xA78BFA", "siren": "0xF87171", "humidifier": "0x38BDF8",
    "cover": "0x60A5FA", "lock": "0xF87171", "alarm_control_panel": "0xA78BFA", "media_player": "0x38BDF8", "binary_sensor": "0xF87171", "person": "0x34D399",
    "device_tracker": "0x34D399", "climate": "0xFB923C",
}
DEFAULT_ACCENT = "0x2DD4BF"
# icons the SmartDeck Editor can pick for PC shortcuts (all compiled into the panel's icon font)
PC_ICON_SET = ['microsoft-visual-studio-code', 'console', 'console-line', 'powershell', 'bash', 'git', 'github', 'gitlab', 'docker', 'kubernetes', 'code-braces', 'code-tags', 'language-python', 'language-javascript', 'language-typescript', 'database', 'server', 'cloud', 'cloud-upload', 'cloud-download', 'api', 'bug', 'rocket-launch', 'web', 'google-chrome', 'firefox', 'microsoft-edge', 'apple-safari', 'opera', 'email', 'gmail', 'microsoft-outlook', 'calendar', 'calendar-today', 'note-text', 'notebook', 'file-document', 'file-word', 'file-excel', 'file-powerpoint', 'file-pdf-box', 'folder', 'folder-open', 'folder-download', 'folder-home', 'microsoft-teams', 'slack', 'whatsapp', 'skype', 'video', 'video-account', 'phone', 'message', 'chat', 'chat-processing-outline', 'forum', 'creation', 'robot', 'robot-outline', 'brain', 'lightbulb-on-outline', 'star', 'heart', 'spotify', 'music', 'music-note', 'play-pause', 'play', 'pause', 'stop', 'skip-next', 'skip-previous', 'volume-high', 'volume-low', 'volume-off', 'volume-plus', 'volume-minus', 'microphone', 'microphone-off', 'headphones', 'speaker', 'youtube', 'playlist-music', 'playlist-play', 'album', 'radio', 'guitar-electric', 'piano', 'dumbbell', 'meditation', 'compass-outline', 'netflix', 'twitch', 'movie-open', 'television', 'steam', 'controller', 'gamepad-variant', 'minecraft', 'sony-playstation', 'nintendo-switch', 'trophy', 'monitor', 'monitor-lock', 'monitor-off', 'monitor-screenshot', 'monitor-dashboard', 'monitor-multiple', 'laptop', 'desktop-tower', 'keyboard', 'mouse', 'camera', 'image', 'image-edit', 'palette', 'brush', 'draw', 'pencil', 'crop', 'scissors-cutting', 'content-copy', 'content-paste', 'content-cut', 'undo', 'redo', 'magnify', 'cog', 'cog-outline', 'tune', 'wrench', 'hammer-wrench', 'shield-lock', 'lock', 'lock-open', 'key', 'account', 'account-group', 'power', 'restart', 'sleep', 'weather-night', 'timer', 'timer-outline', 'clock', 'alarm', 'bell', 'bell-sleep', 'bell-off', 'wifi', 'bluetooth', 'usb', 'lan', 'download', 'upload', 'sync', 'refresh', 'chart-box-outline', 'chart-line', 'calculator', 'currency-usd', 'cart', 'shopping', 'home', 'home-assistant', 'lightbulb', 'lamp', 'desk-lamp', 'fan', 'air-conditioner', 'thermometer', 'water-boiler', 'fire', 'coffee', 'food', 'pizza', 'beer', 'car', 'airplane', 'map-marker', 'earth', 'check', 'close', 'plus', 'minus', 'arrow-right', 'arrow-left', 'arrow-up', 'arrow-down', 'open-in-new', 'link', 'apps', 'view-grid', 'view-dashboard', 'dots-horizontal', 'flash', 'speedometer', 'gauge', 'chip', 'memory', 'water-percent', 'battery', 'solar-power', 'lightning-bolt', 'star-outline', 'bookmark', 'tag', 'flag', 'pin', 'headphones-off', 'microsoft-xbox', 'record-rec', 'party-popper', 'briefcase', 'bullhorn', 'hand-clap', 'bell-ring', 'emoticon-lol', 'emoticon-sad', 'emoticon-neutral', 'star-face', 'close-octagon', 'music-box-multiple', 'drama-masks', 'account-tie', 'kubernetes', 'terraform', 'source-branch', 'source-commit']
CLIMATE_MODES = [("off", "power", "Off"), ("cool", "snowflake", "Cool"), ("heat", "fire", "Heat"), ("dry", "water-percent", "Dry"), ("fan_only", "fan", "Fan"), ("auto", "thermostat-auto", "Auto")]
PRESS_ACCENT = "0x8B5CF6"

# Theme
C_BG, C_TILE, C_TILE_BORDER = "0x0A0F1E", "0x1B2033", "0x2A3147"
C_TEXT, C_MUTED, C_ON_TEXT = "0xF8FAFC", "0x9AA3B2", "0x0A0F1E"
C_OK, C_BAD, C_TEAL = "0x34D399", "0xF87171", "0x2DD4BF"


# ----------------------------------------------------------------------------
# YAML helpers (ESPHome tags)
# ----------------------------------------------------------------------------
class Lambda(str): pass
class Include(str): pass
class Secret(str): pass
class Raw(str): pass  # emitted unquoted (e.g. FR(1), 0xRRGGBB)


class Dumper(yaml.SafeDumper):
    pass


def _str_rep(d, s):
    style = "|" if "\n" in s else None
    if any(ord(ch) > 127 for ch in s):
        style = style or '"'
    return d.represent_scalar("tag:yaml.org,2002:str", s, style=style)


Dumper.add_representer(str, _str_rep)
Dumper.add_representer(Lambda, lambda d, s: d.represent_scalar("!lambda", s, style="|" if "\n" in s else "'"))
Dumper.add_representer(Include, lambda d, s: d.represent_scalar("!include", s))
Dumper.add_representer(Secret, lambda d, s: d.represent_scalar("!secret", s))
Dumper.add_representer(Raw, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style=""))


def cstr(s: str) -> str:
    """C++ string literal."""
    return json.dumps(s, ensure_ascii=False)


# ----------------------------------------------------------------------------
# Hebrew visual reorder for static labels (mirror of deck_bidi in C++)
# ----------------------------------------------------------------------------
HEB = re.compile(r"[֐-׿]")


def bidi(s: str) -> str:
    if not HEB.search(s):
        return s
    first = re.search(r"[A-Za-z\u0590-\u05FF]", s)
    if first and not HEB.match(first.group(0)):
        # base direction LTR (starts with Latin): only flip the Hebrew runs
        return re.sub(r"[\u0590-\u05FF]+(?: +[\u0590-\u05FF]+)*", lambda m: m.group(0)[::-1], s)
    rev = s[::-1]
    rev = re.sub(r"[0-9A-Za-z.:%°À-֏]+(?: [0-9A-Za-z.:%°À-֏]+)*", lambda m: m.group(0)[::-1], rev)
    return rev.translate(str.maketrans("()", ")("))


# ----------------------------------------------------------------------------
# MDI icons
# ----------------------------------------------------------------------------
_mdi: dict[str, str] | None = None


def mdi_map() -> dict[str, str]:
    global _mdi
    if _mdi is None:
        CACHE.mkdir(exist_ok=True)
        f = CACHE / f"mdi-meta-{MDI_VERSION}.json"
        if not f.exists():
            print(f"Downloading MDI icon index ({MDI_VERSION})...")
            urllib.request.urlretrieve(MDI_META_URL, f)
        meta = json.loads(f.read_text(encoding="utf-8"))
        _mdi = {i["name"]: i["codepoint"] for i in meta}
        for i in meta:
            for a in i.get("aliases", []):
                _mdi.setdefault(a, i["codepoint"])
    return _mdi


def glyph(icon: str) -> str:
    name = icon.split(":", 1)[-1]
    cp = mdi_map().get(name)
    if cp is None:
        print(f"  ! unknown icon '{icon}', using help-circle", file=sys.stderr)
        cp = mdi_map()["help-circle"]
    return chr(int(cp, 16))


# ----------------------------------------------------------------------------
# IMPORT: Lovelace dashboard -> deck.yaml
# ----------------------------------------------------------------------------
class _Loose(yaml.SafeLoader):
    pass


_Loose.add_multi_constructor("!", lambda loader, suffix, node: None)


ENTITY_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
SKIP_KEYS = {"conditions", "visibility", "state_filter", "tap_action", "hold_action", "double_tap_action"}


def walk_cards(obj, found: list, key: str | None = None):
    """Deep-scan any card structure (stacks, grids, sections, mushroom, button-card, bubble...) for entities."""
    if isinstance(obj, list):
        for x in obj:
            walk_cards(x, found, key)
        return
    if isinstance(obj, str):
        if key in ("entity", "entity_id", "entities") and ENTITY_RE.match(obj):
            found.append((obj, None, None))
        return
    if not isinstance(obj, dict):
        return
    ent = obj.get("entity")
    if isinstance(ent, str) and ENTITY_RE.match(ent):
        found.append((ent, obj.get("name") if isinstance(obj.get("name"), str) else None,
                      obj.get("icon") if isinstance(obj.get("icon"), str) else None))
    for k, v in obj.items():
        if k == "entity" or k in SKIP_KEYS:
            continue
        walk_cards(v, found, k)


async def fetch_live(url: str, token: str, dashboard: str | None, need_dashboard: bool = True):
    import websockets

    ws_url = re.sub(r"^http", "ws", url.rstrip("/")) + "/api/websocket"
    reqs = {1: {"type": "lovelace/config", "force": False}, 2: {"type": "get_states"},
            3: {"type": "lovelace/dashboards/list"}, 4: {"type": "config/area_registry/list"},
            5: {"type": "config/entity_registry/list"}, 6: {"type": "config/device_registry/list"}}
    if dashboard:
        reqs[1]["url_path"] = dashboard
    async with websockets.connect(ws_url, max_size=64 * 1024 * 1024) as ws:
        json.loads(await ws.recv())
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(await ws.recv()).get("type") != "auth_ok":
            sys.exit("Auth failed - check the long-lived access token")
        for i, r in reqs.items():
            await ws.send(json.dumps({"id": i, **r}))
        res = {}
        while len(res) < len(reqs):
            m = json.loads(await ws.recv())
            if m.get("type") == "result":
                res[m["id"]] = m
    if not res[1]["success"] and need_dashboard:
        names = [d.get("url_path") for d in (res[3].get("result") or [])]
        sys.exit(f"Could not read dashboard ({res[1]['error'].get('message')}).\n"
                 f"Auto-generated dashboards can't be exported - pick one with --dashboard: {names}")
    reg = {k: (res[i].get("result") or []) if res[i].get("success") else [] for k, i in
           (("areas", 4), ("entities", 5), ("devices", 6))}
    states = {s["entity_id"]: s for s in res[2]["result"]}
    return (res[1].get("result") or {}), states, reg


def make_tile(ent, name, icon, states):
    attrs = states.get(ent, {}).get("attributes", {})
    t = {"entity": ent, "name": name or attrs.get("friendly_name") or pretty_id(ent)}
    ic = icon or attrs.get("icon")
    if ic:
        t["icon"] = ic
    if attrs.get("unit_of_measurement"):
        t["unit"] = attrs["unit_of_measurement"]
    if attrs.get("device_class"):
        t["device_class"] = attrs["device_class"]
    return t


SUPPORTED = TOGGLE_DOMAINS | ACTION_DOMAINS | DISPLAY_DOMAINS | SPECIAL_DOMAINS


def pages_by_area(states, reg):
    """Fallback for strategy/area dashboards: one page per HA area with its controllable entities."""
    dev_area = {d["id"]: d.get("area_id") for d in reg["devices"]}
    areas = {a["area_id"]: a for a in reg["areas"]}
    groups: dict = {}
    for e in reg["entities"]:
        ent = e["entity_id"]
        dom = ent.split(".")[0]
        if e.get("hidden_by") or e.get("disabled_by") or e.get("entity_category") or ent not in states:
            continue
        if dom not in TOGGLE_DOMAINS | {"cover", "lock", "scene", "script", "climate"} and not (
                dom == "sensor" and states[ent]["attributes"].get("device_class") in ("temperature", "humidity")):
            continue
        area = e.get("area_id") or dev_area.get(e.get("device_id"))
        if area:
            groups.setdefault(area, []).append(make_tile(ent, None, e.get("icon"), states))
    pages = []
    for area_id, tiles in groups.items():
        a = areas.get(area_id, {})
        order = {"light": 0, "switch": 1, "fan": 2, "cover": 3, "climate": 4, "scene": 5, "script": 6}
        tiles.sort(key=lambda t: (order.get(t["entity"].split(".")[0], 9), t["name"]))
        pages.append({"name": a.get("name", area_id), "icon": a.get("icon") or "mdi:home-outline", "tiles": tiles})
    return pages


# ----------------------------------------------------------------------------
# IMPORT from homedash (a custom HA dashboard server): mirrors server.py's room logic
# ----------------------------------------------------------------------------
HD_CONTROL = {"switch", "light", "fan", "cover", "media_player", "climate", "lock"}
HD_HIDDEN_PREFIXES = ("zigbee2mqtt bridge",)
ROOM_ICONS = [("office", "desk"), ("living", "sofa"), ("bed", "bed"), ("bath", "shower"), ("door", "door"),
              ("kitchen", "silverware-fork-knife"), ("kid", "teddy-bear"), ("garden", "flower"), ("balcony", "balcony"),
              ("laundry", "washing-machine"), ("garage", "garage")]


def room_icon(name: str) -> str:
    low = name.lower()
    return "mdi:" + next((ic for k, ic in ROOM_ICONS if k in low), "home-outline")


def homedash_pages(layout: dict, states: dict, reg: dict, routines_enabled: bool):
    ents = {e["entity_id"]: e for e in reg["entities"]}
    devs = {d["id"]: d for d in reg["devices"]}
    areas = {a["area_id"]: a["name"] for a in reg["areas"]}
    dev_of = lambda eid: ents.get(eid, {}).get("device_id")
    camera_devs = {dev_of(e) for e in states if e.startswith("camera.")} - {None}
    climate_devs = {dev_of(e) for e in states if e.startswith("climate.")} - {None}
    remaining = {}
    for eid in states:
        if eid.startswith("sensor.") and eid.endswith("_remaining_time") and dev_of(eid):
            remaining[dev_of(eid)] = eid

    rooms: dict = {}
    switcher = None
    for eid, st in states.items():
        dom = eid.split(".")[0]
        if dom not in HD_CONTROL:
            continue
        meta = ents.get(eid, {})
        if dom == "switch" and meta.get("device_id") in camera_devs | climate_devs:
            continue
        if meta.get("entity_category") or meta.get("hidden_by") or meta.get("disabled_by"):
            continue
        dev = devs.get(meta.get("device_id"), {})
        dev_name = (dev.get("name_by_user") or dev.get("name") or "").strip()
        if dev_name.lower().startswith(HD_HIDDEN_PREFIXES):
            continue
        area = areas.get(meta.get("area_id") or dev.get("area_id"), "Other")
        name = st["attributes"].get("friendly_name") or eid
        if dom in ("switch", "light") and dev_name and meta.get("original_name") in ("Socket", "Switch", "Light", None):
            name = dev_name[:1].upper() + dev_name[1:]
        t = make_tile(eid, name, meta.get("icon"), states)
        if meta.get("platform") == "switcher_kis" and dom == "switch":
            switcher = switcher or (t, remaining.get(meta.get("device_id")))
        if re.search(r"boiler|heater|water", name, re.I) and "icon" not in t:
            t["icon"] = "mdi:fire"
        rooms.setdefault(area, []).append(t)

    widget_types = {w.get("type") for pg in layout.get("pages", []) for w in pg.get("widgets", [])}
    room_order = [w["cfg"]["room"] for pg in layout.get("pages", []) for w in pg.get("widgets", [])
                  if w.get("type") == "room" and (w.get("cfg") or {}).get("room")]

    home = []
    if "routines" in widget_types and routines_enabled:
        home += [{"name": "Leaving", "icon": "mdi:exit-run", "hold": {"homedash_routine": "leaving"}, "color": "#8B5CF6"},
                 {"name": "Bedtime", "icon": "mdi:weather-night", "hold": {"homedash_routine": "bedtime"}, "color": "#8B5CF6"}]
    if switcher and "boiler" in widget_types:
        bt, rem = switcher
        boiler = {**bt, "icon": "mdi:fire", "color": "#FB923C", "hint": "",
                  "timer": {"action": "switcher_kis.turn_on_with_timer", "field": "timer_minutes",
                            "minutes": [15, 30, 45, 60], "off": "switch.turn_off"}}
        if rem:
            boiler.update(detail_entity=rem, detail_format="%s min left")
        home.append(boiler)
    if "locks" in widget_types:
        for eid in states:
            if eid.startswith("lock.") and not ents.get(eid, {}).get("hidden_by"):
                home.append({**make_tile(eid, None, None, states), "tap_when_on": "lock.lock",
                             "hold": "lock.unlock", "hint": ""})
    if "alarm" in widget_types:
        for eid in states:
            if eid.startswith("alarm_control_panel."):
                home.append(make_tile(eid, None, None, states))
    for eid in states:
        if eid.startswith("climate.") and len(home) < 15:
            pass  # climates stay in their rooms

    pages = [{"name": "Home", "icon": "mdi:home", "tiles": home}] if home else []
    for room in room_order:
        tiles = sorted((t for t in rooms.get(room, []) if not t["entity"].startswith("media_player.")),
                       key=lambda t: t["name"]) + \
                sorted((t for t in rooms.get(room, []) if t["entity"].startswith("media_player.")), key=lambda t: t["name"])
        if tiles:
            pages.append({"name": room, "icon": room_icon(room), "tiles": tiles})
    media = next((t["entity"] for r in room_order for t in rooms.get(r, []) if t["entity"].startswith("media_player.")), None)
    weather = next((e for e in states if e.startswith("weather.")), None)
    return pages, weather, media


def cmd_import(a):
    states: dict = {}
    reg = {"areas": [], "entities": [], "devices": []}
    if a.file:
        dash = yaml.load(Path(a.file).read_text(encoding="utf-8"), Loader=_Loose)
    elif a.homedash:
        if not a.token:   # reuse homedash's own HA token from the .env next to layout.json
            env = Path(a.homedash).resolve().parent / ".env"
            if env.exists():
                for line in env.read_text(encoding="utf-8").splitlines():
                    k, _, v = line.strip().partition("=")
                    if k.strip() == "HA_TOKEN" and v.strip():
                        a.token = v.strip().strip('"').strip("'")
                        print(f"  using HA_TOKEN from {env}")
        if not (a.url and a.token):
            sys.exit("--homedash needs --url, and --token (or a homedash .env with HA_TOKEN next to layout.json)")
        dash, states, reg = asyncio.run(fetch_live(a.url, a.token, None, need_dashboard=False))
    else:
        if not (a.url and a.token):
            sys.exit("Give --file, or --url and --token")
        dash, states, reg = asyncio.run(fetch_live(a.url, a.token, a.dashboard))
        CACHE.mkdir(exist_ok=True)
        (CACHE / "dashboard_dump.json").write_text(json.dumps(dash, indent=2, ensure_ascii=False), encoding="utf-8")

    pages, weather, media = [], None, None
    if a.homedash:
        layout = json.loads(Path(a.homedash).read_text(encoding="utf-8"))
        pages, weather, media = homedash_pages(layout, states, reg, routines_enabled=True)
        for p in pages:
            print(f"  page '{p['name']}': {len(p['tiles'])} tile(s)")
        dash = {"views": []}
    for vi, view in enumerate(dash.get("views", []) or []):
        found: list = []
        walk_cards(view, found)
        tiles, seen = [], set()
        for ent, name, icon in found:
            dom = ent.split(".")[0]
            if ent in seen:
                continue
            seen.add(ent)
            if dom == "weather":
                weather = weather or ent
                continue
            if dom == "media_player":
                media = media or ent
                continue
            if dom in SKIP_DOMAINS or dom not in SUPPORTED:
                continue
            tiles.append(make_tile(ent, name, icon, states))
        title = view.get("title") or view.get("path") or f"Page {vi + 1}"
        print(f"  view '{title}': {len(tiles)} tile(s)" + ("  (strategy view - no cards)" if view.get("strategy") else ""))
        if tiles:
            pages.append({"name": title, "icon": view.get("icon") or "mdi:view-dashboard", "tiles": tiles})

    if (a.by_area or not pages) and not a.homedash:
        if not reg["entities"]:
            sys.exit("No entities found in that dashboard's cards. Run the live import (--url/--token) so the "
                     "area fallback can be used, or send the file .cache/dashboard_dump.json for a look.")
        why = "--by-area" if a.by_area else "dashboard cards had no usable entities (strategy/area dashboard?)"
        print(f"  building pages from your HA areas instead ({why})")
        pages = pages_by_area(states, reg)
        for ent, st in states.items():
            if ent.startswith("weather.") and not weather:
                weather = ent
        if not pages:
            sys.exit("No areas with controllable entities found - assign devices to areas in HA, or edit deck.yaml by hand.")

    out_path = HERE / "deck.yaml"
    cfg = yaml.safe_load(out_path.read_text(encoding="utf-8")) if out_path.exists() and not a.overwrite else default_settings()
    cfg = cfg or default_settings()
    kept = [p for p in (cfg.get("pages") or []) if p.get("keep")]
    cfg["pages"] = kept + pages   # your own pages (keep: true) survive re-imports and come first
    if kept:
        print(f"  kept your page(s): {', '.join(p['name'] for p in kept)}")
    if a.homedash and a.homedash_url:
        cfg["homedash"] = {"url": a.homedash_url}
    if weather:
        cfg["weather"] = weather
    if media:
        cfg["media"] = {"entity": media, "name": states.get(media, {}).get("attributes", {}).get("friendly_name", pretty_id(media))}
    out_path.write_text("# SmartDeck config - edit freely, then: python deckgen.py build\n" +
                        yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    n = sum(len(p["tiles"]) for p in pages)
    print(f"Imported {len(pages)} page(s), {n} tile(s)" + (f", weather={weather}" if weather else "") +
          (f", media={media}" if media else "") + f" -> {out_path.name}")


def pretty_id(ent: str) -> str:
    return ent.split(".", 1)[1].replace("_", " ").title()


def default_settings() -> dict:
    return {
        "name": "smartdeck", "friendly_name": "Smart Deck",
        "panel_model": "JC8012P4A1", "rotation": 90,
        "grid": {"columns": 5, "rows": 3},
        "brightness": 100,
        "idle": {"dim_after": "never", "dim_brightness": 15, "off_after": "never"},
        "font": "Heebo",
    }


# ----------------------------------------------------------------------------
# BUILD: deck.yaml -> smartdeck.yaml (ESPHome)
# ----------------------------------------------------------------------------
def tile_kind(t: dict) -> str:
    if not t.get("entity"):
        return "action"
    dom = t["entity"].split(".")[0]
    if t.get("action") or t.get("tap"):
        return "toggle" if (dom in TOGGLE_DOMAINS or dom in ("cover", "lock", "media_player")) else "action"
    if dom in TOGGLE_DOMAINS or dom in ("cover", "lock", "media_player"):
        return "toggle"
    if dom in ACTION_DOMAINS:
        return "action"
    return "display"


def tile_icon(t: dict) -> str:
    if t.get("icon"):
        return t["icon"]
    if not t.get("entity"):
        return "mdi:gesture-tap"
    dom = t["entity"].split(".")[0]
    dc = t.get("device_class")
    if dom == "switch" and re.search(r"\b(lights?|lamps?|shelf|shelves)\b", str(t.get("name", "")), re.I):
        return "mdi:lightbulb-on-outline" if re.search(r"\blights?\b", str(t["name"]), re.I) else "mdi:lightbulb"
    if dom == "climate":
        return "mdi:air-conditioner"
    if dc and dc in DEVICE_CLASS_ICONS:
        return "mdi:" + DEVICE_CLASS_ICONS[dc]
    return "mdi:" + DEFAULT_ICONS.get(dom, "help-circle")


PC_CFG: dict = {}


def pc_tile_id(spec) -> str:
    """Must match pc_agent.tile_id()."""
    import hashlib
    return hashlib.sha1(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def shortcut_label(spec) -> str:
    """What a pc tile shows under its name: the key combo, 'Media key', 'Open' or 'Run'."""
    media = {"play_pause", "next", "prev", "previous", "stop", "volume_up", "volume_down", "mute"}
    if isinstance(spec, dict) and spec.get("mic"):
        return "Microphone"
    if isinstance(spec, dict) and spec.get("keys"):
        keys = [k.strip() for k in spec["keys"].split(",")]
        if all(k in media for k in keys):
            return "Media key"
        return " + ".join(k.replace("_", " ").title() if len(k) > 1 else k.upper() for k in keys[0].split("+"))
    if isinstance(spec, dict) and (spec.get("open") or spec.get("url") or "browser" in spec):
        return "Open"
    if isinstance(spec, dict) and spec.get("type"):
        return "Types text"
    return "Run"


def pc_actions(spec, n, hint="") -> list:
    if not PC_CFG.get("host"):
        sys.exit("deck.yaml has pc tiles but no  pc: {host: <this PC's IP>, port: 8765}")
    url = f"http://{PC_CFG['host']}:{int(PC_CFG.get('port', 8765))}/run/{pc_tile_id(spec)}"
    lbl = f"tile_{n}_state"
    if isinstance(spec, dict) and spec.get("mic"):
        # agent answers {"ok":true,"muted":true|false}: tile turns red + "Muted" while muted
        return [{"http_request.post": {
            "url": url, "request_headers": {"X-Deck-Token": Secret("pc_token")}, "body": "{}",
            "capture_response": True,
            "on_response": {"then": [{"lambda":
                f'bool m = body.find("\\"muted\\": true") != std::string::npos;\n'
                f'lv_obj_set_state(id(tile_{n}), LV_STATE_CHECKED, m);\n'
                f'lv_obj_set_state(id(tile_{n}_chip), LV_STATE_CHECKED, m);\n'
                f'lv_obj_set_state(id(tile_{n}_state), LV_STATE_CHECKED, m);\n'
                f'lv_label_set_text(id(tile_{n}_state), response->status_code != 200 ? "Error" : m ? "Muted" : "Mic on");'}]},
            "on_error": {"then": [
                {"lvgl.label.update": {"id": lbl, "text": "PC offline"}},
                {"delay": "2s"}, {"lvgl.label.update": {"id": lbl, "text": hint}}]},
        }}]
    return [{"http_request.post": {
        "url": url, "request_headers": {"X-Deck-Token": Secret("pc_token")}, "body": "{}",
        "on_response": {"then": [
            lbl_update(lbl, 'return response->status_code == 200 ? std::string("Done") : str_sprintf("Error %d", response->status_code);'),
            {"delay": "1500ms"}, {"lvgl.label.update": {"id": lbl, "text": hint}}]},
        "on_error": {"then": [
            {"lvgl.label.update": {"id": lbl, "text": "PC offline"}},
            {"delay": "2s"}, {"lvgl.label.update": {"id": lbl, "text": hint}}]},
    }}]


# "System update" screen. It is drawn by the normal main loop BEFORE the upload starts (deckgen.py flash asks the PC
# agent, the panel sees it on its next poll). Never draw from the ota: triggers - they run inside the updater, on its
# small stack, while flash is being written: that crashed the panel and killed the update (2026-12-25).
OTA_SHOW = (
    "lv_label_set_text(id(ota_title), \"System update\");\n"
    "lv_label_set_text(id(ota_sub), \"Installing the new version - don't unplug the panel\");\n"
    "lv_obj_set_style_text_color(id(ota_icon), lv_color_hex(0x2DD4BF), 0);\n"
    "lv_obj_move_foreground(id(ota_ov)); lv_obj_set_hidden(id(ota_ov), false);\n"
    "auto c = id(backlight).turn_on(); c.set_brightness(std::max(0.5f, id(screen_bri) / 100.0f)); c.perform();\n")
OTA_ERROR = (   # only sets text: the main loop draws it once the updater has let go
    "lv_label_set_text(id(ota_title), \"Update interrupted\");\n"
    "lv_label_set_text(id(ota_sub), \"The panel keeps running the current version\");\n"
    "lv_obj_set_style_text_color(id(ota_icon), lv_color_hex(0xF87171), 0);\n")


def actions_for(spec, ent, hd_url=None) -> list:
    """Action spec from deck.yaml -> ESPHome actions.
       "light.turn_on"                              HA action on the tile's entity
       {action: x.y, data: {...}}                   HA action with explicit data
       {homedash_routine: leaving}                  POST to your homedash server (needs homedash.url + secret)
       {pc_lock: true}                              lock this PC through the PC agent
       [ ...several of the above... ]"""
    if isinstance(spec, list):
        return [a for x in spec for a in actions_for(x, ent, hd_url)]
    if isinstance(spec, str):
        return [ha_action(spec, {"entity_id": ent})]
    if isinstance(spec, dict) and spec.get("pc_lock"):         # lock this PC via the agent (POST /pc/lock)
        return [{"lambda": 'deck_net_send(DECK_NET_VOL, 0, "/pc/lock", true);'}]
    if isinstance(spec, dict) and "homedash_routine" in spec:
        if not hd_url:
            sys.exit("A tile uses homedash_routine but deck.yaml has no homedash: {url: ...}")
        return [{"http_request.post": {"url": f"{hd_url.rstrip('/')}/api/routine/{spec['homedash_routine']}",
                                       "request_headers": {"X-Deck-Token": Secret("homedash_token")},
                                       "body": "{}"}}]
    if isinstance(spec, dict) and "action" in spec:
        return [ha_action(spec["action"], spec.get("data", {"entity_id": ent}))]
    sys.exit(f"Don't understand tile action: {spec!r}")


def tap_actions(t, ent, dom, kind, n, hd_url) -> list | None:
    if t.get("pc"):
        return pc_actions(t["pc"], n, t.get("hint", shortcut_label(t["pc"])))
    on, off = t.get("tap_when_on"), t.get("tap_when_off")
    if ent and (on or off):
        cond = {"lambda": f"return deck_active(id(ha_{n}).state);"}
        if on and off:
            return [{"if": {"condition": cond, "then": actions_for(on, ent, hd_url), "else": actions_for(off, ent, hd_url)}}]
        if on:
            return [{"if": {"condition": cond, "then": actions_for(on, ent, hd_url)}}]
        return [{"if": {"condition": {"not": cond}, "then": actions_for(off, ent, hd_url)}}]
    spec = t.get("tap", t.get("action"))
    if spec:
        return actions_for(spec, ent, hd_url)
    if not ent or kind == "display":
        return None
    default = {"scene": "scene.turn_on", "script": "script.turn_on", "button": "button.press",
               "input_button": "input_button.press", "cover": "cover.toggle",
               "media_player": "media_player.media_play_pause"}.get(dom, "homeassistant.toggle")
    return [ha_action(default, {"entity_id": ent})]


def ip_u32(host: str) -> int:
    """IPv4 "a.b.c.d" as lwIP stores it (network byte order in a little-endian uint32); 0 for a hostname."""
    try:
        import ipaddress
        return int.from_bytes(ipaddress.IPv4Address(str(host)).packed, "little")
    except ValueError:
        return 0


def ha_action(action: str, data: dict) -> dict:
    data = {k: v if isinstance(v, (Lambda, str)) else (json.dumps(v) if isinstance(v, (dict, list)) else str(v).lower() if isinstance(v, bool) else str(v))
            for k, v in data.items()}
    return {"homeassistant.action": {"action": action, "data": data}}


def lbl_update(wid: str, text_lambda: str) -> dict:
    return {"lvgl.label.update": {"id": wid, "text": Lambda(text_lambda)}}


BLOBS = [  # (x, y, radius, (r, g, b), max alpha) - soft glows behind the glass
    (154, 64, 640, (124, 58, 237), 0.30),
    (998, 0, 560, (59, 70, 200), 0.22),
    (1178, 704, 640, (20, 184, 166), 0.20),
]


def mix(fg: str, bg: str, a: float) -> Raw:
    """Pre-blend fg over bg (both '0xRRGGBB') -> opaque colour, so LVGL never has to alpha-blend."""
    f = [int(str(fg)[2:][i:i + 2], 16) for i in (0, 2, 4)]
    b = [int(str(bg)[2:][i:i + 2], 16) for i in (0, 2, 4)]
    return Raw("0x" + "".join(f"{round(b[i] + (f[i] - b[i]) * a):02X}" for i in range(3)))


def idle_secs(v) -> int:
    """'60s' / '10min' / '1h' / 0 / 'never' -> seconds."""
    v = str(v).strip().lower()
    if v in ("", "0", "never", "off", "none"):
        return 0
    m = re.match(r"^(\d+)\s*(s|sec|min|m|h)?$", v)
    if not m:
        sys.exit(f"bad idle time {v!r} (use e.g. 60s, 5min, 1h, never)")
    n, u = int(m.group(1)), m.group(2) or "s"
    return n * {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600}[u]


PC_SLOTS = 24   # tile slots on the panel; SmartDeck Editor's grid (cols x rows) decides how many show
# official brand colours (Simple Icons); near-black ones swapped for light grey so they show on dark tiles
BRAND_COLORS = {'discord': '#5865F2', 'steam': '#E5E7EB', 'claude': '#D97757', 'claudecode': '#D97757', 'anthropic': '#E5E7EB', 'googlegemini': '#8E75B2', 'perplexity': '#1FB8CD', 'deepseek': '#5786FE', 'mistralai': '#FA520F', 'metaai': '#9844FF', 'ollama': '#E5E7EB', 'huggingface': '#FFD21E', 'cursor': '#E5E7EB', 'windsurf': '#E5E7EB', 'githubcopilot': '#E5E7EB', 'telegram': '#26A5E4', 'whatsapp': '#25D366', 'signal': '#3B45FD', 'messenger': '#0866FF', 'viber': '#7360F2', 'snapchat': '#FFFC00', 'tiktok': '#E5E7EB', 'threads': '#E5E7EB', 'mastodon': '#6364FF', 'bluesky': '#1185FE', 'reddit': '#FF4500', 'x': '#E5E7EB', 'instagram': '#FF0069', 'facebook': '#0866FF', 'pinterest': '#BD081C', 'spotify': '#1ED760', 'youtube': '#FF0000', 'youtubemusic': '#FF0000', 'netflix': '#E50914', 'twitch': '#9146FF', 'applemusic': '#FA243C', 'soundcloud': '#FF5500', 'plex': '#EBAF00', 'jellyfin': '#00A4DC', 'vlcmediaplayer': '#FF8800', 'obsstudio': '#302E31', 'github': '#E5E7EB', 'gitlab': '#FC6D26', 'docker': '#6172FF', 'kubernetes': '#326CE5', 'jetbrains': '#E5E7EB', 'intellijidea': '#E5E7EB', 'pycharm': '#E5E7EB', 'webstorm': '#E5E7EB', 'postman': '#FF6C37', 'nodedotjs': '#5FA04E', 'python': '#3776AB', 'javascript': '#F7DF1E', 'typescript': '#3178C6', 'rust': '#E5E7EB', 'go': '#00ADD8', 'ubuntu': '#E95420', 'linux': '#FCC624', 'android': '#3DDC84', 'apple': '#E5E7EB', 'raspberrypi': '#A22846', 'arduino': '#00878F', 'espressif': '#E7352C', 'esphome': '#18BCF2', 'homeassistant': '#18BCF2', 'zigbee': '#EB0443', 'nodered': '#E5E7EB', 'grafana': '#F46800', 'prometheus': '#E6522C', 'proxmox': '#E57000', 'truenas': '#0095D5', 'synology': '#B5B5B6', 'portainer': '#13BEF9', 'tailscale': '#E5E7EB', 'cloudflare': '#F38020', 'googlecloud': '#4285F4', 'vercel': '#E5E7EB', 'notion': '#E5E7EB', 'obsidian': '#7C3AED', 'figma': '#F24E1E', 'blender': '#E87D0D', 'trello': '#0052CC', 'jira': '#0052CC', 'confluence': '#E5E7EB', 'asana': '#F06A6A', 'clickup': '#7B68EE', 'todoist': '#E44332', 'evernote': '#00A82D', 'ticktick': '#4772FA', 'googlecalendar': '#4285F4', 'googlemeet': '#00897B', 'zoom': '#0B5CFF', 'gmail': '#EA4335', 'googledrive': '#4285F4', 'dropbox': '#0061FF', '1password': '#145FE4', 'bitwarden': '#175DDC', 'googlechrome': '#4285F4', 'firefoxbrowser': '#FF7139', 'brave': '#FB542B', 'opera': '#FF1B2D', 'vivaldi': '#EF3939', 'unity': '#FFFFFF', 'unrealengine': '#E5E7EB', 'epicgames': '#313131', 'battledotnet': '#4381C3', 'ea': '#E5E7EB', 'ubisoft': '#E5E7EB', 'gogdotcom': '#86328A', 'playstation': '#0070D1', 'riotgames': '#EB0029', 'valorant': '#FA4454', 'leagueoflegends': '#C28F2C', 'counterstrike': '#E5E7EB', 'roblox': '#E5E7EB', 'fortnite': '#E5E7EB', 'nvidia': '#76B900', 'amd': '#ED1C24', 'intel': '#0071C5', 'razer': '#00FF00', 'corsair': '#E5E7EB', 'steelseries': '#FF5200', 'googlemaps': '#4285F4', 'waze': '#33CCFF', 'uber': '#E5E7EB', 'airbnb': '#FF5A5F', 'paypal': '#E5E7EB', 'revolut': '#E5E7EB', 'binance': '#F0B90B', 'duolingo': '#58CC02', 'coursera': '#0056D2', 'udemy': '#A435F0', 'lichess': '#E5E7EB'}
# brand logos (Simple Icons, CC0 - fonts/SimpleIcons.ttf) offered in SmartDeck Editor as "si:<name>"
BRAND_ICONS = {'discord': 'ED0F', 'steam': 'F533', 'claude': 'EC17', 'claudecode': 'EC18', 'anthropic': 'EA92', 'googlegemini': 'EEB2', 'perplexity': 'F2C0', 'deepseek': 'ECE6', 'mistralai': 'F15F', 'metaai': 'F13A', 'ollama': 'F22F', 'huggingface': 'EF5B', 'cursor': 'ECB1', 'windsurf': 'F71A', 'githubcopilot': 'EE6A', 'telegram': 'F5A8', 'whatsapp': 'F70C', 'signal': 'F4A7', 'messenger': 'F138', 'viber': 'F6A4', 'snapchat': 'F4CD', 'tiktok': 'F5E6', 'threads': 'F5D5', 'mastodon': 'F10E', 'bluesky': 'EB75', 'reddit': 'F3D1', 'x': 'F738', 'instagram': 'EFA6', 'facebook': 'EDB0', 'pinterest': 'F2E6', 'spotify': 'F50A', 'youtube': 'F75B', 'youtubemusic': 'F75E', 'netflix': 'F1C3', 'twitch': 'F643', 'applemusic': 'EAC8', 'soundcloud': 'F4EF', 'plex': 'F307', 'jellyfin': 'EFD5', 'vlcmediaplayer': 'F6BF', 'obsstudio': 'F218', 'github': 'EE68', 'gitlab': 'EE6F', 'docker': 'ED1E', 'kubernetes': 'F054', 'jetbrains': 'EFDA', 'intellijidea': 'EFAC', 'pycharm': 'F369', 'webstorm': 'F6FC', 'postman': 'F329', 'nodedotjs': 'F1ED', 'python': 'F372', 'javascript': 'EFCF', 'typescript': 'F648', 'rust': 'F43E', 'go': 'EE86', 'ubuntu': 'F651', 'linux': 'F0AA', 'android': 'EA81', 'apple': 'EAC6', 'raspberrypi': 'F3B2', 'arduino': 'EADB', 'espressif': 'ED93', 'esphome': 'ED92', 'homeassistant': 'EF3B', 'zigbee': 'F782', 'nodered': 'F1EC', 'grafana': 'EED1', 'prometheus': 'F34B', 'proxmox': 'F359', 'truenas': 'F62C', 'synology': 'F57D', 'portainer': 'F322', 'tailscale': 'F586', 'cloudflare': 'EC27', 'googlecloud': 'EEA3', 'vercel': 'F69A', 'notion': 'F1FD', 'obsidian': 'F21A', 'figma': 'EDD6', 'blender': 'EB6E', 'trello': 'F61A', 'jira': 'EFE1', 'confluence': 'EC71', 'asana': 'EAE9', 'clickup': 'EC1C', 'todoist': 'F5F3', 'evernote': 'ED9E', 'ticktick': 'F5DF', 'googlecalendar': 'EE9B', 'googlemeet': 'EEB9', 'zoom': 'F78F', 'gmail': 'EE7C', 'googledrive': 'EEAD', 'dropbox': 'ED39', '1password': 'EA08', 'bitwarden': 'EB67', 'googlechrome': 'EEA0', 'firefoxbrowser': 'EDE5', 'brave': 'EB97', 'opera': 'F267', 'vivaldi': 'F6BA', 'unity': 'F669', 'unrealengine': 'F66F', 'epicgames': 'ED86', 'battledotnet': 'EB3C', 'ea': 'ED4B', 'ubisoft': 'F64F', 'gogdotcom': 'EE8C', 'playstation': 'F2FE', 'riotgames': 'F405', 'valorant': 'F686', 'leagueoflegends': 'F076', 'counterstrike': 'EC8C', 'roblox': 'F40E', 'fortnite': 'EE14', 'nvidia': 'F210', 'amd': 'EA76', 'intel': 'EFAB', 'razer': 'F3B8', 'corsair': 'EC8A', 'steelseries': 'F537', 'googlemaps': 'EEB7', 'waze': 'F6E8', 'uber': 'F64C', 'airbnb': 'EA4E', 'paypal': 'F2AE', 'revolut': 'F3FC', 'binance': 'EB57', 'duolingo': 'ED44', 'coursera': 'EC8E', 'udemy': 'F654', 'lichess': 'F099'}


def write_pc_icons():
    """name -> codepoint for every icon the editor offers (the agent turns names into glyphs)."""
    meta = mdi_map()
    table = {n: meta[n] for n in PC_ICON_SET if n in meta}
    if (HERE / "fonts/SimpleIcons.ttf").exists():
        table.update({f"si:{n}": cp for n, cp in BRAND_ICONS.items()})
    (HERE / "pc_icons.json").write_text(json.dumps(table, indent=0), encoding="utf-8")
    (HERE / "pc_brand_colors.json").write_text(json.dumps({f"si:{k}": v for k, v in BRAND_COLORS.items()}, indent=0),
                                               encoding="utf-8")


# name keyword -> (icon, colour)  - nicer defaults for common shortcuts
LOOK = [
    ("claude", ("si:claude", "#D97757")), ("chatgpt", ("chat-processing-outline", "#10A37F")),
    ("steam", ("si:steam", "#E5E7EB")), ("discord", ("si:discord", "#5865F2")), ("spotify", ("si:spotify", "#1ED760")),
    ("vs code", ("microsoft-visual-studio-code", "#3B9FE8")), ("terminal", ("console", "#4ADE80")),
    ("browser", ("web", "#60A5FA")), ("home dash", ("si:homeassistant", "#18BCF2")), ("download", ("folder-download", "#FBBF24")),
    ("mute mic", ("microphone-off", "#F87171")), ("mute sound", ("volume-off", "#F87171")), ("screenshot", ("monitor-screenshot", "#A78BFA")),
    ("show desktop", ("monitor-dashboard", "#38BDF8")), ("lock", ("monitor-lock", "#F472B6")),
    ("task manager", ("chart-box-outline", "#34D399")), ("play", ("play-pause", "#FB923C")),
    ("previous", ("skip-previous", "#FB923C")), ("next", ("skip-next", "#FB923C")),
    ("volume -", ("volume-minus", "#FBBF24")), ("volume +", ("volume-plus", "#FBBF24")),
]


def restyle(tiles):
    for t in tiles:
        n = str(t.get("name", "")).lower()
        brand = next(((i, c) for k, (i, c) in LOOK if k in n and i.startswith("si:")), None)
        if brand and not str(t.get("icon", "")).startswith("si:"):
            t["icon"], t["color"] = brand              # known apps always get their real logo
            continue
        if t.get("color") not in (None, "", "#2DD4BF"):
            continue                                   # user already picked a colour - leave it
        for key, (icon, color) in LOOK:
            if key in n:
                t["icon"], t["color"] = icon, color
                break
    return tiles


def seed_pc_layout(tiles):
    """First run: create pc_layout.json (what SmartDeck Editor edits) from the PC page in deck.yaml."""
    f = HERE / "pc_layout.json"
    if f.exists():
        return
    out = []
    for t in tiles[:PC_SLOTS]:
        if not t.get("pc"):
            continue
        icon = str(t.get("icon", "mdi:apps"))
        icon = icon if icon.startswith("si:") else icon.split(":")[-1]
        out.append({"name": str(t.get("name", "")), "icon": icon,
                    "color": str(t.get("color") or BRAND_COLORS.get(icon[3:], "#2DD4BF")), "sub": "", "action": t["pc"]})
    out = restyle(out)
    f.write_text(json.dumps({"version": 1, "tiles": out}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"  created {f.name} from your PC page ({len(out)} shortcuts) - edit it with SmartDeck Editor")


def make_wallpaper(path: Path, base=(6, 8, 18), w=1280, h=800):
    """Render the glow background and pre-dither it to RGB565 so the 16-bit panel shows no rings."""
    from PIL import Image
    key = json.dumps([BLOBS, base, w, h, 3])
    stamp = path.with_suffix(".key")
    if path.exists() and stamp.exists() and stamp.read_text() == key:
        return
    sw, sh = w // 4, h // 4                      # gradients are smooth: render small, upscale
    small = Image.new("RGB", (sw, sh))
    px = small.load()
    for y in range(sh):
        for x in range(sw):
            r, g, b = (float(c) for c in base)
            for bx, by, rad, col, amax in BLOBS:
                d = (((x * 4 - bx) ** 2 + (y * 4 - by) ** 2) ** 0.5) / rad
                a = amax * max(0.0, 1.0 - d)
                r, g, b = r + (col[0] - r) * a, g + (col[1] - g) * a, b + (col[2] - b) * a
            px[x, y] = (int(r), int(g), int(b))
    img = small.resize((w, h), Image.BICUBIC)
    bayer = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]
    src = img.load()
    out = Image.new("RGB", (w, h))
    dst = out.load()
    for y in range(h):
        row = bayer[y & 3]
        for x in range(w):
            t = (row[x & 3] + 0.5) / 16.0
            r, g, b = src[x, y]
            r5 = min(31, int(r / 255 * 31 + t)); g6 = min(63, int(g / 255 * 63 + t)); b5 = min(31, int(b / 255 * 31 + t))
            dst[x, y] = ((r5 << 3) | (r5 >> 2), (g6 << 2) | (g6 >> 4), (b5 << 3) | (b5 >> 2))
    out.save(path)
    stamp.write_text(key)
    print(f"  rendered {path.name} (pre-dithered for the 16-bit panel)")


DECK_FILE = None        # deckgen.py build --deck other.yaml


def deck_file() -> Path:
    """deck.yaml, or on a fresh clone a copy of deck.example.yaml."""
    if DECK_FILE:
        return DECK_FILE
    f = HERE / "deck.yaml"
    if not f.exists():
        shutil.copyfile(HERE / "deck.example.yaml", f)
        print("  no deck.yaml yet - copied deck.example.yaml, edit it to taste")
    return f


def build_ceramic():
    """Compile the vector housing as a one-byte material index per texel.

    Opaque samples get 191 luminance bands. Silhouette pixels share the
    remaining 64 slots by material and coverage. Zero means transparent.
    """
    import io
    import resvg_py
    from PIL import Image
    source = HERE / "device" / "ceramic.svg"
    raw = resvg_py.svg_to_bytes(svg_path=str(source), width=420, height=350)
    image = Image.open(io.BytesIO(raw))
    if image.mode != "RGBA" or image.size != (420, 350):
        raise ValueError("Unexpected Ceramic shell dimensions or pixel format")
    pixels = image.tobytes()
    totals = [[0] * 5 for _ in range(256)]
    indices = bytearray()
    for i in range(0, len(pixels), 4):
        r, g, b, a = pixels[i:i+4]
        y = (r + 2*g + b) // 4
        key = 0 if a == 0 else 1 + y*190//255 if a == 255 else 192 + (y//64)*16 + a//16
        indices.append(key)
        p = totals[key]
        p[0] += r
        p[1] += g
        p[2] += b
        p[3] += a
        p[4] += 1
    palette = []
    for r, g, b, a, count in totals:
        n = max(1, count)
        palette.append(f"0x{a//n:02X}{r//n:02X}{g//n:02X}{b//n:02X}u")
    path = CACHE / "ceramic_shell.h"
    data = ("#pragma once\n#include <cstdint>\nstatic constexpr uint32_t ceramic_colors[256] = {\n"
            + ",".join(palette) + "};\nstatic constexpr uint8_t ceramic_shell[420*350] = {\n"
            + "".join(",".join(map(str, indices[i:i+84])) + ",\n" for i in range(0, len(indices), 84))
            + "};\n")
    CACHE.mkdir(exist_ok=True)
    if not path.exists() or path.read_text(encoding="ascii") != data:
        path.write_text(data, encoding="ascii")


def cmd_build(a):
    global DECK_FILE
    DECK_FILE = Path(a.deck).resolve() if getattr(a, "deck", None) else None
    cfg = {**default_settings(), **(yaml.safe_load(deck_file().read_text(encoding="utf-8")) or {})}
    public = bool(cfg.get("public"))        # firmware for everybody, see deck_public.py
    if getattr(a, "model", None):
        cfg["panel_model"] = a.model
    cols, rows = cfg["grid"]["columns"], cfg["grid"]["rows"]
    per_page = cols * rows
    font_family = cfg.get("font", "Heebo")
    bright = int(cfg.get("brightness", 100))
    idle = cfg["idle"]
    hd_url = (cfg.get("homedash") or {}).get("url")
    full_fx = str(cfg.get("effects", "fast")).lower() == "full"   # fast = opaque pre-blended glass, no gradients/glow
    glow_bg = str(cfg.get("background", "flat")).lower() == "glow" or full_fx   # flat = solid colour (fastest)
    BASE = "0x0B0F1E"
    PC_CFG.clear()
    PC_CFG.update(cfg.get("pc") or {})
    pc_dynamic = bool(PC_CFG.get("host")) and PC_CFG.get("dynamic", True) is not False
    # Music screen (3rd swipe screen): now playing on the PC (Windows media session via pc_agent) + playlist tiles
    music_on = pc_dynamic and bool(cfg.get("music"))
    # JobMail (deck.yaml `jobmail: http://server`): the PC agent summarises it -> header chip with a badge + popup
    jobmail_on = pc_dynamic and bool(cfg.get("jobmail"))
    buddy = (cfg.get("idle") or {}).get("buddy", "Hezi") if pc_dynamic else None      # the creature on the idle screen
    buddy = None if str(buddy).lower() in ("none", "off", "false", "no", "") else str(buddy)
    if buddy:
        build_ceramic()
    # where his picture is on the glass, which is mounted turned (800 x 1280): screen 42, 102 -> panel
    hz_rot = int(cfg.get("rotation", 90))
    hz_px, hz_py = {90: (800 - 102 - 576, 42), 270: (102, 1280 - 42 - 576)}.get(hz_rot, (42, 102))
    # small Hezi, always peeking over the tiles of the desk layout (deck.yaml idle: {buddy_peek: off})
    buddy_peek = bool(buddy) and str(cfg.get("layout", "desk")).lower() != "tabs" and \
        str((cfg.get("idle") or {}).get("buddy_peek", "on")).lower() not in ("off", "false", "no", "none")
    buddy_move = str((cfg.get("idle") or {}).get("buddy_motion", "on")).lower() not in ("off", "false", "no", "none")
    lock_n = []                     # [(tile number, name)] of the first door lock: Hezi keeps an eye on it
    # deck.yaml layout: desk (default) = one screen, PC section on top + Job updates & Home below, no tabs;
    #                   tabs = the older Home | PC | Music screens with nav buttons
    desk = pc_dynamic and str(cfg.get("layout", "desk")).lower() != "tabs"
    orbit_art = desk and cfg.get("orbit_wallpaper", True) and (HERE / deck_designs.ORBIT_ART).is_file()   # 2 MB of flash

    # every deck.yaml page becomes a section on one of two swipeable screens:
    #   left = Home Assistant (all rooms, scrolls), right = PC (pages whose tiles are pc: shortcuts)
    pages = [{"name": p["name"], "icon": p.get("icon", "mdi:view-dashboard"), "tiles": p.get("tiles", []),
              "pc": p.get("screen") == "pc" or (p.get("screen") != "home" and any(
                  t.get("pc") or t.get("pc_hold") for t in p.get("tiles", [])))}
             for p in cfg.get("pages", [])]
    if not pages:
        sys.exit("deck.yaml has no pages - run `deckgen.py import` first or add pages by hand")
    media = None   # media players appear as tiles in their rooms (tap = play/pause)
    if pc_dynamic:
        # PC shortcuts are loaded from the PC agent at runtime (edit them with SmartDeck Editor - no reflash)
        seed_pc_layout([t for p in pages if p["pc"] for t in p["tiles"]])
        write_pc_icons()
        pages = [p for p in pages if not p["pc"]]
    weather = cfg.get("weather")

    icon_glyphs: set[str] = set()
    icon_glyphs.add(glyph("update"))          # system update screen (ota_screen)
    text_chars: set[str] = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+-.,:()/&'!?MutedMic onDoneErrorPC offlineSent·…%0123456789 Good morning afternoon evening night,WiFi-NoHome")
    for g in ["thermostat", "minus", "plus", "power", "fire", "home-assistant", "wifi", "wifi-off", "skip-previous", "play", "pause", "skip-next", "volume-high",
              "volume-low", "close", "brightness-6", "lightbulb-off-outline", "music", "lightbulb", "dots-horizontal",
              "weather-sunny"]:
        icon_glyphs.add(glyph(g))

    if public:
        icon_glyphs.update(glyph(g) for g in deck_public.ICONS)

    text_sensors, globals_, nav_buttons = [], [], []
    sections = []
    timer_tile: dict = {}
    climate_tiles: list = []
    accents_used: set[str] = set()
    lv_pages = []
    tile_no = 0
    light_tiles = []

    # desk geometry (1280x800, from the approved mockup "C"): 20 px margins, PC section 400 high, 268 px bottom row
    DESK_X, DESK_W, DESK_GAP, DESK_JOBS_W, DESK_BOTTOM_H = 20, 1240, 12, 520, 268
    DESK_HOME_W = DESK_W - DESK_JOBS_W - 16 if jobmail_on else DESK_W
    DESK_TILE_GAP, DESK_TILE_H = 11, 82          # three full rows; the rest scrolls, row by row
    DESK_COLS = 3 if jobmail_on else 5
    DESK_TILE_W = (DESK_HOME_W - (DESK_COLS - 1) * DESK_TILE_GAP) // DESK_COLS
    DESK_ICON = {"light": "0xFBBF24", "switch": "0xFBBF24", "input_boolean": "0xFBBF24", "climate": "0x38BDF8",
                 "lock": "0x34D399", "alarm_control_panel": "0xF87171", "media_player": "0x60A5FA", "action": "0xA78BFA"}
    desk_rank: dict[str, tuple] = {}

    def desk_order(t, dom):
        """What you switch most comes first: climate, lights, timers, lock, routines, alarms, media, the rest."""
        if str(t.get("entity", "")).endswith("display_backlight"):
            return 9                              # the panel's own backlight: it has the Screen popup
        if t.get("timer"):
            return 2
        return {"climate": 0, "light": 1, "switch": 1, "input_boolean": 1, "fan": 1, "cover": 1, "lock": 3, "action": 4,
                "scene": 4, "script": 4, "alarm_control_panel": 5, "media_player": 6}.get(dom, 7)

    def compact_tile(b):
        """Desk Home grid: 3 per row, icon on the left, name + state on the right, no badge."""
        b.update(width=DESK_TILE_W, height=DESK_TILE_H, pad_all=0, pad_left=14, pad_right=10, radius=18)
        lbl_w = DESK_TILE_W - 14 - 10 - 58
        kept = []
        for c in b["widgets"]:
            kind, o = next(iter(c.items()))
            oid = str(o.get("id", ""))
            if kind == "obj" and oid.endswith("_chip"):
                o.update(align="LEFT_MID", width=46, height=46, radius=23, text_color=b.pop("_icon_color"))
                o.pop("x", None); o.pop("y", None)
                for ic in o.get("widgets", []):
                    ic["label"]["text_font"] = "icon_chip"
            elif kind == "label" and oid.endswith("_name"):
                o.update(align="LEFT_MID", x=58, y=-11, text_font="font_tile", width=lbl_w, height=21)
            elif kind == "label" and oid.endswith("_state"):
                o.update(align="LEFT_MID", x=58, y=11, text_font="font_t14", width=lbl_w, height=18)
            else:
                continue          # badges ("Hold", "...") don't fit the compact tile
            kept.append(c)
        b["widgets"] = kept

    def bg_layers(media=False):
        """Soft colour glow behind the glass: full-screen radial gradients (static, drawn by LVGL)."""
        ox, oy = (-48, -104) if media else (0, 0)   # media page has padding; the wallpaper must still cover the screen
        if not glow_bg:
            return []
        return [{"image": {"src": "wallpaper", "x": ox, "y": oy, "clickable": False, "ignore_layout": True}}]

    # ------------------------------------------------------------------ pages
    seen_ents: set[str] = set()       # desk: a device on several pages shows once
    for pi, p in enumerate(pages):
        pid = f"page_{pi}"
        nav_ic = glyph(p["icon"])
        icon_glyphs.add(nav_ic)
        nav_name = bidi(p["name"])
        text_chars.update(nav_name)
        widgets = []
        for ti, t in enumerate(p["tiles"]):
            if desk and not p["pc"] and t.get("entity"):
                if t["entity"] in seen_ents:
                    continue
                seen_ents.add(t["entity"])
            tile_no += 1
            n = tile_no
            ent = t.get("entity")
            dom = ent.split(".")[0] if ent else "action"
            if dom == "lock" and not any(k in t for k in ("tap", "action", "tap_when_on", "tap_when_off", "hold")):
                # safety: a tap only ever LOCKS; unlocking needs a long-press
                t = {**t, "tap_when_on": "lock.lock", "hold": "lock.unlock", "hint": t.get("hint", "")}
            kind = tile_kind(t)
            ic = glyph(tile_icon(t))
            icon_glyphs.add(ic)
            name = bidi(str(t.get("name") or (pretty_id(ent) if ent else "Action")))
            text_chars.update(name)
            accent = t.get("color", ACCENT.get(dom, DEFAULT_ACCENT))
            accent = Raw(accent if str(accent).startswith("0x") else "0x" + str(accent).lstrip("#"))
            unit = t.get("unit", "")
            text_chars.update(unit)
            if dom == "climate" and not any(k in t for k in ("tap", "action", "tap_when_on", "tap_when_off")):
                climate_tiles.append(n)
                globals_.append({"id": f"setp_{n}", "type": "float", "initial_value": "24"})
                step = float(t.get("step", 1))
                mode_lambda = "\n".join(f'lv_obj_set_state(id(clm_{m}), LV_STATE_CHECKED, id(ha_{n}).state == "{m}");'
                                         for m, _, _ in CLIMATE_MODES)
                tap = [
                    {"globals.set": {"id": "clim_entity", "value": Lambda(f"return std::string({cstr(ent)});")}},
                    {"globals.set": {"id": "clim_step", "value": str(step)}},
                    {"globals.set": {"id": "clim_set", "value": Lambda(f"return id(setp_{n});")}},
                    {"lvgl.label.update": {"id": "clim_title", "text": name}},
                    lbl_update("clim_status", f"return std::string(lv_label_get_text(id(tile_{n}_state)));"),
                    lbl_update("clim_value", 'return str_sprintf(id(clim_step) < 1 ? "%.1f°" : "%.0f°", id(clim_set));'),
                    {"lambda": mode_lambda},
                    {"lvgl.widget.show": "clim_panel"},
                ]
                text_sensors.append({"platform": "homeassistant", "id": f"ha_{n}_setp", "entity_id": ent,
                                     "attribute": "temperature", "internal": True,
                                     "on_value": [{"lambda": f"float v = atof(x.c_str()); if (v > 0) id(setp_{n}) = v;"}]})
            elif t.get("timer"):
                if timer_tile:
                    sys.exit("only one tile can have timer: (the popup is shared)")
                timer_tile.update(n=n, ent=ent, name=name, spec=t["timer"])
                tap = [{"script.execute": "timer_open"}]
            else:
                tap = tap_actions(t, ent, dom, kind, n, hd_url)
            hold = pc_actions(t["pc_hold"], n) if t.get("pc_hold") else (
                actions_for(t["hold"], ent, hd_url) if t.get("hold") else None)
            # second line under the name (static part); badge = top-right hint for long-press actions
            if t.get("pc"):
                hint = t.get("hint", shortcut_label(t["pc"]))
            elif not ent:
                hint = t.get("hint", "Run")
            elif kind == "action":
                hint = t.get("hint", "Scene" if dom == "scene" else "Run")
            else:
                hint = t.get("hint", "")
            if desk and not p["pc"] and not ent and hold and not tap and "hint" not in t:
                hint = "Hold to run"              # the compact tile has no "Hold" badge
            badge = t.get("badge")
            if badge is None:
                badge = ("Hold" if hold and not tap else "Hold to unlock" if dom == "lock" else
                         "..." if dom == "light" and kind == "toggle" and not hold else "")
            text_chars.update(hint + badge)
            if hold and not ent:   # entity-less hold tiles (routines): brief confirmation on the tile
                hold = hold + [lbl_update(f"tile_{n}_state", 'return std::string("Sent");'), {"delay": "2s"},
                               {"lvgl.label.update": {"id": f"tile_{n}_state", "text": hint}}]
                text_chars.update("Sent")
            acc_hex = str(accent)[2:].upper()
            accents_used.add(acc_hex)

            badge_w = []
            if badge == "...":
                badge_w = [{"label": {"text": glyph("dots-horizontal"), "text_font": "icon_chip", "align": "TOP_RIGHT",
                                      "text_color": Raw(C_MUTED), "y": -2}}]
            elif badge:
                badge_w = [{"label": {"text": badge, "styles": "badge_style", "align": "TOP_RIGHT", "y": 2}}]
            btn = {
                "id": f"tile_{n}",
                "grid_cell_column_pos": ti % cols, "grid_cell_row_pos": ti // cols,
                "grid_cell_x_align": "STRETCH", "grid_cell_y_align": "STRETCH",
                "styles": "glass_tile",
                # not "checkable": the lit state comes only from HA, so a long-press
                # can never flip it locally out of sync
                "checked": ({"bg_grad": f"g_acc_{acc_hex}", "border_color": accent, "border_opa": "70%",
                             "shadow_color": accent, "shadow_width": 36, "shadow_opa": "45%", "shadow_spread": -6}
                            if full_fx else
                            {"bg_color": mix(str(accent), BASE, 0.24), "bg_opa": "COVER", "border_color": accent,
                             "border_opa": "COVER"}),
                "pressed": {"bg_grad": "g_press"} if full_fx else {"bg_color": mix("0xFFFFFF", BASE, 0.22), "bg_opa": "COVER"},
                "widgets": [
                    {"obj": {"id": f"tile_{n}_chip", "styles": "circle_chip", "align": "TOP_LEFT", "clickable": False,
                             "checked": {"bg_color": accent, "bg_opa": "COVER", "text_color": Raw(C_ON_TEXT)},
                             "widgets": [{"label": {"id": f"tile_{n}_icon", "text": ic, "text_font": "icon_tile",
                                                    "align": "CENTER"}}]}},
                    *badge_w,
                    {"label": {"id": f"tile_{n}_name", "text": name, "text_font": "font_md", "align": "BOTTOM_LEFT",
                               "x": 0, "y": -28, "long_mode": "DOT", "width": Raw("100%")}},
                    {"label": {"id": f"tile_{n}_state", "text": hint, "text_font": "font_sm", "align": "BOTTOM_LEFT",
                               "x": 0, "y": 0, "text_color": Raw(C_MUTED), "long_mode": "DOT", "width": Raw("100%"),
                               "checked": {"text_color": accent}}},
                ],
            }
            if tap and kind == "toggle" and ent and dom not in ("lock", "cover") and not t.get("timer") \
                    and not any(k in t for k in ("tap", "action", "tap_when_on", "tap_when_off", "pc")):
                tap = [{"lambda": f"bool a = !lv_obj_has_state(id(tile_{n}), LV_STATE_CHECKED);\n"
                                  f"lv_obj_set_state(id(tile_{n}), LV_STATE_CHECKED, a);\n"
                                  f"lv_obj_set_state(id(tile_{n}_chip), LV_STATE_CHECKED, a);\n"
                                  f"lv_obj_set_state(id(tile_{n}_state), LV_STATE_CHECKED, a);"}] + tap
            if tap:
                btn["on_short_click"] = tap
            if hold:
                btn["on_long_press"] = hold
            elif dom == "light" and kind == "toggle":
                light_tiles.append(n)
                globals_.append({"id": f"bri_{n}", "type": "int", "initial_value": "255"})
                btn["on_long_press"] = [
                    {"globals.set": {"id": "dim_entity", "value": Lambda(f"return std::string({cstr(ent)});")}},
                    {"lvgl.label.update": {"id": "dimmer_title", "text": name}},
                    {"lvgl.label.update": {"id": "dimmer_sub", "text": nav_name}},
                    {"lvgl.slider.update": {"id": "dimmer_slider", "value": Lambda(f"return id(bri_{n}) * 100 / 255;")}},
                    {"lvgl.label.update": {"id": "dimmer_value", "text": Lambda(f"return str_sprintf(\"%d%%\", id(bri_{n}) * 100 / 255);")}},
                    {"lvgl.widget.show": "dimmer"},
                ]
            if desk and not p["pc"]:
                btn["_icon_color"] = Raw(str(accent) if t.get("color") else DESK_ICON.get(dom, "0x5EEAD4"))
                desk_rank[btn["id"]] = (desk_order(t, dom), n)
            if not btn.get("on_short_click") and not btn.get("on_long_press"):
                btn["clickable"] = False
            widgets.append({"button": btn})
            if not ent:
                continue

            # ---- state from HA
            on_value = []
            if kind == "toggle" or dom in ("binary_sensor", "person", "device_tracker", "climate", "alarm_control_panel"):
                on_value.append({"lambda": f"bool a = deck_active(x);\n"
                                           f"lv_obj_set_state(id(tile_{n}), LV_STATE_CHECKED, a);\n"
                                           f"lv_obj_set_state(id(tile_{n}_chip), LV_STATE_CHECKED, a);\n"
                                           f"lv_obj_set_state(id(tile_{n}_state), LV_STATE_CHECKED, a);"})
            on_value.append({"lvgl.widget.update": {"id": f"tile_{n}", "opa": Lambda("return deck_unavailable(x) ? LV_OPA_50 : LV_OPA_COVER;")}})
            det = t.get("detail_entity")
            if det:
                fmt = cstr(t.get("detail_format", "%s"))
                text_chars.update(t.get("detail_format", ""))
                state_txt = (f"auto &d = id(ha_{n}_detail).state;\n"
                             f"if (deck_active(x) && !deck_unavailable(d) && atof(d.c_str()) > 0)\n"
                             f"  return str_sprintf({fmt}, deck_number(d, \"\").c_str());\n"
                             f"return deck_bidi(deck_pretty(x));")
            elif dom == "light":
                state_txt = (f"if (x != \"on\") return deck_pretty(x);\n"
                             f"return str_sprintf(\"%d%%\", id(bri_{n}) * 100 / 255);")
            elif kind == "action":
                state_txt = f"return deck_unavailable(x) ? deck_pretty(x) : std::string({cstr(hint)});"
            elif dom in ("sensor", "input_number", "number") and unit:
                state_txt = f"return deck_bidi(deck_number(x, {cstr(unit if unit in ('%', '°C', '°F') else ' ' + unit)}));"
            elif dom in ("sensor", "input_number", "number"):
                state_txt = "return deck_bidi(deck_number(x, \"\"));"
            else:
                state_txt = "return deck_bidi(deck_pretty(x));"
            on_value.append(lbl_update(f"tile_{n}_state", state_txt))
            text_sensors.append({"platform": "homeassistant", "id": f"ha_{n}", "entity_id": ent,
                                 "internal": True, "on_value": on_value})
            if det:
                text_sensors.append({"platform": "homeassistant", "id": f"ha_{n}_detail", "entity_id": det,
                                     "internal": True,
                                     "on_value": [lbl_update(f"tile_{n}_state", state_txt.replace("(x)", f"(id(ha_{n}).state)"))]})
            if dom == "light" and not hold:
                text_sensors.append({
                    "platform": "homeassistant", "id": f"ha_{n}_bri", "entity_id": ent, "attribute": "brightness",
                    "internal": True,
                    "on_value": [
                        {"lambda": f"id(bri_{n}) = atoi(x.c_str()) > 0 ? atoi(x.c_str()) : id(bri_{n});"},
                        {"if": {"condition": {"lambda": f"return id(ha_{n}).state == \"on\";"},
                                "then": [lbl_update(f"tile_{n}_state", f"return str_sprintf(\"%d%%\", id(bri_{n}) * 100 / 255);")]}},
                    ],
                })
            if dom == "lock":
                lock_n.append((n, name))
            if dom == "climate":
                text_sensors.append({
                    "platform": "homeassistant", "id": f"ha_{n}_cur", "entity_id": ent,
                    "attribute": "current_temperature", "internal": True,
                    "on_value": [lbl_update(f"tile_{n}_state",
                                            f"std::string m = deck_bidi(deck_pretty(id(ha_{n}).state));\n"
                                            "if (deck_unavailable(x) || x == \"None\") return m;   // this AC reports no room temperature\n"
                                            "return m + \" · \" + deck_number(x, \"°\");")],
                })

        for w in widgets:   # fixed-size tiles in a wrapping flow (screens scroll if they're full)
            for k in ("grid_cell_column_pos", "grid_cell_row_pos", "grid_cell_x_align", "grid_cell_y_align"):
                w["button"].pop(k, None)
            if desk and not p["pc"]:
                compact_tile(w["button"])
                continue
            w["button"]["width"] = 230
            w["button"]["height"] = 182 if p["pc"] else 172
            if p["pc"] and len(widgets) > 15:          # up to 18 shortcuts: 6 per row, still 3 rows
                w["button"]["width"] = (1224 - 5 * 18) // 6
        sections.append({"name": nav_name, "icon": nav_ic, "pc": p["pc"], "widgets": widgets})

    # ------------------------------------------------------------------ the two screens
    def screen(secs, headers, top=None):
        body = list(top or [])
        for sec in secs:
            if headers:
                body.append({"obj": {"width": Raw("100%"), "height": 40, "bg_opa": "TRANSP", "border_width": 0,
                                     "pad_all": 0, "pad_left": 6, "scrollable": False,
                                     "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                                "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 10},
                                     "widgets": [{"label": {"text": sec["icon"], "text_font": "icon_chip",
                                                            "text_color": Raw(C_MUTED)}},
                                                 {"label": {"text": sec["name"], "text_font": "font_lg"}}]}})
            body.append({"obj": {"width": 1224, "height": "SIZE_CONTENT", "bg_opa": "TRANSP", "border_width": 0,
                                 "pad_all": 0, "scrollable": False, "overflow_visible": True,
                                 "layout": {"type": "FLEX", "flex_flow": "ROW_WRAP", "flex_align_main": "START",
                                            "flex_align_cross": "START", "pad_row": 18, "pad_column": 18},
                                 "widgets": sec["widgets"]}})
        if not body:
            body = [{"label": {"text": "No Home Assistant devices yet - run:  python deckgen.py import ...",
                               "text_font": "font_md", "text_color": Raw(C_MUTED)}}]
        return [{"obj": {"align": "TOP_MID", "y": 96, "width": 1264, "height": 704, "bg_opa": "TRANSP",
                         "border_width": 0, "radius": 0, "pad_left": 20, "pad_right": 20, "pad_top": 4,
                         "pad_bottom": 20, "scrollbar_mode": "OFF", "scroll_dir": "VER",
                         "layout": {"type": "FLEX", "flex_flow": "COLUMN", "flex_align_main": "START",
                                    "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_row": 12},
                         "widgets": body}}]

    mode_bar = []
    if pc_dynamic:
        icon_glyphs.update(glyph(g) for g in ("code-braces", "controller", "party-popper", "monitor", "swap-horizontal", "home", "emoticon-happy-outline"))
        MODE_PATH = ["/mode/auto", "/mode/0", "/mode/1"] if desk else [f"/mode/{k}" for k in range(3)]

        def mode_btn(k, g, name):
            if desk:                              # one segmented pill, like the mockup
                return {"button": {
                    "id": f"md_{k}", "height": 44, "width": "SIZE_CONTENT", "radius": 22, "styles": "nav_style",
                    "pad_left": 18, "pad_right": 20, "text_color": Raw(C_TEXT),
                    "checked": {"bg_color": Raw(C_TEAL), "bg_opa": "COVER", "text_color": Raw("0x0B0D12")},
                    "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER", "flex_align_cross": "CENTER",
                               "flex_align_track": "CENTER", "pad_column": 8},
                    "widgets": [{"label": {"text": glyph(g), "text_font": "icon_s"}},
                                {"label": {"id": f"md_{k}_lbl", "text": name, "text_font": "font_tile"}}],
                    "on_click": [{"lambda": "".join(f"lv_obj_set_state(id(md_{j}), LV_STATE_CHECKED, {str(j == k).lower()});" for j in range(3))
                                            + f'\ndeck_set_text(id(md_why), "");\ndeck_net_send(DECK_NET_MODE, {k}, "{MODE_PATH[k]}", true);'}]}}
            return {"button": {
                "id": f"md_{k}", "height": 50, "width": "SIZE_CONTENT", "radius": 25, "styles": "nav_style",
                "pad_left": 22, "pad_right": 24, "pad_top": 0, "pad_bottom": 0,
                "border_width": 1, "border_color": Raw("0xFFFFFF"), "border_opa": "12%",
                "checked": {"bg_color": Raw(C_TEAL), "bg_opa": "COVER", "border_opa": "0%", "text_color": Raw("0x0B0D12")},
                "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER", "flex_align_cross": "CENTER",
                           "flex_align_track": "CENTER", "pad_column": 10},
                "widgets": [{"label": {"text": glyph(g), "text_font": "icon_chip"}},
                            {"label": {"id": f"md_{k}_lbl", "text": name, "text_font": "font_chip"}}],
                "on_click": [{"lambda": "".join(f"lv_obj_set_state(id(md_{j}), LV_STATE_CHECKED, {str(j == k).lower()});" for j in range(3))
                                        + f'\ndeck_set_text(id(md_why), "");\ndeck_net_send(DECK_NET_MODE, {k}, "{MODE_PATH[k]}", true);'}]}}
        mode_bar = [{"obj": {"width": DESK_W if desk else 1224, "height": 52 if desk else 56, "bg_opa": "TRANSP", "border_width": 0, "pad_all": 0, "pad_left": 0,
                             "scrollable": False,
                             "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START", "flex_align_cross": "CENTER",
                                        "flex_align_track": "CENTER", "pad_column": 10},
                             "widgets": ([{"obj": {
                                 "styles": "glass_chip", "width": "SIZE_CONTENT", "height": 52, "pad_all": 4, "pad_left": 4, "pad_right": 4,
                                 "pad_top": 4, "pad_bottom": 4, "scrollable": False,
                                 "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START", "flex_align_cross": "CENTER",
                                            "flex_align_track": "CENTER", "pad_column": 4},
                                 "widgets": [mode_btn(0, "home", "Default"), mode_btn(1, "code-braces", "Work"),
                                             mode_btn(2, "controller", "Game")]}}] if desk else
                                         [mode_btn(0, "code-braces", "Work"), mode_btn(1, "controller", "Game"),
                                          mode_btn(2, "party-popper", "Fun")]) + [
                                         {"label": {"id": "md_why", "text": "", "text_font": "font_t14" if desk else "font_sm",
                                                    "text_color": Raw(C_MUTED), "pad_left": 10, "flex_grow": 1, "long_mode": "DOT"}},
                                         *([{"button": {      # the desk buddy, now (instead of after clock_after)
                                             "id": "hz_btn", "height": 44 if desk else 50, "width": "SIZE_CONTENT", "radius": 25,
                                             "styles": "nav_style", "pad_left": 16, "pad_right": 18, "pad_top": 0, "pad_bottom": 0,
                                             "border_width": 1, "border_color": Raw("0xFFFFFF"), "border_opa": "12%",
                                             "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER",
                                                        "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 9},
                                             "widgets": [{"label": {"text": glyph("emoticon-happy-outline"), "text_font": "icon_s" if desk else "icon_chip",
                                                                    "text_color": Raw("0xFFD43B")}},
                                                         {"label": {"text": bidi(buddy)[:12], "text_font": "font_tile" if desk else "font_chip"}}],
                                             "on_click": [{"script.execute": "hz_open"}]}}] if buddy and not buddy_peek else []),
                                         {"button": {
                                             "id": "pc_sw", "hidden": not desk, "height": 44 if desk else 50, "width": "SIZE_CONTENT", "radius": 25,
                                             "styles": "nav_style", "pad_left": 18, "pad_right": 18, "pad_top": 0, "pad_bottom": 0,
                                             "border_width": 1, "border_color": Raw("0xFFFFFF"), "border_opa": "12%",
                                             "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER",
                                                        "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 10},
                                             "widgets": [{"label": {"text": glyph("monitor"), "text_font": "icon_s" if desk else "icon_chip"}},
                                                         {"label": {"id": "pc_sw_lbl", "text": "PC", "text_font": "font_tile" if desk else "font_chip"}},
                                                         {"label": {"id": "pc_sw_ic", "text": glyph("swap-horizontal"), "text_font": "icon_s" if desk else "icon_chip",
                                                                    "text_color": Raw(C_MUTED), "hidden": desk}}],
                                             # tap = next PC (the dispatcher connects to it); hold = connection details
                                             "on_short_click": [{"lambda": "uint32_t nx = deck_pc_next(id(pc_sel));\n"
                                                                           "if (nx != id(pc_sel)) { id(pc_sel) = nx;\n"
                                                                           "  deck_set_text(id(pc_sw_lbl), deck_pc_name(nx)); }"
                                                                           + ("\nelse id(pc_panel_open)->execute();   // only one PC: show its connection" if desk else "")}],
                                             "on_long_press": [{"script.execute": "pc_panel_open"}]}}]}}]
        text_chars.update("WorkGameFunauto: in frontDefaultEverythingfirstpinned · tap Default for auto")

    if desk:
        mode_bar[0]["obj"]["widgets"].extend(deck_designs.shortcuts(glyph, music_on))
    ha_secs = [x for x in sections if not x["pc"]]
    pc_secs = [x for x in sections if x["pc"]]
    if pc_dynamic:
        for g in PC_ICON_SET:
            if g in mdi_map():
                icon_glyphs.add(glyph(g))
        slot_w = (1224 - 5 * 18) // 6
        slots = []
        for i in range(PC_SLOTS):
            slots.append({"button": {
                "id": f"pcs_{i}", "hidden": True, "width": slot_w, "height": 182, "styles": "glass_tile",
                # muted: dark red tile, red outline (an explicit colour - LVGL's own "checked" red would hide the icon)
                "checked": {"border_color": Raw(C_BAD), "border_opa": "COVER", "border_width": 3,
                            **({"bg_color": Raw("0x4A1D24"), "bg_opa": "COVER"} if desk else {})},
                "pressed": {"bg_color": mix("0xFFFFFF", BASE, 0.22), "bg_opa": "COVER"},
                "on_short_click": [{"script.execute": {"id": "pc_run", "slot": i}}],
                "widgets": [
                    {"obj": {"id": f"pcs_{i}_chip", "styles": "circle_chip", **({"bg_opa": "TRANSP"} if desk else {}), "align": "CENTER", "y": -22, "width": 76,
                             "height": 76, "radius": 38, "clickable": False,
                             "checked": {"bg_opa": "TRANSP"} if desk else {"bg_color": Raw(C_BAD), "bg_opa": "COVER"},
                             "widgets": [{"label": {"id": f"pcs_{i}_icon", "text": "", "text_font": "icon_tile", "align": "CENTER"}}]}},
                    {"label": {"id": f"pcs_{i}_name", "text": "", "text_font": "font_md", "align": "CENTER", "y": 42,
                               "long_mode": "DOT", "width": Raw("100%"), "text_align": "CENTER"}},
                    {"obj": {"id": f"pcs_{i}_dot", "hidden": True, "width": 8, "height": 8, "radius": 4, "align": "TOP_LEFT",
                             "x": -4, "y": -4, "bg_color": Raw("0x7C5CFF"), "bg_opa": "COVER", "border_width": 0, "pad_all": 0,
                             "clickable": False}},
                    {"obj": {"id": f"pcs_{i}_bar", "hidden": True, "width": 5, "height": 100, "radius": 3,
                             "bg_color": Raw("0x5EEAD4"), "bg_opa": "COVER", "border_width": 0, "pad_all": 0,
                             "clickable": False, "align": "LEFT_MID", "x": -20}},
                    # only used for feedback (Done / Muted / PC offline) - empty otherwise
                    {"label": {"id": f"pcs_{i}_sub", "text": "", "text_font": "font_xs", "align": "BOTTOM_MID", "y": 6,
                               "text_color": Raw(C_MUTED), "long_mode": "DOT", "width": Raw("100%"), "text_align": "CENTER",
                               "checked": {"text_color": Raw(C_BAD)}}},
                ]}})
        pc_secs = [{"name": "PC", "icon": glyph("monitor"), "pc": True, "widgets": slots}]

    music_tiles = []
    if music_on:
        brand_font = (HERE / "fonts/SimpleIcons.ttf").exists()
        for g in ("music", "playlist-music", "play", "pause", "skip-previous", "skip-next", "volume-low", "volume-high"):
            icon_glyphs.add(glyph(g))
        text_chars.update("YouTube MusicPlaylistsNothing playingStart a song in YouTube Music on the PCPlaying on PC · Paused · "
                          "IdleAdd playlists in SmartDeck Editor on the PCMixStarting…")
        mbtn = lambda wid, g, cmd, size, font, accent=False: {"button": {
            "id": wid, "width": size, "height": size, "styles": "glass_btn", "radius": size // 2,
            **({"bg_color": Raw("0x5EEAD4"), "bg_opa": "COVER", "border_color": Raw("0x5EEAD4"),
                "pressed": {"bg_color": Raw("0x99F6E4"), "bg_opa": "COVER"}} if accent else {}),
            "widgets": [{"label": {"id": wid + "_lbl", "text": glyph(g), "text_font": font, "align": "CENTER",
                                   **({"text_color": Raw(BASE)} if accent else {})}}],
            "on_click": [{"script.execute": {"id": "music_cmd", "cmd": cmd}}]}}
        card = {"obj": {
            "id": "mu_card", "styles": "glass_tile", "x": 28, "y": 104, "width": 656, "height": 584, "pad_all": 0,
            "scrollable": False, "scrollbar_mode": "OFF",
            "widgets": [
                {"obj": {"styles": "circle_chip", "x": 34, "y": 30, "width": 64, "height": 64, "radius": 32, "clickable": False,
                         "bg_color": Raw("0x3A1F28"), "bg_opa": "COVER",
                         "widgets": [{"label": {"text": chr(int(BRAND_ICONS["youtubemusic"], 16)) if brand_font else glyph("music"),
                                                "text_font": "icon_brand" if brand_font else "icon_tile",
                                                "text_color": Raw("0xFF0000"), "align": "CENTER"}}]}},
                {"label": {"text": "YouTube Music", "text_font": "font_md", "x": 114, "y": 30}},
                {"obj": {"id": "mu_dot", "x": 114, "y": 71, "width": 10, "height": 10, "radius": 5, "border_width": 0,
                         "bg_color": Raw(C_MUTED), "bg_opa": "COVER", "clickable": False, "pad_all": 0}},
                {"label": {"id": "mu_src", "text": "Idle", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                           "x": 132, "y": 62, "width": 480, "long_mode": "DOT"}},
                {"label": {"id": "mu_title", "text": "Nothing playing", "text_font": "font_title",
                           "x": 34, "y": 140, "width": 588, "long_mode": "DOT"}},
                {"label": {"id": "mu_artist", "text": "Start a song in YouTube Music on the PC", "text_font": "font_md",
                           "text_color": Raw(C_MUTED), "x": 34, "y": 200, "width": 588, "long_mode": "DOT"}},
                {"obj": {"align": "TOP_MID", "y": 262, "width": 600, "height": 170, "bg_opa": "TRANSP", "border_width": 0,
                         "pad_all": 0, "scrollable": False,
                         "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER",
                                    "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 44},
                         "widgets": [mbtn("mu_prev", "skip-previous", "prev", 112, "icon_md"),
                                     mbtn("mu_play", "play", "play_pause", 150, "icon_lg", accent=True),
                                     mbtn("mu_next", "skip-next", "next", 112, "icon_md")]}},
                {"label": {"text": glyph("volume-low"), "text_font": "icon_chip", "text_color": Raw(C_MUTED),
                           "align": "BOTTOM_LEFT", "x": 34, "y": -42}},
                {"slider": {"id": "mu_vol", "align": "BOTTOM_MID", "y": -46, "width": 470, "height": 28,
                            "min_value": 0, "max_value": 100, "value": 0, "radius": 14,
                            "bg_color": mix("0xFFFFFF", BASE, 0.12), "bg_opa": "COVER",
                            "indicator": {"bg_color": Raw("0x5EEAD4"), "radius": 14},
                            "knob": {"bg_color": Raw(C_TEXT), "pad_all": 8, "shadow_width": 0},
                            "on_release": [{"script.execute": {"id": "music_cmd",
                                                               "cmd": Lambda('return str_sprintf("vol/%d", (int) x);')}}]}},
                {"label": {"text": glyph("volume-high"), "text_font": "icon_chip", "text_color": Raw(C_MUTED),
                           "align": "BOTTOM_RIGHT", "x": -34, "y": -42}},
            ]}}
        pl_btns = []
        for k in range(6):
            pl_btns.append({"button": {
                "id": f"mpl_{k}", "hidden": True, "styles": "glass_tile",
                "x": 702 + (k % 2) * 284, "y": 160 + (k // 2) * 178, "width": 266, "height": 160,
                "pressed": {"bg_color": mix("0xFFFFFF", BASE, 0.22), "bg_opa": "COVER"},
                "on_short_click": [{"script.execute": {"id": "music_cmd", "cmd": f"pl/{k}"}}],
                "widgets": [
                    {"obj": {"styles": "circle_chip", "align": "TOP_LEFT", "width": 60, "height": 60, "radius": 30,
                             "clickable": False,
                             "widgets": [{"label": {"id": f"mpl_{k}_icon", "text": "", "text_font": "icon_tile", "align": "CENTER"}}]}},
                    {"label": {"id": f"mpl_{k}_name", "text": "", "text_font": "font_md", "align": "BOTTOM_LEFT", "y": -22,
                               "width": Raw("100%"), "long_mode": "DOT"}},
                    {"label": {"id": f"mpl_{k}_sub", "text": "", "text_font": "font_xs", "text_color": Raw(C_MUTED),
                               "align": "BOTTOM_LEFT", "y": 4}},
                ]}})
        music_tiles = [{"id": "scr_music", "row": 0, "column": 2, "dir": "LEFT", "bg_opa": "TRANSP", "scrollbar_mode": "OFF",
                        "widgets": [card,
                                    {"label": {"text": glyph("playlist-music"), "text_font": "icon_chip",
                                               "text_color": Raw(C_MUTED), "x": 710, "y": 114}},
                                    {"label": {"text": "Playlists", "text_font": "font_lg", "text_color": Raw(C_TEXT), "x": 748, "y": 106}},
                                    {"label": {"id": "mpl_hint", "text": "Add playlists in SmartDeck Editor on the PC",
                                               "text_font": "font_sm", "text_color": Raw(C_MUTED), "x": 710, "y": 172}},
                                    *([{"button": {   # the desk has no tabs: this is the visible way back (or swipe right)
                                        "id": "mu_home", "x": 1108, "y": 98, "width": 144, "height": 54, "radius": 27, "pad_all": 0,
                                        "styles": "glass_btn",
                                        "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER",
                                                   "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 10},
                                        "widgets": [{"label": {"text": glyph("home"), "text_font": "icon_chip"}},
                                                    {"label": {"text": "Home", "text_font": "font_chip"}}],
                                        "on_click": [{"lvgl.tileview.select": {"id": "main_tv", "tile_id": "scr_pc", "animated": False}},
                                                     {"script.execute": {"id": "nav_select", "page": 0}}]}}] if desk else []),
                                    *pl_btns]}]
    DESK_PC_GRID_H = 328            # two rows of PC buttons; more rows scroll inside the section
    PC_NAV = 0 if desk else 1       # nav index of the PC screen (desk has no Home screen)

    JC_ROWS = 4                     # latest updates on the Job updates card

    def jobs_card():
        """Desk: the latest job updates (summary of the JobMail popup; tap = the full popup)."""
        def row(k):
            return {"obj": {"id": f"jc_r{k}", "hidden": True, "width": Raw("100%"), "height": 32, "bg_opa": "TRANSP",
                            "border_width": 0, "pad_all": 0, "scrollable": False, "clickable": False,
                            "text_color": Raw(C_TEXT),
                            "widgets": [
                                {"obj": {"id": f"jc_r{k}_dot", "align": "LEFT_MID", "width": 8, "height": 8, "radius": 4,
                                         "bg_color": Raw(C_BAD), "bg_opa": "COVER", "border_width": 0, "pad_all": 0,
                                         "clickable": False}},
                                {"label": {"id": f"jc_r{k}_co", "text": "", "text_font": "font_tile", "align": "LEFT_MID",
                                           "x": 18, "width": 160, "height": 21, "long_mode": "DOT"}},
                                {"label": {"id": f"jc_r{k}_ro", "text": "", "text_font": "font_t14", "text_color": Raw(C_MUTED),
                                           "align": "LEFT_MID", "x": 188, "width": 190, "height": 18, "long_mode": "DOT"}},
                                {"obj": {"id": f"jc_r{k}_cat", "align": "RIGHT_MID", "width": 84, "height": 24, "radius": 12,
                                         "bg_color": Raw("0x34D399"), "bg_opa": "COVER", "border_width": 0, "pad_all": 0,
                                         "clickable": False,
                                         "widgets": [{"label": {"id": f"jc_r{k}_cl", "text": "", "text_font": "font_t14",
                                                                "align": "CENTER"}}]}}]}}
        return {"button": {
            "id": "jc_card", "styles": "glass_tile", "width": DESK_JOBS_W, "height": DESK_BOTTOM_H, "pad_all": 0, "pad_left": 20,
            "pad_right": 18, "pad_top": 16, "pad_bottom": 14, "radius": 22, "scrollable": False,
            "pressed": {"bg_color": mix("0xFFFFFF", BASE, 0.18), "bg_opa": "COVER"},
            "on_click": [{"script.execute": "jm_open"}],
            "widgets": [
                {"label": {"text": glyph("briefcase"), "text_font": "icon_chip", "text_color": Raw("0x60A5FA"),
                           "align": "TOP_LEFT", "x": 0, "y": 0}},
                {"label": {"text": "Job updates", "text_font": "font_chip", "align": "TOP_LEFT", "x": 38, "y": 2}},
                {"obj": {"id": "jc_badge", "hidden": True, "align": "TOP_LEFT", "x": 172, "y": 2, "height": 26,
                         "width": "SIZE_CONTENT", "radius": 13, "bg_color": Raw(C_BAD), "bg_opa": "COVER", "border_width": 0,
                         "pad_all": 0, "pad_left": 10, "pad_right": 10, "clickable": False, "scrollable": False,
                         "widgets": [{"label": {"id": "jc_badge_lbl", "text": "", "text_font": "font_xs", "align": "CENTER",
                                                "text_color": Raw("0xFFFFFF")}}]}},
                {"label": {"id": "jc_sync", "text": "", "text_font": "font_t14", "height": 18, "text_color": Raw(C_MUTED),
                           "align": "TOP_RIGHT", "y": 6}},
                {"obj": {"align": "TOP_LEFT", "y": 42, "width": Raw("100%"), "height": 140, "bg_opa": "TRANSP",
                         "border_width": 0, "pad_all": 0, "scrollable": False, "clickable": False,
                         "layout": {"type": "FLEX", "flex_flow": "COLUMN", "flex_align_main": "START",
                                    "flex_align_cross": "START", "pad_row": 4},
                         "widgets": [row(k) for k in range(JC_ROWS)]}},
                {"label": {"id": "jc_empty", "text": "No job updates yet", "text_font": "font_sm",
                           "text_color": Raw(C_MUTED), "align": "TOP_LEFT", "y": 54}},
                {"obj": {"align": "BOTTOM_MID", "y": -46, "width": Raw("100%"), "height": 1, "bg_color": Raw("0xFFFFFF"),
                         "bg_opa": "12%", "border_width": 0, "pad_all": 0, "clickable": False}},
                {"label": {"id": "jc_foot", "text": "", "text_font": "font_t14", "height": 18, "text_color": Raw(C_MUTED),
                           "align": "BOTTOM_LEFT", "y": -21, "width": Raw("100%"), "long_mode": "DOT"}},
                {"label": {"id": "jc_iv", "text": "", "text_font": "font_t14", "height": 18, "text_color": Raw("0x5EEAD4"),
                           "align": "BOTTOM_LEFT", "y": 0, "width": Raw("100%"), "long_mode": "DOT"}},
            ]}}

    def desk_screen():
        icon_glyphs.update(glyph(g) for g in ("play", "pause", "skip-next", "skip-previous"))
        extra = deck_designs.extra_widgets(cfg, glyph, music_on, jobmail_on)
        home = sorted((w for sec in ha_secs for w in sec["widgets"]), key=lambda w: desk_rank.get(w["button"]["id"], (8, 0)))
        grid = lambda gid, w, h, gap, kids: {"obj": {
            "id": gid, "width": w, "height": h, "bg_opa": "TRANSP", "border_width": 0, "radius": 0, "pad_all": 0,
            "scrollbar_mode": "OFF", "scroll_dir": "VER", "scroll_snap_y": "START",
            "layout": {"type": "FLEX", "flex_flow": "ROW_WRAP", "flex_align_main": "START", "flex_align_cross": "START",
                       "pad_row": gap, "pad_column": gap},
            "widgets": kids}}
        return [
            *([{"image": {"id": "ds_orbit", "src": "ds_wallpaper", "hidden": True, "clickable": False,
                          "x": 0, "y": 0, "ignore_layout": True}}] if orbit_art else []),
            *extra,
            {"obj": {"id": "desk_pc", "x": DESK_X, "y": 96, "width": DESK_W, "height": 400, "bg_opa": "TRANSP",
                     "border_width": 0, "radius": 0, "pad_all": 0, "scrollable": False,
                     "layout": {"type": "FLEX", "flex_flow": "COLUMN", "flex_align_main": "START",
                                "flex_align_cross": "START", "pad_row": 12},
                     "widgets": mode_bar + [grid("desk_pc_grid", DESK_W, DESK_PC_GRID_H, DESK_GAP,
                                                 pc_secs[0]["widgets"] if pc_secs else [])]}},
            # The Pulse canvas is rendered at native resolution. Other layouts scale it down.
            *([{"canvas": {"id": "hz_peek", "x": 772, "y": 4, "width": 256, "height": 208, "hidden": True, "transparent": True, "clickable": True,
                           "on_click": [{"script.execute": "hz_open"}]}}] if buddy_peek else []),
            {"obj": {"id": "desk_home", "x": DESK_X, "y": 512, "width": DESK_W, "height": DESK_BOTTOM_H, "bg_opa": "TRANSP",
                     "border_width": 0, "radius": 0, "pad_all": 0, "scrollable": False,
                     "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                "flex_align_cross": "START", "pad_column": 16},
                     "widgets": ([jobs_card()] if jobmail_on else []) + [
                         grid("desk_home_grid", DESK_HOME_W, DESK_BOTTOM_H, DESK_TILE_GAP, (deck_public.home_tiles(DESK_TILE_W, DESK_TILE_H) if public else home) or [
                             {"label": {"text": "No Home Assistant devices yet - run:  python deckgen.py import ...",
                                        "text_font": "font_sm", "text_color": Raw(C_MUTED)}}])]}},
        ]

    lv_pages.append({
        "id": "page_main", "bg_color": Raw(BASE), "bg_opa": "COVER", "pad_all": 0, "scrollbar_mode": "OFF", "scrollable": False,
        "widgets": bg_layers() + [{"tileview": {
            "id": "main_tv", "x": 0, "y": 0, "width": 1280, "height": 800, "bg_opa": "TRANSP", "scrollbar_mode": "OFF",
            "on_value": [{"if": {"condition": {"lambda": "return lv_tileview_get_tile_active(id(main_tv)) == id(scr_pc);"},
                                 "then": [{"script.execute": {"id": "nav_select", "page": PC_NAV}}],
                                 "else": ([{"if": {"condition": {"lambda": "return lv_tileview_get_tile_active(id(main_tv)) == id(scr_music);"},
                                                   "then": [{"script.execute": {"id": "nav_select", "page": PC_NAV + 1}}],
                                                   "else": [{"script.execute": {"id": "nav_select", "page": 0}}]}}]
                                          if music_on else [{"script.execute": {"id": "nav_select", "page": 0}}])}}],
            "tiles": ([   # desk: one screen (+ Music to the right)
                {"id": "scr_pc", "row": 0, "column": 0, "dir": "RIGHT" if music_on else "LEFT", "bg_opa": "TRANSP",
                 "scrollbar_mode": "OFF", "widgets": desk_screen()},
                *[dict(m, column=1) for m in music_tiles],
            ] if desk else [   # first tile listed = shown at boot
                {"id": "scr_pc", "row": 0, "column": 1, "dir": "HOR" if music_on else "LEFT", "bg_opa": "TRANSP", "scrollbar_mode": "OFF",
                 "widgets": screen(pc_secs, headers=len(pc_secs) > 1, top=mode_bar)},
                {"id": "scr_ha", "row": 0, "column": 0, "dir": "RIGHT", "bg_opa": "TRANSP", "scrollbar_mode": "OFF",
                 "widgets": screen(ha_secs, headers=True)},
                *music_tiles,
            ])}}],
    })
    nav_buttons = ([("scr_pc", glyph("monitor"), "PC")] if desk else
                   [("scr_ha", glyph("home"), "Home"), ("scr_pc", glyph("monitor"), "PC")]) + \
                  ([("scr_music", glyph("music"), "Music")] if music_on else [])
    icon_glyphs.update(glyph(g) for g in ("home", "monitor"))
    if jobmail_on:
        icon_glyphs.update(glyph(g) for g in ("briefcase", "calendar-clock", "close"))
    start_ha = not desk and (str(cfg.get("start_page", "")).lower() in ("home", "ha", "home assistant") or not pc_secs)

    # ------------------------------------------------------------------ media page
    if media:
        mi = len(pages)
        me = media["entity"]
        mname = bidi(media.get("name") or pretty_id(me))
        text_chars.update(mname)
        nav_buttons.append(("page_media", glyph("music"), "Media"))
        text_chars.update("Media")
        ctl = lambda wid, g, action, size: {"button": {
            "id": wid, "width": size, "height": size, "styles": "glass_btn", "radius": size // 2,
            "widgets": [{"label": {"id": wid + "_lbl", "text": glyph(g), "text_font": "icon_lg", "align": "CENTER"}}],
            "on_click": [ha_action(action, {"entity_id": me})]}}
        lv_pages.append({
            "id": "page_media", "bg_color": Raw(C_BG), "pad_top": 104, "pad_bottom": 112, "pad_left": 48, "pad_right": 48,
            "scrollbar_mode": "OFF",
            "scrollable": False,
            "on_load": [{"script.execute": {"id": "nav_select", "page": mi}}],
            "widgets": bg_layers(media=True) + [
                {"label": {"id": "media_source", "text": mname, "text_font": "font_md", "text_color": Raw(C_MUTED),
                           "align": "TOP_MID", "y": 10}},
                {"label": {"id": "media_title", "text": "--", "text_font": "font_xl", "align": "TOP_MID", "y": 60,
                           "width": 1100, "long_mode": "SCROLL_CIRCULAR", "text_align": "CENTER"}},
                {"label": {"id": "media_artist", "text": "", "text_font": "font_lg", "text_color": Raw(C_MUTED),
                           "align": "TOP_MID", "y": 130, "width": 1000, "long_mode": "DOT", "text_align": "CENTER"}},
                {"obj": {"align": "CENTER", "y": 30, "width": 640, "height": 180, "bg_opa": "TRANSP", "border_width": 0,
                         "pad_all": 0, "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "SPACE_EVENLY",
                                                  "flex_align_cross": "CENTER", "flex_align_track": "CENTER"},
                         "widgets": [ctl("media_prev", "skip-previous", "media_player.media_previous_track", 120),
                                     ctl("media_play", "play", "media_player.media_play_pause", 168),
                                     ctl("media_next", "skip-next", "media_player.media_next_track", 120)]}},
                {"label": {"text": glyph("volume-low"), "text_font": "icon_md", "align": "BOTTOM_LEFT", "x": 140, "y": -18}},
                {"slider": {"id": "media_volume", "align": "BOTTOM_MID", "y": -24, "width": 800, "height": 28,
                            "min_value": 0, "max_value": 100, "value": 0, "radius": 14,
                            "bg_color": Raw("0xFFFFFF"), "bg_opa": "12%",
                            "indicator": {"bg_color": Raw(C_TEAL), "radius": 14},
                            "knob": {"bg_color": Raw(C_TEXT), "pad_all": 8, "shadow_width": 0},
                            "on_release": [ha_action("media_player.volume_set", {
                                "entity_id": me, "volume_level": Lambda("return x / 100.0f;")})]}},
                {"label": {"text": glyph("volume-high"), "text_font": "icon_md", "align": "BOTTOM_RIGHT", "x": -140, "y": -18}},
            ],
        })
        text_sensors += [
            {"platform": "homeassistant", "id": "media_state", "entity_id": me, "internal": True,
             "on_value": [lbl_update("media_play_lbl", f"return std::string(x == \"playing\" ? {cstr(glyph('pause'))} : {cstr(glyph('play'))});"),
                          {"if": {"condition": {"lambda": "return x == \"off\" || x == \"idle\" || deck_unavailable(x);"},
                                  "then": [{"lvgl.label.update": {"id": "media_title", "text": Lambda("return deck_pretty(x);")}},
                                           {"lvgl.label.update": {"id": "media_artist", "text": ""}}]}}]},
            {"platform": "homeassistant", "id": "media_title_s", "entity_id": me, "attribute": "media_title",
             "internal": True, "on_value": [lbl_update("media_title", "return deck_bidi(x);")]},
            {"platform": "homeassistant", "id": "media_artist_s", "entity_id": me, "attribute": "media_artist",
             "internal": True, "on_value": [lbl_update("media_artist", "return deck_bidi(x);")]},
            {"platform": "homeassistant", "id": "media_vol_s", "entity_id": me, "attribute": "volume_level",
             "internal": True, "on_value": [{"lvgl.slider.update": {"id": "media_volume", "value": Lambda("return atof(x.c_str()) * 100;")}}]},
        ]

    # ------------------------------------------------------------------ weather
    if weather:
        icon_glyphs.update(chr(c) for c in [0xF0594, 0xF0590, 0xF0591, 0xF0592, 0xF0593, 0xF067E, 0xF0595, 0xF0596,
                                            0xF0597, 0xF0598, 0xF067F, 0xF0599, 0xF059D, 0xF0026])
        text_sensors += [
            {"platform": "homeassistant", "id": "wx_state", "entity_id": weather, "internal": True,
             "on_value": [lbl_update("wx_icon", "return std::string(deck_weather_icon(x));"),
                          lbl_update("wx_cond_lbl", 'return x == "partlycloudy" ? std::string("Partly cloudy") : x == "clear-night" ? std::string("Clear") : deck_pretty(x);')]},
            {"platform": "homeassistant", "id": "wx_temp", "entity_id": weather, "attribute": "temperature",
             "internal": True, "on_value": [lbl_update("wx_temp_lbl", "return deck_number(x, \"°\");"),
                                            {"script.execute": "update_clock"}]},
        ]
        wt = cfg.get("weather_today")
        if wt and desk:
            text_chars.update("HL·Rain%°mm")
            fc = ("std::string hi = id(wxf_hi).state, lo = id(wxf_lo).state, rn = id(wxf_rain).state, mm = id(wxf_mm).state;\n"
                  "std::string s;\n"
                  "if (!deck_unavailable(hi) && !hi.empty()) s += \"H \" + deck_number(hi, \"°\");\n"
                  "if (!deck_unavailable(lo) && !lo.empty()) s += (s.empty() ? \"\" : \" \\u00B7 \") + std::string(\"L \") + deck_number(lo, \"°\");\n"
                  "if (!deck_unavailable(rn) && !rn.empty()) s += (s.empty() ? \"\" : \" \\u00B7 \") + std::string(\"Rain \") + deck_number(rn, \"%\");\n"
                  "else if (!deck_unavailable(mm) && atof(mm.c_str()) > 0) s += (s.empty() ? \"\" : \" \\u00B7 \") + std::string(\"Rain \") + deck_number(mm, \" mm\");\n"
                  "return s;")
            for sid, attr in (("wxf_hi", "high"), ("wxf_lo", "low"), ("wxf_rain", "rain"), ("wxf_mm", "precip")):
                text_sensors.append({"platform": "homeassistant", "id": sid, "entity_id": wt, "attribute": attr,
                                     "internal": True, "on_value": [lbl_update("wx_fc_lbl", fc)]})

    # ------------------------------------------------------------------ nav bar (floating glass pill)
    nav_count = len(nav_buttons)
    nav_widgets = []
    for k, (pid, ic, label) in enumerate(nav_buttons):
        nav_widgets.append({"button": {
            "id": f"nav_{k}", "height": 52, "width": 52, "radius": 26, "styles": "nav_style", "pad_all": 0,
            "bg_color": Raw("0xFFFFFF"), "bg_opa": "7%",
            "checked": {"bg_color": Raw(C_TEAL), "bg_opa": "COVER", "text_color": Raw("0x0B0D12")},
            "widgets": [{"label": {"text": ic, "text_font": "icon_chip", "align": "CENTER"}}],
            "on_click": [{"lvgl.tileview.select": {"id": "main_tv", "tile_id": pid, "animated": False}},
                         {"script.execute": {"id": "nav_select", "page": k}}],
        }})
    nav_select_lambda = "\n".join(
        f"lv_obj_set_state(id(nav_{k}), LV_STATE_CHECKED, page == {k});" for k in range(nav_count))
    if desk:
        nav_select_lambda += "\nlv_obj_set_hidden(id(status_bar), id(ds_layout) == 3 && page == 0);"

    def chip(cid, children, clickable=False, on_click=None):
        o = {"id": cid, "styles": "glass_chip", "height": 52, "width": "SIZE_CONTENT", "clickable": clickable,
             "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER", "flex_align_cross": "CENTER", "flex_align_track": "CENTER",
                        "pad_column": 10},
             "widgets": children}
        if on_click:
            o["on_click"] = on_click
        return {"button" if clickable else "obj": o}

    chips, hidden_chips = [], []
    wx_box = None
    if weather and desk:
        icon_glyphs.add(chr(0xF0599))
        wx_box = {"obj": {
            "id": "wx_chip", "styles": "glass_chip", "height": 64, "width": "SIZE_CONTENT", "radius": 32,
            "pad_left": 18, "pad_right": 22, "clickable": False, "scrollable": False,
            "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER", "flex_align_cross": "CENTER",
                       "flex_align_track": "CENTER", "pad_column": 14},
            "widgets": [
                {"label": {"id": "wx_icon", "text": chr(0xF0599), "text_font": "icon_tile", "text_color": Raw("0xFCD34D")}},
                {"obj": {"width": "SIZE_CONTENT", "height": "SIZE_CONTENT", "bg_opa": "TRANSP", "border_width": 0,
                         "pad_all": 0, "clickable": False, "scrollable": False,
                         "layout": {"type": "FLEX", "flex_flow": "COLUMN", "flex_align_main": "CENTER",
                                    "flex_align_cross": "START", "pad_row": 0},
                         "widgets": [
                             {"obj": {"width": "SIZE_CONTENT", "height": "SIZE_CONTENT", "bg_opa": "TRANSP", "border_width": 0,
                                      "pad_all": 0, "clickable": False, "scrollable": False,
                                      "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                                 "flex_align_cross": "END", "pad_column": 8},
                                      "widgets": [
                                          {"label": {"id": "wx_temp_lbl", "text": "--°", "text_font": "font_greet",
                                                     "text_color": Raw(C_TEXT)}},
                                          {"label": {"id": "wx_cond_lbl", "text": "", "text_font": "font_t14", "pad_bottom": 3,
                                                     "text_color": Raw(C_MUTED)}}]}},
                             {"label": {"id": "wx_fc_lbl", "text": "", "text_font": "font_t14", "text_color": Raw(C_MUTED),
                                        "hidden": not cfg.get("weather_today")}}]}}]}}
    elif weather:
        hidden_chips.append(chip("wx_chip", [
            {"label": {"id": "wx_icon", "text": chr(0xF0599), "text_font": "icon_chip", "text_color": Raw("0xFCD34D")}},
            {"label": {"id": "wx_temp_lbl", "text": "--°", "text_font": "font_chip"}},
            {"label": {"id": "wx_cond_lbl", "text": "", "text_font": "font_chip", "text_color": Raw(C_MUTED)}}]))
    hidden_chips.append(chip("scr_btn", [
        {"label": {"text": glyph("brightness-6"), "text_font": "icon_chip", "text_color": Raw("0xFDE68A")}},
        {"label": {"id": "scr_lbl", "text": "", "text_font": "font_chip"}}],
        clickable=True, on_click=[{"script.execute": "screen_panel_open"}]))
    pill = [
        *([{"label": {"id": "iv_pill", "hidden": True, "text": "", "text_font": "font_chip", "text_color": Raw("0x5EEAD4"),
                      "pad_right": 8}}] if jobmail_on else []),
        {"label": {"id": "wifi_icon", "text": glyph("wifi-off"), "text_font": "icon_chip", "text_color": Raw(C_BAD)}},
        {"label": {"id": "net_lbl", "text": "Wi-Fi", "text_font": "font_chip", "hidden": True}},
        {"label": {"text": glyph("home-assistant"), "text_font": "icon_chip", "pad_left": 6}},
        {"obj": {"id": "ha_dot", "width": 9, "height": 9, "radius": 5, "bg_color": Raw(C_BAD), "bg_opa": "COVER",
                 "border_width": 0, "pad_all": 0, "clickable": False}}]
    if jobmail_on:
        pill += [
            {"label": {"text": glyph("briefcase"), "text_font": "icon_chip", "text_color": Raw("0x60A5FA"), "pad_left": 6}},
            {"obj": {"id": "jm_badge", "hidden": True, "height": 28, "width": "SIZE_CONTENT", "min_width": 28, "radius": 14,
                     "bg_color": Raw(C_BAD), "bg_opa": "COVER", "border_width": 0, "pad_all": 0, "pad_left": 8, "pad_right": 8,
                     "clickable": False, "scrollable": False,
                     "widgets": [{"label": {"id": "jm_badge_lbl", "text": "0", "text_font": "font_xs", "align": "CENTER",
                                            "text_color": Raw("0xFFFFFF")}}]}}]
    if pc_dynamic:
        pill += [
            {"label": {"text": glyph("monitor"), "text_font": "icon_chip", "pad_left": 6}},
            {"obj": {"id": "pc_dot", "width": 9, "height": 9, "radius": 5, "bg_color": Raw(C_MUTED), "bg_opa": "COVER",
                     "border_width": 0, "pad_all": 0, "clickable": False}}]
    icon_glyphs.add(glyph("chevron-down"))
    pill.append({"label": {"text": glyph("chevron-down"), "text_font": "icon_chip", "text_color": Raw(C_MUTED), "pad_left": 4}})
    if desk:                       # labelled, like the mockup: Wi-Fi · HA · <PC> · job updates
        dot = lambda i, c: {"obj": {"id": i, "width": 9, "height": 9, "radius": 5, "bg_color": Raw(c), "bg_opa": "COVER",
                                    "border_width": 0, "pad_all": 0, "clickable": False}}
        txt = lambda i, x: {"label": {**({"id": i} if i else {}), "text": x, "text_font": "font_t14", "text_color": Raw(C_MUTED),
                                      "pad_right": 6}}
        iv = [w for w in pill if w.get("label", {}).get("id") == "iv_pill"]
        for w in iv:
            w["label"].update(text_font="font_t14", max_width=180, height=18, long_mode="DOT")   # must not reach the clock
        badge = [w for w in pill if w.get("obj", {}).get("id") == "jm_badge"]
        for w in badge:
            w["obj"].update(height=22, min_width=26, radius=11)
            w["obj"]["widgets"][0]["label"]["text_font"] = "font_t14"
        icon_glyphs.update(glyph(g) for g in ("wifi", "wifi-off", "briefcase"))
        text_chars.update("Wi-FiHANo")
        pill = iv + [
            {"label": {"id": "wifi_icon", "text": glyph("wifi-off"), "text_font": "icon_s", "text_color": Raw(C_BAD)}},
            txt("net_lbl", "Wi-Fi"), dot("ha_dot", C_BAD), txt(None, "HA"), dot("pc_dot", C_MUTED), txt("pc_nm_lbl", "PC"),
            *([{"label": {"text": glyph("briefcase"), "text_font": "icon_s", "text_color": Raw("0x60A5FA")}}] + badge if jobmail_on else [])]
    chips.append(chip("st_pill", pill, clickable=True, on_click=[{"script.execute": "shade_open"}]))
    if desk:
        chips[-1]["button"].update(height=48, radius=24)
        chips[-1]["button"]["layout"]["pad_column"] = 7
    chips[-1]["button"]["pad_left"], chips[-1]["button"]["pad_right"] = 20, 16
    st_pill = chips.pop() if desk else None
    if desk:               # no tabs on the desk: the nav buttons stay (scripts refer to them) but are never shown
        for nw in nav_widgets:
            nw["button"]["hidden"] = True
    chips += nav_widgets

    def glass_btn(bid, children, on_click, w, h, **extra):
        return {"button": {"id": bid, "width": w, "height": h, "styles": "glass_btn",
                           "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER",
                                      "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 10},
                           "widgets": children, "on_click": on_click, **extra}}

    def vol_popup():
        """PC volume: big slider (follows your finger, sends at most every 250 ms), Mute, presets."""
        drag = ("int v = (int) x;\n"
                "lv_label_set_text(id(vol_value), str_sprintf(\"%d%%\", v).c_str());\n"
                "static uint32_t last = 0;\n"
                "if ((lv_obj_get_state(id(vol_slider)) & LV_STATE_PRESSED) && millis() - last >= 250) { last = millis(); id(vol_set)->execute(v); }")
        def preset(v):
            return glass_btn(f"vol_p{v}", [{"label": {"text": f"{v}%", "text_font": "font_chip"}}],
                             [{"lambda": f'lv_slider_set_value(id(vol_slider), {v}, LV_ANIM_OFF);\n'
                                         f'lv_label_set_text(id(vol_value), "{v}%");\n'
                                         'lv_obj_set_state(id(vol_mute), LV_STATE_CHECKED, false);'},
                              {"script.execute": {"id": "vol_set", "v": v}}], 140, 64)
        return {"obj": {"id": "vol_panel", "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"),
                        "bg_color": Raw("0x050812"), "bg_opa": "55%", "border_width": 0, "radius": 0,
                        "scrollbar_mode": "OFF", "scrollable": False,
                        "on_click": [{"lvgl.widget.hide": "vol_panel"}],
                        "widgets": [{"obj": {
                            "align": "CENTER", "width": 880, "height": 340, "styles": "glass_card", "pad_all": 36,
                            "scrollbar_mode": "OFF", "scrollable": False,
                            "widgets": [
                                {"obj": {"styles": "circle_chip", "bg_color": Raw("0xFDE68A"), "bg_opa": "COVER",
                                         "text_color": Raw(C_ON_TEXT), "align": "TOP_LEFT", "clickable": False,
                                         "widgets": [{"label": {"text": glyph("volume-high"), "text_font": "icon_tile", "align": "CENTER"}}]}},
                                {"label": {"text": "PC volume", "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0}},
                                {"label": {"text": "Windows master volume", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "TOP_LEFT", "x": 82, "y": 40}},
                                {"label": {"id": "vol_value", "text": "--", "text_font": "font_xl", "align": "TOP_RIGHT", "y": -6}},
                                {"slider": {"id": "vol_slider", "align": "TOP_MID", "y": 100, "width": Raw("100%"), "height": 72,
                                            "min_value": 0, "max_value": 100, "value": 0, "radius": 36,
                                            "bg_color": Raw("0xFFFFFF"), "bg_opa": "10%", "border_color": Raw("0xFFFFFF"),
                                            "border_opa": "14%", "border_width": 2,
                                            "indicator": {"bg_opa": "COVER", "radius": 36, "bg_color": Raw("0x5EEAD4")},
                                            "knob": {"bg_opa": "TRANSP", "shadow_width": 0},
                                            "on_value": [{"lambda": drag}],
                                            "on_release": [{"script.execute": {"id": "vol_set", "v": Lambda("return (int) x;")}}]}},
                                {"obj": {"align": "BOTTOM_LEFT", "width": Raw("100%"), "height": 64, "bg_opa": "TRANSP",
                                         "border_width": 0, "pad_all": 0, "scrollable": False,
                                         "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "SPACE_BETWEEN",
                                                    "flex_align_cross": "CENTER", "flex_align_track": "CENTER"},
                                         "widgets": [glass_btn("vol_mute", [{"label": {"text": glyph("volume-off"), "text_font": "icon_chip"}},
                                                                           {"label": {"text": "Mute", "text_font": "font_chip"}}],
                                                               [{"script.execute": "vol_mute_toggle"}], 196, 64,
                                                               checked={"bg_color": Raw(C_BAD), "bg_opa": "COVER", "border_opa": "0%"})]
                                                    + [preset(v) for v in (25, 50, 75, 100)]}},
                            ]}}]}}

    def pc_popup():
        """PC connection: address, state, the reason it isn't connecting, Reconnect."""
        return {"obj": {"id": "pc_panel", "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"),
                        "bg_color": Raw("0x050812"), "bg_opa": "55%", "border_width": 0, "radius": 0,
                        "scrollbar_mode": "OFF", "scrollable": False,
                        "on_click": [{"lvgl.widget.hide": "pc_panel"}],
                        "widgets": [{"obj": {
                            "align": "CENTER", "width": 860, "height": 430, "styles": "glass_card", "pad_all": 36,
                            "scrollbar_mode": "OFF", "scrollable": False,
                            "widgets": [
                                {"obj": {"styles": "circle_chip", "bg_color": Raw("0x99F6E4"), "bg_opa": "COVER",
                                         "text_color": Raw(C_ON_TEXT), "align": "TOP_LEFT", "clickable": False,
                                         "widgets": [{"label": {"text": glyph("monitor"), "text_font": "icon_tile", "align": "CENTER"}}]}},
                                {"label": {"text": "PC connection", "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0}},
                                {"label": {"id": "pc_addr", "text": "", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "TOP_LEFT", "x": 82, "y": 40}},
                                {"label": {"id": "pc_state", "text": "", "text_font": "font_lg", "align": "TOP_RIGHT", "y": 4}},
                                {"label": {"id": "pc_why", "text": "", "text_font": "font_md", "align": "TOP_LEFT", "y": 104,
                                           "width": Raw("100%"), "long_mode": "WRAP"}},
                                {"obj": {"align": "BOTTOM_RIGHT", "width": "SIZE_CONTENT", "height": 64, "bg_opa": "TRANSP",
                                         "border_width": 0, "pad_all": 0, "scrollable": False,
                                         "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "END",
                                                    "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 14},
                                         "widgets": [glass_btn("pc_close", [{"label": {"text": "Close", "text_font": "font_chip"}}],
                                                               [{"lvgl.widget.hide": "pc_panel"}], 160, 64),
                                                     glass_btn("pc_reconn", [{"label": {"text": glyph("refresh"), "text_font": "icon_chip"}},
                                                                             {"label": {"text": "Reconnect", "text_font": "font_chip"}}],
                                                               [{"script.execute": "pc_reconnect"}], 240, 64,
                                                               bg_color=Raw(C_TEAL), bg_opa="COVER", text_color=Raw("0x06201C"))]}},
                            ]}}]}}

    JM_ROWS = 6

    def jm_popup():
        """JobMail: next interview, the 6 latest updates (dot = new), sync time + totals."""
        def row(k):
            return {"obj": {"id": f"jm_r{k}", "hidden": True, "text_color": Raw(C_TEXT), "x": 0, "y": 168 + k * 62, "width": Raw("100%"), "height": 62,
                            "bg_opa": "TRANSP", "border_width": 0, "pad_all": 0, "scrollable": False, "clickable": False,
                            "widgets": [
                                {"obj": {"id": f"jm_r{k}_dot", "x": 0, "align": "LEFT_MID", "width": 10, "height": 10, "radius": 5,
                                         "bg_color": Raw("0x60A5FA"), "bg_opa": "COVER", "border_width": 0, "pad_all": 0,
                                         "clickable": False}},
                                {"label": {"id": f"jm_r{k}_co", "height": 32, "text": "", "text_font": "font_md", "text_color": Raw(C_TEXT), "align": "LEFT_MID", "x": 24,
                                           "width": 210, "long_mode": "DOT"}},
                                {"label": {"id": f"jm_r{k}_ro", "height": 24, "text": "", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "LEFT_MID", "x": 248, "width": 470, "long_mode": "DOT"}},
                                {"obj": {"id": f"jm_r{k}_cat", "align": "LEFT_MID", "x": 734, "width": 116, "height": 32, "radius": 16,
                                         "bg_color": Raw("0x34D399"), "bg_opa": "COVER", "border_width": 0, "pad_all": 0,
                                         "clickable": False, "scrollable": False,
                                         "widgets": [{"label": {"id": f"jm_r{k}_cl", "text": "", "text_font": "font_xs",
                                                                "align": "CENTER", "text_color": Raw("0x06281E")}}]}},
                                {"label": {"id": f"jm_r{k}_ag", "text": "", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "RIGHT_MID", "x": 0, "width": 70, "text_align": "RIGHT"}},
                            ]}}
        return {"obj": {"id": "jm_panel", "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"),
                        "bg_color": Raw("0x050812"), "bg_opa": "55%", "border_width": 0, "radius": 0,
                        "scrollbar_mode": "OFF", "scrollable": False,
                        "on_click": [{"lvgl.widget.hide": "jm_panel"}],
                        "widgets": [{"obj": {
                            "align": "CENTER", "width": 1000, "height": 640, "styles": "glass_card", "pad_all": 32, "pad_left": 36,
                            "pad_right": 36, "scrollbar_mode": "OFF", "scrollable": False,
                            "widgets": [
                                {"obj": {"styles": "circle_chip", "align": "TOP_LEFT", "clickable": False, "text_color": Raw("0x60A5FA"),
                                         "widgets": [{"label": {"text": glyph("briefcase"), "text_font": "icon_tile", "align": "CENTER"}}]}},
                                {"label": {"text": "Job updates", "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0}},
                                {"label": {"id": "jm_sub", "text": "Waiting for the PC agent...", "text_font": "font_sm",
                                           "text_color": Raw(C_MUTED), "align": "TOP_LEFT", "x": 82, "y": 40, "width": 720,
                                           "long_mode": "DOT"}},
                                glass_btn("jm_close", [{"label": {"text": glyph("close"), "text_font": "icon_chip"}}],
                                          [{"lvgl.widget.hide": "jm_panel"}], 56, 56, radius=28, align="TOP_RIGHT"),
                                glass_btn("jm_refresh", [{"label": {"text": glyph("refresh"), "text_font": "icon_chip"}}],
                                          [{"lambda": 'deck_set_text(id(jm_sub), "Checking for new mail...");\n'
                                                      'deck_net_send(DECK_NET_VOL, 0, "/jobs/refresh", true);'}],
                                          56, 56, radius=28, align="TOP_RIGHT", x=-70),
                                {"obj": {"id": "jm_iv", "hidden": True, "text_color": Raw(C_TEXT), "y": 86, "width": Raw("100%"), "height": 62, "radius": 18,
                                         "bg_color": Raw(C_TEAL), "bg_opa": "18%", "border_width": 0, "pad_left": 20, "pad_right": 20,
                                         "pad_top": 0, "pad_bottom": 0, "clickable": False, "scrollable": False,
                                         "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                                    "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 14},
                                         "widgets": [{"label": {"text": glyph("calendar-clock"), "text_font": "icon_chip",
                                                                "text_color": Raw("0x5EEAD4")}},
                                                     {"label": {"text": "Next interview", "text_font": "font_md"}},
                                                     {"label": {"id": "jm_iv_lbl", "text": "", "text_font": "font_lg"}}]}},
                                *[row(k) for k in range(JM_ROWS)],
                                {"label": {"id": "jm_empty", "hidden": True, "text": "No job updates yet", "text_font": "font_md",
                                           "text_color": Raw(C_MUTED), "align": "CENTER"}},
                                {"label": {"id": "jm_foot", "text": "", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "BOTTOM_LEFT"}},
                                {"label": {"id": "jm_tot", "text": "", "text_font": "font_sm", "align": "BOTTOM_RIGHT"}},
                            ]}}]}}

    def shade():
        """Pull-down status: compact cards (icon left, title / value / detail). Tap outside or swipe up to close."""
        W, H = 394, 96
        icon_glyphs.update(glyph(g) for g in ("weather-partly-cloudy", "wifi", "home-assistant", "monitor", "briefcase", "brightness-6"))
        def card(cid, ic, col, title, on_click=None):
            o = {"id": cid, "width": W, "height": H, "styles": "glass_btn", "radius": 20, "pad_all": 0,
                 "scrollable": False, "border_width": 0,
                 "widgets": [
                     {"label": {"text": glyph(ic), "text_font": "icon_md", "text_color": Raw(col), "align": "LEFT_MID", "x": 22}},
                     {"label": {"text": title, "text_font": "font_xs", "text_color": Raw(C_MUTED), "align": "LEFT_MID", "x": 84, "y": -26}},
                     {"label": {"id": f"{cid}_v", "text": "--", "text_font": "font_md", "align": "LEFT_MID", "x": 84, "y": -1,
                                "width": W - 100, "long_mode": "DOT"}},
                     {"label": {"id": f"{cid}_s", "text": "", "text_font": "font_xs", "text_color": Raw(C_MUTED), "align": "LEFT_MID",
                                "x": 84, "y": 25, "width": W - 100, "long_mode": "DOT"}}]}
            if on_click:
                o["on_click"] = [{"lvgl.widget.hide": "shade"}] + on_click
                return {"button": o}
            o["clickable"] = False
            return {"obj": o}
        cards = []
        if weather:
            cards.append(card("sh_wx", "weather-partly-cloudy", "0xFBBF24", "Weather"))
        cards.append(card("sh_wifi", "wifi", "0x34D399", "Wi-Fi", [{"script.execute": "wifi_setup_open"}]))
        cards.append(card("sh_ha", "home-assistant", "0x34D399", "Home Assistant"))
        if pc_dynamic:
            cards.append(card("sh_pc", "monitor", "0x34D399", "PC agent", [{"script.execute": "pc_panel_open"}]))
        if jobmail_on:
            cards.append(card("sh_jm", "briefcase", "0x60A5FA", "Job updates", [{"script.execute": "jm_open"}]))
        cards.append(card("sh_scr", "brightness-6", "0xFDE68A", "Screen", [{"script.execute": "screen_panel_open"}]))
        rows = (len(cards) + 2) // 3
        h = 32 + 46 + rows * H + (rows - 1) * 14 + 40
        return {"obj": {"id": "shade", "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"),
                        "bg_color": Raw("0x000000"), "bg_opa": "55%", "border_width": 0, "radius": 0,
                        "scrollbar_mode": "OFF", "scrollable": False,
                        "on_click": [{"lvgl.widget.hide": "shade"}],
                        "widgets": [{"obj": {
                            "id": "shade_card", "align": "TOP_MID", "y": -32, "width": 1280, "height": h + 32, "styles": "glass_card",
                            "radius": 32, "pad_left": 32, "pad_right": 32, "pad_top": 32 + 24, "pad_bottom": 0,
                            "scrollbar_mode": "OFF", "scrollable": False,
                            "widgets": [
                                {"label": {"text": "Status", "text_font": "font_lg", "align": "TOP_LEFT"}},
                                {"obj": {"y": 50, "width": Raw("100%"), "height": rows * H + (rows - 1) * 14, "bg_opa": "TRANSP",
                                         "border_width": 0, "pad_all": 0, "scrollable": False, "clickable": False,
                                         "layout": {"type": "FLEX", "flex_flow": "ROW_WRAP", "flex_align_main": "START",
                                                    "flex_align_cross": "START", "pad_row": 14, "pad_column": 15},
                                         "widgets": cards}},
                                {"obj": {"align": "BOTTOM_MID", "y": -14, "width": 72, "height": 6, "radius": 3, "bg_color": Raw("0xFFFFFF"),
                                         "bg_opa": "20%", "border_width": 0, "pad_all": 0, "clickable": False}},
                            ]}}]}}

    iv_cfg = cfg.get("interview") or {}
    iv_lights = [e for e in (iv_cfg.get("lights") or []) if isinstance(e, str) and "." in e]
    icon_glyphs.update(glyph(g) for g in ("account-tie", "check-circle", "emoticon-sad", "emoticon-neutral", "emoticon-excited",
                                         "microphone", "microphone-off", "music-box-multiple", "stop", "close", "headset", "headphones"))
    text_chars.update("ON AIRMute micUnmute micInterview:Get readyLaterHow did the interview go?SoundboardPlays on the PCStop"
                      "Pause the music on the PCOpen the Meet linkDesk lights onOn Air turns on when the call startsSkip")

    def overlay(oid, w, h, widgets, close=None):
        return {"obj": {"id": oid, "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"),
                        "bg_color": Raw("0x050812"), "bg_opa": "55%", "border_width": 0, "radius": 0,
                        "scrollbar_mode": "OFF", "scrollable": False,
                        "on_click": close or [{"lvgl.widget.hide": oid}],
                        "widgets": [{"obj": {"align": "CENTER", "width": w, "height": h, "styles": "glass_card", "pad_all": 32,
                                             "scrollbar_mode": "OFF", "scrollable": False, "widgets": widgets}}]}}

    def head_chip(g, col):
        return {"obj": {"styles": "circle_chip", "align": "TOP_LEFT", "clickable": False, "text_color": Raw(col),
                        "widgets": [{"label": {"text": glyph(g), "text_font": "icon_tile", "align": "CENTER"}}]}}

    def sb_popup():
        def btn(k):
            return {"button": {"id": f"sb_{k}", "hidden": True, "width": 221, "height": 124, "styles": "glass_btn", "radius": 20,
                               "pad_all": 0, "scrollable": False,
                               "widgets": [{"label": {"id": f"sb_{k}_ic", "text": "", "text_font": "icon_md", "align": "CENTER", "y": -18}},
                                           {"label": {"id": f"sb_{k}_n", "text": "", "text_font": "font_sm", "align": "CENTER", "y": 32,
                                                      "width": 200, "long_mode": "DOT", "text_align": "CENTER"}}],
                               "on_click": [{"lambda": f'deck_net_send(DECK_NET_VOL, 0, "/sound/{k}", true);'}]}}
        def vol_row(sid, g, title, route, start, y):
            drag = ("int v = (int) x;\n"
                    f"lv_label_set_text(id({sid}_val), str_sprintf(\"%d%%\", v).c_str());\n"
                    "static uint32_t last = 0;\n"
                    f"if ((lv_obj_get_state(id({sid})) & LV_STATE_PRESSED) && millis() - last >= 300) {{\n"
                    f"  last = millis(); deck_net_send(DECK_NET_VOL, 0, str_sprintf(\"/sound/{route}/%d\", v), true);\n"
                    "}")
            return {"obj": {"align": "BOTTOM_LEFT", "y": y, "width": Raw("100%"), "height": 52, "bg_opa": "TRANSP", "border_width": 0,
                            "pad_all": 0, "scrollable": False, "clickable": False, "text_color": Raw(C_TEXT),
                            "widgets": [
                                {"label": {"text": glyph(g), "text_font": "icon_chip", "align": "LEFT_MID"}},
                                {"label": {"text": title, "text_font": "font_md", "align": "LEFT_MID", "x": 44}},
                                {"slider": {"id": sid, "align": "LEFT_MID", "x": 250, "width": 560, "height": 40,
                                            "min_value": 5, "max_value": 100, "value": start, "radius": 20,
                                            "bg_color": Raw("0xFFFFFF"), "bg_opa": "10%", "border_width": 0,
                                            "indicator": {"bg_opa": "COVER", "radius": 20, "bg_color": Raw("0x5EEAD4")},
                                            "knob": {"bg_opa": "TRANSP", "shadow_width": 0},
                                            "on_value": [{"lambda": drag}],
                                            "on_release": [{"lambda": f'deck_net_send(DECK_NET_VOL, 0, str_sprintf("/sound/{route}/%d", (int) x), true);'}]}},
                                {"label": {"id": f"{sid}_val", "text": f"{start}%", "text_font": "font_lg", "align": "RIGHT_MID"}}]}}
        gain_rows = [vol_row("sb_local", "headphones", "My volume", "local", 35, -64),
                     vol_row("sb_gain", "headset", "Discord volume", "gain", 35, 0)]
        return overlay("sb_panel", 1000, 724, [*gain_rows,
            head_chip("music-box-multiple", "0xF59E0B"),
            {"label": {"text": "Soundboard", "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0}},
            {"label": {"id": "sb_sub", "text": "Plays on the PC", "text_font": "font_sm", "text_color": Raw(C_MUTED), "align": "TOP_LEFT",
                       "x": 82, "y": 40, "width": 420, "long_mode": "DOT"}},
            glass_btn("sb_route", [{"label": {"text": glyph("headset"), "text_font": "icon_chip"}},
                                   {"label": {"text": "To Discord", "text_font": "font_chip"}}],
                      [{"lambda": 'bool on = !lv_obj_has_state(id(sb_route), LV_STATE_CHECKED);\n'
                                  'lv_obj_set_state(id(sb_route), LV_STATE_CHECKED, on);\n'
                                  'deck_net_send(DECK_NET_VOL, 0, on ? "/sound/route/1" : "/sound/route/0", true);'}],
                      210, 56, radius=28, align="TOP_RIGHT", x=-224,
                      checked={"bg_color": Raw(C_TEAL), "bg_opa": "COVER", "text_color": Raw("0x06201C"), "border_opa": "0%"}),
            glass_btn("sb_stop", [{"label": {"text": glyph("stop"), "text_font": "icon_chip"}},
                                  {"label": {"text": "Stop", "text_font": "font_chip"}}],
                      [{"lambda": 'deck_net_send(DECK_NET_VOL, 0, "/sound/stop", true);'}], 140, 56, radius=28, align="TOP_RIGHT", x=-70),
            glass_btn("sb_close", [{"label": {"text": glyph("close"), "text_font": "icon_chip"}}],
                      [{"lvgl.widget.hide": "sb_panel"}], 56, 56, radius=28, align="TOP_RIGHT"),
            {"obj": {"y": 92, "width": Raw("100%"), "height": 3 * 124 + 2 * 14, "bg_opa": "TRANSP", "border_width": 0, "pad_all": 0,
                     "scrollable": False, "clickable": False,
                     "layout": {"type": "FLEX", "flex_flow": "ROW_WRAP", "flex_align_main": "START", "flex_align_cross": "START",
                                "pad_row": 14, "pad_column": 14},
                     "widgets": [btn(k) for k in range(12)]}}])

    def ivp_popup():
        def line(lid, text):
            return {"obj": {"width": Raw("100%"), "height": 40, "bg_opa": "TRANSP", "border_width": 0, "pad_all": 0, "scrollable": False,
                            "clickable": False, "text_color": Raw(C_TEXT),
                            "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START", "flex_align_cross": "CENTER",
                                       "flex_align_track": "CENTER", "pad_column": 14},
                            "widgets": [{"label": {"text": glyph("check-circle"), "text_font": "icon_chip", "text_color": Raw("0x5EEAD4")}},
                                        {"label": {"id": lid, "text": text, "text_font": "font_md"}}]}}
        ready = [{"lambda": 'deck_net_send(DECK_NET_VOL, 0, "/iv/ready", true);'}]
        if iv_lights:
            ready.append(ha_action("homeassistant.turn_on", {"entity_id": ", ".join(iv_lights)}))
        ready.append({"lvgl.widget.hide": "ivp_panel"})
        return overlay("ivp_panel", 900, 480, [
            head_chip("account-tie", "0x5EEAD4"),
            {"label": {"id": "ivp_title", "text": "Interview", "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0,
                       "width": 560, "long_mode": "DOT"}},
            {"label": {"id": "ivp_sub", "text": "", "text_font": "font_sm", "text_color": Raw(C_MUTED), "align": "TOP_LEFT", "x": 82, "y": 40,
                       "width": 560, "long_mode": "DOT"}},
            {"label": {"id": "ivp_left", "text": "", "text_font": "font_xl", "align": "TOP_RIGHT", "y": -6}},
            {"obj": {"y": 104, "width": Raw("100%"), "height": 4 * 46, "bg_opa": "TRANSP", "border_width": 0, "pad_all": 0,
                     "scrollable": False, "clickable": False,
                     "layout": {"type": "FLEX", "flex_flow": "COLUMN", "flex_align_main": "START", "pad_row": 6},
                     "widgets": [line("ivp_l1", "Pause the music on the PC"), line("ivp_l2", "Open the Meet link")]
                                + ([line("ivp_l3", "Desk lights on")] if iv_lights else [])
                                + [line("ivp_l4", "On Air turns on when the call starts")]}},
            {"obj": {"align": "BOTTOM_RIGHT", "width": "SIZE_CONTENT", "height": 64, "bg_opa": "TRANSP", "border_width": 0, "pad_all": 0,
                     "scrollable": False,
                     "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "END", "flex_align_cross": "CENTER",
                                "flex_align_track": "CENTER", "pad_column": 14},
                     "widgets": [glass_btn("ivp_later", [{"label": {"text": "Later", "text_font": "font_chip"}}],
                                           [{"lvgl.widget.hide": "ivp_panel"}], 150, 64),
                                 glass_btn("ivp_go", [{"label": {"text": glyph("account-tie"), "text_font": "icon_chip"}},
                                                      {"label": {"text": "Get ready", "text_font": "font_chip"}}],
                                           ready, 230, 64, bg_color=Raw(C_TEAL), bg_opa="COVER", text_color=Raw("0x06201C"))]}}])

    def ivr_popup():
        rated = lambda n: [{"lambda": f'deck_net_send(DECK_NET_VOL, 0, "/iv/rate/{n}", true); id(iv_rated) = id(iv_t);'},
                           {"lvgl.widget.hide": "ivr_panel"}]
        face = lambda bid, g, col, n: {"button": {"id": bid, "width": 140, "height": 140, "radius": 70, "styles": "glass_btn", "pad_all": 0,
                                                  "widgets": [{"label": {"text": glyph(g), "text_font": "icon_lg", "align": "CENTER",
                                                                         "text_color": Raw(col)}}],
                                                  "on_click": rated(n)}}
        return overlay("ivr_panel", 760, 380, [
            {"label": {"id": "ivr_title", "text": "How did the interview go?", "text_font": "font_lg", "align": "TOP_MID", "y": 4,
                       "width": 680, "long_mode": "DOT", "text_align": "CENTER"}},
            {"label": {"text": "Saved to interview_log.json on the PC", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                       "align": "TOP_MID", "y": 46}},
            {"obj": {"align": "BOTTOM_MID", "y": -10, "width": "SIZE_CONTENT", "height": 140, "bg_opa": "TRANSP", "border_width": 0,
                     "pad_all": 0, "scrollable": False,
                     "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER", "flex_align_cross": "CENTER",
                                "flex_align_track": "CENTER", "pad_column": 40},
                     "widgets": [face("ivr_0", "emoticon-sad", "0xF87171", 0), face("ivr_1", "emoticon-neutral", "0xFBBF24", 1),
                                 face("ivr_2", "emoticon-excited", "0x34D399", 2)]}}],
            close=[{"lambda": "id(iv_rated) = id(iv_t);"}, {"lvgl.widget.hide": "ivr_panel"}])

    def air_bar():
        return {"obj": {"id": "air_bar", "hidden": True, "align": "TOP_MID", "width": 1280, "height": 96, "radius": 0, "border_width": 0,
                        "bg_color": Raw("0xB91C1C"), "bg_opa": "COVER", "text_color": Raw("0xFFFFFF"), "pad_left": 32, "pad_right": 28,
                        "scrollable": False, "scrollbar_mode": "OFF",
                        "on_click": [{"lambda": "id(air_dismiss) = true;"}, {"lvgl.widget.hide": "air_bar"}],
                        "widgets": [
                            {"label": {"text": glyph("microphone"), "text_font": "icon_md", "align": "LEFT_MID"}},
                            {"label": {"text": "ON AIR", "text_font": "font_lg", "align": "LEFT_MID", "x": 60, "text_letter_space": 4}},
                            {"label": {"id": "air_app", "text": "", "text_font": "font_md", "align": "LEFT_MID", "x": 232,
                                       "width": 640, "long_mode": "DOT"}},
                            {"button": {"id": "air_mute", "align": "RIGHT_MID", "height": 56, "width": "SIZE_CONTENT", "radius": 28,
                                        "bg_color": Raw("0x000000"), "bg_opa": "25%", "border_width": 0, "shadow_width": 0,
                                        "pad_left": 22, "pad_right": 24, "text_color": Raw("0xFFFFFF"),
                                        "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER",
                                                   "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 10},
                                        "widgets": [{"label": {"text": glyph("microphone-off"), "text_font": "icon_chip"}},
                                                    {"label": {"id": "air_mute_lbl", "text": "Mute mic", "text_font": "font_chip"}}],
                                        "on_click": [{"lambda": 'deck_net_send(DECK_NET_VOL, 0, "/air/mute", true);'}]}},
                        ]}}

    def boot_cover():
        """Plain start screen until the PC sent the saved layout and theme (else the built-in Desk look shows first).
        No PC after 20 s: it goes away, so the Home Assistant tiles can be used."""
        text_chars.update("Starting…")
        return {"obj": {"id": "boot_ov", "width": Raw("100%"), "height": Raw("100%"), "radius": 0, "border_width": 0,
                        "bg_color": Raw("0x05070C"), "bg_opa": "COVER", "text_color": Raw(C_TEXT), "scrollable": False,
                        "scrollbar_mode": "OFF", "clickable": True,
                        "widgets": [{"label": {"text": "Starting…", "text_font": "font_lg", "align": "CENTER"}}]}}

    def ota_screen():
        """Full-screen 'System update' while new firmware is being installed (see OTA_SHOW)."""
        return {"obj": {"id": "ota_ov", "hidden": True, "width": Raw("100%"), "height": Raw("100%"), "radius": 0, "border_width": 0,
                        "bg_color": Raw("0x05070C"), "bg_opa": "COVER", "text_color": Raw(C_TEXT), "scrollable": False,
                        "scrollbar_mode": "OFF", "clickable": True,
                        "widgets": [
                            {"label": {"id": "ota_icon", "text": glyph("update"), "text_font": "icon_lg", "text_color": Raw(C_TEAL),
                                       "align": "CENTER", "y": -170}},
                            {"label": {"id": "ota_title", "text": "System update", "text_font": "font_xl", "align": "CENTER", "y": -70}},
                            {"label": {"id": "ota_sub", "text": "Installing the new version - don't unplug the panel",
                                       "text_font": "font_md", "text_color": Raw(C_MUTED), "align": "CENTER", "y": 0,
                                       "width": 1100, "text_align": "CENTER", "long_mode": "WRAP"}},
                            {"label": {"text": "The panel restarts by itself when it's done", "text_font": "font_sm",
                                       "text_color": Raw("0x4B5563"), "align": "BOTTOM_MID", "y": -30}}]}}

    # ---- desk buddy on the idle screen (deck.yaml idle: {buddy: <name>}, off = the plain big clock) ----
    HZ_ROWS = 5

    def buddy_screen():
        def shape(i, x, y, w, h, r, c, hidden=False, opa="COVER", **kw):
            return {"obj": {"id": i, "x": x, "y": y, "width": w, "height": h, "radius": r, "bg_color": Raw(c), "bg_opa": opa,
                            "border_width": 0, "pad_all": 0, "clickable": False, "scrollable": False, "scrollbar_mode": "OFF",
                            "hidden": hidden, **kw}}

        group = lambda i, x, y, w, h, kids, hidden=False: shape(i, x, y, w, h, 0, "0x000000", hidden, "TRANSP", widgets=kids)
        row = lambda k: group(f"hz_row{k}", 0, 0, 540, 28, [
            shape(f"hz_dot{k}", 0, 8, 12, 12, 6, C_OK),
            {"label": {"id": f"hz_k{k}", "text": "", "text_font": "font_chip", "text_color": Raw("0x8A93A6"), "x": 28, "y": 0,
                       "width": 96, "height": 27, "long_mode": "DOT"}},
            {"label": {"id": f"hz_v{k}", "text": "", "text_font": "font_chip", "text_color": Raw("0xE5E7EB"), "x": 130, "y": 0,
                       "width": 408, "height": 27, "long_mode": "DOT"}}], True)
        return [
            # the character (576 x 576 at 42, 102) is not an LVGL object: script hz_draw sends it straight to the display
            {"button": {"id": "hz_mute", "x": 1152, "y": 20, "width": 84, "height": 60, "radius": 20, "bg_opa": "TRANSP", "shadow_width": 0,
                        "border_width": 0, "hidden": True, "on_click": [{"lambda":
                            "id(hz_v) = id(hz_v) == 2 ? 1 : 2; id(hz_show)->execute(); deck_net_send(DECK_NET_VOL, 0, \"/buddy/mute\", true);"}],
                        "widgets": [{"label": {"id": "hz_mute_i", "text": glyph("volume-high"), "text_font": "icon_chip",
                                               "text_color": Raw("0x8A93A6"), "align": "CENTER"}}]}},
            {"obj": {"id": "hz_side", "x": 676, "y": 86, "width": 548, "height": 640, "bg_opa": "TRANSP", "border_width": 0, "radius": 0,
                     "pad_all": 0, "clickable": False, "scrollable": False,
                     "layout": {"type": "FLEX", "flex_flow": "COLUMN", "flex_align_main": "START", "flex_align_cross": "START", "pad_row": 14},
                     "widgets": [
                         {"label": {"id": "ic_time", "text": "--:--", "text_font": "font_huge", "text_color": Raw("0xF1F5F9")}},
                         {"label": {"id": "ic_date", "text": "", "text_font": "font_chip", "text_color": Raw("0x8A93A6"), "width": 540,
                                    "height": 27, "long_mode": "DOT"}},
                         {"obj": {"id": "hz_bubble", "width": 540, "height": "SIZE_CONTENT", "min_height": 112, "radius": 26,
                                  "bg_color": Raw("0x241C08"), "bg_opa": "COVER", "border_width": 0, "pad_all": 0, "pad_left": 28,
                                  "pad_right": 24, "pad_top": 20, "pad_bottom": 20, "clickable": False, "scrollable": False,
                                  "widgets": [{"label": {"id": "hz_say", "text": "", "text_font": "font_lg", "text_color": Raw("0xF1F5F9"),
                                                         "width": 488, "long_mode": "WRAP", "align": "LEFT_MID"}}]}},
                         *[row(k) for k in range(HZ_ROWS)]]}},
            # talk to Home Assistant through the PC's microphone (pc_agent.py: talk)
            *[{"button": {"id": i, "x": x, "y": 690, "height": 68, "width": wd, "radius": 34, "shadow_width": 0, "pad_all": 0, "hidden": True,
                          "bg_color": Raw(bg), "bg_opa": "COVER", "border_width": 1, "border_color": Raw(bd), "border_opa": "COVER",
                          "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER", "flex_align_cross": "CENTER",
                                     "flex_align_track": "CENTER", "pad_column": 12},
                          "widgets": [*([{"label": {"text": glyph(ic), "text_font": "icon_chip", "text_color": Raw(fg)}}] if ic else []),
                                      {"label": {"text": txt, "text_font": "font_chip", "text_color": Raw(fg)}}],
                          "on_click": [{"lambda": f"id(tk_s) = id(tk_n) = {st}; id(tk_ms) = millis(); " + (f"id(tk_w) = {int(cmd == 'home/start')}; id(tk_t).clear(); id(tk_h).clear(); " if st == 1 else "") +
                                                  f"id(hz_show)->execute(); deck_net_send(DECK_NET_VOL, 0, \"/buddy/{cmd}\", true);"}]}}
              for i, x, wd, bg, bd, fg, txt, ic, st, cmd in (
                  ("hz_tkh", 676, 230, "0x0B2622", "0x1B5A50", "0x5EEAD4", "Talk to Home", "home", 1, "home/start"),
                  ("hz_tks", 676, 160, "0x2DD4BF", "0x2DD4BF", "0x04201E", "Send", "microphone", 3, "talk/send"),
                  ("hz_tkc", 852, 136, "0x15181F", "0x2B303B", "0xE5E7EB", "Cancel", "", 0, "talk/cancel"))],
            {"label": {"id": "ic_info", "text": "", "text_font": "font_xs", "hidden": True}},
            {"label": {"id": "ic_hint", "text": "tap anywhere to wake", "text_font": "font_xs", "text_color": Raw("0x5B6472"),
                       "align": "BOTTOM_RIGHT", "x": -56, "y": -12}}]

    def idle_clock():
        if buddy:
            return {"obj": {"id": "idle_clk", "hidden": True, "width": Raw("100%"), "height": Raw("100%"), "radius": 0, "border_width": 0,
                            "pad_all": 0, "bg_color": Raw("0x000000"), "bg_opa": "COVER", "text_color": Raw("0xE5E7EB"), "scrollable": False,
                            "scrollbar_mode": "OFF", "clickable": True, "widgets": buddy_screen()}}
        return {"obj": {"id": "idle_clk", "hidden": True, "width": Raw("100%"), "height": Raw("100%"), "radius": 0, "border_width": 0,
                        "bg_color": Raw("0x000000"), "bg_opa": "COVER", "text_color": Raw("0xE5E7EB"), "scrollable": False,
                        "scrollbar_mode": "OFF", "clickable": True,
                        "widgets": [
                            {"label": {"id": "ic_time", "text": "--:--", "text_font": "font_huge", "align": "CENTER", "y": -80}},
                            {"label": {"id": "ic_date", "text": "", "text_font": "font_lg", "text_color": Raw("0x8A93A6"),
                                       "align": "CENTER", "y": 70}},
                            {"label": {"id": "ic_info", "text": "", "text_font": "font_md", "text_color": Raw("0xC8CED8"),
                                       "align": "CENTER", "y": 132, "width": 1180, "long_mode": "DOT", "text_align": "CENTER"}},
                            {"label": {"id": "ic_hint", "text": "tap anywhere to wake", "text_font": "font_xs", "text_color": Raw("0x4B5563"),
                                       "align": "BOTTOM_MID", "y": -26}}]}}

    presets = [glass_btn(f"dim_p{v}", [{"label": {"text": f"{v}%", "text_font": "font_chip"}}],
                         [ha_action("light.turn_on", {"entity_id": Lambda("return id(dim_entity);"), "brightness_pct": str(v)}),
                          {"lvgl.slider.update": {"id": "dimmer_slider", "value": v}},
                          {"lvgl.label.update": {"id": "dimmer_value", "text": f"{v}%"}}], 120, 64)
               for v in (25, 50, 75, 100)]

    field = {"bg_color": Raw("0xFFFFFF"), "bg_opa": "8%", "border_color": Raw("0xFFFFFF"), "border_opa": "16%",
             "border_width": 2, "radius": 18, "text_color": Raw(C_TEXT), "pad_left": 20, "pad_top": 16,
             "focused": {"border_color": Raw(C_TEAL), "border_opa": "COVER"}}
    focus_ssid = ("lv_obj_set_hidden(id(ws_kb)->obj, false); lv_keyboard_set_textarea(id(ws_kb)->obj, id(ws_ssid)); lv_obj_add_state(id(ws_ssid), LV_STATE_FOCUSED); "
                  "lv_obj_remove_state(id(ws_pass), LV_STATE_FOCUSED);")
    focus_pass = ("lv_obj_set_hidden(id(ws_kb)->obj, false); lv_keyboard_set_textarea(id(ws_kb)->obj, id(ws_pass)); lv_obj_add_state(id(ws_pass), LV_STATE_FOCUSED); "
                  "lv_obj_remove_state(id(ws_ssid), LV_STATE_FOCUSED);")

    def climate_popup():
        text_chars.update("Set to")
        send = [{"script.execute": "clim_send"}]
        round_btn = lambda bid, g, delta: glass_btn(bid, [{"label": {"text": glyph(g), "text_font": "icon_md"}}], [
            {"lambda": f"id(clim_set) = std::max(16.0f, std::min(32.0f, id(clim_set) {delta} id(clim_step)));"},
            lbl_update("clim_value", 'return str_sprintf(id(clim_step) < 1 ? "%.1f°" : "%.0f°", id(clim_set));'),
            *send], 84, 84, radius=42)
        modes = [glass_btn(f"clm_{m}", [{"label": {"text": glyph(g), "text_font": "icon_chip"}},
                                        {"label": {"text": label, "text_font": "font_chip"}}],
                           [ha_action("climate.set_hvac_mode", {"entity_id": Lambda("return id(clim_entity);"), "hvac_mode": m}),
                            {"lambda": "\n".join(f'lv_obj_set_state(id(clm_{x}), LV_STATE_CHECKED, {str(x == m).lower()});'
                                                 for x, _, _ in CLIMATE_MODES)}],
                           124, 64, checked={"bg_color": Raw(C_TEAL), "bg_opa": "COVER", "text_color": Raw("0x06201C"),
                                             "border_opa": "0%"})
                 for m, g, label in CLIMATE_MODES]
        for m, g, label in CLIMATE_MODES:
            icon_glyphs.add(glyph(g)); text_chars.update(label)
        return {"obj": {"id": "clim_panel", "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"),
                        "bg_color": Raw("0x050812"), "bg_opa": "55%", "border_width": 0, "radius": 0,
                        "scrollbar_mode": "OFF", "scrollable": False, "on_click": [{"lvgl.widget.hide": "clim_panel"}],
                        "widgets": [{"obj": {
                            "align": "CENTER", "width": 880, "height": 440, "styles": "glass_card", "pad_all": 36,
                            "scrollbar_mode": "OFF", "scrollable": False,
                            "widgets": [
                                {"obj": {"styles": "circle_chip", "bg_color": Raw(ACCENT["climate"]), "bg_opa": "COVER",
                                         "text_color": Raw(C_ON_TEXT), "align": "TOP_LEFT", "clickable": False,
                                         "widgets": [{"label": {"text": glyph("thermostat"), "text_font": "icon_tile", "align": "CENTER"}}]}},
                                {"label": {"id": "clim_title", "text": "", "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0}},
                                {"label": {"id": "clim_status", "text": "", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "TOP_LEFT", "x": 82, "y": 40}},
                                glass_btn("clim_close", [{"label": {"text": glyph("close"), "text_font": "icon_chip"}}],
                                          [{"lvgl.widget.hide": "clim_panel"}], 64, 64, align="TOP_RIGHT"),
                                {"label": {"text": "Set to", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "TOP_MID", "y": 92}},
                                {"obj": {"align": "TOP_MID", "y": 118, "width": "SIZE_CONTENT", "height": 96, "bg_opa": "TRANSP",
                                         "border_width": 0, "pad_all": 0, "scrollable": False,
                                         "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "CENTER",
                                                    "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 36},
                                         "widgets": [round_btn("clim_minus", "minus", "-"),
                                                     {"label": {"id": "clim_value", "text": "--°", "text_font": "font_xl",
                                                                "width": 170, "text_align": "CENTER"}},
                                                     round_btn("clim_plus", "plus", "+")]}},
                                {"label": {"text": "Mode", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "TOP_LEFT", "y": 238}},
                                {"obj": {"align": "BOTTOM_LEFT", "width": Raw("100%"), "height": 64, "bg_opa": "TRANSP",
                                         "border_width": 0, "pad_all": 0, "scrollable": False,
                                         "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "SPACE_BETWEEN",
                                                    "flex_align_cross": "CENTER", "flex_align_track": "CENTER"},
                                         "widgets": modes}},
                            ]}}]}}

    def timer_popup():
        tt, spec = timer_tile, timer_tile["spec"]
        minutes = spec.get("minutes", [15, 30, 45, 60])
        action = spec.get("action", "switcher_kis.turn_on_with_timer")
        field = spec.get("field", "timer_minutes")
        off = spec.get("off", "homeassistant.turn_off")
        color = Raw("0x" + str(spec.get("color", "FB923C")).lstrip("#"))
        btns = [glass_btn(f"tmr_{m}", [{"label": {"text": f"{m} min", "text_font": "font_chip"}}],
                          [ha_action(action, {"entity_id": tt["ent"], field: str(m)}), {"lvgl.widget.hide": "timer_panel"}],
                          150, 72) for m in minutes]
        text_chars.update("min Off Timer")
        return {"obj": {"id": "timer_panel", "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"),
                        "bg_color": Raw("0x050812"), "bg_opa": "55%", "border_width": 0, "radius": 0,
                        "scrollbar_mode": "OFF", "scrollable": False, "on_click": [{"lvgl.widget.hide": "timer_panel"}],
                        "widgets": [{"obj": {
                            "align": "CENTER", "width": 880, "height": 340, "styles": "glass_card", "pad_all": 36,
                            "scrollbar_mode": "OFF", "scrollable": False,
                            "widgets": [
                                {"obj": {"styles": "circle_chip", "bg_color": color, "bg_opa": "COVER",
                                         "text_color": Raw(C_ON_TEXT), "align": "TOP_LEFT", "clickable": False,
                                         "widgets": [{"label": {"text": glyph(spec.get("icon", "mdi:fire")), "text_font": "icon_tile",
                                                                "align": "CENTER"}}]}},
                                {"label": {"text": tt["name"], "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0}},
                                {"label": {"id": "tmr_status", "text": "", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "TOP_LEFT", "x": 82, "y": 40}},
                                glass_btn("tmr_close", [{"label": {"text": glyph("close"), "text_font": "icon_chip"}}],
                                          [{"lvgl.widget.hide": "timer_panel"}], 64, 64, align="TOP_RIGHT"),
                                {"label": {"text": "Turn on for", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                           "align": "TOP_LEFT", "y": 104}},
                                {"obj": {"align": "TOP_LEFT", "y": 132, "width": Raw("100%"), "height": 72, "bg_opa": "TRANSP",
                                         "border_width": 0, "pad_all": 0, "scrollable": False,
                                         "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                                    "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 14},
                                         "widgets": btns}},
                                glass_btn("tmr_off", [{"label": {"text": glyph("power"), "text_font": "icon_chip"}},
                                                      {"label": {"text": "Off", "text_font": "font_chip"}}],
                                          [ha_action(off, {"entity_id": tt["ent"]}), {"lvgl.widget.hide": "timer_panel"}],
                                          180, 64, align="BOTTOM_LEFT", bg_color=Raw(C_BAD), bg_opa="22%",
                                          border_color=Raw(C_BAD), border_opa="60%"),
                            ]}}]}}

    # ------------------------------------------------------------------ top layer (header + nav + popups)
    top_layer = {"widgets": [
        {"obj": {"id": "status_bar", "align": "TOP_MID", "width": Raw("100%"), "height": 96, "bg_opa": "TRANSP",
                 "text_color": Raw(C_TEXT),
                 "border_width": 0, "radius": 0, "scrollbar_mode": "OFF",
                 # the default LVGL padding would push the centred clock down and cut off the date under it
                 **({"pad_all": 0, "pad_left": 20, "pad_right": 20} if desk else {"pad_left": 32, "pad_right": 32}),
                 "scrollable": False,
                 "widgets": ([
                     {"obj": {"align": "LEFT_MID", "width": "SIZE_CONTENT", "height": 56, "bg_opa": "TRANSP",
                              "border_width": 0, "pad_all": 0, "scrollable": False,
                              "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                         "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 12},
                              "widgets": [st_pill]}},
                     {"label": {"id": "clock_lbl", "text": "--:--", "text_font": "font_clk", "align": "TOP_MID", "y": 4}},
                     {"label": {"id": "greet_lbl", "text": "", "text_font": "font_xs", "hidden": True, "align": "TOP_MID"}},
                     {"label": {"id": "date_lbl", "text": "", "text_font": "font_xs", "text_color": Raw(C_MUTED),
                                "align": "TOP_MID", "y": 62}},
                     *([{"obj": {"align": "RIGHT_MID", "width": "SIZE_CONTENT", "height": 64, "bg_opa": "TRANSP",
                                 "border_width": 0, "pad_all": 0, "scrollable": False,
                                 "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "END",
                                            "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 12},
                                 "widgets": [wx_box]}}] if wx_box else []),
                 ] if desk else [
                     {"label": {"id": "clock_lbl", "text": "--:--", "text_font": "font_clock", "align": "LEFT_MID"}},
                     {"label": {"id": "greet_lbl", "text": "", "text_font": "font_greet", "align": "LEFT_MID",
                                "x": 196, "y": -14}},
                     {"label": {"id": "date_lbl", "text": "", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                "align": "LEFT_MID", "x": 196, "y": 16}},
                 ]) + [
                     {"obj": {"align": "RIGHT_MID", "width": "SIZE_CONTENT", "height": 56, "bg_opa": "TRANSP",
                              "border_width": 0, "pad_all": 0, "scrollable": False,
                              "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "END",
                                         "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 12},
                              "widgets": [dict(c, **{k: {**v, "hidden": True} for k, v in c.items()}) for c in hidden_chips] + chips}},
                 ]}},
        # brightness popup (long-press a light tile)
        {"obj": {"id": "dimmer", "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"), "bg_color": Raw("0x050812"),
                 "bg_opa": "55%", "border_width": 0, "radius": 0, "scrollbar_mode": "OFF", "scrollable": False,
                 "on_click": [{"lvgl.widget.hide": "dimmer"}],
                 "widgets": [{"obj": {
                     "align": "CENTER", "width": 880, "height": 400, "styles": "glass_card", "pad_all": 36,
                     "scrollbar_mode": "OFF", "scrollable": False,
                     "widgets": [
                         {"obj": {"styles": "circle_chip", "bg_color": Raw(ACCENT["light"]), "bg_opa": "COVER",
                                  "text_color": Raw(C_ON_TEXT), "align": "TOP_LEFT", "clickable": False,
                                  "widgets": [{"label": {"text": glyph("lightbulb"), "text_font": "icon_tile", "align": "CENTER"}}]}},
                         {"label": {"id": "dimmer_title", "text": "", "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0}},
                         {"label": {"id": "dimmer_sub", "text": "", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                    "align": "TOP_LEFT", "x": 82, "y": 40}},
                         {"label": {"id": "dimmer_value", "text": "", "text_font": "font_xl", "align": "TOP_RIGHT", "y": -6}},
                         {"slider": {"id": "dimmer_slider", "align": "TOP_MID", "y": 108, "width": Raw("100%"), "height": 84,
                                     "min_value": 1, "max_value": 100, "radius": 42,
                                     "bg_color": Raw("0xFFFFFF"), "bg_opa": "10%", "border_color": Raw("0xFFFFFF"),
                                     "border_opa": "14%", "border_width": 2,
                                     "indicator": {"bg_opa": "COVER", "radius": 42,
                                                   **({"bg_grad": "g_amber"} if full_fx else {"bg_color": Raw("0xFBBF24")})},
                                     "knob": {"bg_opa": "TRANSP", "shadow_width": 0},
                                     "on_value": [{"lvgl.label.update": {"id": "dimmer_value", "text": Lambda("return str_sprintf(\"%d%%\", (int) x);")}}],
                                     "on_release": [ha_action("light.turn_on", {
                                         "entity_id": Lambda("return id(dim_entity);"),
                                         "brightness_pct": Lambda("return (int) x;")})]}},
                         {"obj": {"align": "BOTTOM_LEFT", "width": Raw("100%"), "height": 64, "bg_opa": "TRANSP",
                                  "border_width": 0, "pad_all": 0, "scrollable": False,
                                  "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                             "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 14},
                                  "widgets": presets + [
                                      {"obj": {"flex_grow": 1, "height": 10, "bg_opa": "TRANSP", "border_width": 0, "clickable": False}},
                                      glass_btn("dim_off", [{"label": {"text": glyph("lightbulb-off-outline"), "text_font": "icon_chip"}},
                                                            {"label": {"text": "Off", "text_font": "font_chip"}}],
                                                [ha_action("light.turn_off", {"entity_id": Lambda("return id(dim_entity);")}),
                                                 {"lvgl.widget.hide": "dimmer"}], 150, 64),
                                      glass_btn("dim_close", [{"label": {"text": glyph("close"), "text_font": "icon_chip"}}],
                                                [{"lvgl.widget.hide": "dimmer"}], 64, 64)]}},
                     ]}}]}},
        *([timer_popup()] if timer_tile else []),
        *([climate_popup()] if climate_tiles else []),
        *([vol_popup(), pc_popup()] if pc_dynamic else []),
        *([jm_popup()] if jobmail_on else []),
        shade(),
        *([sb_popup()] if pc_dynamic else []),
        *([ivp_popup(), ivr_popup()] if jobmail_on else []),
        # Screen panel: brightness + when to dim / turn off (saved across reboots)
        {"obj": {"id": "screen_panel", "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"), "bg_color": Raw("0x050812"),
                 "bg_opa": "55%", "border_width": 0, "radius": 0, "scrollbar_mode": "OFF", "scrollable": False,
                 "on_click": [{"lvgl.widget.hide": "screen_panel"}],
                 "widgets": [{"obj": {
                     "align": "CENTER", "width": 880, "height": 680, "styles": "glass_card", "pad_all": 36,
                     "scrollbar_mode": "OFF", "scrollable": False,
                     "widgets": [
                         {"obj": {"styles": "circle_chip", "bg_color": Raw("0xFDE68A"), "bg_opa": "COVER",
                                  "text_color": Raw(C_ON_TEXT), "align": "TOP_LEFT", "clickable": False,
                                  "widgets": [{"label": {"text": glyph("brightness-6"), "text_font": "icon_tile", "align": "CENTER"}}]}},
                         {"label": {"text": "Screen", "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0}},
                         {"label": {"text": "Brightness and sleep", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                    "align": "TOP_LEFT", "x": 82, "y": 40}},
                         {"label": {"id": "scr_value", "text": "", "text_font": "font_xl", "align": "TOP_RIGHT", "y": -6}},
                         {"slider": {"id": "scr_slider", "align": "TOP_MID", "y": 100, "width": Raw("100%"), "height": 72,
                                     "min_value": 5, "max_value": 100, "radius": 36,
                                     "bg_color": Raw("0xFFFFFF"), "bg_opa": "10%", "border_color": Raw("0xFFFFFF"),
                                     "border_opa": "14%", "border_width": 2,
                                     "indicator": {"bg_opa": "COVER", "radius": 36,
                                                   **({"bg_grad": "g_amber"} if full_fx else {"bg_color": Raw("0xFBBF24")})},
                                     "knob": {"bg_opa": "TRANSP", "shadow_width": 0},
                                     "on_value": [{"lambda": "id(screen_bri) = (int) x;"},
                                                  {"lvgl.label.update": {"id": "scr_value", "text": Lambda("return str_sprintf(\"%d%%\", (int) x);")}},
                                                  {"light.turn_on": {"id": "backlight", "transition_length": "0s",
                                                                     "brightness": Lambda("return x / 100.0f;")}}],
                                     "on_release": [{"script.execute": "screen_labels"}]}},
                         {"label": {"text": "Dim when idle", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                    "align": "TOP_LEFT", "y": 196}},
                         {"obj": {"align": "TOP_LEFT", "y": 222, "width": Raw("100%"), "height": 58, "bg_opa": "TRANSP",
                                  "border_width": 0, "pad_all": 0, "scrollable": False,
                                  "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                             "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 12},
                                  "widgets": [glass_btn(f"dim_opt_{v}", [{"label": {"text": t, "text_font": "font_chip"}}],
                                                        [{"lambda": f"id(dim_after) = {v};"}, {"script.execute": "screen_labels"}],
                                                        190, 58, checked={"bg_color": Raw(C_TEAL), "bg_opa": "COVER",
                                                                          "text_color": Raw("0x06201C"), "border_opa": "0%"})
                                              for v, t in [(0, 'Never'), (60, '1 min'), (300, '5 min'), (900, '15 min')]],
                                  }},
                         {"label": {"text": "Turn off when idle", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                    "align": "TOP_LEFT", "y": 300}},
                         {"obj": {"align": "TOP_LEFT", "y": 326, "width": Raw("100%"), "height": 58, "bg_opa": "TRANSP",
                                  "border_width": 0, "pad_all": 0, "scrollable": False,
                                  "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                             "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 12},
                                  "widgets": [glass_btn(f"off_opt_{v}", [{"label": {"text": t, "text_font": "font_chip"}}],
                                                        [{"lambda": f"id(off_after) = {v};"}, {"script.execute": "screen_labels"}],
                                                        190, 58, checked={"bg_color": Raw(C_TEAL), "bg_opa": "COVER",
                                                                          "text_color": Raw("0x06201C"), "border_opa": "0%"})
                                              for v, t in [(0, 'Never'), (600, '10 min'), (1800, '30 min'), (3600, '1 hour')]],
                                  }},
                         {"label": {"text": "Clock screensaver after", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                    "align": "TOP_LEFT", "y": 404}},
                         {"obj": {"align": "TOP_LEFT", "y": 430, "width": Raw("100%"), "height": 58, "bg_opa": "TRANSP",
                                  "border_width": 0, "pad_all": 0, "scrollable": False,
                                  "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                             "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 12},
                                  "widgets": [glass_btn(f"clk_opt_{v}", [{"label": {"text": t, "text_font": "font_chip"}}],
                                                        [{"lambda": f"id(clock_after) = {v};"}, {"script.execute": "screen_labels"}],
                                                        190, 58, checked={"bg_color": Raw(C_TEAL), "bg_opa": "COVER",
                                                                          "text_color": Raw("0x06201C"), "border_opa": "0%"})
                                              for v, t in [(0, 'Never'), (60, '1 min'), (300, '5 min'), (900, '15 min')]],
                                  }},
                         {"label": {"text": "Wake the screensaver by", "text_font": "font_sm", "text_color": Raw(C_MUTED),
                                    "align": "TOP_LEFT", "y": 508}},
                         {"obj": {"align": "TOP_LEFT", "y": 534, "width": Raw("100%"), "height": 58, "bg_opa": "TRANSP",
                                  "border_width": 0, "pad_all": 0, "scrollable": False,
                                  "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "START",
                                             "flex_align_cross": "CENTER", "flex_align_track": "CENTER", "pad_column": 12},
                                  "widgets": [glass_btn(f"wake_opt_{v}", [{"label": {"text": t, "text_font": "font_chip"}}],
                                                        [{"lambda": f"id(clock_wake) = {v};"}, {"script.execute": "screen_labels"}],
                                                        190, 58, checked={"bg_color": Raw(C_TEAL), "bg_opa": "COVER",
                                                                          "text_color": Raw("0x06201C"), "border_opa": "0%"})
                                              for v, t in [(0, 'Tap'), (1, 'Double tap'), (2, 'Hold'), (3, 'Swipe up')]],
                                  }},
                     ]}}]}},
        # Wi-Fi setup (tap the Wi-Fi pill; opens by itself if there's no Wi-Fi at boot)
        {"obj": {"id": "wifi_setup", "hidden": True, "text_color": Raw(C_TEXT), "width": Raw("100%"), "height": Raw("100%"), "bg_color": Raw("0x080B18"),
                 "bg_opa": "96%", "border_width": 0, "radius": 0, "pad_all": 0, "scrollbar_mode": "OFF", "scrollable": False,
                 "widgets": [
                     {"label": {"text": glyph("wifi"), "text_font": "icon_md", "text_color": Raw("0x5EEAD4"),
                                "align": "TOP_LEFT", "x": 36, "y": 30}},
                     {"label": {"text": "Wi-Fi", "text_font": "font_lg", "align": "TOP_LEFT", "x": 92, "y": 32}},
                     {"label": {"id": "ws_status", "text": "", "styles": "badge_style", "align": "TOP_LEFT", "x": 190, "y": 40}},
                     # status card (shown when connected)
                     {"obj": {"id": "ws_info", "align": "CENTER", "y": 20, "width": 760, "height": 440, "styles": "glass_card",
                              "pad_all": 36, "scrollable": False, "scrollbar_mode": "OFF",
                              "widgets": [
                                  {"obj": {"styles": "circle_chip", "bg_color": Raw(C_TEAL), "bg_opa": "COVER",
                                           "text_color": Raw(C_ON_TEXT), "align": "TOP_LEFT", "clickable": False,
                                           "widgets": [{"label": {"text": glyph("wifi"), "text_font": "icon_tile", "align": "CENTER"}}]}},
                                  {"label": {"id": "wsi_ssid", "text": "", "text_font": "font_lg", "align": "TOP_LEFT", "x": 82, "y": 0,
                                             "width": 560, "long_mode": "DOT"}},
                                  {"label": {"text": "Connected", "text_font": "font_sm", "text_color": Raw("0x5EEAD4"),
                                             "align": "TOP_LEFT", "x": 82, "y": 40}},
                                  {"label": {"text": "IP address", "text_font": "font_sm", "text_color": Raw(C_MUTED), "x": 0, "y": 110}},
                                  {"label": {"id": "wsi_ip", "text": "", "text_font": "font_md", "x": 0, "y": 136}},
                                  {"label": {"text": "Signal", "text_font": "font_sm", "text_color": Raw(C_MUTED), "x": 360, "y": 110}},
                                  {"label": {"id": "wsi_rssi", "text": "", "text_font": "font_md", "x": 360, "y": 136}},
                                  {"label": {"text": "Panel address", "text_font": "font_sm", "text_color": Raw(C_MUTED), "x": 0, "y": 196}},
                                  {"label": {"text": "${name}.local", "text_font": "font_md", "x": 0, "y": 222}},
                                  {"obj": {"align": "BOTTOM_LEFT", "width": Raw("100%"), "height": 64, "bg_opa": "TRANSP",
                                           "border_width": 0, "pad_all": 0, "scrollable": False,
                                           "layout": {"type": "FLEX", "flex_flow": "ROW", "flex_align_main": "SPACE_BETWEEN",
                                                      "flex_align_cross": "CENTER", "flex_align_track": "CENTER"},
                                           "widgets": [
                                               glass_btn("wsi_change", [{"label": {"text": glyph("swap-horizontal"), "text_font": "icon_chip"}},
                                                                        {"label": {"text": "Change network", "text_font": "font_chip"}}],
                                                         [{"script.execute": "wifi_show_form"}], 300, 64),
                                               {"button": {"id": "wsi_done", "width": 200, "height": 64, "bg_color": Raw(C_TEAL),
                                                           "bg_opa": "COVER", "radius": 22, "shadow_width": 0, "border_width": 0,
                                                           "text_color": Raw("0x06201C"),
                                                           "widgets": [{"label": {"text": "Done", "text_font": "font_md", "align": "CENTER"}}],
                                                           "on_click": [{"lvgl.widget.hide": "wifi_setup"}]}}]}},
                              ]}},
                     # change-network form (shown when not connected, or after "Change network")
                     {"obj": {"id": "ws_form", "hidden": True, "clickable": False, "x": 0, "y": 0, "width": Raw("100%"), "height": Raw("100%"), "bg_opa": "TRANSP",
                              "border_width": 0, "radius": 0, "pad_all": 0, "scrollable": False, "scrollbar_mode": "OFF",
                              "widgets": [
                              {"label": {"text": "Network", "text_font": "font_sm", "text_color": Raw(C_MUTED), "x": 36, "y": 112}},
                              {"dropdown": {"id": "ws_list", "x": 36, "y": 140, "width": 520, "height": 64, "text_font": "montserrat_24",
                                            "options": ["Scanning..."], **{k: v for k, v in field.items() if k != "focused"},
                                            "dropdown_list": {"text_font": "montserrat_24", "bg_color": Raw(C_TILE),
                                                              "text_color": Raw(C_TEXT), "max_height": 300, "radius": 18,
                                                              "border_color": Raw("0xFFFFFF"), "border_opa": "16%"},
                                            "on_change": [{"lambda": 'char b[80]; lv_dropdown_get_selected_str(id(ws_list)->obj, b, sizeof(b));\n'
                                                                     'if (strcmp(b, "Scanning...") != 0) lv_textarea_set_text(id(ws_ssid), b);'}]}},
                              {"label": {"text": "Network name", "text_font": "font_sm", "text_color": Raw(C_MUTED), "x": 580, "y": 112}},
                              {"textarea": {"id": "ws_ssid", "x": 580, "y": 140, "width": 664, "height": 64, "one_line": True,
                                            "text_font": "montserrat_24", "placeholder_text": "or type it", "max_length": 32, **field,
                                            "on_click": [{"lambda": focus_ssid}], "on_focus": [{"lambda": focus_ssid}]}},
                              {"label": {"text": "Password", "text_font": "font_sm", "text_color": Raw(C_MUTED), "x": 36, "y": 222}},
                              {"textarea": {"id": "ws_pass", "x": 36, "y": 250, "width": 900, "height": 64, "one_line": True,
                                            "password_mode": True, "text_font": "montserrat_24", "max_length": 64, **field,
                                            "on_click": [{"lambda": focus_pass}], "on_focus": [{"lambda": focus_pass}]}},
                              {"button": {"id": "ws_connect", "x": 956, "y": 250, "width": 288, "height": 64,
                                          "bg_color": Raw(C_TEAL), "bg_opa": "COVER", "radius": 22, "shadow_width": 0,
                                          "border_width": 0, "text_color": Raw("0x06201C"),
                                          "widgets": [{"label": {"text": "Connect", "text_font": "font_md", "align": "CENTER"}}],
                                          "on_click": [{"script.execute": "wifi_setup_connect"}]}},
                              {"label": {"id": "ws_chip", "text": "", "text_font": "font_xs", "text_color": Raw(C_MUTED),
                                         "x": 36, "y": 330}},
                              {"button": {"id": "ws_c6", "x": 1004, "y": 322, "width": 240, "height": 40, "styles": "glass_btn",
                                          "widgets": [{"label": {"text": "Update Wi-Fi chip", "text_font": "font_xs", "align": "CENTER"}}],
                                          "on_click": [
                                              {"lvgl.label.update": {"id": "ws_chip", "text": "Updating Wi-Fi chip - don't unplug (about 1 min)..."}},
                                              {"update.perform": {"id": "c6_update"}}]}},
                              {"keyboard": {"id": "ws_kb", "hidden": True, "textarea": "ws_pass", "align": "BOTTOM_MID", "width": Raw("100%"),
                                            "height": 400, "text_font": "montserrat_28", "bg_color": Raw("0x0A0E1C"), "bg_opa": "COVER",
                                            "border_width": 0, "pad_all": 14,
                                            "items": {"bg_color": Raw("0xFFFFFF"), "bg_opa": "12%", "text_color": Raw(C_TEXT),
                                                      "radius": 16, "border_width": 0, "shadow_width": 0,
                                                      "pressed": {"bg_opa": "30%"}},
                                            "on_ready": [{"script.execute": "wifi_setup_connect"}],
                                            "on_cancel": [{"lvgl.widget.hide": "wifi_setup"}]}},
                              ]}},
                     glass_btn("ws_home", [{"label": {"text": glyph("home"), "text_font": "icon_chip"}},
                                           {"label": {"text": "Home", "text_font": "font_chip"}}],
                               [{"script.execute": "go_home"}], 150, 64, align="TOP_RIGHT", x=-116, y=26),
                     glass_btn("ws_close", [{"label": {"text": glyph("close"), "text_font": "icon_chip"}}],
                               [{"lvgl.widget.hide": "wifi_setup"}], 64, 64, align="TOP_RIGHT", x=-36, y=26),
                 ]}},
    ]}

    # ------------------------------------------------------------------ fonts
    try:
        import esphome_glyphsets
        latin = {chr(u) for u in esphome_glyphsets.unicodes_per_glyphset("GF_Latin_Core")}
    except ImportError:
        latin = {chr(u) for u in range(0x20, 0x7F)}
    hebrew = {chr(c) for c in range(0x05D0, 0x05EB)} | {"\u05BE", "\u05F3", "\u05F4", "\u00B0"}
    extra_glyphs = "".join(sorted((text_chars | hebrew) - latin - {" "}))

    he_fallback = font_family.lower() != "heebo"     # Heebo has Hebrew itself; other fonts borrow it from Heebo
    he_fonts, mono_family = [], cfg.get("font_mono")

    def fsrc(family, weight):
        local = HERE / "fonts" / f"{family.replace(' ', '')}_{ {400: '400Regular', 500: '500Medium', 600: '600SemiBold'}[weight]}.ttf"
        if not local.exists():
            local = HERE / "fonts" / f"{family}_{ {400: '400Regular', 500: '500Medium', 600: '600SemiBold'}[weight]}.ttf"
        return f"fonts/{local.name}" if local.exists() else {"type": "gfonts", "family": family, "weight": weight}

    def tfont(fid, size, weight=400, family=None):
        family = family or font_family
        if not he_fallback and family == font_family:
            return {"file": fsrc(family, weight), "id": fid, "size": size,
                    "bpp": 4, "glyphsets": ["GF_Latin_Core"], "glyphs": [extra_glyphs]}
        he_fonts.append((fid, f"{fid}_he"))
        he = "".join(sorted(c for c in extra_glyphs if "\u0590" <= c <= "\u05FF"))
        fonts_he.append({"file": fsrc("Heebo", weight), "id": f"{fid}_he", "size": size, "bpp": 4, "glyphs": [he]})
        return {"file": fsrc(family, weight), "id": fid, "size": size, "bpp": 4, "glyphsets": ["GF_Latin_Core"],
                **({"glyphs": [g]} if (g := "".join(c for c in extra_glyphs if not "\u0590" <= c <= "\u05FF")) else {})}

    fonts_he = []

    def ifont(fid, size):
        src = "fonts/materialdesignicons-webfont.ttf" if (HERE / "fonts/materialdesignicons-webfont.ttf").exists() else MDI_TTF_URL
        return {"file": src, "id": fid, "size": size, "bpp": 4,
                "glyphs": ["".join(sorted(icon_glyphs))]}

    fonts = [tfont("font_xs", 16), tfont("font_sm", 18), tfont("font_chip", 20, 500), tfont("font_greet", 22, 500),
             tfont("font_md", 24, 500), tfont("font_lg", 30, 600), tfont("font_xl", 52, 600), tfont("font_clock", 56, 600, mono_family),
             ifont("icon_chip", 28), ifont("icon_nav", 30), ifont("icon_tile", 36), ifont("icon_md", 40),
             ifont("icon_lg", 72)] + ([tfont("font_title", 40, 600)] if music_on else []) +             ([ifont("icon_xl", 52)] if pc_dynamic else [])   # "Large" icons on PC tiles
    if desk:                        # mockup text sizes
        fonts.append({"file": fsrc(mono_family or font_family, 600), "id": "ds_digits", "size": 78,
                      "bpp": 4, "glyphs": ["0123456789:-"]})
        fonts += [tfont("font_tile", 16, 500), tfont("font_t14", 14), tfont("font_clk", 46, 600, mono_family), ifont("icon_s", 20)]
    fonts += fonts_he
    fonts.append({"file": fsrc(mono_family or font_family, 600), "id": "font_huge", "size": 148 if buddy else 190, "bpp": 4, "glyphs": ["0123456789:"]})
    if pc_dynamic and (HERE / "fonts/SimpleIcons.ttf").exists():
        brand_glyphs = ["".join(sorted(chr(int(cp, 16)) for cp in BRAND_ICONS.values()))]
        # three sizes for the editor's Icons: Small / Medium / Large
        for fid, size in (("icon_brand_s", 26), ("icon_brand", 34), ("icon_brand_l", 40 if desk else 48)):
            fonts.append({"file": "fonts/SimpleIcons.ttf", "id": fid, "size": size, "bpp": 4, "glyphs": brand_glyphs})

    net = {"dispatch": ""}

    def pc_scripts():
        base = ""   # deck_net_send() prepends the PC address, which discovery can change at runtime
        arr = lambda suf: "{" + ", ".join(f"id(pcs_{i}{suf})" for i in range(PC_SLOTS)) + "}"
        decl = (f"lv_obj_t *btn[{PC_SLOTS}] = {arr('')}; lv_obj_t *chip[{PC_SLOTS}] = {arr('_chip')};\n"
                f"lv_obj_t *ic[{PC_SLOTS}] = {arr('_icon')}; lv_obj_t *nm[{PC_SLOTS}] = {arr('_name')};\n"
                f"lv_obj_t *sb[{PC_SLOTS}] = {arr('_sub')}; lv_obj_t *bar[{PC_SLOTS}] = {arr('_bar')};\n"
                f"lv_obj_t *dt[{PC_SLOTS}] = {arr('_dot')};\n")
        # Music screen: playlist tiles ("pl", sent with the layout) + now playing ("np", sent when it changes)
        mpl = lambda suf: "{" + ", ".join(f"id(mpl_{k}{suf})" for k in range(6)) + "}"
        brand_sw = ("      lv_obj_set_style_text_font(pi[i], (o[\"f\"] | 0) ? id(icon_brand) : id(icon_tile), 0);\n"
                    if (HERE / "fonts/SimpleIcons.ttf").exists() else "")
        apply_music = (
            "JsonArray pl = doc[\"pl\"].as<JsonArray>();\n"
            "if (!pl.isNull()) {\n"
            f"  lv_obj_t *pb[6] = {mpl('')}; lv_obj_t *pi[6] = {mpl('_icon')};\n"
            f"  lv_obj_t *pn[6] = {mpl('_name')}; lv_obj_t *ps[6] = {mpl('_sub')};\n"
            "  for (int i = 0; i < 6; i++) {\n"
            "    if (i < (int) pl.size()) {\n"
            "      JsonObject o = pl[i].as<JsonObject>();\n"
            "      lv_label_set_text(pn[i], o[\"n\"] | \"\"); lv_label_set_text(ps[i], o[\"s\"] | \"\");\n"
            "      lv_label_set_text(pi[i], o[\"g\"] | \"\");\n"
            "      { const char *k = o[\"k\"] | \"\"; if (k[0] == '#') lv_obj_set_style_text_color(pi[i], deck_icon_color(k), 0); }\n"
            + brand_sw +
            "      lv_obj_set_hidden(pb[i], false);\n"
            "    } else lv_obj_set_hidden(pb[i], true);\n"
            "  }\n"
            "  lv_obj_set_hidden(id(mpl_hint), pl.size() > 0);\n"
            "}\n"
            "JsonObject np = doc[\"np\"].as<JsonObject>();\n"
            "if (!np.isNull()) {\n"
            "  // biggest font that fits on ONE line, then lock the label to that one line (still too long -> ends in ...)\n"
            "  auto fit = [](lv_obj_t *l, const std::string &s, std::initializer_list<const lv_font_t *> fs) {\n"
            "    lv_label_set_text(l, s.c_str());\n"
            "    for (const lv_font_t *f : fs) {\n"
            "      lv_obj_set_style_text_font(l, f, 0);\n"
            "      lv_obj_set_size(l, LV_SIZE_CONTENT, LV_SIZE_CONTENT);\n"
            "      lv_obj_update_layout(l);\n"
            "      if (lv_obj_get_width(l) <= 588) break;\n"
            "    }\n"
            "    lv_obj_set_size(l, 588, lv_obj_get_height(l));\n"
            "  };\n"
            "  auto fit_title = [&](const std::string &s) { fit(id(mu_title), s, {id(font_title)->get_lv_font(), id(font_lg)->get_lv_font(), id(font_md)->get_lv_font()}); };\n"
            "  auto fit_artist = [&](const std::string &s) { fit(id(mu_artist), s, {id(font_md)->get_lv_font(), id(font_sm)->get_lv_font()}); };\n"
            "  std::string st = np[\"s\"] | \"none\";\n"
            "  bool playing = st == \"playing\";\n"
            "  if (st == \"none\") {\n"
            "    fit_title(\"Nothing playing\");\n"
            "    fit_artist(\"Start a song in YouTube Music on the PC\");\n"
            "    lv_label_set_text(id(mu_src), \"Idle\");\n"
            "  } else {\n"
            "    fit_title(deck_bidi(std::string(np[\"t\"] | \"\")));\n"
            "    fit_artist(deck_bidi(std::string(np[\"a\"] | \"\")));\n"
            "    lv_label_set_text(id(mu_src), ((playing ? std::string(\"Playing on PC \\u00B7 \") : std::string(\"Paused \\u00B7 \")) + (np[\"app\"] | \"\")).c_str());\n"
            "  }\n"
            "  lv_obj_align_to(id(mu_artist), id(mu_title), LV_ALIGN_OUT_BOTTOM_LEFT, 0, 4);   // artist sits right under the title\n"
            "  lv_obj_set_style_bg_color(id(mu_dot), lv_color_hex(playing ? 0x34D399 : 0x9AA3B2), 0);\n"
            f"  lv_label_set_text(id(mu_play_lbl), playing ? {cstr(glyph('pause'))} : {cstr(glyph('play'))});\n"
            "  int vol = np[\"vol\"] | -1;\n"
            "  if (vol >= 0 && !(lv_obj_get_state(id(mu_vol)) & LV_STATE_PRESSED)) lv_slider_set_value(id(mu_vol), vol, LV_ANIM_OFF);\n"
            "}\n") if music_on else ""
        # PC widgets: stats ("st") and now playing ("np") from the agent's /layout response; HA values come from
        # the 3s interval (the panel's own Home Assistant sensors)
        # PC volume (popup slider + "Volume" tile) from `npw`: /layout replies and the agent's instant UDP push
        vol_vals = (' {\n  int pv = npw["vol"] | -1, pm = npw["mu"] | -1;\n  if (pv >= 0 && millis() - id(pc_vol_t) > 2500) {\n   id(pc_vol) = pv; if (pm >= 0) id(pc_vmute) = pm;\n   if (!lv_obj_has_flag(id(vol_panel), LV_OBJ_FLAG_HIDDEN) && !(lv_obj_get_state(id(vol_slider)) & LV_STATE_PRESSED)) {\n    lv_slider_set_value(id(vol_slider), pv, LV_ANIM_OFF);\n    lv_label_set_text(id(vol_value), str_sprintf("%d%%", pv).c_str());\n    lv_obj_set_state(id(vol_mute), LV_STATE_CHECKED, id(pc_vmute));\n   }\n  }\n  if (id(pc_vol) >= 0) {\n   std::string vs = id(pc_vmute) ? std::string("muted") : str_sprintf("%d%%", id(pc_vol));\n   for (int i = 0; i < ' + str(PC_SLOTS) + '; i++) if (id(pc_vpop)[i] == 1) {   // "Volume 60%" in the name line (the sub line overlaps on short tiles)\n    deck_set_text(nm[i], id(pc_went)[i] + " " + vs);\n    deck_set_text(ic[i], id(pc_vmute) ? ' + cstr(glyph("volume-off")) + ' : ' + cstr(glyph("volume-high")) + ');\n   }\n  }\n }\n')
        widget_vals = (
            "{\n"
            " JsonObject st = doc[\"st\"].as<JsonObject>();\n"
            " JsonObject npw = doc[\"np\"].as<JsonObject>();\n"
            + vol_vals +
            f" for (int i = 0; i < {PC_SLOTS}; i++) {{\n"
            "  int w = id(pc_wtype)[i]; if (w != 1 && w != 2) continue;\n"
            "  bool wide = id(pc_wspan)[i] == 2; int vw = id(pc_wvw)[i];\n"
            "  std::string v, c;\n"
            "  if (w == 1) {\n"
            "    if (st.isNull()) continue;\n"
            "    int cu = st[\"c\"] | -1, ra = st[\"r\"] | -1, gp = st[\"g\"] | -1, gt = st[\"t\"] | -1;\n"
            "    auto pct = [](int x) { return x < 0 ? std::string(\"--\") : str_sprintf(\"%d%%\", x); };\n"
            "    if (wide) {\n"
            "      v = \"CPU \" + pct(cu) + \"  \\u00B7  RAM \" + pct(ra);\n"
            "      c = \"GPU \" + pct(gp) + (gt >= 0 ? str_sprintf(\"  \\u00B7  %d\\u00B0C\", gt) : std::string());\n"
            "    } else { v = \"CPU \" + pct(cu); c = \"RAM \" + pct(ra); }\n"
            "  } else {\n"
            "    if (npw.isNull()) continue;\n"
            "    std::string s = npw[\"s\"] | \"none\"; bool on = s == \"playing\";\n"
            "    std::string ti = deck_bidi(std::string(npw[\"t\"] | \"\")), ar = deck_bidi(std::string(npw[\"a\"] | \"\"));\n"
            "    if (s == \"none\" || ti.empty()) { v = wide ? \"Nothing playing\" : \"Idle\"; c = \"Music\"; }\n"
            "    else if (wide) { v = ti; c = ar; }\n"
            "    else { v = on ? \"Playing\" : \"Paused\"; c = ti; }\n"
            f"    deck_set_text(ic[i], on ? {cstr(glyph('pause'))} : {cstr(glyph('play'))});\n"
            "  }\n"
            "  if (wide) deck_fit(nm[i], v, vw, {id(font_lg)->get_lv_font(), id(font_md)->get_lv_font(), id(font_sm)->get_lv_font()});\n"
            "  else deck_fit(nm[i], v, vw, {id(font_md)->get_lv_font(), id(font_sm)->get_lv_font()});\n"
            "  deck_set_text(sb[i], c);\n"
            " }\n"
            "}\n")
        jm_vals = (
            "{\n"
            " JsonObject jm = doc[\"jm\"].as<JsonObject>();\n"
            " if (!jm.isNull()) {\n"
            "  int n = jm[\"n\"] | 0, t = jm[\"t\"] | 0;\n"
            "  if (!lv_obj_has_flag(id(jm_panel), LV_OBJ_FLAG_HIDDEN)) n = 0;   // looking at it right now\n"
            "  lv_obj_set_hidden(id(jm_badge), n <= 0);\n"
            "  deck_set_text(id(jm_badge_lbl), n > 99 ? std::string(\"99+\") : str_sprintf(\"%d\", n));\n"
            "  std::string e = jm[\"e\"] | \"\";\n"
            "  int nn = jm[\"n\"] | 0;\n"
            "  deck_set_text(id(jm_sub), !e.empty() ? e : nn > 0 ? str_sprintf(\"%d new since you last looked \\u00B7 %d tracked\", nn, t)\n"
            "                                                    : str_sprintf(\"Nothing new \\u00B7 %d tracked\", t));\n"
            "  std::string iv = jm[\"iv\"] | \"\";\n"
            "  lv_obj_set_hidden(id(jm_iv), iv.empty());\n"
            "  deck_set_text(id(jm_iv_lbl), deck_bidi_head(iv));\n"
            "  int y0 = iv.empty() ? 92 : 168;\n"
            "  JsonArray r = jm[\"r\"].as<JsonArray>();\n"
            f"  lv_obj_t *row[{JM_ROWS}] = {{{', '.join(f'id(jm_r{k})' for k in range(JM_ROWS))}}};\n"
            f"  lv_obj_t *dot[{JM_ROWS}] = {{{', '.join(f'id(jm_r{k}_dot)' for k in range(JM_ROWS))}}};\n"
            f"  lv_obj_t *co[{JM_ROWS}] = {{{', '.join(f'id(jm_r{k}_co)' for k in range(JM_ROWS))}}};\n"
            f"  lv_obj_t *ro[{JM_ROWS}] = {{{', '.join(f'id(jm_r{k}_ro)' for k in range(JM_ROWS))}}};\n"
            f"  lv_obj_t *cat[{JM_ROWS}] = {{{', '.join(f'id(jm_r{k}_cat)' for k in range(JM_ROWS))}}};\n"
            f"  lv_obj_t *cl[{JM_ROWS}] = {{{', '.join(f'id(jm_r{k}_cl)' for k in range(JM_ROWS))}}};\n"
            f"  lv_obj_t *ag[{JM_ROWS}] = {{{', '.join(f'id(jm_r{k}_ag)' for k in range(JM_ROWS))}}};\n"
            "  static const char *cn[3] = {\"Interview\", \"Applied\", \"Declined\"};\n"
            "  static const uint32_t cb[3] = {0x34D399, 0xFBBF24, 0xF87171}, cf[3] = {0x06281E, 0x2A1E04, 0x2B0B0B};\n"
            f"  for (int k = 0; k < {JM_ROWS}; k++) {{\n"
            "    if (r.isNull() || k >= (int) r.size()) { lv_obj_set_hidden(row[k], true); continue; }\n"
            "    JsonArray x = r[k].as<JsonArray>();\n"
            "    int c = x[2] | 1; if (c < 0 || c > 2) c = 1;\n"
            "    deck_set_text(co[k], deck_bidi(std::string(x[0] | \"\")));\n"
            "    deck_set_text(ro[k], deck_bidi(std::string(x[1] | \"\")));\n"
            "    deck_set_text(cl[k], cn[c]);\n"
            "    lv_obj_set_style_bg_color(cat[k], lv_color_hex(cb[c]), 0);\n"
            "    lv_obj_set_style_text_color(cl[k], lv_color_hex(cf[c]), 0);\n"
            "    deck_set_text(ag[k], std::string(x[3] | \"\"));\n"
            "    lv_obj_set_hidden(dot[k], !(x[4] | 0));\n"
            "    lv_obj_set_y(row[k], y0 + k * 62);\n"
            "    lv_obj_set_hidden(row[k], false);\n"
            "  }\n"
            "  lv_obj_set_hidden(id(jm_empty), !r.isNull() && r.size() > 0);\n"
            "  deck_set_text(id(jm_foot), std::string(jm[\"sy\"] | \"\"));\n"
            "  deck_set_text(id(jm_tot), std::string(jm[\"c\"] | \"\"));\n"
            + ("  {   // desk card: latest 3, new count, totals, next interview\n"
               + "".join(f"    lv_obj_t *{v}[{JC_ROWS}] = {{" + ", ".join(f"id(jc_r{k}{x})" for k in range(JC_ROWS)) + "};\n"
                         for v, x in (("jr", ""), ("jd", "_dot"), ("jco", "_co"), ("jro", "_ro"), ("jca", "_cat"), ("jcl", "_cl"))) +
               "    static const uint32_t jb[3] = {0x0F3D3A, 0x17324A, 0x3A1F28}, jf[3] = {0x5EEAD4, 0x93C5FD, 0xFCA5A5};\n"
               "    for (int k = 0; k < " + str(JC_ROWS) + "; k++) {\n"
               "      if (r.isNull() || k >= (int) r.size()) { lv_obj_set_hidden(jr[k], true); continue; }\n"
               "      JsonArray x = r[k].as<JsonArray>();\n"
               "      int c = x[2] | 1; if (c < 0 || c > 2) c = 1;\n"
               "      deck_set_text(jco[k], deck_bidi(std::string(x[0] | \"\")));\n"
               "      deck_set_text(jro[k], deck_bidi(std::string(x[1] | \"\")));\n"
               "      deck_set_text(jcl[k], cn[c]);\n"
               "      lv_obj_set_style_bg_color(jca[k], deck_hex565(jb[c]), 0);\n"
               "      lv_obj_set_style_text_color(jcl[k], lv_color_hex(jf[c]), 0);\n"
               "      lv_obj_set_style_bg_opa(jd[k], (x[4] | 0) ? LV_OPA_COVER : LV_OPA_TRANSP, 0);\n"
               "      lv_obj_set_hidden(jr[k], false);\n"
               "    }\n"
               "    lv_obj_set_hidden(id(jc_empty), !r.isNull() && r.size() > 0);\n"
               "    int nn2 = jm[\"n\"] | 0;\n"
               "    lv_obj_set_hidden(id(jc_badge), nn2 <= 0);\n"
               "    deck_set_text(id(jc_badge_lbl), str_sprintf(\"%d new\", nn2));\n"
               "    deck_set_text(id(jc_sync), !e.empty() ? e : std::string(jm[\"sy\"] | \"\"));\n"
               "    deck_set_text(id(jc_foot), std::string(jm[\"c\"] | \"\"));\n"
               "    deck_set_text(id(jc_iv), iv.empty() ? std::string() : \"Next interview: \" + deck_bidi_head(iv));\n"
               "  }\n" if desk else "") +
            " }\n"
            "}\n") if jobmail_on else ""
        widget_vals += (
            ("{ JsonObject jm2 = doc[\"jm\"].as<JsonObject>();\n"
             "  if (!jm2.isNull()) { id(iv_t) = jm2[\"ivt\"] | 0; id(iv_c) = deck_bidi(std::string(jm2[\"ivc\"] | \"\"));\n"
             "    id(iv_r) = std::string(jm2[\"ivr\"] | \"\"); id(iv_h) = std::string(jm2[\"ivh\"] | \"\"); id(iv_m) = (jm2[\"ivm\"] | 0) != 0; } }\n"
             if jobmail_on else "") +
            "{ JsonObject air = doc[\"air\"].as<JsonObject>();\n"
            "  if (!air.isNull()) {\n"
            "    bool on = (air[\"on\"] | 0) != 0;\n"
            "    if (on && !id(air_on)) { id(air_dismiss) = false; lv_obj_set_hidden(id(idle_clk), true); }\n"
            + ("    if (!on && id(air_on)) id(iv_after)->execute();   // a call just ended\n" if jobmail_on else "") +
            "    id(air_on) = on;\n"
            "    lv_obj_set_hidden(id(air_bar), !on || id(air_dismiss));\n"
            "    if (on) deck_set_text(id(air_app), std::string(air[\"app\"] | \"\") + ((air[\"cam\"] | 0) ? \" \\u00B7 camera\" : \"\")\n"
            "                                       + \" \\u00B7 since \" + std::string(air[\"t\"] | \"\"));\n"
            "    int mm = air[\"mm\"] | -1; if (mm >= 0) deck_set_text(id(air_mute_lbl), mm ? \"Unmute mic\" : \"Mute mic\");\n"
            "  }\n"
            "}\n"
            "{ JsonObject sbr = doc[\"sbr\"].as<JsonObject>();\n"
            "  if (!sbr.isNull()) {\n"
            "    bool r = (sbr[\"r\"] | 0) != 0, c = (sbr[\"c\"] | 0) != 0;\n"
            "    lv_obj_set_state(id(sb_route), LV_STATE_CHECKED, r);\n"
            "    int l = sbr[\"l\"] | -1;\n"
            "    if (l >= 0 && !(lv_obj_get_state(id(sb_local)) & LV_STATE_PRESSED)) {\n"
            "      lv_slider_set_value(id(sb_local), l, LV_ANIM_OFF); deck_set_text(id(sb_local_val), str_sprintf(\"%d%%\", l));\n"
            "    }\n"
            "    int g = sbr[\"g\"] | -1;\n"
            "    if (g >= 0 && !(lv_obj_get_state(id(sb_gain)) & LV_STATE_PRESSED)) {\n"
            "      lv_slider_set_value(id(sb_gain), g, LV_ANIM_OFF); deck_set_text(id(sb_gain_val), str_sprintf(\"%d%%\", g));\n"
            "    }\n"
            "    deck_set_text(id(sb_sub), !r ? \"Plays on the PC\" : c ? \"Plays on the PC and in Discord\"\n"
            "                                                     : \"Install VB-CABLE to play into Discord\");\n"
            "  }\n"
            "}\n"
            "{ JsonArray sb = doc[\"sb\"].as<JsonArray>();\n"
            "  if (!sb.isNull()) {\n"
            "    lv_obj_t *sbb[12] = {" + ", ".join(f"id(sb_{k})" for k in range(12)) + "};\n"
            "    lv_obj_t *sbi[12] = {" + ", ".join(f"id(sb_{k}_ic)" for k in range(12)) + "};\n"
            "    lv_obj_t *sbn[12] = {" + ", ".join(f"id(sb_{k}_n)" for k in range(12)) + "};\n"
            "    for (int k = 0; k < 12; k++) {\n"
            "      if (k >= (int) sb.size()) { lv_obj_set_hidden(sbb[k], true); continue; }\n"
            "      JsonObject o = sb[k].as<JsonObject>();\n"
            "      deck_set_text(sbi[k], std::string(o[\"g\"] | \"\")); deck_set_text(sbn[k], std::string(o[\"n\"] | \"\"));\n"
            "      { const char *c = o[\"k\"] | \"\"; if (c[0] == '#') lv_obj_set_style_text_color(sbi[k], deck_icon_color(c), 0); }\n"
            "      lv_obj_set_hidden(sbb[k], false);\n"
            "    }\n"
            "  }\n"
            "}\n") + jm_vals + (
            "if (doc[\"up\"] | 0) id(ota_show)->execute();   // deckgen.py flash is about to upload\n"
            + ("{ JsonObject hz = doc[\"hz\"].as<JsonObject>();   // desk buddy: mood, sentence, why\n"
               "  if (!hz.isNull()) {\n"
               "    id(hz_m) = hz[\"m\"] | 0; id(hz_v) = hz[\"v\"] | 0; id(hz_s) = std::string(hz[\"s\"] | \"\"); id(hz_w).clear();\n"
               "    for (JsonArray w : hz[\"w\"].as<JsonArray>()) {\n"
               "      id(hz_w).push_back(std::string(1, (char) ('0' + (w[0] | 0))));\n"
               "      id(hz_w).push_back(std::string(w[1] | \"\")); id(hz_w).push_back(std::string(w[2] | \"\"));\n"
               "    }\n"
               "    int tk = hz[\"tk\"] | 0;   // talking: 1 opening 2 listening 3 sending 4 done 5 didn't work\n"
               "    id(tk_n) = tk;   // the PC sends each state once: what comes too soon after a tap is used later (BUDDY_TICK)\n"
               "    if (tk != id(tk_s) && (millis() - id(tk_ms) > 2500 || (id(tk_s) == 1 && tk == 2))) { if (tk == 2) id(tk_ms) = millis() - 2501; id(tk_s) = tk; }\n"
               "    if (tk) id(tk_w) = hz[\"tw\"] | 0;   // 0 Claude 1 Home Assistant\n"
               "    id(tk_t) = std::string(hz[\"tt\"] | \"\"); id(tk_h) = std::string(hz[\"th\"] | \"\");\n"
               "    int k = hz[\"k\"] | 0;   // the PC starts speaking about a second from now\n"
               "    if (k != id(hz_k)) { id(hz_k) = k; uint32_t duration = hz[\"t\"] | 0;\n"
               "      id(hz_talk) = k > 0 && duration ? ((millis() + 450 + duration) | 1u) : 0; }\n"
               "    int g = hz[\"g\"] | 0;   // good morning: come forward now, once per greeting\n"
               "    if (g > 0 && g != id(hz_g)) { id(hz_g) = g; " + ("if (lv_obj_has_flag(id(ivp_panel), LV_OBJ_FLAG_HIDDEN)) " if jobmail_on else "") + "id(hz_greet)->execute(); }\n"
               "    else " + ("" if buddy_peek else "if (!lv_obj_has_flag(id(idle_clk), LV_OBJ_FLAG_HIDDEN)) ") + "id(hz_show)->execute();\n"
               "  } }\n" if buddy else "") +
            "{ JsonObject md = doc[\"md\"].as<JsonObject>();\n"
            "  if (!md.isNull()) {\n"
            "    int a = md[\"a\"] | 0; id(md_game) = a == 1; JsonArray mn = md[\"n\"].as<JsonArray>();\n"
            "    lv_obj_t *mb[3] = {id(md_0), id(md_1), id(md_2)}; lv_obj_t *ml[3] = {id(md_0_lbl), id(md_1_lbl), id(md_2_lbl)};\n"
            + ("    bool pin = (md[\"p\"] | 0) != 0; (void) ml;   // desk: Default / Work / Game\n"
               "    std::string name = (!mn.isNull() && a < (int) mn.size()) ? std::string(mn[a] | \"\") : std::string(a == 1 ? \"Game\" : \"Work\");\n"
               "    std::string w = md[\"w\"] | \"\"; if (w.rfind(\"auto: \", 0) == 0) w = w.substr(6);\n"
               "    lv_obj_set_state(mb[0], LV_STATE_CHECKED, !pin);\n"
               "    lv_obj_set_state(mb[1], LV_STATE_CHECKED, pin && a == 0);\n"
               "    lv_obj_set_state(mb[2], LV_STATE_CHECKED, pin && a == 1);\n"
               "    deck_set_text(id(md_why), pin ? name + \" pinned \\u00B7 tap Default for auto\"\n"
               "                                   : \"Everything \\u00B7 \" + name + \" first\" + (w.empty() ? std::string() : \" \\u00B7 \" + w));\n"
               if desk else
               "    for (int k = 0; k < 3; k++) {\n"
               "      lv_obj_set_state(mb[k], LV_STATE_CHECKED, k == a);\n"
               "      if (!mn.isNull() && k < (int) mn.size()) deck_set_text(ml[k], std::string(mn[k] | \"\"));\n"
               "    }\n"
               "    deck_set_text(id(md_why), std::string(md[\"w\"] | \"\"));\n") +
            "  }\n"
            "}\n")
        apply_layout = decl + (
            "if (response->status_code != 200) { deck_where = \"\"; return; }   // 204 = unchanged\n"
            "deck_where = \"apply_layout\";\n"
            "id(pc_fail) = 0;\n"
            "JsonDocument doc = json::parse_json(body);\n"
            "JsonArray t = doc[\"t\"].as<JsonArray>();\n"
            "id(pc_ver) = doc[\"v\"] | id(pc_ver);\n"
            "id(mu_ver) = doc[\"m\"] | id(mu_ver);\n"
            + (apply_music if music_on else "") +
            "if (!t.isNull()) {   // tiles/theme only come when the layout changed\n"
            "JsonObject th = doc[\"th\"].as<JsonObject>();\n"
            "if (!th.isNull()) {   // live theme from SmartDeck Editor\n"
            "  auto hx = [](const char *c) { return deck_hex565(strtoul(c + 1, nullptr, 16)); };\n"
            "  const char *bg = th[\"bg\"] | \"\"; const char *tl = th[\"tile\"] | \"\";\n"
            "  const char *bd = th[\"border\"] | \"\"; const char *cp = th[\"chip\"] | \"\";\n"
            "  if (bg[0] == '#') lv_obj_set_style_bg_color(id(page_main)->obj, hx(bg), 0);\n"
            "  if (tl[0] == '#') { for (lv_style_t *st : {id(glass_tile), id(glass_chip), id(glass_panel)}) lv_style_set_bg_color(st, hx(tl)); }\n"
            "  if (bd[0] == '#') { for (lv_style_t *st : {id(glass_chip), id(glass_panel)}) lv_style_set_border_color(st, hx(bd));\n"
            "    // buttons: theme border pushed 30% towards the text colour so the outline stands out (editor: .slot)\n"
            "    // \"tb\" = outline colour picked by hand in the editor, used as is\n"
            "    const char *tb = th[\"tb\"] | \"\";\n"
            "    lv_style_set_border_color(id(glass_tile), tb[0] == '#' ? hx(tb) : lv_color_mix(hx(th[\"text\"] | \"#F8FAFC\"), hx(bd), 77)); }\n"
            "  if (cp[0] == '#') lv_style_set_bg_color(id(circle_chip), hx(cp));\n"
            "  if (tl[0] == '#') lv_style_set_bg_color(id(glass_card), hx(tl));\n"
            "  if (bd[0] == '#') { lv_style_set_border_color(id(glass_card), hx(bd)); lv_style_set_border_opa(id(glass_card), LV_OPA_COVER); }\n"
            # text colours: light themes have dark text. Styles first, then every object's own colours (deck_set_ink)
            "  const char *tx = th[\"text\"] | \"#F8FAFC\"; const char *mu = th[\"muted\"] | \"#9AA3B2\";\n"
            "  const char *ac = th[\"accent\"] | \"\";   // futuristic themes: their own accent instead of teal\n"
            "  DeckInk ink{hx(tx), hx(mu), bg[0] == '#' ? hx(bg) : lv_color_hex(0x080B18),\n"
            "              strcmp(tx, \"#F8FAFC\") == 0 ? lv_color_hex(0xFFFFFF) : hx(tx),\n"
            "              ac[0] == '#' ? hx(ac) : lv_color_hex(0x5EEAD4), ac[0] == '#' ? hx(ac) : lv_color_hex(0x2DD4BF)};\n"
            "  for (lv_style_t *st : {id(glass_tile), id(glass_panel), id(glass_chip), id(glass_btn), id(glass_card), id(circle_chip), id(round_btn)})\n"
            "    lv_style_set_text_color(st, ink.text);\n"
            "  lv_style_set_text_color(id(nav_style), ink.muted); lv_style_set_text_color(id(badge_style), ink.muted);\n"
            "  for (lv_style_t *st : {id(glass_btn), id(round_btn), id(badge_style)}) lv_style_set_bg_color(st, ink.pill);\n"
            "  lv_style_set_border_color(id(glass_btn), ink.pill);\n"
            "  deck_set_ink(ink, {lv_obj_get_screen(id(page_main)->obj), lv_layer_top()});\n"
            + ("  for (uint32_t k = 0; cp[0] == '#' && k < lv_obj_get_child_count(id(desk_home_grid)); k++) {   // lit Home tiles\n"
               "    lv_obj_t *b = lv_obj_get_child(id(desk_home_grid), k);\n"
               "    if (lv_obj_get_child_count(b) < 3) continue;\n"
               "    lv_obj_set_style_bg_color(b, hx(cp), LV_STATE_CHECKED);\n"
               "    lv_obj_set_style_bg_color(lv_obj_get_child(b, 0), ink.acc2, LV_STATE_CHECKED);\n"
               "    lv_obj_set_style_text_color(lv_obj_get_child(b, 2), ink.acc2, LV_STATE_CHECKED);\n"
               "  }\n" if desk else "") +
            "  lv_obj_report_style_change(nullptr);\n"
            "}\n"
            # grid (cols x rows) + icon size from SmartDeck Editor: same maths as the editor preview
            "JsonObject gr = doc[\"gr\"].as<JsonObject>();\n"
            "int cols = gr[\"c\"] | 6, rows = gr[\"r\"] | 3, isz = gr[\"i\"] | 1;\n"
            "if (cols < 2 || cols > 8) cols = 6;\n"
            "if (rows < 1 || rows > 4) rows = 3;\n"
            "if (isz < 0 || isz > 2) isz = 1;\n"
            + (deck_designs.layout_code(jobmail_on, music_on, buddy_peek, orbit_art, JC_ROWS)
               if desk else "int gw = (1224 - (cols - 1) * 18) / cols, gh = (600 - (rows - 1) * 18) / rows;\n")
            + ("static const int CHIP[3] = {34, 42, 48};   // desk: just the icon, no circle\n" if desk else
               "static const int CHIP[3] = {60, 76, 100};\n") +
            "bool small_name = gh < 150 || gw < 170;   // short or narrow tiles: smaller name text\n"
            "int name_h = small_name ? 24 : 30;\n"
            "while (isz > 0 && (CHIP[isz] + 8 + name_h > gh - 36 || CHIP[isz] > gw - 40)) isz--;   // icons too big for the tile\n"
            + ("small_name = true; name_h = lv_font_get_line_height(id(font_tile)->get_lv_font());\n" if desk else "") +
            f"int cs = CHIP[isz], total = cs + {10 if desk else 8} + name_h;\n"
            "const lv_font_t *ifont = isz == 0 ? id(icon_chip)->get_lv_font() : isz == 1 ? id(icon_tile)->get_lv_font() : id("
            + ("icon_md" if desk else "icon_xl") + ")->get_lv_font();\n"
            + ("const lv_font_t *bfont = isz == 0 ? id(icon_brand_s)->get_lv_font() : isz == 1 ? id(icon_brand)->get_lv_font() : id(icon_brand_l)->get_lv_font();\n"
               if (HERE / "fonts/SimpleIcons.ttf").exists() else "")
            + ("const lv_font_t *nfont = id(font_tile)->get_lv_font();\n" if desk else
               "const lv_font_t *nfont = small_name ? id(font_sm)->get_lv_font() : id(font_md)->get_lv_font();\n") 
            + ("const lv_font_t *bf_s = id(icon_brand_s)->get_lv_font(), *bf_m = id(icon_brand)->get_lv_font();\n"
               if (HERE / "fonts/SimpleIcons.ttf").exists() else
               "const lv_font_t *bfont = ifont, *bf_s = id(icon_chip)->get_lv_font(), *bf_m = id(icon_tile)->get_lv_font();\n") +
            # place tiles like the flex wrap does: a 2-wide widget that doesn't fit the row starts the next one;
            # whatever lands below the last row is hidden (the editor marks those red)
            "int c0 = 0, r0 = 0;\n"
            f"for (int i = 0; i < {PC_SLOTS}; i++) {{\n"
            "  bool vis = false; int w = 0, sp = 1;\n"
            "  JsonObject o;\n"
            "  if (i < (int) t.size()) {\n"
            "    o = t[i].as<JsonObject>();\n"
            "    w = o[\"w\"] | 0; sp = w ? (int) (o[\"sp\"] | 1) : 1;\n"
            "    sp = std::max(1, std::min(sp, std::min(2, cols)));\n"
            "    if (c0 + sp > cols) { c0 = 0; r0++; }\n"
            "    vis = r0 < rows;\n"
            "    c0 += sp; if (c0 >= cols) { c0 = 0; r0++; }\n"
            "  }\n"
            "  id(pc_wtype)[i] = vis ? w : 0;\n"
            "  id(pc_vpop)[i] = vis && w == 0 ? ((int) (o[\"vp\"] | 0) ? 1 : (int) (o[\"sbp\"] | 0) ? 2 : 0) : 0;\n"
            "  if (id(pc_vpop)[i] == 1) id(pc_went)[i] = std::string(o[\"n\"] | \"Volume\");   // its name, for \"Volume 60%\"\n"
            "  if (!vis) { lv_obj_set_hidden(btn[i], true); continue; }\n"
            f"  int W = sp == 2 ? 2 * gw + {DESK_GAP if desk else 18} : gw;\n"
            "  bool brand = (o[\"f\"] | 0) != 0;\n"
            "  lv_obj_set_size(btn[i], W, gh);\n"
            "  id(pc_wspan)[i] = sp;\n"
            "  id(pc_sub)[i] = std::string(o[\"s\"] | \"\");\n"
            "  lv_label_set_text(ic[i], o[\"g\"] | \"\");\n"
            "  { const char *k = o[\"k\"] | \"\"; if (k[0] == '#') { lv_obj_set_style_text_color(ic[i], deck_icon_color(k), 0);\n"
            "      lv_obj_set_style_bg_color(dt[i], deck_icon_color(k), 0); } }\n"
            + (deck_designs.KEY_STYLE if desk else "  lv_obj_set_hidden(dt[i], w != 0);\n") +
            "  lv_obj_set_state(btn[i], LV_STATE_CHECKED, false); lv_obj_set_state(chip[i], LV_STATE_CHECKED, false);\n"
            "  lv_obj_set_state(sb[i], LV_STATE_CHECKED, false);\n"
            "  if (w == 0) {   // button: icon chip + name, centred\n"
            "    lv_obj_set_hidden(bar[i], true);\n"
            "    lv_obj_remove_local_style_prop(btn[i], LV_STYLE_BORDER_COLOR, 0);\n"
            "    lv_obj_remove_local_style_prop(btn[i], LV_STYLE_BORDER_OPA, 0);\n"
            "    lv_obj_set_size(chip[i], cs, cs); lv_obj_set_style_radius(chip[i], cs / 2, 0);\n"
            f"    lv_obj_align(chip[i], LV_ALIGN_CENTER, 0, -total / 2 + cs / 2{' - 8' if desk else ''});\n"
            "    lv_obj_set_style_text_font(ic[i], brand ? bfont : ifont, 0);\n"
            "    lv_obj_set_style_text_font(nm[i], nfont, 0);\n"
            f"    lv_obj_set_size(nm[i], lv_pct(100), {'name_h' if desk else 'LV_SIZE_CONTENT'}); lv_obj_set_style_text_align(nm[i], LV_TEXT_ALIGN_CENTER, 0);\n"
            f"    lv_obj_align(nm[i], LV_ALIGN_CENTER, 0, total / 2 - name_h / 2{' - 8' if desk else ''});\n"
            "    lv_label_set_text(nm[i], o[\"n\"] | \"\");\n"
            f"    lv_obj_set_style_text_font(sb[i], id({'font_t14' if desk else 'font_xs'})->get_lv_font(), 0);\n"
            "    lv_obj_set_size(sb[i], lv_pct(100), LV_SIZE_CONTENT); lv_obj_set_style_text_align(sb[i], LV_TEXT_ALIGN_CENTER, 0);\n"
            f"    lv_obj_align(sb[i], LV_ALIGN_BOTTOM_MID, 0, {8 if desk else 6});\n"
            "    lv_label_set_text(sb[i], id(pc_sub)[i].c_str());\n"
            "  } else {   // widget: live value in the name label, caption in the sub label\n"
            "    lv_obj_set_height(bar[i], gh - 36); lv_obj_set_hidden(bar[i], false);\n"
            "    lv_label_set_text(nm[i], \"\");   // makes deck_fit measure again\n"
            "    int vw;\n"
            "    if (sp == 2) {   // chip on the left, value + caption next to it\n"
            "      int c2 = std::min(cs, 76);\n"
            "      lv_obj_set_size(chip[i], c2, c2); lv_obj_set_style_radius(chip[i], c2 / 2, 0);\n"
            "      lv_obj_align(chip[i], LV_ALIGN_LEFT_MID, 0, 0);\n"
            "      lv_obj_set_style_text_font(ic[i], c2 <= 60 ? (brand ? bf_s : id(icon_chip)->get_lv_font()) : (brand ? bf_m : id(icon_tile)->get_lv_font()), 0);\n"
            "      int x = c2 + 16; vw = W - 44 - x;\n"
            "      lv_obj_set_style_text_align(nm[i], LV_TEXT_ALIGN_LEFT, 0);\n"
            "      lv_obj_align(nm[i], LV_ALIGN_LEFT_MID, x, -13);\n"
            "      lv_obj_set_style_text_font(sb[i], id(font_sm)->get_lv_font(), 0);\n"
            "      lv_obj_set_size(sb[i], vw, lv_font_get_line_height(id(font_sm)->get_lv_font())); lv_obj_set_style_text_align(sb[i], LV_TEXT_ALIGN_LEFT, 0);\n"
            "      lv_obj_align(sb[i], LV_ALIGN_LEFT_MID, x, 20);\n"
            "    } else {   // small chip, value and caption stacked\n"
            "      lv_obj_set_size(chip[i], 60, 60); lv_obj_set_style_radius(chip[i], 30, 0);\n"
            "      lv_obj_align(chip[i], LV_ALIGN_CENTER, 0, -29);\n"
            "      lv_obj_set_style_text_font(ic[i], brand ? bf_s : id(icon_chip)->get_lv_font(), 0);\n"
            "      vw = gw - 36;\n"
            "      lv_obj_set_style_text_align(nm[i], LV_TEXT_ALIGN_CENTER, 0);\n"
            "      lv_obj_align(nm[i], LV_ALIGN_CENTER, 0, 22);\n"
            "      lv_obj_set_style_text_font(sb[i], id(font_xs)->get_lv_font(), 0);\n"
            "      lv_obj_set_size(sb[i], vw, lv_font_get_line_height(id(font_xs)->get_lv_font())); lv_obj_set_style_text_align(sb[i], LV_TEXT_ALIGN_CENTER, 0);\n"
            "      lv_obj_align(sb[i], LV_ALIGN_CENTER, 0, 49);\n"
            "    }\n"
            "    id(pc_wvw)[i] = vw;\n"
            "    id(pc_went)[i] = std::string(o[\"e\"] | \"\"); id(pc_wunit)[i] = std::string(o[\"u\"] | \"\");\n"
            "    lv_label_set_text(sb[i], deck_bidi(std::string(o[\"n\"] | \"\")).c_str());\n"
            "    deck_fit(nm[i], \"--\", vw, {id(font_md)->get_lv_font()});\n"
            "  }\n"
            "  lv_obj_set_hidden(btn[i], false);\n"
            "}\n"
            + ("lv_obj_set_hidden(id(boot_ov), true);\n" if desk else "") +
            "}   // tiles\n" + widget_vals + (deck_designs.live_values(music_on, jobmail_on) if desk else "") + "deck_where = \"\";\n")
        run_result = decl + (
            "int s = id(pc_slot);\n"
            "if (id(pc_wtype)[s]) {   // widget: the reply may carry fresh now-playing info\n"
            "  if (response->status_code != 200) return;\n"
            "  JsonDocument doc = json::parse_json(body);\n"
            + (apply_music if music_on else "") + widget_vals +
            "  return;\n"
            "}\n"
            "if (response->status_code != 200) { lv_label_set_text(sb[s], \"Error\"); return; }\n"
            "JsonDocument doc = json::parse_json(body);\n"
            "const char *lbl = doc[\"label\"] | (const char *) nullptr;\n"
            "if (lbl != nullptr) { id(pc_sub)[s] = lbl; }\n"
            "lv_label_set_text(sb[s], lbl != nullptr ? lbl : \"Done\");\n"
            "if (!doc[\"active\"].isNull()) {\n"
            "  bool a = doc[\"active\"] | false;\n"
            "  lv_obj_set_state(btn[s], LV_STATE_CHECKED, a); lv_obj_set_state(chip[s], LV_STATE_CHECKED, a);\n"
            "  lv_obj_set_state(sb[s], LV_STATE_CHECKED, a);\n"
            "}")
        restore = decl + "if (id(pc_wtype)[id(pc_slot)]) return;\n" + "lv_label_set_text(sb[id(pc_slot)], id(pc_sub)[id(pc_slot)].c_str());"

        # Requests run in a background task (deck_net.h) so a slow link never freezes the UI; replies are handled
        # here, in the main loop, by the 50 ms dispatcher. `return` inside a handler only leaves that handler.
        def sub(code):
            return "[&]() {\n" + code.replace("response->status_code", "status") + "\n}();\n"
        net["dispatch"] = (
            "{ uint32_t fip; int fport;   // the selected PC announced its address (signed with pc_token)\n"
            "  if (deck_net_take_found(id(pc_sel), id(pc_ip), id(pc_port), fip, fport)) {\n"
            "    ESP_LOGW(\"deck_net\", \"PC agent found at %s:%d\", deck_net_ip_str(fip).c_str(), fport);\n"
            "    id(pc_ip) = fip; id(pc_port) = fport; deck_net_set_host(deck_net_ip_str(fip), fport);\n"
            "    id(pc_ver) = 0; id(mu_ver) = 0; id(pc_ok_ms) = 0; id(pc_err) = \"\";   // another PC: load all of its buttons\n"
            "    id(pc_fail) = 0; deck_net_reconnect(); id(pc_trying) = true; id(pc_fetch)->execute(); id(pc_conn_show)->execute();\n"
            "  }\n"
            "  static uint32_t sw_t = 0;   // PC switch button: name of the PC in use, shown once 2+ PCs are around\n"
            "  if (millis() - sw_t > 2000) { sw_t = millis();\n"
            "    DeckPc l[DECK_PC_MAX]; int n = deck_pc_list(l);\n"
            + ("    lv_obj_set_hidden(id(pc_sw_ic), n < 2);\n" if desk else "    lv_obj_set_hidden(id(pc_sw), n < 2);\n") +
            "    std::string nm = deck_pc_name(id(pc_sel));\n"
            "    deck_set_text(id(pc_sw_lbl), nm.empty() ? std::string(\"PC\") : nm);\n"
            + ("    deck_set_text(id(pc_nm_lbl), nm.empty() ? std::string(\"PC\") : nm);\n" if desk else "") +
            "  } }\n"
            "int vp = deck_net_vol_pkt.exchange(-1);   // volume changed on the PC (pushed over UDP)\n"
            "if (vp >= 0) " + sub("JsonDocument doc; doc[\"np\"][\"vol\"] = vp & 0xFF; doc[\"np\"][\"mu\"] = vp >> 8;\n"
                                  "JsonObject npw = doc[\"np\"].as<JsonObject>();\n" + decl + vol_vals
                                  + ("if (!(lv_obj_get_state(id(mu_vol)) & LV_STATE_PRESSED)) "
                                     "lv_slider_set_value(id(mu_vol), vp & 0xFF, LV_ANIM_OFF);\n" if music_on else "")) +
            "for (int k = 0; k < 4; k++) {\n"
            " DeckNetResp *r = deck_net_poll();\n"
            " if (r == nullptr) break;\n"
            " int status = r->status; std::string &body = r->body;\n"
            " if (r->kind == DECK_NET_LAYOUT || r->kind == DECK_NET_RUN) {   // PC chip: can we reach the agent?\n"
            f"  lv_obj_set_style_bg_color(id(pc_dot), lv_color_hex(status >= 200 && status < 300 ? {C_OK} : {C_BAD}), 0);\n"
            "  if (status >= 200 && status < 300) { id(pc_ok_ms) = millis(); id(pc_err) = \"\"; }\n"
            "  else if (status == 401) id(pc_err) = \"The agent rejected the panel's token: pc_token in secrets.yaml is not the one the agent uses. Rebuild and flash after changing it.\";\n"
            "  else if (status < 0) id(pc_err) = r->err;\n"
            "  else id(pc_err) = str_sprintf(\"The agent answered with HTTP %d.\", status);\n"
            "  if (r->kind == DECK_NET_LAYOUT) id(pc_trying) = false;\n"
            "  id(pc_conn_show)->execute();\n"
            " }\n"
            " if (r->kind == DECK_NET_LAYOUT) {\n"
            "  if (status < 0) id(pc_fail) = 5;   // PC offline: retry in ~20 s\n"
            "  else " + sub(apply_layout) +
            " } else if (r->kind == DECK_NET_RUN) {\n"
            "  id(pc_slot) = r->slot;\n"
            "  if (status < 0) " + sub(decl + 'lv_label_set_text(sb[id(pc_slot)], "PC offline");') +
            "  else " + sub(run_result) +
            " } else if (r->kind == DECK_NET_MODE) {\n"
            "  if (status == 200) { id(pc_fail) = 0; id(pc_fetch)->execute(); }\n"
            " } else if (r->kind == DECK_NET_VOL) {\n"
            "  if (status == 200) " + sub("JsonDocument doc = json::parse_json(body);\n" + decl + widget_vals) +
            " }" + (" else if (r->kind == DECK_NET_MUSIC) {\n"
                    "  if (status < 0) lv_label_set_text(id(mu_src), \"PC offline\");\n"
                    "  else " + sub("if (status != 200) return;\nJsonDocument doc = json::parse_json(body);\n"
                                    + apply_music + decl + widget_vals) +
                    " }" if music_on else "") + "\n"
            " delete r;\n"
            "}\n")
        return [
            {"id": "ota_show", "then": [{"lambda": OTA_SHOW}]},
            {"id": "pc_conn_show", "then": [{"lambda": 'bool ok = id(pc_err).empty() && id(pc_ok_ms) != 0;\n{ std::string nm = deck_pc_name(id(pc_sel)); lv_label_set_text(id(pc_addr), ((nm.empty() ? std::string("Agent") : nm) + " at " + deck_net_base.substr(7)).c_str()); }\nlv_label_set_text(id(pc_state), ok ? "Connected" : id(pc_trying) ? "Connecting..." : "Not connected");\nlv_obj_set_style_text_color(id(pc_state), lv_color_hex(ok ? 0x34D399 : id(pc_trying) ? 0xFBBF24 : 0xF87171), 0);\nstd::string why;\nif (!wifi::global_wifi_component->is_connected()) why = "The panel itself is not connected to Wi-Fi.";\nelse if (ok) why = str_sprintf("The SmartDeck agent on your PC answered %u s ago.", (unsigned) ((millis() - id(pc_ok_ms)) / 1000));\nelse if (id(pc_trying)) why = "Trying to reach the agent...";\nelse why = id(pc_err).empty() ? std::string("No reply from the PC yet.") : id(pc_err);\nif (!ok) {\n  uint32_t h = deck_net_heard_ms;\n  if (h) why += str_sprintf("\\n\\nThe PC last announced itself %u s ago at %s.", (unsigned) ((millis() - h) / 1000),\n                           deck_net_ip_str(deck_net_found_ip).c_str());\n  else why += "\\n\\nThe PC hasn\'t announced itself on the network. Is the agent running on the PC? "\n              "(it broadcasts its address every 5 s, so a new IP is picked up automatically)";\n}\nlv_label_set_text(id(pc_why), why.c_str());\n'}]},
            *([{"id": "jm_open", "then": [
                {"lambda": "for (auto *o : {" + ", ".join(f"id({x})" for x in popup_ids) + "}) lv_obj_set_hidden(o, true);\n"
                           "lv_obj_set_hidden(id(jm_panel), false); lv_obj_set_hidden(id(jm_badge), true);\n"
                           'deck_net_send(DECK_NET_VOL, 0, "/jobs/seen", true);'}]}] if jobmail_on else []),
            {"id": "pc_reconnect", "then": [
                {"lambda": "id(pc_trying) = true; id(pc_fail) = 0; deck_net_reconnect();"},
                {"script.execute": "pc_fetch"}, {"script.execute": "pc_conn_show"}]},
            {"id": "pc_panel_open", "then": [
                {"script.execute": "pc_conn_show"}, {"lvgl.widget.show": "pc_panel"},
                {"if": {"condition": {"lambda": "return !(id(pc_err).empty() && id(pc_ok_ms) != 0);"},
                        "then": [{"script.execute": "pc_reconnect"}]}}]},
            {"id": "pc_fetch", "then": [{"lambda":
                f'deck_net_send(DECK_NET_LAYOUT, 0, str_sprintf("{base}/layout?v=%d&m=%d&h=%d", id(pc_ver), id(mu_ver), api::global_api_server->is_connected(true) ? 1 : 0)'
                + (' + std::string("&ui=1&screen=") + (id(ds_layout)==3 ? "pulse" : id(ds_layout)==2 ? "relay" : id(ds_layout)==1 ? "orbit" : "desk")' if desk else '')
                + (' + (id(hz_perf).empty() ? std::string() : "&f=" + id(hz_perf)), false); id(hz_perf).clear();' if buddy else ', false);')}]},
            {"id": "pc_run", "mode": "queued", "parameters": {"slot": "int"}, "then": [{"if": {
                "condition": {"lambda": "return slot >= 0 && slot < %d && id(pc_vpop)[slot];" % PC_SLOTS},
                "then": [{"if": {"condition": {"lambda": "return id(pc_vpop)[slot] == 2;"},
                                 "then": [{"script.execute": "sb_open"}], "else": [{"script.execute": "vol_panel_open"}]}}],
                "else": [
                # HA widget on a toggleable entity: the panel toggles it in HA itself (no PC round trip)
                {"if": {"condition": {"lambda":
                    "if (slot < 0 || slot >= %d || id(pc_wtype)[slot] != 3) return false;\n"
                    "const std::string &e = id(pc_went)[slot]; std::string d = e.substr(0, e.find('.'));\n"
                    "return d == \"switch\" || d == \"light\" || d == \"fan\" || d == \"input_boolean\" || d == \"cover\" "
                    "|| d == \"automation\" || d == \"siren\" || d == \"humidifier\";" % PC_SLOTS},
                        "then": [ha_action("homeassistant.toggle",
                                           {"entity_id": Lambda("return id(pc_went)[slot];")})],
                        "else": [
                {"lambda": f'id(pc_slot) = slot; deck_net_send(DECK_NET_RUN, slot, str_sprintf("{base}/run/slot/%d?v=%d", slot, id(pc_ver)), true);'},
                {"delay": "1500ms"},
                {"lambda": restore}]}}]}}]},
            {"id": "vol_set", "mode": "queued", "max_runs": 3, "parameters": {"v": "int"}, "then": [{"lambda":
                f'id(pc_vol_t) = millis(); id(pc_vol) = v; id(pc_vmute) = 0;\n'
                f'deck_net_send(DECK_NET_VOL, 0, str_sprintf("{base}/music/vol/%d", v), true);'}]},
            {"id": "vol_mute_toggle", "then": [{"lambda":
                f'id(pc_vol_t) = millis(); id(pc_vmute) = !id(pc_vmute);\n'
                'lv_obj_set_state(id(vol_mute), LV_STATE_CHECKED, id(pc_vmute));\n'
                f'deck_net_send(DECK_NET_VOL, 0, "{base}/music/mute", true);'}]},
            {"id": "vol_panel_open", "then": [{"lambda":
                "int v = id(pc_vol) >= 0 ? id(pc_vol) : 50;\n"
                "lv_slider_set_value(id(vol_slider), v, LV_ANIM_OFF);\n"
                "lv_label_set_text(id(vol_value), id(pc_vol) >= 0 ? str_sprintf(\"%d%%\", v).c_str() : \"--\");\n"
                "lv_obj_set_state(id(vol_mute), LV_STATE_CHECKED, id(pc_vmute));"},
                {"lvgl.widget.show": "vol_panel"}]},
        ] + ([
            {"id": "music_cmd", "mode": "queued", "max_runs": 4, "parameters": {"cmd": "string"}, "then": [
                {"lambda": f'deck_net_send(DECK_NET_MUSIC, 0, std::string("{base}/music/") + cmd, true);'}]},
        ] if music_on else [])

    # Home Assistant widgets on the PC page show a state the panel already follows (its Home pages)
    ha_ws = {}
    for ts in text_sensors:
        if ts.get("platform") == "homeassistant" and "attribute" not in ts:
            ha_ws.setdefault(ts["entity_id"], ts["id"])
    ha_widget_lambda = ""
    if pc_dynamic and ha_ws:
        nms = ", ".join(f"id(pcs_{i}_name)" for i in range(PC_SLOTS))
        ha_widget_lambda = (
            f"lv_obj_t *nm[{PC_SLOTS}] = {{{nms}}};\n"
            "auto ha = [](const std::string &e) -> std::string {\n"
            + "".join(f"  if (e == {cstr(e)}) return id({tid}).state;\n" for e, tid in ha_ws.items()) +
            "  return \"unknown\";\n"
            "};\n"
            f"for (int i = 0; i < {PC_SLOTS}; i++) {{\n"
            "  if (id(pc_wtype)[i] != 3) continue;\n"
            "  const std::string &u = id(pc_wunit)[i];\n"
            "  std::string unit = u.empty() || u[0] == '%' || u.rfind(\"\\u00B0\", 0) == 0 ? u : \" \" + u;\n"
            "  std::string v = deck_bidi(deck_number(ha(id(pc_went)[i]), unit.c_str()));\n"
            "  if (id(pc_wspan)[i] == 2) deck_fit(nm[i], v, id(pc_wvw)[i], {id(font_lg)->get_lv_font(), id(font_md)->get_lv_font(), id(font_sm)->get_lv_font()});\n"
            "  else deck_fit(nm[i], v, id(pc_wvw)[i], {id(font_md)->get_lv_font(), id(font_sm)->get_lv_font()});\n"
            "}")

    popup_ids = ["wifi_setup", "screen_panel", "dimmer"] + (["vol_panel", "pc_panel"] if pc_dynamic else []) + (["jm_panel", "ivp_panel", "ivr_panel"] if jobmail_on else []) + ["shade"] + (["sb_panel"] if pc_dynamic else []) + (["timer_panel"] if timer_tile else []) + \
                (["clim_panel"] if climate_tiles else [])

    # ------------------------------------------------------------------ gradients (glass + background glow)
    def stop(color, opa, pos):
        return {"color": Raw("0x" + color), "opa": opa, "position": pos}

    def radial(gid, cx, cy, r, color, opa):
        return {"id": gid, "direction": "RADIAL", "radial": {"center_x": cx, "center_y": cy, "to_x": cx + r, "to_y": cy},
                "stops": [stop(color, opa, "0%"), stop(color, "0%", "100%")]}

    def linear(gid, c1, o1, c2, o2, horizontal=False):
        return {"id": gid, "direction": "LINEAR",
                "linear": {"from_x": 0, "from_y": 0, "to_x": "100%", "to_y": "0%" if horizontal else "100%"},
                "stops": [stop(c1, o1, "0%"), stop(c2, o2, "100%")]}

    if glow_bg:
        make_wallpaper(HERE / "wallpaper.png")
    glass_fill = ({"bg_opa": "COVER", "bg_grad": "g_glass"} if full_fx else
                  {"bg_color": Raw("0xFFFFFF"), "bg_opa": "8%"} if glow_bg else
                  {"bg_color": mix("0xFFFFFF", BASE, 0.08), "bg_opa": "COVER"})
    def border(a):
        if glow_bg:
            return {"border_color": Raw("0xFFFFFF"), "border_opa": f"{int(a * 100)}%"}
        return {"border_color": mix("0xFFFFFF", mix("0xFFFFFF", BASE, 0.08), a), "border_opa": "COVER"}

    gradients = [
        linear("g_glass", "FFFFFF", "11%", "FFFFFF", "4%"),
        linear("g_press", "FFFFFF", "30%", "FFFFFF", "14%"),
        linear("g_card", "282E46", "94%", "141828", "94%"),
        linear("g_amber", "F59E0B", "COVER", "FDE68A", "COVER", horizontal=True),
    ] + [linear(f"g_acc_{h}", h, "32%", h, "10%") for h in sorted(accents_used)]
    if not full_fx:
        gradients = []   # no gradient drawing at all in fast mode


    # instant page flips: the tileview no longer follows the finger; a left/right swipe selects the next tile
    SWIPE = (
        "lv_obj_remove_flag(id(main_tv), LV_OBJ_FLAG_SCROLLABLE);\n"
        "lv_obj_remove_flag(id(main_tv), LV_OBJ_FLAG_GESTURE_BUBBLE);   // else LVGL hands the swipe to the page, not to us\n"
        "lv_obj_add_event_cb(id(main_tv), [](lv_event_t *e) {\n"
        "  lv_dir_t d = lv_indev_get_gesture_dir(lv_indev_active());\n"
        "  if (d != LV_DIR_LEFT && d != LV_DIR_RIGHT) return;\n"
        "  lv_indev_wait_release(lv_indev_active());   // a swipe that started on a tile must not also tap it\n"
        "  lv_obj_t *tv = id(main_tv);\n"
        "  int w = lv_obj_get_width(tv); if (w <= 0) return;\n"
        "  int col = lv_obj_get_x(lv_tileview_get_tile_active(tv)) / w + (d == LV_DIR_LEFT ? 1 : -1);\n"
        f"  if (col < 0 || col > {nav_count - 1}) return;\n"
        "  lv_tileview_set_tile_by_index(tv, col, 0, LV_ANIM_OFF);\n"
        "  id(nav_select)->execute(col);\n"
        "}, LV_EVENT_GESTURE, nullptr);"
        + ("\nlv_obj_remove_flag(id(mu_vol), LV_OBJ_FLAG_GESTURE_BUBBLE);" if music_on else ""))

    def fmt_secs():
        return ('auto fm = [](int s) { return s <= 0 ? std::string("never") : s < 3600 ? str_sprintf("%d min", s / 60) : str_sprintf("%d h", s / 3600); };\n')
    shade_lambda = (
        ("deck_set_text(id(sh_wx_v), lv_label_get_text(id(wx_temp_lbl)));\n"
         "deck_set_text(id(sh_wx_s), lv_label_get_text(id(wx_cond_lbl)));\n" if weather else "")
        + "bool w = wifi::global_wifi_component->is_connected();\n"
        "deck_set_text(id(sh_wifi_v), w ? id(wifi_ssid_now).state : std::string(\"Not connected\"));\n"
        "{ float r = id(wifi_rssi).state; std::string q = std::isnan(r) ? std::string(\"--\") :\n"
        "    str_sprintf(\"%s \\u00B7 %.0f dBm\", r > -55 ? \"Excellent\" : r > -67 ? \"Good\" : r > -75 ? \"Fair\" : \"Weak\", r);\n"
        "  deck_set_text(id(sh_wifi_s), w ? q + \" \\u00B7 \" + id(wifi_ip).state : std::string(\"Tap to set up Wi-Fi\")); }\n"
        "bool ha = api::global_api_server->is_connected(true);\n"
        "deck_set_text(id(sh_ha_v), ha ? \"Connected\" : \"Not connected\");\n"
        "deck_set_text(id(sh_ha_s), ha ? \"Lights and devices are live\" : \"Waiting for Home Assistant\");\n"
        + ("{ bool ok = id(pc_err).empty() && id(pc_ok_ms) != 0;\n"
           "  deck_set_text(id(sh_pc_v), ok ? \"Connected\" : id(pc_trying) ? \"Connecting...\" : \"Not connected\");\n"
           "  std::string m; lv_obj_t *mb[3] = {id(md_0), id(md_1), id(md_2)}; lv_obj_t *ml[3] = {id(md_0_lbl), id(md_1_lbl), id(md_2_lbl)};\n"
           "  for (int k = 0; k < 3; k++) if (lv_obj_has_state(mb[k], LV_STATE_CHECKED)) m = std::string(lv_label_get_text(ml[k])) + \" mode\";\n"
           "  std::string why = lv_label_get_text(id(md_why)); if (why.rfind(\"auto: \", 0) == 0) why = why.substr(6);\n"
           "  deck_set_text(id(sh_pc_s), ok ? m + (why.empty() ? std::string() : \" \\u00B7 \" + why) : std::string(\"Tap for details\")); }\n"
           if pc_dynamic else "")
        + ("{ bool nw = !lv_obj_has_flag(id(jm_badge), LV_OBJ_FLAG_HIDDEN);\n"
           "  deck_set_text(id(sh_jm_v), nw ? std::string(lv_label_get_text(id(jm_badge_lbl))) + \" new\" : std::string(\"Nothing new\"));\n"
           "  deck_set_text(id(sh_jm_s), !lv_obj_has_flag(id(jm_iv), LV_OBJ_FLAG_HIDDEN) ? \"Next: \" + std::string(lv_label_get_text(id(jm_iv_lbl)))\n"
           "                                                                       : std::string(lv_label_get_text(id(jm_foot)))); }\n"
           if jobmail_on else "")
        + fmt_secs() +
        "deck_set_text(id(sh_scr_v), str_sprintf(\"%d%%\", id(screen_bri)));\n"
        "deck_set_text(id(sh_scr_s), \"Dims after \" + fm(id(dim_after)) + \" \\u00B7 off \" + fm(id(off_after)));\n")
    shade_scripts = [
        {"id": "shade_refresh", "then": [{"lambda": shade_lambda}]},
        {"id": "shade_open", "then": [
            {"lambda": "for (auto *o : {" + ", ".join(f"id({x})" for x in popup_ids) + "}) lv_obj_set_hidden(o, true);"},
            {"script.execute": "shade_refresh"}, {"lvgl.widget.show": "shade"}]},
    ]
    SHADE_GESTURE = (
        "lv_obj_add_flag(id(status_bar), LV_OBJ_FLAG_CLICKABLE);\n"
        "for (lv_obj_t *o : {id(status_bar), id(shade)}) lv_obj_remove_flag(o, LV_OBJ_FLAG_GESTURE_BUBBLE);\n"
        "lv_obj_add_event_cb(id(status_bar), [](lv_event_t *e) {   // swipe down on the top bar -> status shade\n"
        "  if (lv_indev_get_gesture_dir(lv_indev_active()) != LV_DIR_BOTTOM) return;\n"
        "  lv_indev_wait_release(lv_indev_active()); id(shade_open)->execute();\n"
        "}, LV_EVENT_GESTURE, nullptr);\n"
        "for (lv_obj_t *o : {id(shade), id(shade_card)}) lv_obj_add_event_cb(o, [](lv_event_t *e) {   // swipe up closes it\n"
        "  if (lv_indev_get_gesture_dir(lv_indev_active()) != LV_DIR_TOP) return;\n"
        "  lv_indev_wait_release(lv_indev_active()); lv_obj_set_hidden(id(shade), true);\n"
        "}, LV_EVENT_GESTURE, nullptr);\n")

    SHADE_GESTURE += (
        "lv_obj_remove_flag(id(idle_clk), LV_OBJ_FLAG_GESTURE_BUBBLE);\n"
        "lv_obj_add_event_cb(id(idle_clk), [](lv_event_t *e) {   // screensaver wake: tap / double tap / hold / swipe up\n"
        "  static uint32_t last = 0;\n"
        + ("  if (id(tk_s) > 0 && id(tk_s) < 4) return;   // he is listening: only his buttons count\n" if buddy else "") +
        "  lv_event_code_t c = lv_event_get_code(e); int m = id(clock_wake); bool wake = false;\n"
        + ("  if (id(hz_man) && id(tk_s) == 0 && (c == LV_EVENT_CLICKED || c == LV_EVENT_SHORT_CLICKED)) {   // his face (42, 102, 576 x 576): talk\n"
           "    lv_point_t p; lv_indev_get_point(lv_indev_active(), &p);\n"
           "    if (p.x >= 42 && p.x < 618 && p.y >= 102 && p.y < 678) { if (c == LV_EVENT_CLICKED) id(hz_home)->execute(); return; }\n"
           "  }\n" if buddy else "") +
        "  if (c == LV_EVENT_CLICKED) wake = m == 0;\n"
        "  else if (c == LV_EVENT_SHORT_CLICKED && m == 1) { uint32_t n = lv_tick_get(); wake = n - last < 500; last = n; }\n"
        "  else if (c == LV_EVENT_LONG_PRESSED) wake = m == 2;\n"
        "  else if (c == LV_EVENT_GESTURE) wake = m == 3 && lv_indev_get_gesture_dir(lv_indev_active()) == LV_DIR_TOP;\n"
        "  if (!wake) return;\n"
        "  lv_indev_wait_release(lv_indev_active());\n"
        "  lv_obj_set_hidden(id(idle_clk), true); id(screen_wake)->execute();\n"
        "}, LV_EVENT_ALL, nullptr);\n"
        "id(screen_labels)->execute();\n")

    phase2_scripts = [
        {"id": "sb_open", "then": [
            {"lambda": "for (auto *o : {" + ", ".join(f"id({x})" for x in popup_ids) + "}) lv_obj_set_hidden(o, true);"},
            {"lvgl.widget.show": "sb_panel"}]},
        {"id": "idle_fill", "then": [{"lambda":
            "auto n = id(ha_time).now();\n"
            "if (n.is_valid()) { deck_set_text(id(ic_time), n.strftime(\"%H:%M\")); deck_set_text(id(ic_date), n.strftime(\"%A, %d %B\")); }\n"
            "std::vector<std::string> parts;\n"
            + ("parts.push_back(std::string(lv_label_get_text(id(wx_temp_lbl))) + \" \" + lv_label_get_text(id(wx_cond_lbl)));\n" if weather else "")
            + ("if (!lv_obj_has_flag(id(iv_pill), LV_OBJ_FLAG_HIDDEN)) parts.push_back(\"Interview: \" + std::string(lv_label_get_text(id(iv_pill))));\n"
               "else if (!lv_obj_has_flag(id(jm_iv), LV_OBJ_FLAG_HIDDEN)) parts.push_back(\"Next interview: \" + std::string(lv_label_get_text(id(jm_iv_lbl))));\n"
               "if (!lv_obj_has_flag(id(jm_badge), LV_OBJ_FLAG_HIDDEN)) parts.push_back(std::string(lv_label_get_text(id(jm_badge_lbl))) + \" new job updates\");\n"
               if jobmail_on else "") +
            "std::string t; for (auto &x : parts) { if (!t.empty()) t += \"   \\u00B7   \"; t += x; }\n"
            "deck_set_text(id(ic_info), t);\n"
            + (("if (n.is_valid()) deck_set_text(id(ic_date), n.strftime(\"%A %d %B\")" +
                (" + \" \\u00B7 \" + lv_label_get_text(id(wx_temp_lbl)) + \" \" + lv_label_get_text(id(wx_cond_lbl))" if weather else "") + ");\n"
                "id(hz_show)->execute();\n") if buddy else "")}]},
    ]
    if buddy:
        text_chars.update(buddy)
        text_chars.update("Talk to Claude Send Cancel Opening Claude... I'm listening. What should we do next? Sending it to Claude... Mic On 0:00"
                          "Talk to Home Wait a moment... Talk now. I'm listening. One moment... You")
        text_chars.update("Good morning! All done. Have a good one. I lost your Wi-Fi. Trying to reconnect. Napping until your PC answers. I can't reach the agent on your PC. Agent not answering'?()%°0123456789:ZzDoorlockedunlockedPCisoffHome·")
        vis = lambda i, c: f"lv_obj_set_hidden(id({i}), !({c}));\n"
        ln = lock_n[0][0] if lock_n else None
        phase2_scripts += [
            # moods: 0 calm 1 hot 2 interview 3 asleep 4 happy 5 music 6 tired 7 worried (door open at night) 8 good morning
            {"id": "hz_show", "then": [{"lambda":
                "int m = id(hz_m); std::string say = id(hz_s); std::vector<std::string> w = id(hz_w);\n"
                "auto now = id(ha_time).now(); int h = now.is_valid() ? now.hour : 12;\n"
                "int bad = id(hz_bad);   // 1 Wi-Fi 2 Home Assistant 3 PC agent not answering 4 the same for long / while locked (see BUDDY_TICK)\n"
                "if (m == 8 && id(hz_t) == 0) { m = 0; say = \"Have a good one.\"; }   // the greeting is over\n"
                "if (bad >= 3) w = {bad == 3 ? \"2\" : \"3\", \"PC\", \"Agent not answering\"};\n"
                "if (bad == 4) { m = 3; say = \"Napping until your PC answers.\"; }\n"
                "if (bad == 3) { m = 9; say = \"I can't reach the agent on your PC.\"; }\n"
                "if (bad == 2) { if (m != 2 && m != 3 && m != 8) { m = 9; say = \"I lost Home Assistant. Trying to reconnect.\"; }\n"
                "  w.push_back(\"2\"); w.push_back(\"Home\"); w.push_back(\"Not connected\"); }\n"
                "if (bad == 1) { m = 9; say = \"No Wi-Fi. Trying to reconnect.\"; w = {\"2\", \"Wi-Fi\", \"Not connected\"}; }\n"
                + (f"{{ const std::string &d = id(ha_{ln}).state; bool open = d == \"unlocked\" || d == \"open\";\n"
                   "  if (d == \"locked\" || open) {\n"
                   "    if (open && (h >= 23 || h < 6) && m != 2 && m != 9) { m = 7; say = \"Psst. The door is still unlocked.\"; }\n"
                   "    if (bad != 1 && bad != 2) w.push_back(open ? \"1\" : \"0\"), w.push_back(\"Door\"), w.push_back(open ? \"Unlocked\" : \"Locked\");\n"
                   "  } }\n" if ln else "") +
                "int tk = id(tk_s);\n"
                "if (tk > 0) {   // talking to Claude (0) or Home Assistant (1)\n"
                "  static const char *T[2][4] = {{\"\", \"Opening Claude...\", \"I'm listening. What should we do next?\", \"Sending it to Claude...\"},\n"
                "                               {\"\", \"Wait a moment...\", \"Talk now. I'm listening.\", \"One moment...\"}};\n"
                "  bool home = id(tk_w) == 1;\n"
                "  m = tk == 4 ? 4 : tk == 5 ? 9 : 10; say = tk > 3 || (home && tk < 3 && !id(tk_t).empty()) ? id(tk_t) : std::string(T[home][tk]); w.clear();\n"
                "  if (tk == 2) { int sec = (int) ((millis() - id(tk_ms)) / 1000); std::string pc = deck_pc_name(id(pc_sel));\n"
                "    w = {\"2\", \"Mic\", str_sprintf(\"On \\u00B7 %d:%02d\", sec / 60, sec % 60), \"0\", \"To\", home ? std::string(\"Home Assistant\") : \"Claude on \" + (pc.empty() ? std::string(\"your PC\") : pc)}; }\n"
                "  if (home && tk > 2 && !id(tk_h).empty()) w = {\"0\", \"You\", id(tk_h)};\n"
                "}\n"
                "lv_obj_set_hidden(id(hz_tkh), tk != 0 || bad != 0 || m == 3);\n"
                "lv_obj_set_hidden(id(hz_tks), tk != 2); lv_obj_set_hidden(id(hz_tkc), tk != 2);\n"
                "lv_obj_set_hidden(id(ic_hint), tk > 0 && tk < 4);\n"
                "static const uint32_t DOT[4] = {0x34D399, 0xFBBF24, 0xF87171, 0xA5B4FC};\n"
                "static const uint32_t BUB[11] = {0x241C08, 0x2A1705, 0x0A1D2C, 0x15162E, 0x14230F, 0x24140F, 0x201908, 0x2A0F12, 0x241C08, 0x2A0F12, 0x0B2622};\n"
                "id(hz_face) = m;\n"
                "lv_obj_set_style_bg_color(id(hz_bubble), lv_color_hex(tk == 2 ? 0x0F6B5C : BUB[m]), 0);   // bright while he listens\n"
                "lv_obj_set_hidden(id(hz_mute), id(hz_v) == 0);\n"
                "deck_set_text(id(hz_mute_i), id(hz_v) == 2 ? \"" + glyph("volume-off") + "\" : \"" + glyph("volume-high") + "\");\n"
                "lv_obj_set_style_text_color(id(hz_mute_i), lv_color_hex(id(hz_v) == 2 ? 0xF87171 : 0x8A93A6), 0);\n"
                "deck_set_para(id(hz_say), say, 488);\n"
                + "".join(f"lv_obj_t *{v}[{HZ_ROWS}] = {{" + ", ".join(f"id(hz_{x}{k})" for k in range(HZ_ROWS)) + "};\n"
                          for v, x in (("ro", "row"), ("dt", "dot"), ("ke", "k"), ("va", "v"))) +
                f"for (int k = 0; k < {HZ_ROWS}; k++) {{\n"
                "  bool on = (size_t) k * 3 + 2 < w.size(); lv_obj_set_hidden(ro[k], !on); if (!on) continue;\n"
                "  int c = w[k * 3][0] - '0'; lv_obj_set_style_bg_color(dt[k], lv_color_hex(DOT[c < 0 || c > 3 ? 0 : c]), 0);\n"
                "  deck_set_text(ke[k], w[k * 3 + 1]); deck_set_text(va[k], deck_bidi_parts(w[k * 3 + 2]));\n"
                "}\n"}]},
            # one frame; called up to 30x a second, and only while the idle screen is showing
            {"id": "hz_draw", "then": [{"lambda":
                "static HzArt art; static uint32_t last = 0, slow = 0; static int busy = 0; static int was = -1, wasf = -1;\n"
                "uint32_t t0 = millis(); int m = id(hz_face); bool talk = id(hz_talk) != 0;\n"
                "if (talk && (int32_t) (t0 - id(hz_talk)) > 0) { id(hz_talk) = 0; talk = false; }\n"
                f"const bool MOVE = {'true' if buddy_move else 'false'};\n"
                "if (m == 3 && t0 - last < 280 && was == m) return;          // asleep: slow and cheap\n"
                "if (t0 - last < std::max<uint32_t>(32, slow)) return;     // 30 a second at most\n"
                "const int N = HzArt::N;\n"
                "if (art.px == nullptr || art.bg == nullptr) {\n"
                "  static uint32_t tried = 0; if (tried && t0 - tried < 10000) return; tried = t0 | 1;\n"
                "  RAMAllocator<uint16_t> al; if (art.bg == nullptr) art.bg = al.allocate(N * N);\n"
                "  // the DMA needs whole 64-byte cache lines\n"
                "  if (art.bg != nullptr && art.px == nullptr) { uint8_t *p = (uint8_t *) al.allocate(N * N + 32); if (p) art.px = (uint16_t *) (((uintptr_t) p + 63) & ~(uintptr_t) 63); }\n"
                "  if (art.px == nullptr || art.bg == nullptr) return;\n"
                f"  art.turn({hz_rot});\n"
                "}\n"
                "// blink now and then, a wink or a big smile sometimes, a short dance about twice a minute\n"
                "static uint32_t face_end = 0, next_face = 0, dance_end = 0, next_dance = 0; static int face = 0;\n"
                "if (next_face == 0) { next_face = t0 + 3000; next_dance = t0 + 12000; }\n"
                "if (face && (int32_t) (t0 - face_end) >= 0) { face = 0; next_face = t0 + 2500 + random_uint32() % 4000; }\n"
                "else if (!face && m != 3 && (int32_t) (t0 - next_face) >= 0) {\n"
                "  uint32_t r = random_uint32() % 10; face = (m == 0 || m == 8) && r >= 8 ? 2 : m == 0 && r == 7 ? 3 : 1;\n"
                "  face_end = t0 + (face == 1 ? 130 : 1300);\n"
                "}\n"
                "if ((int32_t) (t0 - next_dance) >= 0) { dance_end = t0 + 7000; next_dance = t0 + 28000 + random_uint32() % 12000; }\n"
                "bool dance = MOVE && !talk && (m == 5 || m == 4 || (m == 0 && (int32_t) (dance_end - t0) > 0));\n"
                "HzActivity activity = hz_activity(id(tk_s), talk);\n"
                "static int last_action = -1;\n"
                "if (!MOVE && !talk && m == was && face == wasf && activity == last_action && t0-last<500) return;\n"
                "last_action = activity;\n"
                "float dt = last ? (t0 - last) / 1000.0f : 0.1f; last = t0;\n"
                f"art.draw(m, MOVE || talk ? dt : 0.f, face, activity, dance, {'id(ds_ribbon)' if desk else '0u'});\n"
                "was = m; wasf = talk ? -1 : face;\n"
                "uint32_t t1 = millis();\n"
                f"id(panel).draw_pixels_at({hz_px}, {hz_py}, N, N, (const uint8_t *) art.px, display::COLOR_BITNESS_565, false);\n"
                "uint32_t took = millis() - t0;                             // leave room for touch and network on a slow frame\n"
                "slow = took + 12;\n"
                "static uint32_t sum_draw = 0, sum_push = 0; sum_draw += t1 - t0; sum_push += took - (t1 - t0);\n"
                # real numbers for the agent's log (sent with the next poll): frames a second x10, ms to draw, ms to send
                "static uint32_t fps_t = 0; if (fps_t == 0 || t0 - fps_t > 20000) { busy = 0; fps_t = t0; sum_draw = sum_push = 0; }\n"
                "if (++busy == 150) { id(hz_perf) = str_sprintf(\"%u-%u-%u\", (unsigned) (1500000 / std::max<uint32_t>(1, t0 - fps_t)),\n"
                "    (unsigned) (sum_draw / 150), (unsigned) (sum_push / 150)); busy = 0; fps_t = t0; sum_draw = sum_push = 0; }\n"}]},
            *([{"id": "hz_peek_draw", "then": [{"lambda":
                "static HzPeek *pk = nullptr; static uint32_t last = 0, look_at = 0, blink_at = 0, blink_end = 0, pop_at = 0, pop_end = 0;\n"
                "static float look = 0, look_to = 0; static int was = -1, last_action = -1; static uint32_t last_color = 0;\n"
                "uint32_t t = millis(); int m = id(hz_face) == 8 ? 0 : id(hz_face);\n"
                "if (id(hz_talk) && (int32_t)(t-id(hz_talk)) > 0) id(hz_talk) = 0;\n"
                "HzActivity activity = hz_activity(id(tk_s), id(hz_talk) != 0);\n"
                "bool moving = activity != HZ_READY || fabsf(look_to - look) > 0.05f || blink_end;\n"
                f"const bool MOVE = {'true' if buddy_move else 'false'};\n"
                "if (!MOVE && m == was && last_action == activity && last_color == id(ds_ribbon) && !id(hz_talk)) return;\n"
                "if (t - last < (moving ? 45u : m == 3 ? 400u : 110u) && m == was) return;\n"
                "lv_draw_buf_t *db = lv_canvas_get_draw_buf(id(hz_peek));\n"
                "if (db == nullptr || db->data == nullptr || db->header.stride != HzPeek::W * 4) return;\n"
                "if (pk == nullptr) { RAMAllocator<HzPeek> al; pk = al.allocate(1); if (pk == nullptr) return; new (pk) HzPeek(); pop_at = t + 8000; look_at = t + 3000; blink_at = t + 2000; }\n"
                "float dt = last ? std::min(0.3f, (t - last) / 1000.0f) : 0.05f; last = t; was = m;\n"
                "// looks around, blinks, and pops up about once a minute (not in Game mode, not while asleep or before an interview)\n"
                "if ((int32_t) (t - look_at) >= 0) { look_to = look_to != 0 ? 0 : (random_uint32() & 1) ? 1 : -1; look_at = t + (look_to != 0 ? 1200 : 3500 + random_uint32() % 5000); }\n"
                "if (blink_end && (int32_t) (t - blink_end) >= 0) blink_end = 0;\n"
                "if ((int32_t) (t - blink_at) >= 0) { blink_end = (t + 130) | 1; blink_at = t + 2500 + random_uint32() % 4500; }\n"
                "bool calm = m == 0 || m == 4 || m == 1 || m == 6;\n"
                "if ((int32_t) (t - pop_at) >= 0) { if (calm && !id(md_game)) pop_end = t + 2300; pop_at = t + 40000 + random_uint32() % 40000; }\n"
                "bool pop = (int32_t) (pop_end - t) > 0 && pop_end;\n"
                "bool dance = MOVE && !id(md_game) && (pop || m == 5);\n"
                "look += ((m == 3 || pop ? 0 : look_to) - look) * std::min(1.0f, dt * 10);\n"
                "last_action = activity; last_color = id(ds_ribbon);\n"
                "pk->draw((uint32_t *) db->data, m, MOVE || id(hz_talk) ? dt : 0.f, MOVE ? look : 0.f, MOVE && blink_end != 0, dance, last_color, activity);\n"
                "lv_obj_invalidate(id(hz_peek));\n"}]}] if buddy_peek else []),
            # the buddy button: show him now, at the normal brightness; he dims after clock_after like he always does
            {"id": "hz_open", "then": [{"lambda":
                "id(hz_man) = true; lv_display_trigger_activity(NULL); id(idle_fill)->execute(); lv_obj_set_hidden(id(idle_clk), false);"},
                {"script.execute": "hz_home"}]},
            # tap on his face = the "Talk to Home" button (not when something is wrong or the PC is locked)
            {"id": "hz_home", "then": [{"lambda":
                "if (id(tk_s) != 0 || id(hz_bad) != 0 || id(hz_m) == 3) return;\n"
                "id(tk_s) = id(tk_n) = 1; id(tk_ms) = millis(); id(tk_w) = 1; id(tk_t).clear(); id(tk_h).clear();\n"
                "id(hz_show)->execute(); deck_net_send(DECK_NET_VOL, 0, \"/buddy/home/start\", true);"}]},
            # good morning: wake the screen, close whatever is open and show the plan; back to the buttons after 2 minutes
            {"id": "hz_greet", "then": [
                {"lambda": "for (auto *o : {" + ", ".join(f"id({x})" for x in popup_ids) + "}) lv_obj_set_hidden(o, true);"},
                {"script.execute": "screen_wake"},
                {"lambda": "lv_display_trigger_activity(NULL); id(hz_t) = millis() | 1; id(idle_fill)->execute(); lv_obj_set_hidden(id(idle_clk), false);"}]},
        ]
        # once a second: is a connection lost (after a grace time)? + the end of the good morning screen
        BUDDY_TICK = (
            "\nif (id(tk_n) != id(tk_s) && millis() - id(tk_ms) > 2500) { if (id(tk_n) == 2) id(tk_ms) = millis() - 2501; id(tk_s) = id(tk_n); id(hz_show)->execute(); }"
            "\nif (id(tk_s) > 0) {   // talking: stay awake, follow the PC closely; never hang here if it goes away\n"
            "  lv_display_trigger_activity(NULL); id(pc_fetch)->execute();\n"
            "  if (id(tk_s) == 2) id(hz_show)->execute();\n"
            "  if (millis() - id(pc_ok_ms) > 20000 || millis() - id(tk_ms) > 160000) { id(tk_s) = id(tk_n) = 0; id(hz_show)->execute(); }\n"
            "}\n"
            "{ bool vis = !lv_obj_has_flag(id(idle_clk), LV_OBJ_FLAG_HIDDEN) && id(screen_state) < 2;\n"
            "  if (!vis) { id(hz_man) = false; if (id(hz_t)) id(hz_t) = 0; }\n"
            "  else if (id(hz_t) && millis() - id(hz_t) > 120000) { id(hz_t) = 0; lv_obj_set_hidden(id(idle_clk), true); lv_display_trigger_activity(NULL); }\n"
            "  if (id(hz_t)) lv_display_trigger_activity(NULL);   // stay bright while saying good morning\n"
            "  static int wf = 0, ha = 0, up = 0; up++;\n"
            "  bool w = wifi::global_wifi_component->is_connected();\n"
            "  wf = w ? 0 : wf + 1; ha = !w || api::global_api_server->is_connected(true) ? 0 : ha + 1;\n"
            "  uint32_t pc = (millis() - id(pc_ok_ms)) / 1000;   // since boot if it never answered\n"
            "  int bad = up < 90 ? 0 : wf > 20 ? 1 : pc > 90 ? (id(hz_m) == 3 || pc > 1800 ? 4 : 3) : ha > 60 ? 2 : 0;\n"
            "  if (bad == 4 && ha > 60 && id(hz_m) != 3) bad = 2;\n"
            "  if (bad != id(hz_bad)) { id(hz_bad) = bad; id(hz_show)->execute(); }\n"
            "}")
    else:
        BUDDY_TICK = ""
    if jobmail_on:
        phase2_scripts += [
            {"id": "ivp_open", "then": [
                {"lambda": "for (auto *o : {" + ", ".join(f"id({x})" for x in popup_ids) + "}) lv_obj_set_hidden(o, true);\n"
                           "lv_obj_set_hidden(id(idle_clk), true);\n"
                           "deck_set_text(id(ivp_title), \"Interview: \" + id(iv_c));\n"
                           "deck_set_text(id(ivp_sub), id(iv_r) + (id(iv_r).empty() ? \"\" : \" \\u00B7 \") + id(iv_h));\n"
                           "deck_set_text(id(ivp_l2), id(iv_m) ? \"Open the Meet link\" : \"No Meet link in the calendar\");"},
                {"script.execute": "screen_wake"},
                {"lvgl.widget.show": "ivp_panel"}]},
            {"id": "iv_after", "then": [{"lambda":
                "auto n = id(ha_time).now(); if (!n.is_valid() || id(iv_t) <= 0 || id(iv_rated) == id(iv_t)) return;\n"
                "int d = (int) n.timestamp - id(iv_t);\n"
                "if (d < -900 || d > 3 * 3600) return;\n"
                "deck_set_text(id(ivr_title), \"How did the \" + id(iv_c) + \" interview go?\");\n"
                "lv_obj_set_hidden(id(ivr_panel), false);"}]},
        ]
    IV_TICK = (
        "if (id(iv_t) > 0 && id(ha_time).now().is_valid()) {\n"
        "  int left = id(iv_t) - (int) id(ha_time).now().timestamp;\n"
        "  std::string s;\n"
        "  if (left > 0 && left <= 3 * 3600) s = (left >= 3600 ? str_sprintf(\"%dh %02dm\", left / 3600, left % 3600 / 60)\n"
        "                                                                       : str_sprintf(\"%d min\", (left + 59) / 60)) + \" \\u00B7 \" + id(iv_c);   // time first: a long name gets cut, not the time\n"
        "  else if (left <= 0 && left > -1800) s = \"Now \\u00B7 \" + id(iv_c);\n"
        "  lv_obj_set_hidden(id(iv_pill), s.empty()); deck_set_text(id(iv_pill), s);\n"
        "  if (left > 0 && left <= 600 && id(iv_shown) != id(iv_t)) { id(iv_shown) = id(iv_t); id(ivp_open)->execute(); }\n"
        "  if (!lv_obj_has_flag(id(ivp_panel), LV_OBJ_FLAG_HIDDEN))\n"
        "    deck_set_text(id(ivp_left), left > 0 ? str_sprintf(\"%d:%02d\", left / 60, left % 60) : std::string(\"now\"));\n"
        "} else lv_obj_set_hidden(id(iv_pill), true);\n") if jobmail_on else ""

    # ------------------------------------------------------------------ assemble
    doc = {
        "substitutions": {"name": cfg["name"], "friendly_name": cfg["friendly_name"],
                          "panel_model": cfg["panel_model"], "rotation": str(cfg["rotation"]),
                          **({"pc_token": Secret("pc_token")} if pc_dynamic else {})},
        "esphome": {"name": "${name}", "friendly_name": "${friendly_name}", "includes": ["deck_helpers.h", "deck_lvgl.h", "deck_crumb.h", "deck_net.h"] + ([".cache/ceramic_shell.h", "deck_buddy.h"] if buddy else []),
                    "on_boot": [{"priority": -100, "then": [
                        {"lambda": "".join(f"const_cast<lv_font_t *>(id({a})->get_lv_font())->fallback = id({b})->get_lv_font();\n"
                                           for a, b in he_fonts) + "deck_crumb_start(); deck_perf_start();\n" + SWIPE + "\n" + SHADE_GESTURE + "\n" + (' deck_net_start("${pc_token}");\n deck_net_set_host(id(pc_ip) ? deck_net_ip_str(id(pc_ip)) : std::string('
                          + cstr(str(PC_CFG.get("host", ""))) + '), id(pc_port));' if pc_dynamic else "")},
                        *([{"lvgl.tileview.select": {"id": "main_tv", "tile_id": "scr_ha", "animated": False}}] if start_ha else []),
                        {"light.turn_on": {"id": "backlight", "brightness": Lambda("return id(screen_bri) / 100.0f;")}},
                        {"script.execute": "screen_labels"},
                        {"script.execute": {"id": "nav_select", "page": 0 if start_ha else PC_NAV}},
                        # no Wi-Fi 40 s after boot -> open the Wi-Fi screen
                        {"delay": "40s"},
                        {"if": {"condition": {"not": {"wifi.connected": {}}}, "then": [{"script.execute": "wifi_setup_open"}]}}]}]},
        "packages": {"hardware": Include("device/jc8012p4a1.yaml")},
        # 13dB (default 20): cuts the C6's TX current peaks, which trip the brownout detector and stall
        # esp_hosted on weak supplies (-> loopTask blocked -> Task WDT). Raise if signal gets marginal.
        "wifi": {"ssid": Secret("wifi_ssid"), "password": Secret("wifi_password"), "output_power": "17dB",
                 "ap": {"ssid": "SmartDeck Setup", "password": Secret("fallback_ap_password")}},
        "captive_portal": {},
        "api": {"encryption": {"key": Secret("api_encryption_key")},
                "homeassistant_services": True},
                # (HA dot is set by the 3s interval: client connect/disconnect events also fire for
                #  `esphome logs` / dashboard clients, which turned the dot red while HA was still connected)
        "ota": [{"platform": "esphome", "password": Secret("ota_password"),
                 "on_error": [{"lambda": OTA_ERROR}, {"delay": "30s"}, {"lvgl.widget.hide": "ota_ov"}]}],
        # internet time so the clock works even before Home Assistant is connected; HA time as a backup
        "time": [{"platform": "sntp", "id": "ha_time", "timezone": cfg.get("timezone", "Asia/Jerusalem"),
                  "on_time": [{"seconds": 0, "minutes": "/1", "then": [{"script.execute": "update_clock"}]}],
                  "on_time_sync": [{"script.execute": "update_clock"}]},
                 {"platform": "homeassistant", "id": "ha_time_backup", "timezone": cfg.get("timezone", "Asia/Jerusalem"),
                  "on_time_sync": [{"script.execute": "update_clock"}]}],
        "globals": [{"id": "dim_entity", "type": "std::string", "initial_value": '""'},
                    {"id": "screen_bri", "type": "int", "restore_value": True, "initial_value": str(bright)},
                    {"id": "dim_after", "type": "int", "restore_value": True, "initial_value": str(idle_secs(idle.get("dim_after", "0")))},
                    {"id": "off_after", "type": "int", "restore_value": True, "initial_value": str(idle_secs(idle.get("off_after", "0")))},
                    {"id": "screen_state", "type": "int", "initial_value": "0"},
                    {"id": "md_game", "type": "bool", "initial_value": "false"},
                    *([{"id": "hz_m", "type": "int", "initial_value": "0"}, {"id": "hz_s", "type": "std::string", "initial_value": '""'},
                       {"id": "hz_w", "type": "std::vector<std::string>"}, {"id": "hz_g", "type": "int", "initial_value": "0"},
                       {"id": "hz_t", "type": "uint32_t", "initial_value": "0"}, {"id": "hz_face", "type": "int", "initial_value": "0"},
                       {"id": "hz_v", "type": "int", "initial_value": "0"}, {"id": "hz_k", "type": "int", "initial_value": "0"},
                       {"id": "hz_talk", "type": "uint32_t", "initial_value": "0"}, {"id": "hz_bad", "type": "int", "initial_value": "0"},
                       {"id": "hz_man", "type": "bool", "initial_value": "false"}, {"id": "tk_s", "type": "int", "initial_value": "0"},
                       {"id": "tk_n", "type": "int", "initial_value": "0"},
                       {"id": "tk_ms", "type": "uint32_t", "initial_value": "0"}, {"id": "tk_t", "type": "std::string", "initial_value": '""'},
                       {"id": "tk_w", "type": "int", "initial_value": "0"}, {"id": "tk_h", "type": "std::string", "initial_value": '""'}, {"id": "hz_perf", "type": "std::string", "initial_value": '""'}] if buddy else []),
                    {"id": "clock_after", "type": "int", "restore_value": True, "initial_value": str(idle_secs(idle.get("clock_after", "5min")))},
                    {"id": "clock_wake", "type": "int", "restore_value": True,
                     "initial_value": str({"tap": 0, "double_tap": 1, "hold": 2, "swipe_up": 3}.get(str(idle.get("clock_wake", "tap")), 0))},
                    {"id": "air_on", "type": "bool", "initial_value": "false"},
                    {"id": "air_dismiss", "type": "bool", "initial_value": "false"},
                    {"id": "iv_t", "type": "int", "initial_value": "0"},
                    {"id": "iv_shown", "type": "int", "initial_value": "0"},
                    {"id": "iv_rated", "type": "int", "restore_value": True, "initial_value": "0"},
                    {"id": "iv_m", "type": "bool", "initial_value": "false"},
                    *[{"id": g, "type": "std::string", "initial_value": '""'} for g in ("iv_c", "iv_r", "iv_h")],
                    {"id": "clim_entity", "type": "std::string", "initial_value": '""'},
                    {"id": "clim_set", "type": "float", "initial_value": "24"},
                    {"id": "clim_step", "type": "float", "initial_value": "1"},
                    *([{"id": "ds_layout", "type": "int", "initial_value": "0"},
                       {"id": "ds_ribbon", "type": "uint32_t", "initial_value": "0"}] if desk else []),
                    *([{"id": "pc_ver", "type": "int", "initial_value": "0"},
                       {"id": "pc_fail", "type": "int", "initial_value": "0"},
                       {"id": "pc_slot", "type": "int", "initial_value": "0"},
                       {"id": "pc_sub", "type": "std::vector<std::string>", "initial_value": f"std::vector<std::string>({PC_SLOTS})"},
                       {"id": "pc_vpop", "type": "std::vector<int>", "initial_value": f"std::vector<int>({PC_SLOTS})"},
                       {"id": "pc_vol", "type": "int", "initial_value": "-1"},
                       {"id": "pc_vmute", "type": "int", "initial_value": "0"},
                       {"id": "pc_vol_t", "type": "uint32_t", "initial_value": "0"},
                       {"id": "pc_ip", "type": "uint32_t", "restore_value": True, "initial_value": str(ip_u32(PC_CFG.get("host", "")))},
                       {"id": "pc_port", "type": "int", "restore_value": True, "initial_value": str(int(PC_CFG.get("port", 8765)))},
                       {"id": "pc_sel", "type": "uint32_t", "restore_value": True, "initial_value": "0"},   # chosen PC (name hash)
                       {"id": "pc_err", "type": "std::string", "initial_value": '""'},
                       {"id": "pc_ok_ms", "type": "uint32_t", "initial_value": "0"},
                       {"id": "pc_trying", "type": "bool", "initial_value": "false"}]
                      if pc_dynamic else []),
                    *([{"id": "mu_ver", "type": "int", "initial_value": "0"},
                       *[{"id": f"pc_{g}", "type": "std::vector<int>", "initial_value": f"std::vector<int>({PC_SLOTS})"}
                         for g in ("wtype", "wspan", "wvw")],
                       *[{"id": f"pc_{g}", "type": "std::vector<std::string>", "initial_value": f"std::vector<std::string>({PC_SLOTS})"}
                         for g in ("went", "wunit")]] if pc_dynamic else [])] + globals_,
        "script": [
            {"id": "update_clock", "then": [
                {"if": {"condition": {"lambda": "return !lv_obj_has_flag(id(idle_clk), LV_OBJ_FLAG_HIDDEN);"},
                        "then": [{"script.execute": "idle_fill"}]}},
                lbl_update("clock_lbl", "return id(ha_time).now().strftime(\"%H:%M\");"),
                lbl_update("date_lbl", ("int h = id(ha_time).now().hour;\n"
                                        "const char *g = h < 5 ? \"Good night\" : h < 12 ? \"Good morning\" : h < 18 ? \"Good afternoon\" : h < 22 ? \"Good evening\" : \"Good night\";\n"
                                        "return id(ha_time).now().strftime(\"%A %d %B\") + std::string(\" \\u00B7 \") + std::string(g)"
                                        + (f" + std::string({cstr(', ' + cfg['greeting_name'])})" if cfg.get("greeting_name") else "") + ";")
                           if desk else
                           "return id(ha_time).now().strftime(\"%a %d %b\")"
                           + (" + std::string(\" \\u00B7 \") + lv_label_get_text(id(wx_temp_lbl))" if weather else "") + ";"),
                lbl_update("greet_lbl", "int h = id(ha_time).now().hour;\n"
                           "const char *g = h < 5 ? \"Good night\" : h < 12 ? \"Good morning\" : h < 18 ? \"Good afternoon\" : h < 22 ? \"Good evening\" : \"Good night\";\n"
                           + (f"return std::string(g) + {cstr(', ' + cfg['greeting_name'])};" if cfg.get("greeting_name") else "return std::string(g);"))]},
            {"id": "nav_select", "parameters": {"page": "int"}, "then": [{"lambda": nav_select_lambda}]},
            *([{"id": "timer_open", "then": [
                {"lambda": f'lv_label_set_text(id(tmr_status), (std::string(lv_label_get_text(id(tile_{timer_tile["n"]}_state))).empty() ? '
                           f'std::string("Off") : std::string(lv_label_get_text(id(tile_{timer_tile["n"]}_state)))).c_str());'},
                {"lvgl.widget.show": "timer_panel"}]}] if timer_tile else []),
            {"id": "clim_send", "mode": "restart", "then": [   # wait until you stop tapping +/-
                {"delay": "900ms"},
                ha_action("climate.set_temperature", {"entity_id": Lambda("return id(clim_entity);"),
                                                      "temperature": Lambda("return id(clim_set);")})]},
            {"id": "go_home", "then": [
                {"lambda": "for (auto *o : {" + ", ".join(f"id({x})" for x in popup_ids) + "}) lv_obj_set_hidden(o, true);"},
                {"lvgl.tileview.select": {"id": "main_tv", "tile_id": "scr_ha" if start_ha else "scr_pc", "animated": True}},
                {"script.execute": {"id": "nav_select", "page": 0 if start_ha else PC_NAV}}]},
            *(pc_scripts() if pc_dynamic else []),
            *shade_scripts,
            *phase2_scripts,
            {"id": "screen_labels", "then": [
                {"lambda": "lv_obj_set_state(id(dim_opt_0), LV_STATE_CHECKED, id(dim_after) == 0);\nlv_obj_set_state(id(dim_opt_60), LV_STATE_CHECKED, id(dim_after) == 60);\nlv_obj_set_state(id(dim_opt_300), LV_STATE_CHECKED, id(dim_after) == 300);\nlv_obj_set_state(id(dim_opt_900), LV_STATE_CHECKED, id(dim_after) == 900);\nlv_obj_set_state(id(off_opt_0), LV_STATE_CHECKED, id(off_after) == 0);\nlv_obj_set_state(id(off_opt_600), LV_STATE_CHECKED, id(off_after) == 600);\nlv_obj_set_state(id(off_opt_1800), LV_STATE_CHECKED, id(off_after) == 1800);\nlv_obj_set_state(id(off_opt_3600), LV_STATE_CHECKED, id(off_after) == 3600);\n"
                           "for (int v : {0, 60, 300, 900}) lv_obj_set_state(v == 0 ? id(clk_opt_0) : v == 60 ? id(clk_opt_60) : v == 300 ? id(clk_opt_300) : id(clk_opt_900), LV_STATE_CHECKED, id(clock_after) == v);\n"
                           "lv_obj_t *wk[4] = {id(wake_opt_0), id(wake_opt_1), id(wake_opt_2), id(wake_opt_3)};\n"
                           "for (int k = 0; k < 4; k++) lv_obj_set_state(wk[k], LV_STATE_CHECKED, id(clock_wake) == k);\n"
                           "static const char *hint[4] = {\"tap anywhere to wake\", \"double-tap to wake\", \"touch and hold to wake\", \"swipe up to wake\"};\n"
                           "lv_label_set_text(id(ic_hint), hint[id(clock_wake) & 3]);"},
                lbl_update("scr_lbl", 'return str_sprintf("%d%%", id(screen_bri));')]},
            {"id": "screen_panel_open", "then": [
                {"lvgl.slider.update": {"id": "scr_slider", "value": Lambda("return id(screen_bri);")}},
                lbl_update("scr_value", 'return str_sprintf("%d%%", id(screen_bri));'),
                {"script.execute": "screen_labels"},
                {"lvgl.widget.show": "screen_panel"}]},
            {"id": "screen_wake", "then": [
                {"lambda": "id(screen_state) = 0;"},
                {"lvgl.resume": {}},
                {"light.turn_on": {"id": "backlight", "brightness": Lambda("return id(screen_bri) / 100.0f;")}}]},
            {"id": "wifi_setup_open", "then": [
                {"lambda": "lv_textarea_set_text(id(ws_ssid), id(wifi_ssid_now).state.c_str());"
                           " lv_textarea_set_text(id(ws_pass), \"\"); lv_obj_set_hidden(id(ws_kb)->obj, true);"
                           " lv_obj_remove_state(id(ws_pass), LV_STATE_FOCUSED); lv_obj_remove_state(id(ws_ssid), LV_STATE_FOCUSED);"},
                {"lvgl.label.update": {"id": "ws_status", "text": Lambda(
                    'return wifi::global_wifi_component->is_connected() ? "Connected to " + id(wifi_ssid_now).state + "  ·  " + id(wifi_ip).state : std::string("Not connected");')}},
                {"lvgl.label.update": {"id": "ws_chip", "text": Lambda(
                    'auto &u = id(c6_update)->update_info;\n'
                    'std::string cur = u.current_version.empty() ? std::string("unknown") : u.current_version;\n'
                    'return "Wi-Fi chip firmware: " + cur + (cur == u.latest_version ? std::string(" (up to date)") : " -> needs " + u.latest_version);')}},
                {"if": {"condition": {"wifi.connected": {}},
                        "then": [lbl_update("wsi_ssid", "return id(wifi_ssid_now).state;"),
                                 lbl_update("wsi_ip", "return id(wifi_ip).state;"),
                                 lbl_update("wsi_rssi", 'float r = id(wifi_rssi).state; if (std::isnan(r)) return std::string("--");\n'
                                            'const char *q = r > -55 ? "Excellent" : r > -67 ? "Good" : r > -75 ? "Fair" : "Weak";\n'
                                            'return str_sprintf("%s  ·  %.0f dBm", q, r);'),
                                 {"lvgl.widget.show": "ws_info"}, {"lvgl.widget.hide": "ws_form"}],
                        "else": [{"lvgl.widget.hide": "ws_info"}, {"lvgl.widget.show": "ws_form"}]}},
                {"lvgl.widget.show": "wifi_setup"}]},
            {"id": "wifi_show_form", "then": [
                {"lambda": "lv_textarea_set_text(id(ws_ssid), \"\"); lv_textarea_set_text(id(ws_pass), \"\");"
                           " lv_obj_set_hidden(id(ws_kb)->obj, true);"
                           " lv_obj_remove_state(id(ws_ssid), LV_STATE_FOCUSED); lv_obj_remove_state(id(ws_pass), LV_STATE_FOCUSED);"},
                {"lvgl.label.update": {"id": "ws_status", "text": "Choose a network"}},
                {"lvgl.widget.hide": "ws_info"}, {"lvgl.widget.show": "ws_form"}]},
            {"id": "wifi_setup_connect", "mode": "single", "then": [
                {"lvgl.label.update": {"id": "ws_status", "text": "Connecting..."}},
                {"wifi.configure": {
                    "ssid": Lambda("return std::string(lv_textarea_get_text(id(ws_ssid)));"),
                    "password": Lambda("return std::string(lv_textarea_get_text(id(ws_pass)));"),
                    "save": True, "timeout": "30s",
                    "on_connect": [{"lvgl.label.update": {"id": "ws_status", "text": "Connected - saved"}},
                                   {"delay": "1500ms"}, {"lvgl.widget.hide": "wifi_setup"}],
                    "on_error": [{"lvgl.label.update": {"id": "ws_status", "text": "Couldn't connect - check name/password (2.4 GHz only)"}}]}}]},
        ],
        "text_sensor": text_sensors + [
            {"platform": "wifi_info", "ip_address": {"id": "wifi_ip", "internal": True, "on_value": [
                ]},
             "ssid": {"id": "wifi_ssid_now", "internal": True},
             "scan_results": {"id": "wifi_scan", "internal": True, "on_value": [{"lambda":
                # "Name: -60dB\n..." -> unique names, strongest first (already sorted by ESPHome)
                'std::string opts; std::string seen = "\\n";\n'
                'size_t pos = 0;\n'
                'while (pos < x.size()) {\n'
                '  size_t nl = x.find(\'\\n\', pos); if (nl == std::string::npos) nl = x.size();\n'
                '  std::string line = x.substr(pos, nl - pos); pos = nl + 1;\n'
                '  size_t c = line.rfind(": "); if (c == std::string::npos || c == 0) continue;\n'
                '  std::string name = line.substr(0, c);\n'
                '  if (seen.find("\\n" + name + "\\n") != std::string::npos) continue;\n'
                '  seen += name + "\\n"; if (!opts.empty()) opts += "\\n"; opts += name;\n'
                '}\n'
                'if (!opts.empty()) lv_dropdown_set_options(id(ws_list)->obj, opts.c_str());'}]}}],
        "sensor": [{"platform": "wifi_signal", "id": "wifi_rssi", "internal": True, "update_interval": "60s"}],
        "interval": [
            {"interval": "1ms", "then": [{"lambda": "deck_perf_tick();"}]},   # perf probe (temporary)
            {"interval": "10s", "then": [{"lambda": "deck_perf_report();"}]},
            *([{"interval": "50ms", "then": [{"lambda": net["dispatch"]}]}] if pc_dynamic else []),   # PC replies
            *([{"interval": "4s", "then": [{"if": {
                "condition": {"and": [{"wifi.connected": {}}, {"lambda": ("static int off_n = 0; if (id(screen_state) == 2 && ++off_n % 4) return false;   // screen off: still ask every 16 s, the buddy's good morning wakes it\n"
                                                                      "if (id(screen_state) != 2 && id(hz_t) == 0 && lv_display_get_inactive_time(NULL) < 2500) return false;" if buddy else
                                                                      "if (id(screen_state) == 2 || lv_display_get_inactive_time(NULL) < 2500) return false;") + "   // not while touching (the request blocks the UI) or screen off\n"
                                                                     "if (id(pc_fail) > 0) { id(pc_fail)--; return false; } return true;"}]},
                "then": [{"script.execute": "pc_fetch"}]}}]}] if pc_dynamic else []),
            {"interval": "1s", "then": [{"lambda":
                "deck_loop_beat++;\n"
                + ("{ static int up = 0; if (up < 20 && ++up == 20) lv_obj_set_hidden(id(boot_ov), true); }   // no PC\n"
                   if pc_dynamic and desk else "") +
                "{ static int shown = 0;   // no update came: don't stay on the update screen\n"
                "  if (lv_obj_has_flag(id(ota_ov), LV_OBJ_FLAG_HIDDEN)) shown = 0;\n"
                "  else if (++shown > 180) { shown = 0; lv_obj_set_hidden(id(ota_ov), true); } }\n"
                "uint32_t idle = lv_display_get_inactive_time(NULL) / 1000;\n"
                + ("{ // Game mode: never dim, never show the idle screen, never switch off (while the PC is really there)\n"
                   "  static uint32_t game_end = 0;   // when it ends, the idle time starts from zero\n"
                   "  if (id(md_game) && id(pc_ok_ms) && millis() - id(pc_ok_ms) < 90000) {\n"
                   "    game_end = millis() | 1; idle = 0;\n"
                   "    bool on = !lv_obj_has_flag(id(idle_clk), LV_OBJ_FLAG_HIDDEN)" + (" && !id(hz_man) && id(hz_t) == 0 && id(tk_s) == 0" if buddy else "") + ";\n"
                   "    if (on || id(screen_state) != 0) { lv_obj_set_hidden(id(idle_clk), true); id(screen_wake)->execute(); }\n"
                   "  } else if (game_end) { idle = std::min(idle, (millis() - game_end) / 1000); }\n"
                   "}\n" if pc_dynamic else "") +
                "if (id(screen_state) == 0 && id(dim_after) > 0 && idle >= (uint32_t) id(dim_after)) {\n"
                f"  id(screen_state) = 1; auto c = id(backlight).turn_on(); c.set_brightness({int(idle.get('dim_brightness', 15)) / 100:.2f}f); c.perform();\n"
                "}\n"
                "if (id(clock_after) > 0 && idle >= (uint32_t) id(clock_after) && id(screen_state) < 2 && !id(air_on)\n"
                "    && (lv_obj_has_flag(id(idle_clk), LV_OBJ_FLAG_HIDDEN)" + (" || id(hz_man)" if buddy else "") + ")) {\n"
                + ("  id(hz_man) = false;\n" if buddy else "") +
                "  id(idle_fill)->execute(); lv_obj_set_hidden(id(idle_clk), false);\n"
                "  auto c = id(backlight).turn_on(); c.set_brightness(std::max(0.08f, id(screen_bri) / 300.0f)); c.perform();\n"
                "}\n"
                "if (id(screen_state) < 2 && id(off_after) > 0 && idle >= (uint32_t) id(off_after)) {\n"
                "  id(screen_state) = 2; lv_obj_set_hidden(id(dimmer), true);\n"
                "  auto c = id(backlight).turn_off(); c.perform(); id(lvgl_ui).set_paused(true, false);\n"
                "}" + BUDDY_TICK}]},
            *([{"interval": "8ms", "then": [{"lambda":
                "if (!lv_obj_has_flag(id(idle_clk), LV_OBJ_FLAG_HIDDEN) && id(screen_state) < 2 && lv_obj_has_flag(id(ota_ov), LV_OBJ_FLAG_HIDDEN)"
                + (" && lv_obj_has_flag(id(ivp_panel), LV_OBJ_FLAG_HIDDEN)" if jobmail_on else "") + ") id(hz_draw)->execute();"}]}] if buddy else []),
            # small Hezi: only while the home screen is really showing, and never while a finger is on the glass
            *([{"interval": "15ms", "then": [{"lambda":
                "if (id(screen_state) >= 2 || !lv_obj_has_flag(id(idle_clk), LV_OBJ_FLAG_HIDDEN) || !lv_obj_has_flag(id(ota_ov), LV_OBJ_FLAG_HIDDEN)\n"
                "    || lv_display_get_inactive_time(NULL) < 500 || lv_tileview_get_tile_active(id(main_tv)) != id(scr_pc)) return;\n"
                "for (auto *o : {" + ", ".join(f"id({x})" for x in popup_ids if x != "dimmer") + "}) if (!lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN)) return;\n"
                "id(hz_peek_draw)->execute();"}]}] if buddy_peek else []),
            {"interval": "3s", "then": [
                *([{"lambda": deck_designs.clock_update(weather)}] if desk else []),
                # green only while Home Assistant itself is connected (state-subscribed client), not log viewers
                {"lambda": "lv_obj_set_style_bg_color(id(ha_dot), lv_color_hex(api::global_api_server->is_connected(true) "
                           f"? {C_OK} : {C_BAD}), 0);"},
                *([{"lambda": ha_widget_lambda}] if ha_widget_lambda else []),
                {"lambda": "deck_crumb_report();"},
                {"if": {"condition": {"lambda": "return !lv_obj_has_flag(id(shade), LV_OBJ_FLAG_HIDDEN);"},
                        "then": [{"script.execute": "shade_refresh"}]}},
                *([{"lambda": IV_TICK}] if jobmail_on else []),
                {"if": {
            "condition": {"wifi.connected": {}},
            "then": [{"lvgl.label.update": {"id": "wifi_icon", "text": glyph("wifi"), "text_color": Raw("0x5EEAD4")}},
                     {"lvgl.label.update": {"id": "net_lbl", "text": "Wi-Fi"}}],
            "else": [{"lvgl.label.update": {"id": "wifi_icon", "text": glyph("wifi-off"), "text_color": Raw(C_BAD)}},
                     {"lvgl.label.update": {"id": "net_lbl", "text": "No Wi-Fi"}}]}}]}],
        "external_components": [
            # patched copy of ESPHome's mipi_dsi (no endless wait for a transfer that never started -> Task WDT)
            # + patched lvgl (PPA rotation no longer waits forever -> Task WDT)
            {"source": {"type": "local", "path": "components"}, "components": ["mipi_dsi", "lvgl"]},
            {"source": {"type": "git", "url": "https://github.com/jtenniswood/espcontrol",
                                            "ref": "main", "path": "components"},
                                 "components": ["gsl3680"], "refresh": "1d"}],
        # Guition's GSL3680 driver + firmware (from the espcontrol project). ESPHome's built-in gsl3670
        # "GUITION-JC8012P4A1" model loads the Seeed D1001 touch firmware instead.
        "touchscreen": [{"platform": "gsl3680", "id": "touch", "display": "panel",
                         "reset_pin": "GPIO22", "interrupt_pin": "GPIO21",
                         # the controller often sends no interrupt on finger-up; poll so taps (release) register
                         "touch_timeout": "50ms",
                         "update_interval": "16ms",   # read touch ~60x/s so swipes/scrolls track your finger
                         "transform": {"swap_xy": (cfg.get("touch") or {}).get("swap_xy", False),
                                       "mirror_x": (cfg.get("touch") or {}).get("mirror_x", True),
                                       "mirror_y": (cfg.get("touch") or {}).get("mirror_y", False)},
                         "on_release": [{"if": {
            "condition": {"lambda": "if (id(screen_state) == 1 && !lv_obj_has_flag(id(idle_clk), LV_OBJ_FLAG_HIDDEN)) return false;   // screensaver: its own wake gesture\n"
                                   "return id(screen_state) != 0 || id(lvgl_ui).is_paused();"},
            "then": [{"script.execute": "screen_wake"}]}}]}],
        "font": fonts,
        **({"image": ([{"platform": "file", "file": "wallpaper.png", "id": "wallpaper", "type": "RGB565"}] if glow_bg else []) +
                     ([{"platform": "file", "file": deck_designs.ORBIT_ART, "id": "ds_wallpaper", "type": "RGB565", "resize": "1280x800"}]
                      if orbit_art else [])} if glow_bg or orbit_art else {}),
        "lvgl": {
            "id": "lvgl_ui",
            "displays": ["panel"],
            "touchscreens": [{"touchscreen_id": "touch", "long_press_time": "600ms"}],
            "rotation": int(cfg["rotation"]),
            # 1/8-screen buffer -> fits in fast internal RAM (a 100% buffer lives in slow PSRAM)
            "buffer_size": f"{int(cfg.get('lvgl_buffer', 12))}%",
            "default_font": "font_md",
            **({"gradients": gradients} if gradients else {}),
            "bg_color": Raw(C_BG),
            "text_color": Raw(C_TEXT),
            "theme": {"button": {"bg_color": Raw(C_TILE), "radius": 22, "shadow_width": 0, "text_color": Raw(C_TEXT)},
                      "slider": {"bg_opa": "COVER"}},
            "style_definitions": [
                {"id": "glass_tile", "radius": 20, "border_width": 0 if desk else 2, **border(0.36), "pad_all": 18, "shadow_width": 0, "text_color": Raw(C_TEXT), **glass_fill},
                {"id": "glass_panel", "border_width": 0, **border(0.18),
                 "shadow_width": 0, "text_color": Raw(C_TEXT), **glass_fill},
                {"id": "glass_chip", "radius": 26, "border_width": 0, **border(0.18), "shadow_width": 0, "pad_left": 18, "pad_right": 18, "pad_top": 0,
                 "pad_bottom": 0, "text_color": Raw(C_TEXT), **glass_fill},
                {"id": "glass_btn", "bg_color": Raw("0xFFFFFF"), "bg_opa": "12%", "radius": 22, "border_width": 2,
                 "border_color": Raw("0xFFFFFF"), "border_opa": "28%", "shadow_width": 0, "text_color": Raw(C_TEXT),
                 "pad_all": 0},
                {"id": "glass_card", "radius": 36, "border_width": 2, "border_color": Raw("0xFFFFFF"),
                 "border_opa": "18%", "text_color": Raw(C_TEXT),
                 **({"bg_opa": "COVER", "bg_grad": "g_card", "shadow_color": Raw("0x000000"), "shadow_width": 80,
                     "shadow_opa": "50%", "shadow_offset_y": 30} if full_fx else
                    {"bg_color": Raw("0x1A1F33"), "bg_opa": "COVER", "shadow_width": 0})},
                {"id": "circle_chip", "width": 64, "height": 64, "radius": 32, "border_width": 0, "pad_all": 0,
                 "text_color": Raw(C_TEXT),
                 **({"bg_color": Raw("0xFFFFFF"), "bg_opa": "12%"} if glow_bg else
                    {"bg_color": mix("0xFFFFFF", mix("0xFFFFFF", BASE, 0.08), 0.12), "bg_opa": "COVER"})},
                {"id": "badge_style", "text_font": "font_xs", "text_color": Raw("0xC8CED8"), "bg_color": Raw("0xFFFFFF"),
                 "bg_opa": "12%", "radius": 12, "pad_left": 10, "pad_right": 10, "pad_top": 3, "pad_bottom": 3},
                {"id": "nav_style", "bg_opa": "TRANSP", "radius": 30, "border_width": 0, "shadow_width": 0,
                 "text_color": Raw(C_MUTED), "pad_left": 15, "pad_right": 15, "pad_top": 0, "pad_bottom": 0},
                {"id": "round_btn", "bg_color": Raw("0xFFFFFF"), "bg_opa": "12%", "border_width": 0,
                 "shadow_width": 0, "text_color": Raw(C_TEXT)},
            ],
            "top_layer": {"widgets": top_layer["widgets"] + ([air_bar()] if pc_dynamic else []) + ([boot_cover()] if pc_dynamic and desk else []) + [idle_clock(), ota_screen()]},
            "pages": lv_pages,
        },
    }
    if public:
        doc = deck_public.convert(doc, HZ_ROWS)
    out = HERE / f"{cfg['name']}.yaml"
    out.write_text(encoding="utf-8", data="# GENERATED by deckgen.py from deck.yaml - edit deck.yaml, not this file\n" +
                   yaml.dump(doc, Dumper=Dumper, sort_keys=False, allow_unicode=True, width=140))
    print(f"Built {out.name}: {len(pages)} tile page(s), {tile_no} tiles" + (", media page" if media else "") +
          f", {len(icon_glyphs)} icons")


# ----------------------------------------------------------------------------
# PREVIEW: deck.yaml -> preview/*.html (same geometry/colours/fonts as the panel)
# ----------------------------------------------------------------------------
def _hex(c):
    c = str(c)
    return "#" + (c[2:] if c.startswith("0x") else c.lstrip("#"))


def render_preview(cfg: dict, states: dict, out_dir: Path) -> list[Path]:
    """Glass design, same geometry/colours/fonts as the firmware (1280x800)."""
    import html as H
    cols, rows = cfg["grid"]["columns"], cfg["grid"]["rows"]
    pages = []
    for p in cfg.get("pages", []):
        tl = p.get("tiles", [])
        for k in range(0, max(len(tl), 1), cols * rows):
            pages.append({**p, "tiles": tl[k:k + cols * rows],
                          "name": p["name"] + (f" {k // (cols * rows) + 1}" if len(tl) > cols * rows else "")})
    media = cfg.get("media")
    navs = [(pg["name"], glyph(pg.get("icon", "mdi:view-dashboard"))) for pg in pages] + ([("Media", glyph("music"))] if media else [])
    wx = states.get(cfg.get("weather") or "", {})
    hx = lambda c: "#" + str(c)[2:] if str(c).startswith("0x") else str(c)
    bd = lambda txt: f'<span class="bd">{H.escape(bidi(str(txt)))}</span>'
    fonts = "../fonts"
    css = f"""
@font-face{{font-family:T;src:url({fonts}/Heebo_400Regular.ttf);font-weight:400}}
@font-face{{font-family:T;src:url({fonts}/Heebo_500Medium.ttf);font-weight:500}}
@font-face{{font-family:T;src:url({fonts}/Heebo_600SemiBold.ttf);font-weight:600}}
@font-face{{font-family:I;src:url({fonts}/materialdesignicons-webfont.ttf)}}
*{{box-sizing:border-box;margin:0}} body{{width:1280px;height:800px;overflow:hidden;font-family:T;color:#F8FAFC;position:relative;background:#0A0F1E}}
.bg{{position:absolute;inset:0;background:radial-gradient(circle 600px at 154px 64px,rgba(124,58,237,.55),rgba(124,58,237,0)),
 radial-gradient(circle 520px at 998px 0,rgba(37,99,235,.45),rgba(37,99,235,0)),radial-gradient(circle 600px at 1178px 704px,rgba(20,184,166,.42),rgba(20,184,166,0))}}
.i{{font-family:I;line-height:1}}.bd{{unicode-bidi:bidi-override;direction:ltr}}
.glass{{background:linear-gradient(135deg,rgba(255,255,255,.16),rgba(255,255,255,.05));border:2px solid rgba(255,255,255,.18)}}
.hdr{{position:absolute;top:0;left:0;right:0;height:104px;display:flex;align-items:center;padding:0 32px;gap:20px}}
.clock{{font-size:56px;font-weight:600}} .hl{{display:flex;flex-direction:column;gap:2px}} .greet{{font-size:22px;font-weight:500}} .date{{font-size:18px;color:#9AA3B2}}
.chips{{margin-left:auto;display:flex;gap:12px}} .chip{{height:52px;border-radius:26px;display:flex;align-items:center;gap:10px;padding:0 18px;font-size:20px;font-weight:500}}
.chip .i{{font-size:28px}} .dot{{width:10px;height:10px;border-radius:5px}}
.grid{{position:absolute;top:104px;left:28px;width:1224px;height:584px;display:grid;grid-template-columns:repeat({cols},1fr);grid-template-rows:repeat({rows},1fr);gap:18px}}
.tile{{border-radius:28px;padding:20px;position:relative}}
.tile .ic{{width:64px;height:64px;border-radius:32px;background:rgba(255,255,255,.12);display:flex;align-items:center;justify-content:center;font-size:36px}}
.tile .nm{{position:absolute;left:20px;right:20px;bottom:48px;font-size:24px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.tile .st{{position:absolute;left:20px;right:20px;bottom:20px;font-size:18px;color:#9AA3B2;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.badge{{position:absolute;top:22px;right:20px;font-size:16px;padding:3px 10px;border-radius:12px;background:rgba(255,255,255,.12);color:#C8CED8}}
.more{{position:absolute;top:18px;right:20px;font-size:28px;color:#9AA3B2}}
.tile.on{{border-color:color-mix(in srgb,var(--a) 70%,transparent);background:linear-gradient(135deg,color-mix(in srgb,var(--a) 32%,transparent),color-mix(in srgb,var(--a) 10%,transparent));box-shadow:0 0 36px -6px color-mix(in srgb,var(--a) 45%,transparent)}}
.tile.on .ic{{background:var(--a);color:#0A0F1E}} .tile.on .st{{color:var(--a)}} .tile.na{{opacity:.5}}
.nav{{position:absolute;bottom:18px;left:50%;transform:translateX(-50%);height:80px;border-radius:40px;display:flex;align-items:center;gap:6px;padding:0 10px}}
.nb{{height:60px;min-width:60px;border-radius:30px;display:flex;align-items:center;justify-content:center;gap:10px;color:#9AA3B2;font-size:20px;font-weight:500;padding:0 15px}}
.nb .i{{font-size:30px}} .nb.act{{background:rgba(255,255,255,.2);color:#F8FAFC;padding:0 22px}}
.ov{{position:absolute;inset:0;background:rgba(5,8,18,.55);display:flex;align-items:center;justify-content:center}}
.card{{border-radius:36px;position:relative;background:linear-gradient(135deg,rgba(40,46,70,.94),rgba(20,24,40,.94));border:2px solid rgba(255,255,255,.18);box-shadow:0 30px 80px rgba(0,0,0,.5)}}
.btn{{border-radius:22px;display:flex;align-items:center;justify-content:center;gap:10px;font-size:20px;font-weight:500;background:rgba(255,255,255,.12);border:2px solid rgba(255,255,255,.14)}}
.media{{position:absolute;top:104px;bottom:112px;left:48px;right:48px;text-align:center}}
.rb{{border-radius:50%;background:rgba(255,255,255,.12);border:2px solid rgba(255,255,255,.14);display:flex;align-items:center;justify-content:center;font-size:72px}}
"""
    t_ = wx.get("attributes", {}).get("temperature", "--")
    cond = (wx.get("state") or "").replace("partlycloudy", "partly cloudy").replace("-", " ").capitalize()
    wxi = {"sunny": "weather-sunny", "clear-night": "weather-night", "cloudy": "weather-cloudy",
           "partlycloudy": "weather-partly-cloudy", "rainy": "weather-rainy", "pouring": "weather-pouring"}
    gname = cfg.get("greeting_name")
    header = ('<div class="hdr"><div class="clock">18:14</div><div class="hl"><div class="greet">'
              + H.escape("Good evening" + (f", {gname}" if gname else "")) + '</div><div class="date">Thursday, 10 December</div></div><div class="chips">'
              + (f'<div class="chip glass"><span class="i" style="color:#FCD34D">{glyph(wxi.get(wx.get("state"), "weather-cloudy"))}</span>{t_}°'
                 f'<span style="color:#9AA3B2">{H.escape(cond)}</span></div>' if wx else "")
              + f'<div class="chip glass"><span class="i" style="color:#5EEAD4">{glyph("wifi")}</span>Wi-Fi</div>'
              + f'<div class="chip glass"><span class="i">{glyph("home-assistant")}</span><span class="dot" style="background:#34D399"></span>Home</div></div></div>')

    def nav(active):
        return '<div class="nav glass">' + "".join(
            f'<div class="nb{" act" if k == active else ""}"><span class="i">{ic}</span>' + (bd(n) if k == active else "") + "</div>"
            for k, (n, ic) in enumerate(navs)) + "</div>"

    on_states = {"on", "open", "playing", "unlocked", "heat", "cool", "heat_cool", "auto", "dry", "fan_only",
                 "armed_home", "armed_away", "armed_night"}

    def tile_html(t):
        ent = t.get("entity")
        st = states.get(ent, {}) if ent else {}
        s_, a = st.get("state", ""), st.get("attributes", {})
        dom = ent.split(".")[0] if ent else "action"
        kind = tile_kind(t)
        lit = bool(ent) and s_ in on_states and (kind == "toggle" or dom in ("binary_sensor", "climate", "alarm_control_panel", "person"))
        acc = hx(t.get("color", ACCENT.get(dom, DEFAULT_ACCENT)))
        hold = t.get("hold") or t.get("pc_hold")
        tap = t.get("tap") or t.get("action") or t.get("pc") or t.get("tap_when_on") or t.get("tap_when_off")
        if t.get("pc"):
            label = t.get("hint", shortcut_label(t["pc"]))
        elif not ent:
            label = t.get("hint", "Run")
        elif t.get("detail_entity") and lit:
            label = f'{states.get(t["detail_entity"], {}).get("state", "")} min'
        elif dom == "light":
            label = f'{round(int(a.get("brightness", 255)) * 100 / 255)}%' if s_ == "on" else s_.title()
        elif dom == "climate":
            label = f'{s_.replace("_", " ").title()} · {a.get("current_temperature", "")}°'
        elif dom in ("sensor", "number", "input_number"):
            label = f'{s_}{t.get("unit", "")}'
        elif kind == "action":
            label = t.get("hint", "Scene" if dom == "scene" else "Run")
        else:
            label = s_.replace("_", " ").capitalize()
        badge = t.get("badge")
        if badge is None:
            badge = ("Hold" if hold and not tap else "Hold to unlock" if dom == "lock" else
                     "..." if dom == "light" and kind == "toggle" and not hold else "")
        bh = (f'<div class="more i">{glyph("dots-horizontal")}</div>' if badge == "..." else
              f'<div class="badge">{H.escape(badge)}</div>' if badge else "")
        cls = "tile glass" + (" on" if lit else "") + (" na" if s_ in ("unavailable",) else "")
        return (f'<div class="{cls}" style="--a:{acc}"><div class="ic i">{glyph(tile_icon(t))}</div>{bh}'
                f'<div class="nm">{bd(t.get("name") or pretty_id(ent))}</div><div class="st">{bd(label)}</div></div>')

    out_dir.mkdir(exist_ok=True)
    for old in out_dir.glob("*.html"):
        old.unlink()
    files = []
    is_pc = lambda p: p.get("screen") == "pc" or (p.get("screen") != "home" and any(
        t.get("pc") or t.get("pc_hold") for t in p.get("tiles", [])))
    pc_secs = [p for p in cfg.get("pages", []) if is_pc(p)]
    ha_secs = [p for p in cfg.get("pages", []) if not is_pc(p)]
    sec_css = (".scr{position:absolute;top:96px;left:28px;width:1224px;height:612px;overflow:hidden}"
               ".sh{display:flex;align-items:center;gap:10px;height:40px;margin:4px 0 12px 6px;font-size:30px;font-weight:600}"
               ".sh .i{font-size:28px;color:#9AA3B2}.wrap{display:flex;flex-wrap:wrap;gap:18px;margin-bottom:12px}"
               ".wrap .tile{width:230px}.nav2 .nb{min-width:60px}")

    def nav2(active):
        items = [("Home", glyph("home")), ("PC", glyph("monitor"))]
        return '<div class="nav glass nav2">' + "".join(
            f'<div class="nb{" act" if k == active else ""}"><span class="i">{ic}</span>' + (bd(n) if k == active else "") + "</div>"
            for k, (n, ic) in enumerate(items)) + "</div>"

    def screen(secs, headers, h):
        out = '<div class="scr">'
        for p in secs:
            if headers:
                out += f'<div class="sh"><span class="i">{glyph(p.get("icon", "mdi:view-dashboard"))}</span>{bd(p["name"])}</div>'
            tw = (1224 - 5 * 18) // 6 if h == 182 and len(p.get("tiles", [])) > 15 else 230
            out += '<div class="wrap">' + "".join(tile_html(t).replace('style="--a:', f'style="height:{h}px;width:{tw}px;--a:', 1)
                                                for t in p.get("tiles", [])) + "</div>"
        return out + "</div>"

    def write(name, body, height=800):
        f = out_dir / f"{name}.html"
        flat = "" if str(cfg.get("background", "flat")).lower() == "glow" else (
            ".bg{background:#0B0F1E!important}.glass{background:#1C2030!important;border-color:#33374A!important}"
            ".tile.on{box-shadow:none!important;background:color-mix(in srgb,var(--a) 24%,#0B0F1E)!important;border-color:var(--a)!important}")
        f.write_text(f'<!doctype html><meta charset="utf-8"><style>{css}{sec_css}{flat}body{{height:{height}px}}</style>'
                     f'<body><div class="bg"></div>{body}</body>', encoding="utf-8")
        files.append(f)

    lay = HERE / "pc_layout.json"
    if (cfg.get("pc") or {}).get("host") and lay.exists():     # dynamic PC screen: centred icon + name, coloured icons
        icons = json.loads((HERE / "pc_icons.json").read_text(encoding="utf-8")) if (HERE / "pc_icons.json").exists() else {}
        tiles = json.loads(lay.read_text(encoding="utf-8")).get("tiles", [])[:PC_SLOTS]
        tw = (1224 - 5 * 18) // 6
        cells = ""
        for t in tiles:
            ic = t.get("icon", "apps")
            cp = icons.get(ic) or icons.get("apps", "F003B")
            fam = "SI" if ic.startswith("si:") else "I"
            cells += (f'<div class="tile glass" style="width:{tw}px;height:182px;display:flex;flex-direction:column;align-items:center;'
                      f'justify-content:center;gap:12px"><div class="ic" style="width:76px;height:76px;border-radius:38px;font-family:{fam};'
                      f'font-size:{34 if fam == "SI" else 36}px;color:{t.get("color", "#F8FAFC")}">{chr(int(cp, 16))}</div>'
                      f'<div style="font-size:24px;font-weight:500;max-width:100%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">'
                      f'{bd(t.get("name", ""))}</div></div>')
        si_face = f"@font-face{{font-family:SI;src:url({fonts}/SimpleIcons.ttf)}}"
        write("01-pc", f'<style>{si_face}</style>' + header + f'<div class="scr"><div class="wrap">{cells}</div></div>' + nav2(1))
    else:
        write("01-pc", header + screen(pc_secs, len(pc_secs) > 1, 182) + nav2(1))
    write("02-home-assistant", header + screen(ha_secs, True, 172) + nav2(0))   # first screenful; it scrolls on the panel
    base = header + screen(ha_secs, True, 172) + nav2(0)
    all_tiles = [t for p in ha_secs for t in p.get("tiles", [])]

    def card(icon, color, title, sub, body, h):
        return (f'<div class="ov"><div class="card" style="width:880px;height:{h}px;padding:36px">'
                f'<div style="display:flex;align-items:center;gap:18px"><div class="i" style="width:64px;height:64px;border-radius:32px;'
                f'background:{color};color:#0A0F1E;display:flex;align-items:center;justify-content:center;font-size:36px">{glyph(icon)}</div>'
                f'<div><div style="font-size:30px;font-weight:600">{bd(title)}</div><div style="font-size:18px;color:#9AA3B2">{bd(sub)}</div></div>'
                f'<div class="btn" style="margin-left:auto;width:64px;height:64px"><span class="i" style="font-size:28px">{glyph("close")}</span></div></div>'
                f'{body}</div></div>')
    tt = next((t for t in all_tiles if t.get("timer")), None)
    if tt:
        st = states.get(tt.get("entity"), {})
        det = states.get(tt.get("detail_entity", ""), {}).get("state", "")
        sub = f"{det} min left" if st.get("state") == "on" and det else st.get("state", "off").title()
        mins = tt["timer"].get("minutes", [15, 30, 45, 60])
        body = ('<div style="font-size:18px;color:#9AA3B2;margin-top:28px">Turn on for</div><div style="display:flex;gap:14px;margin-top:10px">'
                + "".join(f'<div class="btn" style="width:150px;height:72px">{m} min</div>' for m in mins) + '</div>'
                f'<div class="btn" style="width:180px;height:64px;margin-top:30px;background:rgba(248,113,113,.22);border-color:rgba(248,113,113,.6)">'
                f'<span class="i" style="font-size:28px">{glyph("power")}</span>Off</div>')
        write("03-boiler-popup", base + card("mdi:fire", "#FB923C", tt.get("name", "Boiler"), sub, body, 340))
    ct = next((t for t in all_tiles if (t.get("entity") or "").startswith("climate.")), None)
    if ct:
        st = states.get(ct["entity"], {}); a = st.get("attributes", {})
        cur = st.get("state", "off")
        modes = [("off", "power", "Off"), ("cool", "snowflake", "Cool"), ("heat", "fire", "Heat"), ("dry", "water-percent", "Dry"),
                 ("fan_only", "fan", "Fan"), ("auto", "thermostat-auto", "Auto")]
        body = ('<div style="text-align:center;font-size:18px;color:#9AA3B2;margin-top:14px">Set to</div>'
                '<div style="display:flex;justify-content:center;align-items:center;gap:36px;margin-top:6px">'
                f'<div class="btn" style="width:84px;height:84px;border-radius:42px"><span class="i" style="font-size:40px">{glyph("minus")}</span></div>'
                f'<div style="width:170px;text-align:center;font-size:52px;font-weight:600">{int(float(a.get("temperature", 24)))}°</div>'
                f'<div class="btn" style="width:84px;height:84px;border-radius:42px"><span class="i" style="font-size:40px">{glyph("plus")}</span></div></div>'
                '<div style="font-size:18px;color:#9AA3B2;margin-top:20px">Mode</div><div style="display:flex;justify-content:space-between;margin-top:10px">'
                + "".join(f'<div class="btn" style="width:124px;height:64px;{"background:#2DD4BF;color:#06201C;border:0" if m == cur else ""}">'
                          f'<span class="i" style="font-size:26px">{glyph(g)}</span>{lbl}</div>' for m, g, lbl in modes) + '</div>')
        sub = f'{cur.replace("_", " ").title()} · {a.get("current_temperature", "")}°'
        write("04-ac-popup", base + card("mdi:thermostat", "#FB923C", ct.get("name", "AC"), sub, body, 440))
    return files


def cmd_preview(a):
    cfg = {**default_settings(), **(yaml.safe_load(deck_file().read_text(encoding="utf-8")) or {})}
    states = {}
    if a.url and a.token:
        _, states, _ = asyncio.run(fetch_live(a.url, a.token, None, need_dashboard=False))
    elif a.states:
        states = json.loads(Path(a.states).read_text(encoding="utf-8"))
    files = render_preview(cfg, states, HERE / "preview")
    print(f"Wrote {len(files)} preview page(s) to preview/ - open them in a browser (1280x800 = the panel)")
    for f in files:
        print("  ", f.name)


def cmd_flash(a):
    """build + compile + 'System update' screen on the panel + upload, with the project's own ESPHome (.venv)."""
    import subprocess
    bin_dir, ext = (".venv/Scripts", ".exe") if sys.platform == "win32" else (".venv/bin", "")
    tool = lambda n, fallback: str(HERE / bin_dir / (n + ext)) if (HERE / bin_dir / (n + ext)).exists() else fallback
    py, esp = tool("python", sys.executable), tool("esphome", "esphome")
    cfg = yaml.safe_load(deck_file().read_text(encoding="utf-8")) or {}
    name = cfg.get("name", "smartdeck")
    target, dev = f"{name}.yaml", a.device or f"{name}.local"
    for cmd in ([py, str(HERE / "deckgen.py"), "build"], [esp, "compile", target]):
        if subprocess.run(cmd, cwd=HERE).returncode:
            sys.exit(f"Stopped: {' '.join(cmd[1:])} failed (see above). Nothing was sent to the panel.")
    if not re.match(r"(?i)com\d+$|/dev/", dev):      # over Wi-Fi: let the panel show its update screen first
        port = int((cfg.get("pc") or {}).get("port", 8765))
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/panel/updating", data=b"{}", method="POST")
            with urllib.request.urlopen(req, timeout=20) as r:
                shown = json.load(r).get("shown")
        except (OSError, ValueError):
            shown = False
        print("The panel shows its update screen." if shown else
              "The panel didn't confirm its update screen (agent or panel busy) - updating anyway.")
    sys.exit(subprocess.run([esp, "upload", target, "--device", dev], cwd=HERE).returncode)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("import", help="import a Home Assistant dashboard into deck.yaml")
    i.add_argument("--file", help="dashboard YAML/JSON (Raw configuration editor)")
    i.add_argument("--url", help="Home Assistant URL, e.g. http://homeassistant.local:8123")
    i.add_argument("--token", help="long-lived access token")
    i.add_argument("--dashboard", help="dashboard url_path (default: main dashboard)")
    i.add_argument("--homedash", help="path to your homedash layout.json: mirror its rooms/routines/boiler/locks")
    i.add_argument("--homedash-url", help="URL the panel uses for homedash routines, e.g. https://homedash.example.com")
    i.add_argument("--by-area", action="store_true", help="ignore dashboard cards, make one page per HA area")
    i.add_argument("--overwrite", action="store_true", help="reset all settings in deck.yaml, not just pages")
    b = sub.add_parser("build", help="generate the ESPHome YAML from deck.yaml")
    b.add_argument("--deck", help="another config file, e.g. package/deck.public.yaml")
    b.add_argument("--model", help="panel_model, instead of the one in the config")
    fl = sub.add_parser("flash", help="build, compile and install on the panel (Wi-Fi, or --device COM5 for USB)")
    fl.add_argument("--device", help="COM port for USB, or the panel's address (default: <name>.local)")
    pv = sub.add_parser("preview", help="render deck.yaml as 1280x800 HTML pages (live states with --url/--token)")
    pv.add_argument("--url"); pv.add_argument("--token"); pv.add_argument("--states", help="states JSON (testing)")
    a = ap.parse_args()
    {"import": cmd_import, "build": cmd_build, "flash": cmd_flash, "preview": cmd_preview}[a.cmd](a)


if __name__ == "__main__":
    main()
