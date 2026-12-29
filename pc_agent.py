#!/usr/bin/env python3
"""
SmartDeck PC agent - runs the panel's PC buttons on this computer (Windows, or macOS via mac_platform.py).
Several computers can each run an agent; the panel's switch button picks which one it controls.

The panel only sends a tile id; the agent looks the action up in deck.yaml, so a stolen
token can only press the buttons you defined - never run arbitrary commands.

  python pc_agent.py            # run in the foreground (Ctrl+C to stop)
  python pc_agent.py --install  # start automatically at Windows logon (Task Scheduler, no admin)
  python pc_agent.py --test vscode   # run a tile by name/id locally, no panel needed

deck.yaml:
  pc:
    host: 192.168.1.50      # this PC's LAN IP (reserve it in your router)
    port: 8765

  tile examples (any page):
    - {name: VS Code,    icon: mdi:microsoft-visual-studio-code, pc: {open: code}}
    - {name: Mute mic,   icon: mdi:microphone-off,  pc: {mic: toggle, device: Yeti}}   # system-wide; needs: pip install pycaw
    - {name: Screenshot, icon: mdi:monitor-screenshot, pc: {keys: win+shift+s}}
    - {name: Play/Pause, icon: mdi:play-pause,      pc: {keys: play_pause}}
    - {name: GitHub,     icon: mdi:github,          pc: {open: "https://github.com"}}   # URLs open in your default browser
    - {name: Browser,    icon: mdi:web,             pc: {browser: ""}}                   # default browser (or browser: <url>)
    - {name: Deploy,     icon: mdi:rocket-launch,   pc: {run: "wt -d C:/code/app powershell -NoExit ./deploy.ps1"}}
    - {name: Signature,  icon: mdi:draw,            pc: {type: "Best regards, Alex"}}
    - {name: Copy+Paste, icon: mdi:content-paste,   pc: [{keys: ctrl+c}, {wait: 0.2}, {keys: ctrl+v}]}

Token: secrets.yaml -> pc_token (same file the firmware build uses).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

import deck_features
import deck_setup
import signalrgb_sync

HERE = Path(__file__).resolve().parent
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
if IS_MAC:
    import mac_platform as mac          # macOS versions of the Windows-only parts (keys, sound, lock, autostart...)


def tile_id(spec) -> str:
    """Stable id for a pc action - deckgen.py computes the same value."""
    return hashlib.sha1(json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


# ---------------------------------------------------------------- PC layout (edited live by SmartDeck Editor)
LAYOUT_FILE = HERE / "pc_layout.json"
ICONS_FILE = HERE / "pc_icons.json"
MAX_SLOTS = 24                  # panel has 24 tile slots; the grid (cols x rows) decides how many show
GRIDS = {(4, 2), (4, 3), (5, 3), (6, 3), (6, 4), (8, 3)}
ICON_SIZES = ("s", "m", "l")
# widgets share the grid with buttons (1 or 2 tiles wide); codes as the panel knows them
WIDGETS = {"stats": 1, "np": 2, "ha": 3}
# panel colour themes (applied live, no reflash): background, tile, tile border, icon circle
THEMES = {
    "Pro Dark":   {"bg": "#0B0D12", "tile": "#151922", "border": "#232937", "chip": "#151922", "text": "#F1F3F7", "muted": "#8A93A6", "accent": "#7C5CFF"},
    "Teal":       {"bg": "#041615", "tile": "#0A2B2A", "border": "#17524F", "chip": "#0F3D3A", "text": "#E6FFFB", "muted": "#7FB5AE", "accent": "#2DD4BF"},
    "Midnight":   {"bg": "#0B0F1E", "tile": "#1F2330", "border": "#383C4D", "chip": "#363A4A"},
    "Graphite":   {"bg": "#121212", "tile": "#1E1E1E", "border": "#333333", "chip": "#2C2C2C"},
    "OLED Black": {"bg": "#000000", "tile": "#111111", "border": "#262626", "chip": "#1F1F1F"},
    "Ocean":      {"bg": "#06172A", "tile": "#0E2740", "border": "#1E3D5C", "chip": "#1A3654"},
    "Forest":     {"bg": "#08160F", "tile": "#11261B", "border": "#21402E", "chip": "#1C3727"},
    "Plum":       {"bg": "#150B22", "tile": "#241634", "border": "#3A2752", "chip": "#33224A"},
    "Ember":      {"bg": "#1A0E0A", "tile": "#2A1812", "border": "#44291F", "chip": "#3B241B"},
    "Slate":      {"bg": "#1E293B", "tile": "#2B384D", "border": "#3F4E66", "chip": "#3A4860"},
    # light themes: dark text (the panel swaps every white / grey text colour for these)
    "Daylight":   {"bg": "#E9EDF3", "tile": "#FFFFFF", "border": "#D3D9E3", "chip": "#E6EAF1", "text": "#111827", "muted": "#5B6475"},
    "Paper":      {"bg": "#F2EDE3", "tile": "#FFFDF8", "border": "#E0D8C8", "chip": "#EEE7D9", "text": "#2B2620", "muted": "#776E62"},
    "Mint":       {"bg": "#E3F2EC", "tile": "#FFFFFF", "border": "#C7E1D7", "chip": "#DAEFE7", "text": "#10302A", "muted": "#557069"},
    "Sky":        {"bg": "#E3EEFA", "tile": "#FFFFFF", "border": "#C6D8EE", "chip": "#D9E7F7", "text": "#0F2A44", "muted": "#557089"},
    # futuristic themes: tinted text + their own accent (widget bars, sliders, highlighted buttons)
    "Matrix":     {"bg": "#000A03", "tile": "#03170A", "border": "#0B3B1C", "chip": "#062812", "text": "#7CFFA0", "muted": "#2FA35A", "accent": "#00FF41"},
    "Tron":       {"bg": "#00070F", "tile": "#03182A", "border": "#0A3A5C", "chip": "#06263F", "text": "#D2F7FF", "muted": "#5AA9C4", "accent": "#00E5FF"},
    "Cyberpunk":  {"bg": "#0D0221", "tile": "#1C0B3B", "border": "#3D1A6E", "chip": "#2B1154", "text": "#FCEFFF", "muted": "#B48BD9", "accent": "#FF2A6D"},
    "Synthwave":  {"bg": "#1A0B2E", "tile": "#2C1250", "border": "#4C1D80", "chip": "#3B1866", "text": "#FFE9F8", "muted": "#C68ADB", "accent": "#FF9E3D"},
    "Gamer":      {"bg": "#07070C", "tile": "#13131D", "border": "#2A2A40", "chip": "#1E1E2E", "text": "#F8FAFC", "muted": "#8E8EA8", "accent": "#FF2E4C"},
}
# Screen geometry is independent of a shortcut mode and the user's original Desk grid.
# The first theme in each group is the default when selecting that screen.
DESIGNS = {
    "desk":  {"name": "Desk", "cols": 0, "theme": "OLED Black"},
    "orbit": {"name": "Orbit", "cols": 6, "theme": "Orbit"},
    "relay": {"name": "Relay", "cols": 4, "theme": "Relay"},
    "pulse": {"name": "Pulse", "cols": 4, "theme": "Pulse Mint"},
}
# bg, surface, outline, text, secondary, accent, sidebar, icon, ribbon, second ribbon, on-accent
PRESETS = {
    "Orbit":          "060C1C 14233C 354665 F5F8FF B6C5E1 A9D8FF 101931 D6E7FF FFD844 FFAC2A 0C203D",
    "Relay":          "DADEDA F8F9F6 C2C6C3 191C1E 515656 FF572B 232625 191C1E FF592D FFAE76 151616",
    "Pulse Mint":     "050808 151A1A 232C29 EEF8F5 9AA9A6 75F3CE 0C1B19 DEEBE8 46FFE3 B6FF95 092118",
    "Pulse Amethyst": "0C0B1D 211E3D 3D355D F6F4FF B7B3D6 C9AEFF 1B1537 D8CCFF CFA0FF 69EAFF 1D103B",
    "Pulse Glacier":  "DBE9FB F8FBFF C9D9EE 102442 485F7C 174BC1 EDF5FF 23499A 206FFF 0AA2D5 FFFFFF",
    "Pulse Ember":    "100E0E 282321 443630 FFF2E4 C6B4A8 FF9555 1C1716 F3D7BB FF7D32 FFCF74 2E1308",
    "Pulse Sakura":   "F7E2E2 FFFAF7 E9CED2 422138 775268 A12659 FFF1EC 992C58 EC4074 FF8646 FFFFFF",
    "Pulse Volt":     "0A0C0C 1C1F1D 373C34 F6F9EE B0B9AF CEFC4E 121612 EDFAE6 DCFF4F 88E331 151B0D",
    "Pulse Carbon":   "000000 111111 333333 F9F9F9 A5A6A8 E1E3E5 090909 E1E1E3 FFFFFF 878A90 0D0D0D",
}
for _name, _colors in PRESETS.items():
    _parts = "bg tile border text muted accent side key hz hz2 on".split()
    _p = dict(zip(_parts, ("#" + c for c in _colors.split()), strict=True))
    THEMES[_name] = dict(_p, chip=_p["tile"], tb=_p["border"])

LIVE_THEME = "SignalRGB"                         # follows SignalRGB's colours (signalrgb_sync.py); until they arrive: teal
THEMES[LIVE_THEME] = signalrgb_sync.palette(0.45)
_live = {"rev": 0}

for _t in THEMES.values():                      # dark themes: white text, grey secondary text
    _t.setdefault("text", "#F8FAFC")
    _t.setdefault("muted", "#9AA3B2")
COLOR_PARTS = ("bg", "tile", "border", "chip", "text", "muted", "accent")     # what the editor's colour pickers can change
# colours the firmware uses itself; the panel recolours by "same colour as before", so a picked one must not equal these
_FIXED_COLORS = {"#FFFFFF", "#F87171", "#34D399", "#FBBF24", "#06201C"}
_layout_lock = threading.Lock()


def clean_colors(colors) -> dict:
    """{theme: {part: "#RRGGBB"}} with everything unknown dropped."""
    out = {}
    for th, parts in (colors.items() if isinstance(colors, dict) else ()):
        if th in THEMES and isinstance(parts, dict):
            ok = {p: v.upper() for p, v in parts.items()
                  if p in COLOR_PARTS and isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)}
            if ok:
                out[th] = ok
    return out


def theme_colors(d: dict) -> dict:
    """The active theme with the user's own colours on top, as the panel gets it."""
    name = d.get("theme", "Midnight")
    base = THEMES.get(name, THEMES["Midnight"])
    own = clean_colors(d.get("colors")).get(name, {})
    th = {**base, **own}
    if "tile" in own and "chip" not in own and base["chip"] == base["tile"]:
        th["chip"] = own["tile"]                    # themes without icon circles stay that way
    if "border" in own:
        th["tb"] = own["border"]                    # exact tile outline (otherwise the panel brightens the theme's)
    ink = ("text", "muted", "accent", "bg")
    for p in ink:                                   # keep these four distinct (off by 1 = invisible), see _FIXED_COLORS
        if p in own:
            taken = _FIXED_COLORS | {str(th.get(q, "")).upper() for q in ink if q != p}
            v = int(own[p][1:], 16)
            while f"#{v:06X}" in taken:
                v = v - 1 if v & 0xFF else v + 1 if f"#{v + 1:06X}" not in taken else v + 2
            th[p] = f"#{v:06X}"
    return th

# Work / Game / Fun: each mode has its own tiles (mode 0 = the layout's "tiles"); the panel shows the active one.
# "apps": exe names that switch to the mode when they come to the front (manual pick on the panel holds until then)
_DISCORD = {"open": str(Path.home() / r"AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Discord.lnk")}
DEFAULT_MODES = [
    {"name": "Work", "icon": "code-braces",
     "apps": ["code.exe", "windowsterminal.exe", "wt.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "devenv.exe",
              "idea64.exe", "pycharm64.exe", "slack.exe", "ms-teams.exe", "teams.exe", "outlook.exe", "olk.exe"]},
    {"name": "Game", "icon": "controller",
     "apps": ["steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "battle.net.exe", "riotclientservices.exe",
              "discord.exe"],
     "tiles": [
         {"name": "Steam", "icon": "si:steam", "color": "#E5E7EB", "action": {"open": "steam://open/main"}},
         {"name": "Discord", "icon": "si:discord", "color": "#5865F2", "action": _DISCORD},
         {"name": "Discord mute", "icon": "microphone-off", "color": "#5865F2", "action": {"keys": "ctrl+shift+m"}},
         {"name": "Deafen", "icon": "headphones-off", "color": "#5865F2", "action": {"keys": "ctrl+shift+d"}},
         {"name": "Soundboard", "icon": "music-box-multiple", "color": "#F59E0B", "action": {"soundboard": "popup"}},
         {"name": "Clip last 30s", "icon": "record-rec", "color": "#F87171", "action": {"keys": "win+alt+g"}},
         {"name": "Game shot", "icon": "camera", "color": "#A78BFA", "action": {"keys": "win+alt+printscreen"}},
         {"name": "Mute mic", "icon": "microphone-off", "color": "#F87171", "action": {"mic": "toggle"}},
         {"name": "Volume", "icon": "volume-high", "color": "#FBBF24", "action": {"volume": "popup"}},
         {"name": "Mute sound", "icon": "volume-off", "color": "#F87171", "action": {"speaker": "toggle"}},
         {"name": "Play / Pause", "icon": "play-pause", "color": "#FB923C", "action": {"keys": "play_pause"}},
         {"name": "Next", "icon": "skip-next", "color": "#FB923C", "action": {"keys": "next"}},
         {"name": "PC stats", "icon": "speedometer", "color": "#22D3EE", "span": 2, "widget": {"type": "stats", "entity": "", "unit": ""}},
         {"name": "Now playing", "icon": "music", "color": "#22D3EE", "span": 2, "widget": {"type": "np", "entity": "", "unit": ""}},
     ]},
    {"name": "Fun", "icon": "party-popper",
     "apps": ["spotify.exe", "vlc.exe", "netflix.exe"],
     "tiles": [
         {"name": "Soundboard", "icon": "music-box-multiple", "color": "#F59E0B", "action": {"soundboard": "popup"}},
         {"name": "YouTube Music", "icon": "si:youtubemusic", "color": "#FF0000", "action": {"browser": "https://music.youtube.com"}},
         {"name": "YouTube", "icon": "si:youtube", "color": "#FF0000", "action": {"browser": "https://www.youtube.com"}},
         {"name": "Netflix", "icon": "si:netflix", "color": "#E50914", "action": {"browser": "https://www.netflix.com"}},
         {"name": "Reddit", "icon": "si:reddit", "color": "#FF4500", "action": {"browser": "https://www.reddit.com"}},
         {"name": "Play / Pause", "icon": "play-pause", "color": "#FB923C", "action": {"keys": "play_pause"}},
         {"name": "Next", "icon": "skip-next", "color": "#FB923C", "action": {"keys": "next"}},
         {"name": "Volume", "icon": "volume-high", "color": "#FBBF24", "action": {"volume": "popup"}},
         {"name": "Mute sound", "icon": "volume-off", "color": "#F87171", "action": {"speaker": "toggle"}},
         {"name": "Now playing", "icon": "music", "color": "#22D3EE", "span": 2, "widget": {"type": "np", "entity": "", "unit": ""}},
     ]},
]
GAME_PATHS = ("\\steamapps\\", "\\epic games\\", "\\riot games\\", "\\xboxgames\\", "\\gog galaxy\\games\\",
              "\\ea games\\", "\\ubisoft game launcher\\games\\")
_mode = {"i": 0, "why": "", "exe": "", "pin": None, "auto": 0, "auto_why": ""}
# i = active mode, why = why it's active, exe = last app in front; pin = mode picked on the panel (None = Default:
# follow the app in front), auto/auto_why = what the app in front asks for (applied again when you tap Default)


def layout_modes(d: dict) -> list:
    """The 3 modes with their tiles (mode 0's tiles are the layout's "tiles")."""
    saved = d.get("modes") if isinstance(d.get("modes"), list) else []
    out = []
    for i, dm in enumerate(DEFAULT_MODES):
        m = {**dm, **(saved[i] if i < len(saved) and isinstance(saved[i], dict) else {})}
        m["tiles"] = d.get("tiles", []) if i == 0 else m.get("tiles", [])
        out.append(m)
    return out


def active_tiles(d: dict | None = None) -> list:
    d = d or load_layout()
    modes, i = layout_modes(d), _mode["i"]
    if _mode["pin"] is not None or not mixed_default():
        return modes[i]["tiles"]
    # Default on the one-screen layout = everything: a row of the mode for the app in front, a row of the other one, ...
    cols = max(1, int((d.get("grid") or {}).get("cols", 6)))
    a = modes[i]["tiles"]
    names = {t.get("name", "").lower() for t in a}
    b = [t for t in modes[1 if i == 0 else 0]["tiles"] if t.get("name", "").lower() not in names]
    out = []
    for k in range(0, max(len(a), len(b)), cols):
        out += a[k:k + cols] + b[k:k + cols]
    return out[:MAX_SLOTS]


def mixed_default() -> bool:
    """The one-screen layout (deck.yaml layout: desk, the default) has a Default button; layout: tabs doesn't."""
    return str((_cache.get("cfg") or {}).get("layout", "desk")).lower() != "tabs"


def set_mode(i: int, why: str):
    global _np_ver
    i = max(0, min(len(DEFAULT_MODES) - 1, int(i)))
    with _np_lock:
        if _mode["i"] != i or _mode["why"] != why:
            _mode.update(i=i, why=why)
            _np_ver += 1


def _fg_exe() -> tuple[str, str]:
    """(exe name, full path) of the app in front, lower case."""
    if IS_MAC:
        return mac.front_app()
    import ctypes
    from ctypes import wintypes
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return "", ""
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = k.OpenProcess(0x1000, False, pid.value)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "", ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return "", ""
        path = buf.value.lower()
        return path.rsplit("\\", 1)[-1], path
    finally:
        k.CloseHandle(h)


APP_NAMES = {"code.exe": "VS Code", "windowsterminal.exe": "Terminal", "wt.exe": "Terminal", "cmd.exe": "Terminal",
             "powershell.exe": "PowerShell", "pwsh.exe": "PowerShell", "ms-teams.exe": "Teams", "olk.exe": "Outlook",
             "steamwebhelper.exe": "Steam", "epicgameslauncher.exe": "Epic Games", "riotclientservices.exe": "Riot"}


def _pretty_app(exe: str, path: str) -> str:
    for marker in ("\\steamapps\\common\\", "\\epic games\\", "\\riot games\\", "\\xboxgames\\"):
        if marker in path:                              # games: their install folder ("Apex Legends")
            return path.split(marker, 1)[1].split("\\", 1)[0].title()[:24]
    return APP_NAMES.get(exe) or (exe[:-4] if exe.endswith(".exe") else exe).capitalize()


def _bump():
    """There is something new for the panel: its next poll gets it."""
    global _np_ver
    with _np_lock:
        _np_ver += 1


_upd = {"ask": False}


def ask_update_screen(wait: float = 14) -> bool:
    """The panel picks this up on its next poll; True once it has (plus a moment to draw it)."""
    global _np_ver
    with _np_lock:
        _upd["ask"] = True
        _np_ver += 1
    end = time.monotonic() + wait
    while _upd["ask"] and time.monotonic() < end:
        time.sleep(0.1)
    shown, _upd["ask"] = not _upd["ask"], False
    if shown:
        time.sleep(1.5)
    return shown


def pin_mode(pin):
    """Panel mode bar: None = Default (switch by the app in front), 0 = Work, 1 = Game (stay until Default)."""
    global _np_ver
    with _np_lock:
        _mode["pin"] = None if pin is None else max(0, min(len(DEFAULT_MODES) - 1, int(pin)))
        _np_ver += 1
    if pin is None:
        set_mode(_mode["auto"], _mode["auto_why"])
    else:
        set_mode(int(pin), "panel")


def _mode_thread():
    """Once a second: which app is in front? Switch mode when it belongs to one (games: by install folder),
    unless a mode is pinned on the panel."""
    while True:
        try:
            exe, path = _fg_exe()
            if exe and exe != _mode["exe"]:
                _mode["exe"] = exe
                modes = layout_modes(load_layout())
                hit = next((i for i, m in enumerate(modes) if exe in [a.lower() for a in m.get("apps", [])]), None)
                if hit is None and any(g in path for g in GAME_PATHS):
                    hit = 1
                if hit is not None:
                    _mode["auto"], _mode["auto_why"] = hit, _pretty_app(exe, path)
                    if _mode["pin"] is None:
                        set_mode(hit, _mode["auto_why"])
        except Exception:
            pass
        time.sleep(1)


def load_layout() -> dict:
    if deck_features.PUBLIC and not LAYOUT_FILE.exists():
        shutil.copyfile(HERE / "pc_layout.default.json", LAYOUT_FILE)
    if IS_MAC and not LAYOUT_FILE.exists():
        LAYOUT_FILE.write_text(json.dumps({"version": 1, "tiles": mac.default_tiles()}, indent=1, ensure_ascii=False),
                               encoding="utf-8")
    try:
        d = json.loads(LAYOUT_FILE.read_text(encoding="utf-8"))
        d.setdefault("version", 1)
        d.setdefault("tiles", [])
        return d
    except (OSError, ValueError):
        return {"version": 1, "tiles": []}


def screen_design(d):
    name = d.get("design")
    return name if isinstance(name, str) and name in DESIGNS else "desk"


def save_layout(tiles: list, theme: str | None = None, music: list | None = None,
                grid: dict | None = None, icon: str | None = None, mode: int = 0, apps: list | None = None,
                colors: dict | None = None, design: str | None = None) -> dict:
    with _layout_lock:
        d = load_layout()
        if design is None:
            design = screen_design(d)
        if not isinstance(design, str) or design not in DESIGNS:
            raise ValueError("Unknown screen layout")
        if not isinstance(tiles, list):
            raise ValueError("Expected a list of tiles")
        g = grid if isinstance(grid, dict) else d.get("grid", {"cols": 6, "rows": 3})
        cols, rows = int(g.get("cols", 6)), int(g.get("rows", 3))
        if (cols, rows) not in GRIDS:
            raise ValueError(f"unsupported grid {cols}x{rows}")
        cells = sum(2 if isinstance(x, dict) and x.get("widget") and x.get("span") == 2 else 1 for x in tiles)
        if cells > cols * rows:
            raise ValueError(f"a {cols}x{rows} grid holds {cols * rows} tiles - this layout needs {cells}")
        icon = icon if icon in ICON_SIZES else d.get("icon", "m")
        theme = theme if theme in THEMES else d.get("theme", "Midnight")
        if music is None:
            music = d.get("music", [])
        clean_music = []
        for p in music[:MAX_PLAYLISTS]:
            if not isinstance(p, dict) or not str(p.get("name", "")).strip() or not str(p.get("url", "")).strip():
                raise ValueError("every playlist needs a name and a link")
            clean_music.append({"name": str(p["name"])[:40], "icon": str(p.get("icon", "playlist-music")),
                                "color": str(p.get("color", "#F87171")), "url": str(p["url"]).strip()[:400]})
        clean = []
        for t in tiles[:MAX_SLOTS]:
            if not isinstance(t, dict):
                raise ValueError("bad tile")
            base = {"name": str(t.get("name", ""))[:40], "sub": str(t.get("sub", ""))[:40],
                    "icon": str(t.get("icon", "apps")), "color": str(t.get("color", "#2DD4BF"))}
            w = t.get("widget")
            if isinstance(w, dict):
                if w.get("type") not in WIDGETS:
                    raise ValueError(f"unknown widget {w.get('type')!r}")
                if w["type"] == "ha" and not str(w.get("entity", "")).strip():
                    raise ValueError("a Home Assistant widget needs an entity")
                clean.append({**base, "span": 2 if t.get("span") == 2 else 1,
                              "widget": {"type": w["type"], "entity": str(w.get("entity", "")).strip(),
                                         "unit": str(w.get("unit", ""))[:8]}})
            elif isinstance(t.get("action"), (dict, list)):
                clean.append({**base, "action": t["action"]})
            else:
                raise ValueError("every tile needs a name and an action")
        mode = max(0, min(len(DEFAULT_MODES) - 1, int(mode)))
        modes = layout_modes(d)
        for i, m in enumerate(modes):                   # the other modes must still fit a changed grid
            if i != mode and sum(2 if x.get("widget") and x.get("span") == 2 else 1 for x in m["tiles"]) > cols * rows:
                raise ValueError(f"the {m['name']} tiles don't fit a {cols}x{rows} grid - make it bigger or edit {m['name']} first")
        modes[mode]["tiles"] = clean
        if isinstance(apps, list):
            modes[mode]["apps"] = [str(a).strip().lower() for a in apps if str(a).strip()][:30]
        d = {**d, "version": int(d.get("version", 1)) + 1, "theme": theme, "design": design,
             "colors": clean_colors(d.get("colors") if colors is None else colors),
             "grid": {"cols": cols, "rows": rows}, "icon": icon,
             "tiles": modes[0]["tiles"], "music": clean_music,
             "modes": [{k: v for k, v in m.items() if not (i == 0 and k == "tiles")} for i, m in enumerate(modes)]}
        tmp = LAYOUT_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(LAYOUT_FILE)
        return d


def icon_table() -> dict:
    try:
        return json.loads(ICONS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def brand_colors() -> dict:
    try:
        return json.loads((HERE / "pc_brand_colors.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def auto_sub(action) -> str:
    """Second line under the name when the user leaves it empty (matches deckgen)."""
    media = {"play_pause", "next", "prev", "previous", "stop", "volume_up", "volume_down", "mute"}
    if isinstance(action, list):
        return "Run"
    if action.get("mic"):
        return "Microphone"
    if action.get("speaker"):
        return "Sound"
    if "volume" in action:
        return "Volume"
    if action.get("keys"):
        keys = [k.strip() for k in str(action["keys"]).split(",")]
        if all(k in media for k in keys):
            return "Media key"
        return " + ".join(k.replace("_", " ").title() if len(k) > 1 else k.upper() for k in keys[0].split("+"))
    if action.get("open") or action.get("url") or "browser" in action:
        return "Open"
    if action.get("type"):
        return "Types text"
    return "Run"


def panel_layout() -> dict:
    """Compact form for the panel: name, subtitle, glyph (UTF-8 MDI char), colour."""
    d, icons, brands = load_layout(), icon_table(), brand_colors()

    def item(t, sub):
        name = str(t.get("icon", ""))
        name = name if name.startswith("si:") else name.split(":")[-1]      # "mdi:x" -> "x", brands keep "si:"
        cp = icons.get(name) or icons.get("apps", "F003B")
        it = {"n": t.get("name", ""), "s": sub,
              "g": chr(int(cp, 16)), "k": t.get("color") or brands.get(name, "#2DD4BF")}
        if name.startswith("si:") and name in icons:
            it["f"] = 1                                                      # brand-logo font on the panel
        w = t.get("widget")
        if isinstance(w, dict):
            it["w"], it["sp"] = WIDGETS.get(w.get("type"), 0), 2 if t.get("span") == 2 else 1
            if w.get("type") == "ha":
                it["e"], it["u"] = w.get("entity", ""), w.get("unit", "")
        elif isinstance(t.get("action"), dict) and "volume" in t["action"]:
            it["vp"] = 1                                                     # opens the volume popup on the panel
        elif isinstance(t.get("action"), dict) and "soundboard" in t["action"]:
            it["sbp"] = 1                                                    # opens the soundboard popup on the panel
        return it

    g = d.get("grid", {"cols": 6, "rows": 3})
    cap = min(MAX_SLOTS, int(g.get("cols", 6)) * int(g.get("rows", 3)))
    out = [item(t, t.get("sub", "")) for t in active_tiles(d)[:MAX_SLOTS]]  # panel hides what doesn't fit the grid
    pl = [item(p, "Mix" if "list=RD" in p.get("url", "") else "Playlist") for p in d.get("music", [])[:MAX_PLAYLISTS]]
    sb = [item({"name": x["name"], "icon": x["icon"], "color": x["color"]}, "") for x in list_sounds()]
    return {"sb": sb, "v": layout_v(d), "th": theme_colors(d), "t": out, "pl": pl,
            "design": screen_design(d), "palette": d.get("theme", "Midnight"),
            "gr": {"c": int(g.get("cols", 6)), "r": int(g.get("rows", 3)), "i": ICON_SIZES.index(d.get("icon", "m"))}}


# ---------------------------------------------------------------- config
_cache = {"mtime": None, "tiles": {}, "names": {}}


class _Loose(yaml.SafeLoader):
    pass


_Loose.add_multi_constructor("!", lambda loader, suffix, node: None)


def load_tiles():
    f = HERE / "deck.yaml"
    if not f.exists():                  # an extra PC/Mac doesn't need deck.yaml: its buttons live in pc_layout.json
        _cache.update(mtime=None, tiles={}, names={}, cfg=deck_features.config() if deck_features.PUBLIC else _cache.get("cfg") or {})
        _cache.setdefault("cfg", {})
        return _cache
    m = f.stat().st_mtime
    if _cache["mtime"] != m:
        cfg = yaml.load(f.read_text(encoding="utf-8"), Loader=_Loose) or {}
        tiles, names = {}, {}
        for p in cfg.get("pages", []):
            for t in p.get("tiles", []):
                for key in ("pc", "pc_hold"):
                    if t.get(key):
                        i = tile_id(t[key])
                        tiles[i] = (t.get("name", i), t[key])
                        names[str(t.get("name", "")).lower()] = i
        _cache.update(mtime=m, tiles=tiles, names=names, cfg=cfg)
    return _cache


def load_token() -> str:
    f = HERE / "secrets.yaml"
    if deck_features.PUBLIC and not f.exists():               # first start: this PC's own key; Setup puts it on the panel
        f.write_text(f"pc_token: {deck_setup.make_key()}\n", encoding="utf-8")
    tok = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("pc_token", "") if f.exists() else ""
    if len(tok) < 16:
        sys.exit("secrets.yaml needs pc_token (16+ chars). Generate one with:\n"
                 "  python -c \"import secrets;print(secrets.token_urlsafe(24))\"")
    return tok


def load_remote_token() -> str:
    """secrets.yaml -> pc_remote_token: a second token for the home server (homedash / Home Assistant).
    It only allows GET /pc/status and POST /pc/lock, never the panel's slots."""
    f = HERE / "secrets.yaml"
    tok = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("pc_remote_token", "") if f.exists() else ""
    return tok if len(tok) >= 16 else ""


def _wts_lock_flag(addr: int) -> int:
    """SessionFlags out of a WTSINFOEXW at addr: 0 = locked, 1 = unlocked, -1 = unknown. As real structures, because the
    level-1 part is 8-byte aligned: counting longs lands on SessionState, where 0 means "active", not "locked"."""
    import ctypes

    class Level1(ctypes.Structure):
        _fields_ = [("SessionId", ctypes.c_uint32), ("SessionState", ctypes.c_int32), ("SessionFlags", ctypes.c_int32),
                    ("WinStationName", ctypes.c_uint16 * 33), ("UserName", ctypes.c_uint16 * 21), ("DomainName", ctypes.c_uint16 * 18),
                    ("LogonTime", ctypes.c_int64), ("ConnectTime", ctypes.c_int64), ("DisconnectTime", ctypes.c_int64),
                    ("LastInputTime", ctypes.c_int64), ("CurrentTime", ctypes.c_int64), ("Counters", ctypes.c_uint32 * 6)]

    class InfoEx(ctypes.Structure):
        _fields_ = [("Level", ctypes.c_uint32), ("Data", Level1)]
    return InfoEx.from_address(addr).Data.SessionFlags


def pc_locked() -> bool:
    """True while this Windows session is locked (WTSQuerySessionInformation -> WTSSessionInfoEx flags)."""
    if IS_MAC:
        return mac.locked()
    try:
        import ctypes
        from ctypes import wintypes
        wts, k32 = ctypes.WinDLL("wtsapi32"), ctypes.windll.kernel32
        sid = wintypes.DWORD()
        k32.ProcessIdToSessionId(k32.GetCurrentProcessId(), ctypes.byref(sid))
        buf, n = ctypes.c_void_p(), wintypes.DWORD()
        if not wts.WTSQuerySessionInformationW(None, sid.value, 25, ctypes.byref(buf), ctypes.byref(n)):   # 25 = WTSSessionInfoEx
            return False
        try:
            flags = _wts_lock_flag(buf.value)
        finally:
            wts.WTSFreeMemory(buf)
        return flags == 0   # WTS_SESSIONSTATE_LOCK = 0, UNLOCK = 1, UNKNOWN = -1
    except Exception:
        return False


def lock_pc() -> dict:
    if IS_MAC:
        return mac.lock()
    import ctypes
    ok = bool(ctypes.windll.user32.LockWorkStation())
    return {"ok": ok, "locked": ok or pc_locked()}


# ---------------------------------------------------------------- keyboard (Windows SendInput, no extra packages)
VK = {
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "cmd": 0x5B,
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "printscreen": 0x2C, "capslock": 0x14, "menu": 0x5D,
    "play_pause": 0xB3, "next": 0xB0, "prev": 0xB1, "previous": 0xB1, "stop": 0xB2,
    "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD, "mic_mute": None,
    "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    "\\": 0xDC, "`": 0xC0,
}
VK.update({"right ctrl": 0xA3, "right shift": 0xA1, "right alt": 0xA5, "right win": 0x5C, "left ctrl": 0xA2, "left shift": 0xA0, "left alt": 0xA4})
EXTENDED = {0xA3, 0xA5, 0x5C, 0x5B, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0xB3, 0xB0, 0xB1, 0xB2, 0xAF, 0xAE, 0xAD}

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def _send(events):
        arr = (INPUT * len(events))()
        for k, (vk, scan, flags) in enumerate(events):
            arr[k].type = 1
            arr[k].u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))
else:
    def _send(events):
        print("  (not Windows - would send)", events)


def press_combo(combo: str):
    """'ctrl+shift+m'  or a sequence 'ctrl+c, ctrl+v'."""
    if IS_MAC:
        return mac.press_combo(combo)
    for part in [p.strip() for p in combo.split(",") if p.strip()]:
        keys = [k.strip().lower() for k in part.split("+")]
        vks = []
        for k in keys:
            if k not in VK or VK[k] is None:
                raise ValueError(f"unknown key '{k}' in '{combo}'")
            vks.append(VK[k])
        down = [(v, 0, 1 if v in EXTENDED else 0) for v in vks]
        up = [(v, 0, (1 if v in EXTENDED else 0) | 2) for v in reversed(vks)]
        _send(down + up)
        time.sleep(0.03)


def type_text(text: str):
    if IS_MAC:
        return mac.type_text(text)
    ev = []
    for ch in text:
        for unit in _utf16(ch):
            ev += [(0, unit, 4), (0, unit, 4 | 2)]  # KEYEVENTF_UNICODE (Hebrew works too)
    _send(ev)


def _utf16(ch):
    b = ch.encode("utf-16-le")
    return [int.from_bytes(b[i:i + 2], "little") for i in range(0, len(b), 2)]


# ---------------------------------------------------------------- microphone (Windows Core Audio via pycaw)
def mic_mute(mode: str = "toggle", device: str = "") -> bool:
    """Mute/unmute a capture device system-wide (every app). device = part of its name, e.g. "Yeti";
    empty = Windows' default microphone. Returns True if the mic is now muted."""
    if IS_MAC:
        return mac.mic_mute(mode, device)
    if not IS_WIN:
        print(f"  (not Windows - would {mode} mic {device!r})")
        return mode != "unmute"
    try:
        import comtypes
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    except ImportError:
        raise RuntimeError("mic tiles need pycaw:  pip install pycaw")
    comtypes.CoInitialize()
    try:
        enum = AudioUtilities.GetDeviceEnumerator()
        target, names = None, []
        if device:
            coll = enum.EnumAudioEndpoints(1, 1)  # eCapture, DEVICE_STATE_ACTIVE
            for i in range(coll.GetCount()):
                dev = coll.Item(i)
                name = AudioUtilities.CreateDevice(dev).FriendlyName or ""
                names.append(name)
                if device.lower() in name.lower():
                    target = dev
                    break
            if target is None:
                raise RuntimeError(f"no microphone matching {device!r}; found: {', '.join(names) or 'none'}")
        else:
            target = enum.GetDefaultAudioEndpoint(1, 0)  # eCapture, eConsole
        vol = target.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
        muted = bool(vol.GetMute())
        new = {"mute": True, "unmute": False}.get(mode, not muted)
        vol.SetMute(int(new), None)
        return new
    finally:
        comtypes.CoUninitialize()


def default_browser_exe() -> str | None:
    """Path of the browser Windows has set as default (Settings > Apps > Default apps)."""
    import shlex
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as k:
            prog_id = winreg.QueryValueEx(k, "ProgId")[0]
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id + r"\shell\open\command") as k:
            cmd = winreg.QueryValueEx(k, "")[0]
        return shlex.split(cmd, posix=False)[0].strip('"')
    except OSError:
        return None


def open_browser(url: str = ""):
    if IS_MAC:
        return mac.open_browser(url)
    if url:
        if IS_WIN:
            os.startfile(url)          # Windows opens URLs in the default browser
        else:
            print("  (not Windows - would open)", url)
        return
    if not IS_WIN:
        print("  (not Windows - would open the default browser)")
        return
    exe = default_browser_exe()
    if exe and focus_app_window(Path(exe).name):
        return                         # already open: bring it to the front instead of a new window
    if exe and Path(exe).exists():
        subprocess.Popen([exe])
    else:
        os.startfile("https://")       # fallback: let Windows pick


_U32 = None


def _user32():
    """user32 with HWND-safe signatures (window handles can exceed 32 bits on 64-bit Windows)."""
    global _U32
    if _U32 is None:
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        H = wintypes.HWND
        for name, args, res in [("IsWindowVisible", [H], wintypes.BOOL), ("GetWindow", [H, wintypes.UINT], H),
                                ("GetWindowTextLengthW", [H], ctypes.c_int), ("GetWindowLongW", [H, ctypes.c_int], ctypes.c_long),
                                ("GetWindowThreadProcessId", [H, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
                                ("GetForegroundWindow", [], H), ("IsIconic", [H], wintypes.BOOL),
                                ("ShowWindow", [H, ctypes.c_int], wintypes.BOOL), ("SetForegroundWindow", [H], wintypes.BOOL),
                                ("BringWindowToTop", [H], wintypes.BOOL)]:
            f = getattr(u, name); f.argtypes = args; f.restype = res
        _U32 = u
    return _U32


def _app_windows(exe_name: str) -> list:
    """Visible top-level windows of a program (e.g. chrome.exe), front-most first."""
    import ctypes
    from ctypes import wintypes
    u32, k32, dwm = _user32(), ctypes.windll.kernel32, ctypes.windll.dwmapi
    exe_name, found = exe_name.lower(), []

    def proc_name(pid: int) -> str:
        k32.OpenProcess.restype = wintypes.HANDLE
        h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            return os.path.basename(buf.value).lower() if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
        finally:
            k32.CloseHandle(h)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if not u32.IsWindowVisible(hwnd) or u32.GetWindow(hwnd, 4) or not u32.GetWindowTextLengthW(hwnd):
            return True                                   # hidden, owned (dialog) or untitled
        if u32.GetWindowLongW(hwnd, -20) & 0x80:          # WS_EX_TOOLWINDOW
            return True
        cloaked = wintypes.DWORD(0)
        dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), wintypes.DWORD(14), ctypes.byref(cloaked), wintypes.DWORD(4))
        if cloaked.value:                                 # on another virtual desktop / background
            return True
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if proc_name(pid.value) == exe_name:
            found.append(hwnd)
        return True

    u32.EnumWindows(cb, 0)                                # enumerates in z-order, top first
    return found


def focus_app_window(exe_name: str) -> bool:
    """Bring an open window of exe_name to the front. Pressing again while it's in front
    cycles to that program's next window. Returns False if it has no open window."""
    if not IS_WIN:
        return False
    import ctypes
    try:
        wins = _app_windows(exe_name)
    except Exception as e:  # noqa: BLE001
        print("  window lookup failed:", e)
        return False
    if not wins:
        return False
    u32 = _user32()
    fg = u32.GetForegroundWindow()
    target = wins[-1] if (fg in wins and len(wins) > 1) else wins[0]
    if u32.IsIconic(target):
        u32.ShowWindow(target, 9)                         # SW_RESTORE
    u32.keybd_event(0x12, 0, 0, 0)                        # tap Alt so Windows allows the focus change
    u32.keybd_event(0x12, 0, 2, 0)
    u32.SetForegroundWindow(target)
    u32.BringWindowToTop(target)
    return True


# ---------------------------------------------------------------- music (Windows media session)
# Reads what's playing from Windows' Global System Media Transport Controls - the same source as the
# media flyout - so it works for YouTube Music in Brave/Chrome/Edge without any browser extension.
# Needs:  pip install winrt-Windows.Media.Control  (falls back to media keys / "nothing playing" without it)
MAX_PLAYLISTS = 6
_np = {"t": "", "a": "", "s": "none", "app": "", "vol": -1}
_np_ver = int(time.time()) % 900000 + 1      # not 1: after a restart the panel must never think it has seen this already
_np_lock = threading.Lock()
_np_loop = None             # asyncio loop of the reader thread (WinRT calls are scheduled onto it)
_APP_NAMES = {"brave": "Brave", "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "spotify": "Spotify"}


def _vol_iface():
    # QueryInterface, never ctypes.cast(): a cast pointer isn't counted, gets released twice and crashes the agent minutes later
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    dev = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(0, 1)   # eRender, eMultimedia
    return dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)


_panel_ip = ""              # where /layout polls come from; volume changes are pushed there


def _vol_publish(vol: int, mu: int) -> bool:
    """Record the PC volume for /layout; True if it changed."""
    global _np_ver
    with _np_lock:
        if (_np.get("vol"), _np.get("mu")) == (vol, mu):
            return False
        _np["vol"], _np["mu"] = vol, mu
        _np_ver += 1
        return True


def _vol_push():
    """Send the current volume to the panel now: UDP 'SDKV <vol> <mute> <hmac>' (signed with pc_token)."""
    import socket
    with _np_lock:
        vol, mu = _np.get("vol", -1), _np.get("mu", 0)
    if not _panel_ip or vol < 0:
        return
    msg = f"SDKV {vol} {mu}"
    mac = hmac.new((Handler.token or "").encode(), msg.encode(), hashlib.sha256).hexdigest()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(f"{msg} {mac}".encode(), (_panel_ip, DISCOVERY_PORT))
    except OSError:
        pass


def _vol_thread():
    """Follows the volume of the CURRENT default output 5x a second (headset wheel, Windows, media keys) and pushes
    changes to the panel. The device is looked up again every second: headsets reconnect, outputs get switched."""
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:  # noqa: BLE001
        return
    dev, looked, sent, repeats = None, 0.0, None, []
    while True:
        now = time.monotonic()
        try:
            if dev is None or now - looked >= 1.0:
                dev, looked = _vol_iface(), now
            _vol_publish(round(dev.GetMasterVolumeLevelScalar() * 100), int(bool(dev.GetMute())))
        except Exception:  # noqa: BLE001  (no output device right now)
            dev = None
            _vol_publish(-1, -1)
        cur = (_np.get("vol"), _np.get("mu"))
        if cur != sent:
            sent = cur
            _vol_push()
            # again in case the packet got lost; the last one lands after the panel's 2.5 s "just touched" window
            repeats = [now + 0.4, now + 3.0]
        elif repeats and now >= repeats[0]:
            repeats.pop(0)
            _vol_push()
        time.sleep(0.2 if dev is not None else 1.0)


def set_volume(pct: int):
    """Windows master volume, 0-100 (call from any thread)."""
    if IS_MAC:
        mac.set_volume(pct)
        _vol_publish(max(0, min(100, int(pct))), 0)
        return
    import comtypes
    comtypes.CoInitialize()
    try:
        v = _vol_iface()
        v.SetMasterVolumeLevelScalar(max(0, min(100, int(pct))) / 100.0, None)
        v.SetMute(0, None)                              # moving the slider unmutes, like Windows does
        _vol_publish(max(0, min(100, int(pct))), 0)
    finally:
        comtypes.CoUninitialize()


def _app_label(aumid: str) -> str:
    low = (aumid or "").lower()
    for k, v in _APP_NAMES.items():
        if k in low:
            return v
    return (aumid or "").split("!")[0].split("\\")[-1].removesuffix(".exe")[:20]


async def _np_read(mgr) -> dict:
    s = mgr.get_current_session()
    if s is None:
        return {"t": "", "a": "", "s": "none", "app": ""}
    p = await s.try_get_media_properties_async()
    st = int(s.get_playback_info().playback_status)              # 4 playing, 5 paused, other = stopped/closed
    return {"t": (p.title or "")[:120], "a": (p.artist or "")[:80],
            "s": "playing" if st == 4 else "paused" if st == 5 else "none", "app": _app_label(s.source_app_user_model_id)}


def _np_thread():
    """Polls the media session once a second (volume: _vol_thread); bumps _np_ver whenever anything changes."""
    global _np_ver, _np_loop
    import asyncio
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Mgr
    except ImportError:
        print("[deck] music: now-playing needs  pip install winrt-Windows.Media.Control", flush=True)
        Mgr = None
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    _np_loop = loop

    async def run():
        global _np_ver
        mgr = await Mgr.request_async() if Mgr else None
        while True:
            try:
                cur = await _np_read(mgr) if mgr else {"t": "", "a": "", "s": "none", "app": ""}
            except Exception:  # noqa: BLE001  (session vanished mid-read)
                cur = {"t": "", "a": "", "s": "none", "app": ""}
            with _np_lock:
                cur["vol"], cur["mu"] = _np.get("vol", -1), _np.get("mu", -1)
                if cur != _np:
                    _np.clear(); _np.update(cur); _np_ver += 1
            await asyncio.sleep(1.0)

    loop.run_until_complete(run())


_stats = {"c": -1, "r": -1, "g": -1, "t": -1}     # CPU %, RAM %, GPU %, GPU degC (-1 = unknown)
_has_stats = {"mtime": None, "yes": False}


def _layout_has_stats() -> bool:
    try:
        m = LAYOUT_FILE.stat().st_mtime
    except OSError:
        return False
    if _has_stats["mtime"] != m:
        layout = load_layout()
        _has_stats.update(mtime=m, yes=screen_design(layout) == "pulse" or any(
            (x.get("widget") or {}).get("type") == "stats" for mode in layout_modes(layout) for x in mode["tiles"]))
    return _has_stats["yes"]


_stats_sent = [0.0]


# ---------- desk buddy (deck.yaml idle: {buddy: Hezi}): the creature on the panel's idle screen ----------
# The agent decides its mood, what it says and why; the panel only draws it, so this can change without a reflash.
HZ_CALM, HZ_HOT, HZ_IV, HZ_SLEEP, HZ_HAPPY, HZ_MUSIC, HZ_TIRED = range(7)      # 7 = worried, decided by the panel (door)
HZ_OK, HZ_WARN, HZ_BAD, HZ_DIM = range(4)                                       # dot colours of the "why" lines
HZ_LINES = ["All quiet. Good time to build something.", "Just me and the blinking lights.", "Everything looks fine from here.",
            "I counted the pixels. All there.", "Nothing is on fire. I checked.", "Drink some water. I would, but I'm electric."]
_hz: dict = {}


def _dur(sec: float) -> str:
    m = int(sec // 60)
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m} min"


def hezi_state(now: float, f: dict) -> dict:
    """Facts -> {"m": mood, "s": sentence, "w": [[dot, key, value], ...]}. Pure, so it can be tested.
    f: cpu, ram, gpu_t (-1 = unknown), locked_at, streak (s at the PC without a break), ivt, ivc, new_iv (s since an
    interview invite came in, or None), jobs (new updates), music (title or "")."""
    lt = time.localtime(now)
    left = f["ivt"] - now if f.get("ivt") else None
    pc = "Locked at " + time.strftime("%H:%M", time.localtime(f["locked_at"])) if f.get("locked_at") else \
        " · ".join(x for x in (f"CPU {f['cpu']}%" if f["cpu"] >= 0 else "", f"RAM {f['ram']}%" if f["ram"] >= 0 else "") if x) or "On"
    hot = f["cpu"] >= 85 or f["gpu_t"] >= 82
    if hot and f["gpu_t"] >= 82:
        pc = f"CPU {f['cpu']}% · GPU {f['gpu_t']}°"
    if left is not None and 0 < left <= 1800:
        mood, say = HZ_IV, f"Interview in {_dur(left + 59)}. You've got this!"
    elif left is not None and -3600 < left <= 0:
        mood, say = HZ_IV, "Shh. Interview in progress."
    elif f.get("locked_at"):
        mood, say = HZ_SLEEP, "Zzz... wake me when you're back."
    elif f.get("err"):
        mood, say = 9, f["err"][:80]
    elif f.get("new_iv") is not None and f["new_iv"] < 1800:
        mood, say = HZ_HAPPY, "You got an interview invite!"
    elif hot:
        mood, say = HZ_HOT, "Phew. Your PC is working hard in there."
    elif f["streak"] >= 2 * 3600:
        mood, say = HZ_TIRED, f"{_dur(f['streak'] // 900 * 900)} without a break. Stretch with me?"
    elif lt.tm_hour < 5:
        mood, say = HZ_TIRED, "It's late. Even I'm getting sleepy."
    elif f.get("music"):
        mood, say = HZ_MUSIC, "Ooh, I like this one."
    else:
        mood = HZ_CALM
        say = "It's Friday evening. Please don't deploy." if lt.tm_wday == 4 and lt.tm_hour >= 15 else \
            HZ_LINES[(lt.tm_yday * 24 + lt.tm_hour) % len(HZ_LINES)]
    if left is not None and -3600 < left <= 24 * 3600:
        t = time.localtime(f["ivt"])
        second = [HZ_BAD if left <= 1800 else HZ_WARN, "Next", f"{'' if t.tm_yday == lt.tm_yday else time.strftime('%a ', t)}"
                  f"{time.strftime('%H:%M', t)} · {f.get('ivc') or 'Interview'}"]
    elif mood == HZ_MUSIC:
        second = [HZ_OK, "Music", f["music"][:60]]
    else:
        n = f.get("jobs", 0)
        second = [HZ_WARN if n else HZ_OK, "Jobs", f"{n} new update{'' if n == 1 else 's'}" if n else "Nothing new"]
    return {"m": mood, "s": say, "w": [[HZ_BAD if hot else HZ_DIM if f.get("locked_at") else HZ_OK, "PC", pc], second]}


HZ_MORNING, HZ_ALERT = 8, 9                          # 8 greeting: the panel shows it at once, not only when idle; 9 red
HZ_FILE = HERE / "buddy.json"                        # {"greeted": "2026-12-28"}: one greeting a day


def hezi_agenda(now: float, d: dict) -> list:
    """Today's plan from JobMail's data: interviews + calendar events -> [[start, title, is_interview], ...]."""
    day = time.localtime(now)[:3]
    out = []
    for m in d.get("emails", []):
        t = _jm_ts(m.get("interview_at")) if m.get("category") == "interview" and m.get("interview_at") else 0
        if t >= now - 900 and time.localtime(t)[:3] == day and all(abs(t - o[0]) >= 1800 for o in out):
            out.append([t, "Interview: " + _jm_company(m), 1])
    for e in d.get("events", []):
        raw = e.get("start")
        raw = (raw.get("dateTime") or raw.get("date") or "") if isinstance(raw, dict) else str(raw or "")
        t, title = _jm_ts(raw), str(e.get("summary") or e.get("title") or e.get("subject") or e.get("name") or "").strip()
        if not t or not title or time.localtime(t)[:3] != day:
            continue
        if len(raw) <= 10:                                          # all-day event
            out.append([0, title, 0])
        elif t >= now - 900 and all(not o[2] or abs(t - o[0]) >= 1800 for o in out):    # not the interview again
            out.append([t, title, 0])
    return sorted(out, key=lambda o: o[0])


def hezi_morning(now: float, agenda: list, jobs: int, name: str = "") -> dict:
    n = len(agenda)
    say = f"Good morning{', ' + name if name else ''}! " + (
        "Nothing planned today. Enjoy it." if not n else "One thing on your plan today." if n == 1 else f"{n} things on your plan today.")
    rows = [[HZ_BAD if iv else HZ_OK, time.strftime("%H:%M", time.localtime(t)) if t else "All day", title[:60]] for t, title, iv in agenda[:3]]
    if n > 3:
        rows[2] = [HZ_DIM, "Later", f"and {n - 2} more"]
    rows.append([HZ_WARN if jobs else HZ_OK, "Jobs", f"{jobs} new update{'' if jobs == 1 else 's'}" if jobs else "Nothing new"])
    return {"m": HZ_MORNING, "s": say, "w": rows, "g": int(time.strftime("%j", time.localtime(now)))}


def _hz_store(**kw) -> dict:
    try:
        d = json.loads(HZ_FILE.read_text(encoding="utf-8"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    if kw:
        d.update(kw)
        HZ_FILE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return d


def _greeted_today(mark: bool = False) -> bool:
    today = time.strftime("%Y-%m-%d")
    if mark:
        _hz_store(greeted=today)
        return True
    return _hz_store().get("greeted") == today


# ---- his voice: made on this computer (Windows / macOS voices), played on ONE chosen output, never on another one
_say_lock = threading.Lock()
_say = {"k": 0, "t": 0, "seen": threading.Event()}
_perf = {"t": 0.0, "f": 0}
_panel_ha = {"ok": True, "since": 0.0, "seen": 0.0}      # what the panel says about its Home Assistant connection
# numbers and punctuation inside a Hebrew sentence belong to it: one voice, one request
HEB = re.compile(r"[\u0590-\u05FF](?:[\u0590-\u05FF\s\"'\u05F3\u05F4\d.,:;?!%\u00B0-]*[\u0590-\u05FF\d%\u00B0])?[?!]?")


def voice_cfg(**kw) -> dict:
    v = {"out": "", "vol": 70, "mute": False, "who": "", "open": "", "dictate": "right ctrl", **(_hz_store().get("voice") or {})}
    if kw:
        v.update(kw)
        _hz_store(voice=v)
    return v


def _self_run(*args, timeout=60):
    """Audio runs in a short-lived copy of this script: it always sees the current device list (Bluetooth comes and
    goes) and can't disturb the soundboard."""
    return subprocess.run([sys.executable, str(Path(__file__).resolve()), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                          creationflags=0x08000000 if IS_WIN else 0)


def _outputs() -> list:
    """[(index, name)] of this computer's outputs, full names (WASAPI on Windows)."""
    import sounddevice as sd
    apis = [i for i, a in enumerate(sd.query_hostapis()) if not IS_WIN or "WASAPI" in a["name"]]
    return [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d["max_output_channels"] > 0 and d["hostapi"] in apis]


def list_mics() -> list:
    try:
        return json.loads(_self_run("--mics", timeout=20).stdout.strip().splitlines()[-1])
    except (IndexError, ValueError, OSError, subprocess.SubprocessError):
        return []


def list_outputs() -> list:
    try:
        return json.loads(_self_run("--outputs", timeout=20).stdout.strip().splitlines()[-1])
    except (IndexError, ValueError, OSError, subprocess.SubprocessError):
        return []


def play_on_output(name: str, wav: str, gain: float) -> int:
    """Play a 16-bit wav on the output called name. 3 = that output isn't connected (then nothing plays anywhere)."""
    import wave
    import numpy as np
    import sounddevice as sd
    dev = next((i for i, n in _outputs() if n == name), None)
    if dev is None:
        return 3
    with wave.open(wav, "rb") as w:
        rate, ch = w.getframerate(), w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, ch)[:, 0].astype("float32") / 32768
    info = sd.query_devices(dev)
    to, out_ch = int(info["default_samplerate"]), min(2, info["max_output_channels"])
    n = int(len(x) * to / rate)
    x = np.interp(np.arange(n) * rate / to, np.arange(len(x)), x) if n else x
    # 0.8 s of near-silence first: Bluetooth speakers swallow the start while they wake up
    lead = np.random.default_rng(1).normal(0, 1e-4, int(to * 0.8))
    x = np.concatenate([lead, x * max(0.0, min(1.0, gain)), np.zeros(int(to * 0.4))]).astype("float32")
    with sd.OutputStream(device=dev, samplerate=to, channels=out_ch, dtype="float32") as st:
        st.write(np.ascontiguousarray(np.repeat(x[:, None], out_ch, axis=1)))
    return 0


# SAPI through PowerShell: works with the classic and the newer Windows voices (Hebrew "Asaf" is one of the newer ones)
_PS_SAY = r"""
$ErrorActionPreference='Stop'
$all=@()
foreach($id in 'HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices','HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices'){
  try{ $c=New-Object -ComObject SAPI.SpObjectTokenCategory; $c.SetId($id,$false); foreach($t in $c.EnumerateTokens()){ $all+=$t } }catch{}
}
function Lang($t){ try{ $t.GetAttribute('Language') }catch{ '' } }
$tok=$all | Where-Object { (Lang $_) -match $env:HZ_LANG } | Select-Object -First 1
if(-not $tok){ Write-Output 'novoice'; exit 0 }
if(-not $env:HZ_WAV){ Write-Output ('voice '+$tok.GetDescription()); exit 0 }
$f=New-Object -ComObject SAPI.SpFileStream; $f.Format.Type=22
$f.Open($env:HZ_WAV,3,$false)
$v=New-Object -ComObject SAPI.SpVoice; $v.Voice=$tok; $v.AudioOutputStream=$f
[void]$v.Speak($env:HZ_TEXT,16)
$f.Close(); Write-Output 'ok'
"""


def _tts(text: str, heb: bool, wav: str) -> bool:
    """One language -> wav file (22 kHz, 16 bit, mono). wav "" = only check that there is a voice."""
    if IS_WIN:
        import base64
        env = {**os.environ, "HZ_TEXT": text, "HZ_WAV": wav, "HZ_LANG": "(^|;)40d" if heb else "(^|;)(409|809)"}
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand",
                            base64.b64encode(_PS_SAY.encode("utf-16-le")).decode()], capture_output=True, text=True,
                           errors="replace", timeout=40, env=env, creationflags=0x08000000)
        out = r.stdout.strip()
        if r.returncode or not out:
            raise RuntimeError("Windows voice: " + (r.stderr.strip()[:200] or "no answer"))
        return not out.endswith("novoice")
    if IS_MAC:
        if heb and "he_IL" not in subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout:
            return False
        if wav:
            subprocess.run(["say", *(["-v", "Carmit"] if heb else []), "-o", wav, "--data-format=LEI16@22050", "--", text], check=True, timeout=40)
        return True
    raise RuntimeError("no voice on this system")


# natural voices: Microsoft's online ones (package edge-tts). The sentence is sent to Microsoft to be spoken, so they are
# used only when one is chosen in the editor; no internet = the computer's own voice for that sentence.
NATURAL = {"andrew": ("Andrew, warm and calm", "en-US-AndrewMultilingualNeural", "he-IL-AvriNeural"),
           "brian": ("Brian, young and cheerful", "en-US-BrianMultilingualNeural", "he-IL-AvriNeural"),
           "ryan": ("Ryan, British", "en-GB-RyanNeural", "he-IL-AvriNeural"),
           "ava": ("Ava, bright", "en-US-AvaMultilingualNeural", "he-IL-HilaNeural"),
           "emma": ("Emma, friendly", "en-US-EmmaMultilingualNeural", "he-IL-HilaNeural")}
_voice_note = {"t": ""}                               # why the last sentence used the backup voice


def _tts_natural(text: str, heb: bool, who: str, wav: str):
    import asyncio
    import wave
    import edge_tts
    import miniaudio
    mp3 = wav + ".mp3"
    asyncio.run(asyncio.wait_for(edge_tts.Communicate(text, NATURAL[who][2 if heb else 1]).save(mp3), 20))
    pcm = miniaudio.decode_file(mp3, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=22050)
    with wave.open(wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes(pcm.samples.tobytes())


SPOKEN = {"Hezi": "חזי"}                             # written one way, said another (English voices have no ח)


def _speech_parts(text: str) -> list:
    """Split into [(is_hebrew, text)] so every language gets its own voice."""
    for w, said in SPOKEN.items():
        text = re.sub(rf"\b{w}\b", said, text)
    out, i = [], 0
    for m in HEB.finditer(text):
        out += [(False, text[i:m.start()]), (True, m.group())]
        i = m.end()
    return [(h, t.strip()) for h, t in out + [(False, text[i:])] if re.search(r"\w", t)]


def _make_speech(text: str, wav: str) -> float:
    import tempfile
    import wave
    data, who = b"", voice_cfg()["who"]
    _voice_note["t"] = ""
    with tempfile.TemporaryDirectory() as d:
        if who in NATURAL:
            try:
                for i, (heb, part) in enumerate(_speech_parts(text)):
                    f = str(Path(d) / f"n{i}.wav")
                    _tts_natural(part, heb, who, f)
                    with wave.open(f, "rb") as w:
                        data += w.readframes(w.getnframes())
            except Exception as e:  # noqa: BLE001 - offline, service changed, package missing: use the computer's voice
                data = b""
                _voice_note["t"] = "pip install edge-tts first" if isinstance(e, ImportError) else f"{type(e).__name__}: {e}"[:150]
                print("[deck] natural voice:", _voice_note["t"], flush=True)
        for i, (heb, part) in enumerate([] if data else _speech_parts(text)):
            f = str(Path(d) / f"{i}.wav")
            if not _tts(part, heb, f):
                if not heb:
                    raise RuntimeError("no English voice installed in Windows")
                name = next((w for w, said in SPOKEN.items() if part.startswith(said)), "")     # no Hebrew voice here
                if not _tts(name or "an event in Hebrew", False, f):
                    continue
            with wave.open(f, "rb") as w:
                data += w.readframes(w.getnframes())
    with wave.open(wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes(data)
    return len(data) / 2 / 22050


def _speech_in_child(text: str, wav: str) -> float:
    """Voice engines are native code: they run in a separate process, so a crash there can't take the agent down."""
    r = _self_run(f"--make-speech={text}", "--wav", wav, timeout=90)
    try:
        x = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        last = (r.stderr.strip().splitlines() or [f"the voice process stopped (code {r.returncode})"])[-1]
        raise RuntimeError(last[:200]) from None
    _voice_note["t"] = x.get("note", "")
    if x.get("err"):
        raise RuntimeError(x["err"])
    return float(x["secs"])


def _agent_log(msg: str):
    try:
        with (HERE / "agent.log").open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg.rstrip() + "\n")
    except OSError:
        pass


_spoken: dict = {}                                   # answers said lately: (voice, text) -> wav bytes


def _voice_mp3s(parts: list, who: str) -> list:
    """All parts at once. The online service takes 1 second, or sometimes 10: when one is not there after 2.5 s, ask once more
    next to it and use the first that comes. Nothing within 6 s = TimeoutError."""
    import asyncio
    import edge_tts

    async def ask(heb, text, after):
        await asyncio.sleep(after)
        out = b"".join([c["data"] async for c in edge_tts.Communicate(text, NATURAL[who][2 if heb else 1]).stream() if c["type"] == "audio"])
        if not out:
            raise RuntimeError("no sound")
        return out

    async def first(heb, text):
        tasks = [asyncio.ensure_future(ask(heb, text, k)) for k in (0, 2.5)]
        try:
            for f in asyncio.as_completed(tasks):
                try:
                    return await f
                except Exception as e:  # noqa: BLE001 - another one may still come
                    err = e
            raise err
        finally:
            for x in tasks:
                x.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def every():
        return await asyncio.wait_for(asyncio.gather(*(first(h, s) for h, s in parts)), 6)
    return asyncio.run(every())


_ha_tts = {"id": None}                               # Home Assistant's Google Translate voice; "" = it has none


def _voice_home(text: str) -> bytes:
    """Hebrew by Home Assistant's Google Translate voice: always there in half a second, where the natural Hebrew voice needs
    1 to 15 for a sentence it hasn't said before. b"" = not available."""
    import urllib.request
    try:
        cfg = home_cfg()
        base = re.sub("^ws", "http", cfg["url"]).removesuffix("/api/websocket")

        def call(path, body=None):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body else None,
                                         headers={"Authorization": "Bearer " + cfg["token"], "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=4) as x:
                return x.read()
        if _ha_tts["id"] is None:
            _ha_tts["id"] = next((x["entity_id"] for x in json.loads(call("/api/states")) if x["entity_id"].startswith("tts.google_translate")), "")
        if not _ha_tts["id"]:
            return b""
        path = json.loads(call("/api/tts_get_url", {"engine_id": _ha_tts["id"], "message": text, "language": "iw"}))["path"]
        return call(path) if path.startswith("/api/tts_proxy/") else b""
    except (HomeError, OSError, ValueError, KeyError) as e:
        _agent_log(f"voice: Home Assistant: {type(e).__name__}")
        return b""


def _speech_now(text: str, wav: str) -> float:
    """For a conversation: a natural voice without starting another process (it is only a download), and without the silence
    at the end. Answers that come back often are kept. Too slow today = RuntimeError; the panel shows the answer anyway."""
    import wave
    who = voice_cfg()["who"]
    if who not in NATURAL:
        return _speech_in_child(text, wav)
    key = (who, text)
    if key not in _spoken:
        import miniaudio
        import numpy as np
        try:
            mp3 = _voice_home(text) if HEB.search(text) else b""
            mp3s = [mp3] if mp3 else _voice_mp3s(_speech_parts(text), who)
        except ImportError:
            raise
        except Exception as e:  # noqa: BLE001 - offline, slow, service changed
            raise RuntimeError(f"the online voice didn't answer in time ({type(e).__name__})") from None
        data = b""
        for m in mp3s:
            x = np.frombuffer(miniaudio.decode(m, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=22050).samples.tobytes(), dtype="<i2")
            loud = np.flatnonzero(np.abs(x.astype(np.int32)) > 200)
            data += x[:loud[-1] + 3300].tobytes() if len(loud) else b""          # + 0.15 s
        while len(_spoken) >= 40:
            _spoken.pop(next(iter(_spoken)))
        _spoken[key] = data
    with wave.open(wav, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes(_spoken[key])
    return len(_spoken[key]) / 2 / 22050


def say(text: str, quick: bool = False) -> str:
    """Speak on the chosen output; "" when it worked, else why not. The panel's mouth moves along. quick = in a conversation."""
    global _np_ver
    import tempfile
    v = voice_cfg()
    if not v["out"]:
        return "choose an output first"
    if _talk["s"] in (TK_OPEN, TK_LISTEN, TK_SEND):
        return "listening to you right now"
    with _say_lock:
        if not quick and v["out"] not in list_outputs():    # quick: playing it finds out too
            return f"{v['out']} isn't connected"
        wav = str(Path(tempfile.gettempdir()) / "smartdeck_buddy.wav")
        try:
            secs = _speech_now(text, wav) if quick else _speech_in_child(text, wav)
            with _np_lock:
                _say["seen"].clear()
                _say.update(k=_say["k"] % 9999 + 1, t=int(secs * 1000))
                _np_ver += 1
            _say["seen"].wait(1.2 if quick else 5)        # start together with the panel (it asks every 4 s, in a conversation every second)
            r = _self_run("--play-on", v["out"], "--wav", wav, "--gain", str(v["vol"] / 100), timeout=secs + 30)
            if r.returncode:
                return f"{v['out']} isn't connected" if r.returncode == 3 else (r.stderr.strip().splitlines() or ["playing failed"])[-1][:200]
            return ""
        except Exception as e:  # noqa: BLE001 - always give the reason, in the editor and in agent.log
            import traceback
            _agent_log("voice: " + traceback.format_exc())
            return (str(e) if isinstance(e, RuntimeError) else f"{type(e).__name__}: {e}")[:200]
        finally:
            with _np_lock:
                _say["t"] = 0


def may_speak(kind: str, hour: int, f: dict) -> bool:
    """f: out, mute, locked, on_air (mic in use by a call), interview (one is going on)."""
    if not f["out"] or f["mute"] or f["locked"] or f["on_air"] or f["interview"]:
        return False
    return kind == "morning" or 7 <= hour < 23


def hezi_spoken(x: dict) -> str:
    """The good morning screen as something to say."""
    out = [x["s"]]
    for _, k, v in x["w"]:
        if k == "Jobs":
            out.append(f"{v}." if v == "Nothing new" else f"{v.replace('new update', 'new job update')}.") if v != "Nothing new" else None
        elif k == "Later":
            out.append(v + ".")
        else:
            out.append(f"{'All day' if k == 'All day' else 'At ' + k}: {v}.")
    return " ".join(out)


# ---- "Talk to Claude" on the buddy's screen: opens a new chat in the Claude desktop app (its own claude:// link; the small
# quick box hides itself as soon as anything else gets the focus) and holds its dictation key
CLAUDE_NEW = "claude://claude.ai/new"
# (Settings > Desktop app > Quick write > Dictate anywhere). The app does the listening; this only presses the keys.
TK_IDLE, TK_OPEN, TK_LISTEN, TK_SEND, TK_DONE, TK_FAIL = range(6)
TALK_MAX = 120                                       # forgotten: stop by itself, send nothing
_talk = {"s": TK_IDLE, "t": "", "who": "claude", "heard": "", "want": "", "go": threading.Event(), "until": 0.0}
_talk_lock = threading.Lock()
_home_thread: list = []                              # the running "Talk to Home", also while he says the answer


def _talk_set(s: int, text: str = "", heard: str = "", keep: float = 8):
    global _np_ver
    with _np_lock:
        _talk.update(s=s, t=text, heard=heard, until=time.time() + keep)
        _np_ver += 1


def _front_exe() -> str:
    """Program name of the window in front, e.g. "claude.exe"."""
    import ctypes
    from ctypes import wintypes
    u32, k32 = _user32(), ctypes.windll.kernel32
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(u32.GetForegroundWindow(), ctypes.byref(pid))
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000, False, pid.value)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return os.path.basename(buf.value).lower() if k32.QueryFullProcessImageNameW(wintypes.HANDLE(h), 0, buf, ctypes.byref(n)) else ""
    finally:
        k32.CloseHandle(wintypes.HANDLE(h))


def _in_claude() -> bool:
    return _front_exe().startswith("claude")


def _hold(combo: str, down: bool):
    """Press (or release) keys and leave them that way, with real scan codes so left and right differ."""
    import ctypes
    vks = [VK[k.strip().lower()] for k in combo.split("+")]
    _send([(v, ctypes.windll.user32.MapVirtualKeyW(v, 0), (1 if v in EXTENDED else 0) | (0 if down else 2))
           for v in (vks if down else reversed(vks))])


def _input_mark() -> tuple:
    """Changes when keys arrive (typed by the app too) or the clipboard changes (pasted)."""
    import ctypes

    class LII(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    li = LII(ctypes.sizeof(LII), 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li))
    return li.dwTime, ctypes.windll.user32.GetClipboardSequenceNumber()


def _cursor() -> tuple:
    import ctypes
    from ctypes import wintypes
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _wait_text(limit: float) -> bool:
    """After the key is let go the app turns the speech into text and types it: wait until that has come and gone quiet.
    Moving the mouse also counts as input for Windows, so changes that come with a moved pointer are ignored."""
    time.sleep(0.2)
    start = time.monotonic()
    mark, pos, got, quiet = _input_mark(), _cursor(), False, start
    while time.monotonic() - start < limit:
        time.sleep(0.05)
        cur, at = _input_mark(), _cursor()
        if cur != mark:
            if at == pos or cur[1] != mark[1]:
                got, quiet = True, time.monotonic()
            mark = cur
        elif got and time.monotonic() - quiet >= 1.0 and time.monotonic() - start >= 1.5:
            return True
        pos = at
    return got


def _focus(hwnd) -> bool:
    """Bring that very window back to the front if something else is there now."""
    u32 = _user32()
    if hwnd and u32.GetForegroundWindow() != hwnd and not _in_claude():
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, 9)                       # SW_RESTORE
        u32.keybd_event(0x12, 0, 0, 0)                    # tap Alt so Windows allows the focus change
        u32.keybd_event(0x12, 0, 2, 0)
        u32.SetForegroundWindow(hwnd)
        time.sleep(0.4)
    return _in_claude()


def _open_claude(shortcut: str):
    """New chat in the main window (or the user's own shortcut). Returns the window, or None."""
    for _ in range(2):
        if shortcut:
            press_combo(shortcut)
        else:
            os.startfile(CLAUDE_NEW)                      # starts the app too if it isn't running
        time.sleep(0.5)
        end = time.monotonic() + (3 if shortcut else 10)
        while not _in_claude() and time.monotonic() < end:
            time.sleep(0.1)
        if _in_claude():
            time.sleep(0.4 if shortcut else 1.5)          # the new chat's text box needs a moment
            return _user32().GetForegroundWindow()
    return None


def _mic_muted() -> bool:
    if not IS_WIN:
        return False
    import comtypes
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    comtypes.CoInitialize()

    def ask() -> bool:                                    # own function: every COM object is gone before CoUninitialize
        dev = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(1, 0)
        return bool(dev.Activate(IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume).GetMute())
    try:
        return ask()
    finally:
        comtypes.CoUninitialize()


def _talk_run():
    v = voice_cfg()
    held = False
    try:
        for k in "+".join(x for x in (v["open"], v["dictate"]) if x).split("+"):
            if VK.get(k.strip().lower()) is None:
                return _talk_set(TK_FAIL, f"I don't know the key '{k.strip()}'. Check the editor.")
        if _mic_muted():
            return _talk_set(TK_FAIL, "Your mic is muted. Unmute it and try again.")
        win = _open_claude(v["open"])
        if not win:
            return _talk_set(TK_FAIL, "Claude didn't open. Is the desktop app installed?")
        if _talk["want"] == "cancel":
            return _talk_set(TK_IDLE)
        _hold(v["dictate"], True)
        held = True
        _talk_set(TK_LISTEN)
        end = time.monotonic() + TALK_MAX
        while not _talk["go"].wait(0.5):
            if time.monotonic() > end or pc_locked():
                _talk["want"] = "timeout"
                break
        want = _talk["want"]
        if want == "send":
            _talk_set(TK_SEND)
        before = _front_exe()                             # program names only, for the log
        _focus(win)                                       # the words go to whatever is in front
        _hold(v["dictate"], False)
        held = False
        got = _wait_text(12 if want == "send" else 6)
        after = _front_exe()
        _agent_log(f"talk: {want}, in front: {before or '?'} -> {after or '?'}, words {'seen' if got else 'not seen'}")
        if want == "send":
            if not _focus(win):
                return _talk_set(TK_FAIL, "Claude's window went away, so I didn't send it.")
            press_combo("enter")                          # on an empty box this does nothing
            return _talk_set(TK_DONE, "Sent. The answer is on your PC.") if got else \
                _talk_set(TK_FAIL, "I'm not sure I heard you. Have a look at Claude.")
        if got and _in_claude():                          # cancelled: take the words out again
            press_combo("ctrl+a, backspace")
        _talk_set(*((TK_FAIL, "I stopped listening after 2 minutes. Nothing was sent.") if want == "timeout" else (TK_IDLE,)))
    except Exception as e:  # noqa: BLE001
        import traceback
        _agent_log("talk: " + traceback.format_exc())
        _talk_set(TK_FAIL, f"That didn't work: {type(e).__name__}"[:80])
    finally:
        if held:                                          # never leave Ctrl stuck
            _hold(v["dictate"], False)


# ---- "Talk to Home" on the buddy's screen: this computer's microphone goes to Home Assistant's voice assistant (Assist) over
# its WebSocket API (assist_pipeline/run). Home Assistant turns it into text, does it and answers; the buddy shows and says it.
HOME_MAX = 30                                        # seconds of listening; Home Assistant normally notices the end itself
HOME_WAIT = 60                                       # seconds for the answer
HOME_PATIENCE = 8                                    # seconds to start answering a question of his; then he leaves it
# he asks, in the assistant's language: at the start, after doing something, when he didn't understand / hear, and when he gives up
HOME_ASK = {"he": {"first": "מה לעשות? אני מקשיב.", "more": "עוד משהו?", "again": "שמעתי: {}. לא הבנתי. אפשר להגיד שוב?",
                   "hear": "לא שמעתי. אפשר להגיד שוב?", "stop": "שמעתי: {}. לא הצלחתי להבין."},
            "en": {"first": "What should I do? I'm listening.", "more": "Anything else?", "again": "I heard: {}. I didn't get that. Can you say it again?",
                   "hear": "I didn't hear you. Can you say it again?", "stop": "I heard: {}. I couldn't work that out."}}
# "no, that's all"; also what Whisper makes up when nobody speaks
HOME_BYE = {"לא", "לא תודה", "לא תודה רבה", "תודה", "תודה רבה", "זהו", "זה הכל", "די", "מספיק", "סיימתי", "סיימנו", "ביי", "להתראות",
            "no", "no thanks", "no thank you", "thanks", "thank you", "stop", "nothing", "thats all", "bye"}
_home_lang = {"l": "en"}                             # of the assistant used last


class HomeError(Exception):
    """Something to tell the user, already in plain words. quiet = nothing was said."""
    def __init__(self, text: str, quiet: bool = False):
        super().__init__(text)
        self.quiet = quiet


def home_cfg() -> dict:
    """secrets.yaml: ha_url + ha_token. deck.yaml, optional: assist: {mic: part of its name, pipeline: name of the assistant}."""
    f = HERE / "secrets.yaml"
    if deck_features.PUBLIC:
        s = deck_features.get()
        if not deck_features.talk_on():
            raise HomeError("Voice commands are off. Turn them on in the SmartDeck Editor.")
        return {"url": re.sub("^http", "ws", s["ha"]["url"]) + "/api/websocket", "token": s["ha"]["token"],
                "mic": s["voice"]["mic"], "pipeline": s["voice"]["pipeline"]}
    try:
        sec = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
    except yaml.YAMLError:
        raise HomeError("I can't read secrets.yaml. Check the lines you added.") from None
    a = (_cache.get("cfg") or {}).get("assist") or {}
    url, token = str(sec.get("ha_url") or "").strip().rstrip("/"), str(sec.get("ha_token") or "").strip()
    if not url or not token:
        raise HomeError("Add ha_url and ha_token to secrets.yaml first.")
    if "://" not in url:
        url = "http://" + url
    return {"url": re.sub("^http", "ws", url) + "/api/websocket", "token": token,
            "mic": str(a.get("mic") or ""), "pipeline": str(a.get("pipeline") or "")}


def record_mic(name: str = "", wait: bool = False) -> int:
    """Child process: writes "MIC <rate>" and then the microphone (16 bit, mono) to stdout until it is stopped."""
    import numpy as np
    import sounddevice as sd
    out = sys.stdout.buffer
    if wait:                                                  # a spare: everything is loaded, the microphone stays off until it is needed
        out.write(b"READY\n")
        out.flush()
        if not sys.stdin.buffer.readline():
            return 0                                          # the agent is gone
        sd._terminate()                                       # look again: headsets come and go
        sd._initialize()
    apis = [(i, a) for i, a in enumerate(sd.query_hostapis()) if not IS_WIN or "WASAPI" in a["name"]]
    ins = [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0 and d["hostapi"] in [k for k, _ in apis]]
    dev = next((i for i, n in ins if name.lower() in n.lower()), None) if name else \
        next((a["default_input_device"] for _, a in apis if a["default_input_device"] >= 0), None)
    if dev is None:
        print(f"no microphone called {name}" if name else "no microphone found", file=sys.stderr)
        return 3
    info = sd.query_devices(dev)
    rate = int(info["default_samplerate"])
    step = rate // 16000 if rate % 16000 == 0 else 1          # 48 kHz -> 16 kHz here; anything else Home Assistant converts
    size = rate // 25 // step * step                          # 40 ms
    with sd.InputStream(device=dev, samplerate=rate, channels=min(2, info["max_input_channels"]), dtype="int16", blocksize=size) as st:
        out.write(f"MIC {rate // step}\n".encode())
        out.flush()
        while True:
            x = st.read(size)[0][:, 0].astype(np.float32).reshape(-1, step).mean(axis=1)
            out.write(x.astype("<i2").tobytes())
            out.flush()


class _Mic:
    """The microphone in a child process, like the speakers: a crash in an audio driver can't take the agent down."""
    _spare: list = []                                         # [(name, process)]: started ahead, so he hears your first word
    _spare_lock = threading.Lock()

    @staticmethod
    def _start(name: str):
        return subprocess.Popen([sys.executable, str(Path(__file__).resolve()), f"--mic={name}", "--mic-wait"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=0x08000000 if IS_WIN else 0)

    @classmethod
    def prepare(cls, name: str):
        """Have a process ready for the next time. It does not open the microphone."""
        with cls._spare_lock:
            if cls._spare and cls._spare[0][0] == name and cls._spare[0][1].poll() is None:
                return
            for _, p in cls._spare:
                p.kill()
            cls._spare[:] = [(name, cls._start(name))]

    def __init__(self, name: str):
        with self._spare_lock:
            old, self._spare[:] = list(self._spare), []
        self.p = next((p for n, p in old if n == name and p.poll() is None), None)
        for _, p in old:
            if p is not self.p:
                p.kill()
        self.p = self.p or self._start(name)
        with contextlib.suppress(OSError):
            self.p.stdin.write(b"\n")
            self.p.stdin.flush()
        guard = threading.Timer(15, self.p.kill)                # a driver that never answers
        guard.start()
        line = b"-"
        while line and not line.startswith(b"MIC "):
            line = self.p.stdout.readline()
        guard.cancel()
        if not line:
            err = self.p.stderr.read().decode("utf-8", "replace").strip().splitlines()
            self.close()
            _agent_log("home: microphone: " + (err[-1] if err else "no answer"))
            raise HomeError("I can't open the microphone. agent.log says why.")
        self.rate = int(line.split()[1])

    def read(self) -> bytes:
        return self.p.stdout.read(self.rate // 25 * 2)

    def close(self):
        self.p.kill()
        self.p.wait(5)
        for f in (self.p.stdin, self.p.stdout, self.p.stderr):
            with contextlib.suppress(OSError):
                f.close()


def _plain(text: str) -> str:
    """An answer without what the panel's font doesn't have and a voice shouldn't read: markdown, emoji, niqqud."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`#]+|[\u0591-\u05BD\u05BF-\u05C7]", "", text)
    text = text.translate({0x201C: '"', 0x201D: '"', 0x2018: "'", 0x2019: "'", 0x2013: "-", 0x2014: "-", 0x2026: "...", 0x05F3: "'",
                           0x05F4: '"', 0x05BE: "-", 0xA0: " "})
    text = re.sub(r"[^\x20-\x7E\u00A1-\u017F\u05D0-\u05EA\n]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _short(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 3].rsplit(" ", 1)[0] + "..."


def _pick_assistant(found: dict, name: str) -> dict:
    """The assistant from deck.yaml, else the preferred one, else (when that one can't hear) the first that has speech-to-text."""
    pipes, first = found.get("pipelines") or [], found.get("preferred_pipeline")
    if name:
        x = next((x for x in pipes if str(x.get("name")).lower() == name.lower()), None)
        if not x:
            raise HomeError(f"Home Assistant has no assistant called {name}.")
    else:
        pipes = sorted(pipes, key=lambda x: x.get("id") != first)
        x = next((x for x in pipes if x.get("stt_engine")), None)
    if not x or not x.get("stt_engine"):
        raise HomeError(_home_problem("stt-not-set", "no speech-to-text in " + (f"the assistant {name}" if name else "any assistant")))
    return x


def _show_assistants(found: dict, engines: dict):
    """--home: what Home Assistant has, to see what is missing."""
    print("Speech-to-text engines in Home Assistant:")
    for e in engines.get("providers") or []:
        langs = e.get("supported_languages") or []
        print(f"  {e.get('engine_id')}  (Hebrew: {'yes' if any(str(x).lower()[:2] in ('he', 'iw') for x in langs) else 'no'}, {len(langs)} languages)")
    if not engines.get("providers"):
        print("  none")
    print("Assistants:")
    for x in found.get("pipelines") or []:
        print(f"  {x.get('name')}{' (preferred)' if x.get('id') == found.get('preferred_pipeline') else ''}: speech-to-text "
              f"{x.get('stt_engine') or 'NOT SET'}, speech language {x.get('stt_language') or '-'}, answers by {x.get('conversation_engine') or '-'}")


def home_turn(cfg: dict, conv: str | None, go: threading.Event, state, show: bool = False, patience: float = 0) -> dict:
    """One question and its answer. go = stop listening; _talk["want"] says whether to send or to forget it.
    state("listen") / state("think") tell where it is. Returns {heard, text, ok, conv, more} or {} when cancelled.
    patience: hang up when nobody starts talking within so many seconds (0 = wait for Home Assistant)."""
    try:
        from websockets.exceptions import WebSocketException
        from websockets.sync.client import connect
    except ImportError:
        raise HomeError("Run: pip install websockets") from None
    mic = ws = None
    net = contextlib.ExitStack()                              # newer websockets wants connect() used as a context manager
    stop = threading.Event()                                  # no more microphone
    timer = None

    def ask(n: int, **msg) -> dict:
        ws.send(json.dumps({"id": n, **msg}))
        while True:
            r = json.loads(ws.recv(timeout=10))
            if r.get("id") == n and r.get("type") == "result":
                if not r.get("success"):
                    e = r.get("error") or {}
                    raise HomeError(_home_problem(str(e.get("code") or ""), str(e.get("message") or "")))
                return r.get("result") or {}

    def pump(handler: int):
        """Microphone -> Home Assistant; an empty block means "that was all"."""
        head, end = bytes([handler]), time.monotonic() + HOME_MAX
        try:
            while not stop.is_set() and not go.is_set():
                if time.monotonic() > end:
                    _talk["want"] = "timeout"
                    go.set()
                    break
                block = mic.read()
                if not block:
                    break
                ws.send(head + block)
            if _talk["want"] in ("cancel", "timeout") and not stop.is_set():
                ws.close()                                    # hanging up also cancels it in Home Assistant
            else:
                ws.send(head)
        except (WebSocketException, OSError, ValueError):
            pass                                              # the other side sees it too

    try:
        try:
            ws = net.enter_context(connect(cfg["url"], open_timeout=8, max_size=None))
            json.loads(ws.recv(timeout=8))                    # auth_required
            ws.send(json.dumps({"type": "auth", "access_token": cfg["token"]}))
            if json.loads(ws.recv(timeout=8)).get("type") != "auth_ok":
                raise HomeError("Home Assistant doesn't accept the token in secrets.yaml.")
        except (WebSocketException, OSError, ValueError) as e:
            _agent_log(f"home: can't connect: {type(e).__name__}: {e}")
            raise HomeError("I can't reach Home Assistant.") from None
        run = {"start_stage": "stt", "end_stage": "intent", "timeout": HOME_MAX + HOME_WAIT}
        found = ask(1, type="assist_pipeline/pipeline/list")
        if show:
            _show_assistants(found, ask(2, type="stt/engine/list"))
        x = _pick_assistant(found, cfg["pipeline"])
        run["pipeline"] = x["id"]
        _home_lang["l"] = "he" if str(x.get("stt_language") or x.get("language") or "").lower()[:2] in ("he", "iw") else "en"
        if show:
            print("Using:", x.get("name"), flush=True)
        if conv:
            run["conversation_id"] = conv
        mic = _Mic(cfg["mic"])
        if go.is_set() and _talk["want"] == "cancel":
            return {}
        ask(3, type="assist_pipeline/run", input={"sample_rate": mic.rate}, **run)
        out = {"heard": "", "text": "", "ok": True, "conv": conv, "more": False}
        end = time.monotonic() + HOME_MAX + HOME_WAIT
        while True:
            msg = json.loads(ws.recv(timeout=max(0.1, end - time.monotonic())))
            if msg.get("type") != "event" or msg.get("id") != 3:
                continue
            ev, data = msg["event"].get("type"), msg["event"].get("data") or {}
            if ev == "run-start":
                threading.Thread(target=pump, args=((data.get("runner_data") or {})["stt_binary_handler_id"],), daemon=True).start()
                state("listen")
                if patience:
                    def leave():
                        _talk["want"] = _talk["want"] or "cancel"
                        go.set()
                    timer = threading.Timer(patience, leave)
                    timer.daemon = True
                    timer.start()
            elif ev == "stt-vad-start":
                if timer:
                    timer.cancel()
            elif ev in ("stt-vad-end", "stt-end"):
                if timer:
                    timer.cancel()
                stop.set()
                if ev == "stt-end":
                    out["heard"] = _plain(str((data.get("stt_output") or {}).get("text") or ""))
                state("think", out["heard"])
            elif ev == "intent-end":
                x = data.get("intent_output") or {}
                r = x.get("response") or {}
                out.update(text=_plain(str((((r.get("speech") or {}).get("plain")) or {}).get("speech") or "")),
                           ok=r.get("response_type") != "error", conv=x.get("conversation_id") or conv, more=bool(x.get("continue_conversation")))
            elif ev == "error":
                code = str(data.get("code") or "")
                raise HomeError(_home_problem(code, str(data.get("message") or "")), quiet=code == "stt-no-text-recognized")
            elif ev == "run-end":
                return out
    except TimeoutError:
        raise HomeError("Home Assistant took too long to answer.") from None
    except (WebSocketException, OSError) as e:
        if _talk["want"] in ("cancel", "timeout"):
            return {}
        _agent_log(f"home: {type(e).__name__}: {e}")
        raise HomeError("I lost Home Assistant in the middle. Try again.") from None
    finally:
        stop.set()
        if timer:
            timer.cancel()
        if mic:
            mic.close()
            if not show:
                _Mic.prepare(cfg["mic"])
        with contextlib.suppress(WebSocketException, OSError):
            net.close()


def _home_problem(code: str, message: str) -> str:
    _agent_log(f"home: {code}: {message}")
    if code == "stt-no-text-recognized":
        return "I didn't catch that. Try again."
    if code.startswith("stt-") or code == "pipeline-not-found" or "speech-to-text" in message:
        return "Home Assistant can't turn speech into text yet. Check its voice assistant."
    return _short(_plain(message) or "Home Assistant couldn't do that.", 160)


def _home_bye(heard: str) -> bool:
    x = re.sub(r"[^\w ]", "", heard).strip().lower()
    return x in HOME_BYE or bool(re.fullmatch(r"תודה( רבה)?( לך| לכם)?( אדוני)?( היושבראש| היושב ראש)?", x))    # the last ones: made up from silence


def _warm_voice():
    """While you talk: load what the voice needs, so the first answer isn't later than the others."""
    with contextlib.suppress(Exception):
        import edge_tts, miniaudio, numpy  # noqa: E401,F401
        if _home_lang["l"] == "he":
            _voice_home(HOME_ASK["he"]["more"])


def _home_run():
    """A conversation: he asks, does it, asks for more. It ends when you say no, say nothing, tap Cancel, or he misses twice in a row."""
    question, conv, again, missed = "", None, False, 0

    def state(what: str, heard: str = ""):
        _talk_set(TK_LISTEN, question or HOME_ASK[_home_lang["l"]]["first"]) if what == "listen" else _talk_set(TK_SEND, "", _short(heard, 60))

    try:
        cfg = home_cfg()
        threading.Thread(target=_warm_voice, daemon=True).start()
        if not cfg["mic"] and _mic_muted():
            return _talk_set(TK_FAIL, "Your mic is muted. Unmute it and try again.")
        for _ in range(12):
            try:
                r = home_turn(cfg, conv, _talk["go"], state, patience=HOME_PATIENCE if again else 0)
            except HomeError as e:
                if not e.quiet:
                    raise
                if again:                                     # no answer to his question: leave it
                    return _talk_set(TK_IDLE)
                r = {"heard": "", "text": "", "ok": False, "conv": conv, "more": False}
            if not r:
                return _talk_set(*((TK_FAIL, "I stopped listening after 30 seconds. Nothing was done.")
                                   if _talk["want"] == "timeout" else (TK_IDLE,)))
            ask, heard, bye = HOME_ASK[_home_lang["l"]], r["heard"], _home_bye(r["heard"])         # an AI model answers "thanks" too
            _agent_log(f"home: answered ({'ok' if r['ok'] else 'nothing to do' if bye else 'could not do it'})")
            if bye and again:                                 # "no, thanks"
                return _talk_set(TK_IDLE)
            conv, again, more = r["conv"], True, True
            if r["ok"] and not bye:
                missed, text = 0, r["text"] or "Done."
                question = _short(text, 220) if r["more"] else ask["more"]       # Home Assistant's own question comes first
                text = text if r["more"] else f"{text.rstrip('. ')}{'' if text.rstrip()[-1:] in ('?', '!') else '.'} {ask['more']}"
            else:
                missed += 1
                more = missed < 2
                if not heard or bye:
                    text = question = ask["hear"]
                else:                                         # say what he heard, so you know what went wrong
                    text = question = ask["again" if more else "stop"].format(_short(heard, 80).rstrip(". "))
            _talk_set(TK_DONE if r["ok"] and not bye else TK_FAIL, _short(text, 220), _short(heard, 60), keep=120)
            v = voice_cfg()
            err = say(text, quick=True) if v["out"] and not v["mute"] else "silent"
            if not more:
                with _np_lock:
                    _talk["until"] = time.time() + (4 if not err else 6 + len(text) / 15)
                return None
            if err:
                time.sleep(2.5)                               # time to read it
            _talk["want"] = ""
            _talk["go"].clear()
            _talk_set(TK_OPEN)
        _talk_set(TK_IDLE)
    except HomeError as e:
        _talk_set(TK_FAIL, str(e))
    except Exception as e:  # noqa: BLE001
        import traceback
        _agent_log("home: " + traceback.format_exc())
        _talk_set(TK_FAIL, f"That didn't work: {type(e).__name__}"[:80])


def talk(cmd: str, who: str = "claude") -> dict:
    with _talk_lock:
        busy = _talk["s"] in (TK_OPEN, TK_LISTEN, TK_SEND) or (_talk["who"] == "home" and _home_thread and _home_thread[0].is_alive())
        if cmd == "start" and not busy:
            why = "Voice commands are off. Turn them on in the SmartDeck Editor." if deck_features.PUBLIC and not deck_features.talk_on() else \
                  "Talking to Claude works on Windows only for now." if not IS_WIN and who == "claude" else \
                  "Your PC is locked." if pc_locked() else \
                  f"Your mic is in use by {_air.get('app') or 'a call'}." if _air.get("on") else \
                  "One second, I'm still talking." if _say_lock.locked() else ""
            _talk["who"] = who
            if why:
                _talk_set(TK_FAIL, why)
            else:
                _talk["want"] = ""
                _talk["go"].clear()
                _talk_set(TK_OPEN)
                t = threading.Thread(target=_home_run if who == "home" else _talk_run, name="talk", daemon=True)
                _home_thread[:] = [t] if who == "home" else []
                t.start()
        elif cmd in ("send", "cancel") and _talk["s"] in (TK_OPEN, TK_LISTEN):
            _talk["want"] = cmd
            _talk["go"].set()
    return {"ok": True, "s": _talk["s"]}


def voice_state() -> int:
    v = voice_cfg()
    return 0 if not v["out"] else 2 if v["mute"] else 1


def _say_later(kind: str, text: str, locked: bool, ivt):
    now = time.time()
    v = voice_cfg()
    if deck_features.PUBLIC and not deck_features.get()["hezi"]["on"]:
        return
    if may_speak(kind, time.localtime(now).tm_hour, {**v, "locked": locked, "on_air": bool(_air.get("on")),
                                                     "interview": bool(ivt) and 0 <= now - ivt < 3600}):
        def run():
            err = say(text)
            if err:
                print("[deck] voice:", err, flush=True)
        threading.Thread(target=run, daemon=True).start()


def _input_idle() -> float:
    """Seconds since the last key press / mouse move on this computer (0 if unknown)."""
    if IS_MAC:
        return mac.input_idle()
    if not IS_WIN:
        return 0
    import ctypes

    class LII(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    li = LII(ctypes.sizeof(LII), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0
    return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000


def _hezi_thread():
    global _np_ver
    try:
        import psutil
        psutil.cpu_percent(None)
    except ImportError:
        psutil = None
    cpu, locked_at, start, invites, invite_at, sent = [], None, time.time(), None, None, 0.0
    said_iv, said_ha, said_inv = None, False, None
    born, greet_until, away, back = time.time(), 0.0, True, False      # starting with Windows counts as coming back
    while True:
        time.sleep(2)
        try:
            now = time.time()
            if psutil:
                cpu = (cpu + [psutil.cpu_percent(None)])[-12:]
            locked_at = (locked_at or now) if pc_locked() else None
            if locked_at or _input_idle() >= 300:         # locked or 5 minutes away = a break
                start = now
            with _np_lock:
                jm, np_, st = dict(_jm), dict(_np), dict(_stats)
            inv = sum(1 for r in jm.get("r", []) if r[2] == 0 and r[4])
            if invites is not None and inv > invites:
                invite_at = now
            if jm:
                invites = inv
            if not inv:
                invite_at = None                          # you've seen it
            cur = hezi_state(now, {
                "cpu": round(sum(cpu) / len(cpu)) if cpu else -1, "ram": round(psutil.virtual_memory().percent) if psutil else -1,
                "gpu_t": st.get("t", -1), "locked_at": locked_at, "streak": now - start, "err": jm.get("e", ""), "ivt": jm.get("ivt"), "ivc": jm.get("ivc"),
                "new_iv": now - invite_at if invite_at else None, "jobs": jm.get("n", 0),
                "music": np_.get("t", "") if np_.get("s") == "playing" else ""})
            # first unlock (or logon) of the morning: say good morning with today's plan, once a day
            morning = 5 <= time.localtime(now).tm_hour < 12
            if locked_at:
                away = True
            elif away:
                away, back = False, morning
            if back and morning and (jm or now - born > 25):
                back = False
                if not _greeted_today():
                    _greeted_today(mark=True)
                    greet_until = now + 150
                    cfg = _cache.get("cfg") or {}
                    _say_later("morning", hezi_spoken(hezi_morning(now, hezi_agenda(now, _jm_raw), jm.get("n", 0),
                                                                   str(cfg.get("greeting_name") or ""))), False, jm.get("ivt"))
            if now < greet_until and not locked_at:
                cfg = _cache.get("cfg") or {}
                cur = hezi_morning(now, hezi_agenda(now, _jm_raw), jm.get("n", 0), str(cfg.get("greeting_name") or ""))
            # the few other things worth saying out loud, once each
            ivt = jm.get("ivt")
            if ivt and 0 < ivt - now <= 900 and said_iv != ivt:
                said_iv = ivt
                _say_later("interview", f"Your interview with {jm.get('ivc') or 'the company'} starts in {_dur(ivt - now + 59).replace('min', 'minutes')}. "
                                        "You've got this!", bool(locked_at), ivt)
            if invite_at and invite_at != said_inv:
                said_inv = invite_at
                _say_later("invite", "Good news! You got an interview invite.", bool(locked_at), ivt)
            lost = not _panel_ha["ok"] and now - _panel_ha["since"] > 60 and now - _panel_ha["seen"] < 30
            if lost and not said_ha:
                _say_later("lost", "I lost Home Assistant. I'm trying to reconnect.", bool(locked_at), ivt)
            said_ha = lost or (said_ha and not _panel_ha["ok"])
            cur["v"] = voice_state()
            if _talk["s"] >= TK_DONE and now > _talk["until"]:
                _talk_set(TK_IDLE)
            with _np_lock:
                # a new mood or sentence goes out at once; changing numbers at most once a minute (weak Wi-Fi link)
                if cur != _hz and ((cur["m"], cur["s"], cur["v"]) != (_hz.get("m"), _hz.get("s"), _hz.get("v")) or time.monotonic() - sent >= 60):
                    _hz.clear(); _hz.update(cur); _np_ver += 1
                    sent = time.monotonic()
        except Exception as e:  # noqa: BLE001
            print("[deck] buddy:", type(e).__name__, e, flush=True)
            time.sleep(60)


def _stats_thread():
    """CPU/RAM (psutil) + NVIDIA GPU load/temp (nvidia-smi) every 2 s; bumps the live version on change."""
    global _np_ver
    try:
        import psutil
    except ImportError:
        print("[deck] PC stats widget needs  pip install psutil", flush=True)
        return
    nvsmi = shutil.which("nvidia-smi")
    psutil.cpu_percent(None)
    while True:
        time.sleep(2)
        if not _layout_has_stats():
            continue
        cur = {"c": round(psutil.cpu_percent(None)), "r": round(psutil.virtual_memory().percent), "g": -1, "t": -1}
        if nvsmi:
            try:
                out = subprocess.run([nvsmi, "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
                                     capture_output=True, text=True, timeout=3, creationflags=0x08000000).stdout
                g, tt = (int(x.strip()) for x in out.splitlines()[0].split(",")[:2])
                cur["g"], cur["t"] = g, tt
            except Exception:  # noqa: BLE001
                pass
        # only a noticeable change counts (each one makes the panel download a full reply on its next poll -
        # keep Wi-Fi traffic low, the panel's link is weak)
        with _np_lock:
            moved = any(abs(cur[k] - _stats.get(k, -1)) >= (3 if k == "t" else 5) or (cur[k] < 0) != (_stats.get(k, -1) < 0)
                        for k in cur)
            if moved and time.monotonic() - _stats_sent[0] >= 20:      # at most one stats update per 20 s
                _stats.clear(); _stats.update(cur); _np_ver += 1
                _stats_sent[0] = time.monotonic()


def ha_entities() -> list:
    """Home Assistant entities the panel already subscribes to (its Home pages in deck.yaml) - for HA widgets."""
    out, seen = [], set()
    for p in (load_tiles().get("cfg") or {}).get("pages", []):
        for t in p.get("tiles", []):
            for key in ("entity", "detail_entity"):
                e = t.get(key)
                if e and e not in seen:
                    seen.add(e)
                    out.append({"entity": e, "name": t.get("name", e) + (" (detail)" if key == "detail_entity" else ""),
                                "room": p.get("name", "")})
    return out


def _np_update(cur: dict):
    global _np_ver
    with _np_lock:
        cur["vol"], cur["mu"] = _np.get("vol", -1), _np.get("mu", -1)
        if cur != _np:
            _np.clear(); _np.update(cur); _np_ver += 1


def now_playing(fresh: bool = False) -> dict:
    """Current state; fresh=True re-reads the media session first (after a button press)."""
    global _np_ver
    if IS_MAC:
        if fresh:
            _np_update(mac.now_playing())
        with _np_lock:
            return dict(_np)
    if fresh and _np_loop is not None:
        import asyncio

        async def read():
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Mgr
            return await _np_read(await Mgr.request_async())
        try:
            cur = asyncio.run_coroutine_threadsafe(read(), _np_loop).result(timeout=2)
            with _np_lock:
                cur["vol"], cur["mu"] = _np.get("vol", -1), _np.get("mu", -1)
                if cur != _np:
                    _np.clear(); _np.update(cur); _np_ver += 1
        except Exception:  # noqa: BLE001
            pass
    with _np_lock:
        return dict(_np)


def music_control(cmd: str):
    """play_pause / next / prev on the current media session; media keys if WinRT isn't available."""
    if IS_MAC:
        return mac.music_control(cmd)
    import asyncio
    key = {"play_pause": "play_pause", "next": "next", "prev": "prev"}[cmd]

    async def go():
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Mgr
        s = (await Mgr.request_async()).get_current_session()
        if s is None:
            return False
        fn = {"play_pause": s.try_toggle_play_pause_async, "next": s.try_skip_next_async,
              "prev": s.try_skip_previous_async}[cmd]
        return await fn()

    ok = False
    if _np_loop is not None:
        try:
            ok = asyncio.run_coroutine_threadsafe(go(), _np_loop).result(timeout=3)
        except Exception:  # noqa: BLE001
            ok = False
    if not ok:
        press_combo(key)


def ytm_url(url: str) -> str:
    """Any YouTube / YouTube Music playlist link -> a music.youtube.com link that starts playing it."""
    import re
    url = url.strip()
    m = re.search(r"[?&]list=([\w-]+)", url)
    return f"https://music.youtube.com/watch?list={m.group(1)}" if m else url


def speaker_mute(mode: str = "toggle") -> bool:
    """Mute/unmute the default speakers/headphones (Windows master volume). Returns True if now muted."""
    if IS_MAC:
        new = mac.speaker_mute(mode)
        v, _ = mac.get_volume()
        _vol_publish(v, int(new))
        return new
    if not IS_WIN:
        print(f"  (not Windows - would {mode} the speakers)")
        return mode != "unmute"
    try:
        import comtypes
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    except ImportError:
        raise RuntimeError("sound tiles need pycaw:  pip install pycaw")
    comtypes.CoInitialize()
    try:
        dev = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(0, 1)   # eRender, eMultimedia
        vol = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
        new = {"mute": True, "unmute": False}.get(mode, not bool(vol.GetMute()))
        vol.SetMute(int(new), None)
        _vol_publish(round(vol.GetMasterVolumeLevelScalar() * 100), int(new))
        return new
    finally:
        comtypes.CoUninitialize()


# ---------------------------------------------------------------- actions
def run_spec(spec):
    if isinstance(spec, list):
        out = None
        for s in spec:
            out = run_spec(s) or out
        return out
    if not isinstance(spec, dict):
        raise ValueError(f"bad pc action {spec!r}")
    if "volume" in spec or "soundboard" in spec:        # handled on the panel (popup), nothing to do here
        return None
    if "speaker" in spec:
        m = speaker_mute(str(spec.get("speaker") or "toggle"))
        return {"muted": m, "label": "Sound off" if m else "Sound on", "active": m}
    if "mic" in spec:
        m = mic_mute(str(spec.get("mic", "toggle")), str(spec.get("device", "")))
        return {"muted": m, "label": "Muted" if m else "Mic on", "active": m}
    if "browser" in spec:
        open_browser(str(spec.get("browser") or ""))
        return None
    if "ytm" in spec:                                  # music playlist tile: open it in YouTube Music, playing
        open_browser(ytm_url(str(spec["ytm"])))
        return {"label": "Starting…"}
    if "keys" in spec:
        press_combo(spec["keys"])
    elif "type" in spec:
        type_text(str(spec["type"]))
    elif IS_MAC and ("open" in spec or "url" in spec):
        mac.open_target(str(spec.get("open") or spec.get("url")), spec.get("args"), spec.get("cwd"))
    elif IS_MAC and "run" in spec:
        mac.run(spec["run"], spec.get("cwd"))
    elif IS_MAC and "powershell" in spec:
        raise ValueError("PowerShell buttons only work on Windows - use 'run' (a zsh command) on the Mac")
    elif "open" in spec or "url" in spec:
        target = str(spec.get("open") or spec.get("url"))
        exe = shutil.which(target)
        if (exe and exe.lower().endswith(".exe") and not spec.get("args")
                and spec.get("focus", True) and focus_app_window(os.path.basename(exe))):
            pass                  # already running: brought its window to the front instead of a new one
        elif exe:
            subprocess.Popen([exe] + list(spec.get("args", [])), cwd=spec.get("cwd"),
                             creationflags=0x08000000 if IS_WIN else 0)  # CREATE_NO_WINDOW for the launcher
        elif IS_WIN:
            os.startfile(target)  # URLs, files, folders, .lnk, ms-settings: ...
        else:
            print("  (not Windows - would open)", target)
    elif "run" in spec:
        subprocess.Popen(spec["run"], shell=True, cwd=spec.get("cwd"))
    elif "powershell" in spec:
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", spec["powershell"]],
                         cwd=spec.get("cwd"))
    elif "wait" in spec:
        time.sleep(float(spec["wait"]))
    else:
        raise ValueError(f"pc action needs keys/type/open/url/browser/mic/speaker/run/powershell/wait: {spec!r}")


# ---------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    token = ""
    remote_token = ""

    def _reply(self, code, obj, ctype="application/json"):
        body = obj if isinstance(obj, (bytes, bytearray)) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _local(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def _own_page(self) -> bool:
        """The editor can start programs, so other websites open in this PC's browser must not be able to use it."""
        ours = {f"{h}:{self.server.server_port}" for h in ("127.0.0.1", "localhost", "[::1]")}
        origin = self.headers.get("Origin")
        return self.headers.get("Host", "").lower() in ours and (origin is None or origin.lower().removeprefix("http://") in ours) \
            and self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin")

    def _panel_ok(self) -> bool:
        return hmac.compare_digest(self.headers.get("X-Deck-Token", ""), self.token)

    def _remote_ok(self) -> bool:
        t = self.headers.get("X-Remote-Token", "")
        return bool(self.remote_token) and bool(t) and hmac.compare_digest(t, self.remote_token)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/health":
            return self._reply(200, {"ok": True, "tiles": len(load_layout()["tiles"])})
        if path == "/pc/status":                                # home server: is the PC locked?
            if not (self._remote_ok() or self._panel_ok()):
                return self._reply(401, {"ok": False})
            return self._reply(200, {"ok": True, "locked": pc_locked(), "host": os.environ.get("COMPUTERNAME", "")})
        if path == "/layout":                                   # panel polls this every few seconds
            if not self._panel_ok():
                return self._reply(401, {"ok": False})
            if not self._local():
                global _panel_ip
                _panel_ip = self.client_address[0].removeprefix("::ffff:")
            q = dict(x.split("=", 1) for x in query.split("&") if "=" in x)
            pub = q.get("pub") == "1"                           # the public firmware also wants the features and home tiles
            if pub and not self._local():
                _panel_ha["pub"] = time.time()
            if "h" in q:                                        # the panel's own Home Assistant connection
                if not self._local():
                    _panel_ha["layouts"] = q.get("ui") == "1"
                    _panel_ha["screen"] = q.get("screen", "")
                    _panel_ha["version"] = q.get("v", "")
                ha = q["h"] == "1"
                _panel_ha.update(seen=time.time(), **({} if ha == _panel_ha["ok"] else {"ok": ha, "since": time.time()}))
            if re.fullmatch(r"\d+-\d+-\d+", q.get("f", "")):       # how smooth the buddy runs, once in 10 minutes and on change
                f = [int(x) for x in q["f"].split("-")]
                if time.time() - _perf["t"] > 600 or abs(f[0] - _perf["f"]) >= 30:
                    _perf.update(t=time.time(), f=f[0])
                    _agent_log(f"buddy on the panel: {f[0] / 10:.1f} frames a second (draw {f[1]} ms, send {f[2]} ms)")
            v_ok = q.get("v", "") == str(layout_v(load_layout()))
            if "m" not in q:                                    # firmware without the Music screen
                if v_ok:
                    self.send_response(204)
                    self.end_headers()
                    return
                return self._reply(200, panel_layout())
            with _np_lock:
                m_ok = q["m"] == str(_np_ver)
                out = {"m": _np_ver, "np": dict(_np), "st": dict(_stats)}
                if _jm:
                    out["jm"] = dict(_jm)
                out["air"] = dict(_air)
                if _hz:
                    out["hz"] = {**_hz, "k": _say["k"], **({"t": _say["t"]} if _say["t"] else {}),
                                 **({"tk": _talk["s"], "tt": _talk["t"], "tw": int(_talk["who"] == "home"),
                                     "th": _talk["heard"]} if _talk["s"] else {})}
                if _upd["ask"]:                                 # deckgen.py flash: show the update screen (once)
                    out["up"] = 1
                out["sbr"] = sound_state()
                out["md"] = {"n": [m["name"] for m in layout_modes(load_layout())], "a": _mode["i"],
                             "p": int(_mode["pin"] is not None),
                             "w": ("auto: " + _mode["why"] + " in front") if _mode["why"] and _mode["why"] != "panel" else ""}
            if v_ok and m_ok:
                self.send_response(204)
                self.end_headers()
                return
            if not v_ok:
                out.update(panel_layout())                      # tiles/theme/playlists only when they changed
            if pub:
                out.update(deck_features.panel(full=not v_ok))
            self._reply(200, out)
            if _say["t"]:
                _say["seen"].set()
            if out.get("up"):
                _upd["ask"] = False                             # delivered
            return
        # ---- editor (this PC only)
        if not self._local() or not self._own_page():
            return self._reply(403, {"ok": False, "error": "the editor only works on this PC"})
        if path in ("/setup", "/features"):
            return self._reply(200, (HERE / "deck_features.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/features":
            seen = time.time() - _panel_ha.get("pub", 0)
            return self._reply(200, {**deck_features.for_page(), "panel": seen < 15, "firmware": deck_setup.info()})
        if path == "/api/mics":
            return self._reply(200, list_mics())
        if path == "/api/setup":
            return self._reply(200, {"ports": deck_setup.ports(), **deck_setup.status()})
        if path in ("/", "/edit"):
            return self._reply(200, EDITOR_HTML.encode(), "text/html; charset=utf-8")
        if path == "/designs":
            preview = HERE / "preview" / "redesign" / "SmartDeck.html"
            if preview.is_file():
                return self._reply(200, preview.read_bytes(), "text/html; charset=utf-8")
            return self._reply(404, {"error": "Local preview unavailable"})
        if path == "/api/layout":
            d = load_layout()
            q = dict(x.split("=", 1) for x in query.split("&") if "=" in x)
            mi = max(0, min(len(DEFAULT_MODES) - 1, int(q.get("mode", 0) or 0)))
            modes = layout_modes(d)
            recent = time.time() - _panel_ha.get("seen", 0) < 30
            return self._reply(200, {**d, "tiles": modes[mi]["tiles"], "mode": mi, "active": _mode["i"],
                                     "design": screen_design(d), "designs": DESIGNS,
                                     "preview": (HERE / "preview" / "redesign" / "SmartDeck.html").is_file(),
                                     "panel_design": _panel_ha.get("screen", "") if recent else "",
                                     "layout_ready": bool(_panel_ha.get("layouts")) if recent else None,
                                     "synced": recent and _panel_ha.get("version") == str(layout_v(d)),
                                     "modes": [{k: v for k, v in m.items() if k != "tiles"} for m in modes]})
        if path == "/api/voice":
            v = voice_cfg()
            outs = list_outputs()
            try:
                heb = _tts("", True, "")
            except (OSError, RuntimeError, subprocess.SubprocessError):
                heb = False
            return self._reply(200, {**v, "outs": outs, "heb": heb, "voices": {k: n[0] for k, n in NATURAL.items()}})
        if path == "/api/icons":
            return self._reply(200, icon_table())
        if path == "/api/entities":
            return self._reply(200, ha_entities())
        if path == "/api/themes":
            return self._reply(200, THEMES)
        if path == "/api/brandcolors":
            return self._reply(200, brand_colors())
        if path == "/fonts/mdi.ttf":
            f = HERE / "fonts" / "materialdesignicons-webfont.ttf"
            return self._reply(200, f.read_bytes(), "font/ttf") if f.exists() else self._reply(404, {})
        if path == "/fonts/si.ttf":
            f = HERE / "fonts" / "SimpleIcons.ttf"
            return self._reply(200, f.read_bytes(), "font/ttf") if f.exists() else self._reply(404, {})
        self._reply(404, {"ok": False})

    def do_POST(self):
        path, _, query = self.path.partition("?")
        body = self._body()
        if path == "/panel/updating":                           # deckgen.py flash on this PC, right before the upload
            if not self._local():
                return self._reply(403, {"ok": False})
            return self._reply(200, {"ok": True, "shown": ask_update_screen()})
        if path.startswith("/run/slot/"):                       # panel: run the shortcut in slot N
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            try:
                idx = int(path.rsplit("/", 1)[1])
                tile = active_tiles()[idx]
            except (ValueError, IndexError):
                return self._reply(404, {"ok": False, "error": "no such slot"})
            if isinstance(tile.get("widget"), dict):              # widgets: now playing = play/pause, others nothing
                if tile["widget"].get("type") == "np":
                    music_control("play_pause")
                    time.sleep(0.35)
                    return self._reply(200, {"ok": True, "np": now_playing(fresh=True)})
                return self._reply(200, {"ok": True})
            return self._run(tile.get("name", f"slot {idx}"), tile["action"])
        if path.startswith("/mode/"):                           # panel mode bar: Work / Game / Fun
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            try:
                arg = path.rsplit("/", 1)[1]
                pin_mode(None if arg == "auto" else int(arg))    # /mode/auto = Default
            except ValueError:
                return self._reply(404, {"ok": False})
            return self._reply(200, {"ok": True})
        if path.startswith("/sound/") or path.startswith("/air/") or path.startswith("/iv/"):
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            tail = path.split("/", 2)[2]
            try:
                if path.startswith("/sound/local/"):
                    return self._reply(200, set_local_gain(int(tail.rsplit("/", 1)[-1])))
                if path.startswith("/sound/gain/"):
                    return self._reply(200, set_discord_gain(int(tail.rsplit("/", 1)[-1])))
                if path.startswith("/sound/route/"):
                    return self._reply(200, set_sound_route(tail.endswith("1")))
                if path.startswith("/sound/"):
                    play_sound(-1 if tail == "stop" else int(tail))
                    return self._reply(200, {"ok": True})
                if path == "/air/mute":
                    muted = mic_mute("toggle", _cache.get("cfg", {}).get("mic_device", "") or "")
                    with _np_lock:
                        _air["mm"] = int(muted)
                    return self._reply(200, {"ok": True, "air": dict(_air)})
                if path == "/iv/ready":
                    return self._reply(200, interview_ready())
                if path.startswith("/iv/rate/"):
                    return self._reply(200, interview_rate(int(tail.rsplit("/", 1)[-1])))
            except (ValueError, RuntimeError) as e:
                return self._reply(400, {"ok": False, "error": str(e)})
            return self._reply(404, {"ok": False})
        if path == "/pc/lock":                                  # home server (homedash / HA) or panel: lock Windows
            if not (self._remote_ok() or self._panel_ok()):
                return self._reply(401, {"ok": False, "error": "bad token"})
            return self._reply(200, lock_pc())
        if path == "/jobs/refresh":                             # panel: scan JobMail now + pull new updates
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            threading.Thread(target=jm_refresh, daemon=True).start()
            return self._reply(200, {"ok": True})
        if path in ("/buddy/talk/start", "/buddy/talk/send", "/buddy/talk/cancel"):      # "Talk to Claude"
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            return self._reply(200, talk(path.rsplit("/", 1)[1]))
        if path == "/buddy/home/start":                         # "Talk to Home"; Send and Cancel are the same as above
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            return self._reply(200, talk("start", "home"))
        if path == "/buddy/mute":                               # speaker button on the buddy's screen
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            voice_cfg(mute=not voice_cfg()["mute"])
            return self._reply(200, {"ok": True, "v": voice_state()})
        if path == "/jobs/seen":                                # panel opened the JobMail popup
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            jm_mark_seen()
            return self._reply(200, {"ok": True})
        if path.startswith("/music/"):                          # panel Music screen: play_pause|next|prev|vol/N|pl/N
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            parts = path[len("/music/"):].split("/")
            try:
                if parts[0] in ("play_pause", "next", "prev"):
                    music_control(parts[0])
                    time.sleep(0.35)                            # let the browser update its state before we answer
                elif parts[0] == "vol":
                    set_volume(int(parts[1]))
                elif parts[0] == "mute":
                    speaker_mute("toggle")
                elif parts[0] == "pl":
                    p = load_layout().get("music", [])[int(parts[1])]
                    run_spec({"ytm": p["url"]})
                    print(f"[deck] music: {p['name']}", flush=True)
                else:
                    return self._reply(404, {"ok": False, "error": "unknown music command"})
            except (ValueError, IndexError, KeyError) as e:
                return self._reply(404, {"ok": False, "error": str(e)})
            except Exception as e:  # noqa: BLE001
                print(f"[deck] music {parts[0]}: ERROR {e}", flush=True)
                return self._reply(500, {"ok": False, "error": str(e)})
            return self._reply(200, {"ok": True, "np": now_playing(fresh=parts[0] in ("play_pause", "next", "prev"))})
        if path.startswith("/run/"):                            # legacy: tiles compiled into the firmware
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            entry = load_tiles()["tiles"].get(path[len("/run/"):])
            if not entry:
                return self._reply(404, {"ok": False, "error": "unknown tile - rebuild/reflash after editing deck.yaml?"})
            return self._run(*entry)
        if path.startswith("/home/"):                           # public firmware: a home tile was tapped or held
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            m = re.fullmatch(r"/home/(tap|hold)/(\d{1,2})", path)
            if not m:
                return self._reply(404, {"ok": False})
            try:
                deck_features.press(m[1], int(m[2]))
            except deck_features.HomeProblem as e:
                return self._reply(502, {"ok": False, "error": str(e)})
            return self._reply(200, {"ok": True})
        # ---- editor (this PC only)
        if not self._local() or not self._own_page():
            return self._reply(403, {"ok": False})
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return self._reply(400, {"ok": False, "error": "bad JSON"})
        if not isinstance(data, dict):
            return self._reply(400, {"ok": False, "error": "bad JSON"})
        if path.startswith("/api/features") or path == "/api/setup":
            if not deck_features.PUBLIC:
                return self._reply(400, {"ok": False, "error": "This panel has its own firmware, so these settings don't apply to it."})
            try:
                if path == "/api/features/devices":
                    return self._reply(200, {"ok": True, "devices": deck_features.devices(data), "assistants": deck_features.assistants(data)})
                if path == "/api/setup":
                    deck_setup.start(str(data.get("port")), str(data.get("model")), bool(data.get("fresh")), Handler.token)
                    return self._reply(200, {"ok": True})
                was = deck_features.talk_on()
                deck_features.save(data)
                load_tiles()
                if deck_features.talk_on() and (not was or data.get("voice")):
                    _Mic.prepare(deck_features.get()["voice"]["mic"])
                return self._reply(200, {"ok": True, **deck_features.for_page()})
            except (ValueError, deck_features.HomeProblem) as e:
                return self._reply(400, {"ok": False, "error": str(e)})
        if path == "/api/layout":
            try:
                d = save_layout(data.get("tiles", []), data.get("theme"), data.get("music"), data.get("grid"), data.get("icon"),
                                mode=int(data.get("mode", 0) or 0), apps=data.get("apps"), colors=data.get("colors"),
                                design=data.get("design"))
            except ValueError as e:
                return self._reply(400, {"ok": False, "error": str(e)})
            print(f"[deck] layout saved (v{d['version']}, {len(d['tiles'])} tiles)", flush=True)
            return self._reply(200, {"ok": True, "version": d["version"]})
        if path == "/api/voice":
            v = voice_cfg(out=str(data.get("out", ""))[:200], vol=max(5, min(100, int(data.get("vol", 70)))), mute=bool(data.get("mute")),
                          who=data.get("who") if data.get("who") in NATURAL else "",
                          open=str(data.get("open") or "")[:40], dictate=str(data.get("dictate") or "right ctrl")[:40])
            return self._reply(200, {"ok": True, **v})
        if path == "/api/voice/test":
            name = str((_cache.get("cfg") or {}).get("greeting_name") or "")
            who = str(((_cache.get("cfg") or {}).get("idle") or {}).get("buddy") or "Hezi")
            who = SPOKEN.get(who, who)
            # a Hebrew name gets its own short sentence, so one voice says it properly
            err = say(f"Hi{' ' + name if name else ''}! " + (f"{who} כאן. " if HEB.search(who) else f"This is {who}. ") + "Can you hear me?")
            return self._reply(200, {"ok": not err, "error": err, "note": _voice_note["t"]})
        if path == "/api/test":
            return self._run(data.get("name", "test"), data.get("action") or {})
        if path == "/api/browse":
            return self._reply(200, {"path": browse_file()})
        self._reply(404, {"ok": False})

    def _run(self, name, spec):
        try:
            result = run_spec(spec) or {}
        except Exception as e:  # noqa: BLE001
            print(f"[deck] {name}: ERROR {e}", flush=True)
            return self._reply(500, {"ok": False, "error": str(e)})
        print(f"[deck] {name} {result or ''}", flush=True)
        self._reply(200, {"ok": True, **result})

    def log_message(self, fmt, *a):
        # panel actions only (not the 4 s layout polls) -> agent.log next to this file, kept small
        line = fmt % a
        if "/layout" in line or "/api/" in line:
            return
        try:
            f = HERE / "agent.log"
            if f.exists() and f.stat().st_size > 200_000:
                f.replace(HERE / "agent.log.1")
            with f.open("a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {self.client_address[0]} {line}\n")
        except OSError:
            pass


def browse_file() -> str:
    """Native Windows 'Open' dialog for picking an app/file (runs on the agent's PC)."""
    if IS_MAC:
        return mac.browse_file()
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(title="Choose an app, file or shortcut",
                                          filetypes=[("Apps and shortcuts", "*.exe *.lnk *.bat *.cmd *.url"),
                                                     ("All files", "*.*")])
        root.destroy()
        return path.replace("/", "\\") if IS_WIN else path
    except Exception:  # noqa: BLE001
        return ""


def open_editor(page: str = "edit"):
    url = f"http://127.0.0.1:{agent_port()}/{page}"
    if IS_MAC:
        return mac.open_editor(url)
    if IS_WIN:
        for exe in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
            if Path(exe).exists():
                subprocess.Popen([exe, f"--app={url}", "--window-size=1280,860"])
                return
    import webbrowser
    webbrowser.open(url)


def agent_port() -> int:
    if os.environ.get("SMARTDECK_PORT", "").isdigit():       # to try a second copy next to the real one
        return int(os.environ["SMARTDECK_PORT"])
    try:
        return int((load_tiles()["cfg"].get("pc") or {}).get("port", 8765))
    except Exception:  # noqa: BLE001
        return 8765


EDITOR_HTML = (HERE / "deck_editor.html").read_text(encoding="utf-8") if (HERE / "deck_editor.html").exists() else \
    "<h1>deck_editor.html is missing next to pc_agent.py</h1>"


def install_autostart():
    """Start at logon via the user's Startup folder (no admin rights needed), and start it now."""
    if IS_MAC:
        return mac.install(Path(__file__).resolve(), HERE, agent_port())
    if not IS_WIN:
        sys.exit("--install is for Windows and macOS")
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    startup = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup"
    startup.mkdir(parents=True, exist_ok=True)
    launcher = startup / "SmartDeck PC Agent.cmd"
    # Preferred: a Task Scheduler task at logon - starts right away (Windows holds Startup-folder apps back for
    # minutes), restarts the agent if it dies, no battery / 3-day limits. Falls back to the Startup folder.
    user = f'{os.environ.get("USERDOMAIN", "")}\\{os.environ.get("USERNAME", "")}'.lstrip("\\")
    from xml.sax.saxutils import escape
    q = lambda x: str(x).replace("'", "''")                  # inside a PowerShell '...'
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>SmartDeck PC agent (desk panel shortcuts)</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType>
    <RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(str(exe))}</Command><Arguments>"{escape(str(Path(__file__).resolve()))}"</Arguments>
    <WorkingDirectory>{escape(str(HERE))}</WorkingDirectory></Exec></Actions>
</Task>"""
    xml_file = HERE / ".smartdeck_task.xml"
    xml_file.write_text(xml, encoding="utf-16")
    r = subprocess.run(["schtasks", "/Create", "/F", "/TN", "SmartDeck PC Agent", "/XML", str(xml_file)],
                       capture_output=True, text=True)
    xml_file.unlink(missing_ok=True)
    if r.returncode == 0:
        launcher.unlink(missing_ok=True)                 # one autostart is enough
        launcher = "Task Scheduler: 'SmartDeck PC Agent' (at logon)"
    else:
        print(f"Task Scheduler refused ({(r.stderr or r.stdout).strip()}) - using the Startup folder instead")
        launcher.write_text(f'@echo off\r\ncd /d "{HERE}"\r\nstart "" "{exe}" "{Path(__file__).resolve()}"\r\n',
                            encoding="utf-8")
    # start it now, through Task Scheduler: then it doesn't belong to this terminal, which would close it on exit
    started = r.returncode == 0 and subprocess.run(["schtasks", "/Run", "/TN", "SmartDeck PC Agent"],
                                                   capture_output=True, text=True).returncode == 0
    if not started:
        subprocess.Popen([str(exe), str(Path(__file__).resolve())], cwd=str(HERE),
                         creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    # Start Menu shortcut for the editor (opens like an app window)
    programs = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
    lnk = programs / "SmartDeck Editor.lnk"
    ps = (f"$s=(New-Object -COM WScript.Shell).CreateShortcut('{q(lnk)}');"
          f"$s.TargetPath='{q(exe)}';$s.Arguments='\"{q(Path(__file__).resolve())}\" --editor';"
          f"$s.WorkingDirectory='{q(HERE)}';$s.Description='Edit the SmartDeck PC shortcuts';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False)
    print(f"Start Menu: 'SmartDeck Editor' ({lnk})")
    print(f"Installed: {launcher}")
    print("It starts at every logon and restarts itself if it stops.")
    import urllib.request
    port = agent_port()
    for _ in range(20):                                   # really running? don't just say so
        time.sleep(1)
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2).close()
            print("RUNNING - the agent answers.")
            break
        except Exception:  # noqa: BLE001 - not up yet
            continue
    else:
        print("NOT RUNNING after 20 s. Start it here to see why:  python pc_agent.py")
    print("Check it: open http://localhost:8765/health  -  remove: schtasks /Delete /TN \"SmartDeck PC Agent\" /F")
    print("If Windows Firewall asks, allow Python on PRIVATE networks.")


# ---------------------------------------------------------------- discovery: tell the panel where this PC is
DISCOVERY_PORT = 8766


def _local_ipv4s() -> list[str]:
    import socket
    ips = set()
    try:
        for fam, _, _, _, addr in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(addr[0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


# ---------- Soundboard: sounds/*.wav|*.mp3 (python make_sounds.py makes 12 defaults); first 12 = panel buttons

SOUNDS_DIR = HERE / "sounds"
MAX_SOUNDS = 12
SOUND_ICONS = [("vine", "flash", "#A78BFA"), ("pipe", "wrench", "#9AA3B2"), ("damage", "emoticon-sad", "#F87171"),
               ("windows", "close-octagon", "#60A5FA"), ("taco", "bell-ring", "#A78BFA"), ("bonk", "hammer-wrench", "#FBBF24"),
               ("violin", "emoticon-sad", "#60A5FA"), ("among", "account-group", "#F87171"), ("weide", "movie-open", "#FBBF24"),
               ("rizz", "heart", "#F472B6"),
               ("horn", "bullhorn", "#F87171"), ("rim", "music-note", "#FBBF24"), ("trombone", "emoticon-sad", "#60A5FA"),
               ("cricket", "bug", "#34D399"), ("applau", "hand-clap", "#F472B6"), ("drum", "music-box-multiple", "#A78BFA"),
               ("bruh", "emoticon-neutral", "#9AA3B2"), ("wow", "star-face", "#FBBF24"), ("ding", "bell-ring", "#22D3EE"),
               ("laser", "flash", "#22D3EE"), ("fail", "close-octagon", "#F87171"), ("victory", "trophy", "#FBBF24"),
               ("laugh", "emoticon-lol", "#F97316")]


def sounds_sig() -> int:
    """Changes when files are added/removed/renamed in sounds/ (so the panel refreshes its buttons)."""
    if not SOUNDS_DIR.is_dir():
        return 0
    import zlib
    names = "|".join(sorted(f.name for f in SOUNDS_DIR.iterdir() if f.suffix.lower() in (".wav", ".mp3")))
    return zlib.crc32(names.encode()) % 997 + 1


def _signalrgb_thread():
    def show(colors: dict):
        THEMES[LIVE_THEME] = colors
        _live["rev"] = _live["rev"] % 100000 + 1 if _live["rev"] else int(time.time()) % 50000 + 1    # never the number of an earlier run
    signalrgb_sync.listen(show, _agent_log)


def layout_v(d: dict) -> int:
    d = {**d, "version": int(d["version"]) + deck_features.rev()}      # other features = new version for the panel
    live = _live["rev"] if d.get("theme") == LIVE_THEME else 0         # new SignalRGB colours = new version for the panel
    return sounds_sig() * 1000000 + (int(d["version"]) + live) * 8 + _mode["i"] + (4 if _mode["pin"] is None else 0)


def list_sounds() -> list:
    if not SOUNDS_DIR.is_dir():
        return []
    files = sorted(f for f in SOUNDS_DIR.iterdir() if f.suffix.lower() in (".wav", ".mp3"))[:MAX_SOUNDS]
    out = []
    for f in files:
        name = f.stem.split("_", 1)[1] if "_" in f.stem and f.stem.split("_", 1)[0].isdigit() else f.stem
        name = name.replace("_", " ").replace("-", " ").strip().title().replace("Mlg", "MLG")
        ic, col = next(((i, c) for k, i, c in SOUND_ICONS if k in f.stem.lower()), ("music-note", "#F59E0B"))
        out.append({"name": name[:18], "icon": ic, "color": col, "file": f})
    return out


SND_ROUTE = HERE / "sound_route.json"            # {"discord": true} = also play into VB-CABLE (Discord's mic)
_snd_gen = [0]
_cable = {"t": 0.0, "dev": None}


def sound_route() -> bool:
    try:
        return bool(json.loads(SND_ROUTE.read_text(encoding="utf-8")).get("discord"))
    except (OSError, ValueError):
        return False


def cable_device():
    """Output device index of VB-CABLE ("CABLE Input"), or None. Cached for 30 s."""
    if time.time() - _cable["t"] < 30:
        return _cable["dev"]
    dev = None
    try:
        import sounddevice as sd
        api = sd.default.hostapi
        for i, d in enumerate(sd.query_devices()):
            if d["max_output_channels"] > 0 and d["hostapi"] == api and "cable input" in d["name"].lower():
                dev = i
                break
    except Exception:
        pass
    _cable.update(t=time.time(), dev=dev)
    return dev


def sound_state() -> dict:
    return {"r": int(sound_route()), "c": int(cable_device() is not None), "g": int(round(discord_gain() * 100)),
            "l": int(round(local_gain() * 100))}


def set_local_gain(pct: int) -> dict:
    global _np_ver
    _save_route(local=max(5, min(100, int(pct))) / 100)
    with _np_lock:
        _np_ver += 1
    return {"ok": True, "sbr": sound_state()}


def set_discord_gain(pct: int) -> dict:
    global _np_ver
    _save_route(gain=max(5, min(100, int(pct))) / 100)
    with _np_lock:
        _np_ver += 1
    return {"ok": True, "sbr": sound_state()}


def discord_gain() -> float:
    """Soundboard volume in Discord (sound_route.json "gain", 0.05-1.0; default 0.6). Speakers stay at 100%."""
    try:
        g = float(json.loads(SND_ROUTE.read_text(encoding="utf-8")).get("gain", 0.6))
    except (OSError, ValueError, TypeError):
        g = 0.6
    return max(0.05, min(1.0, g))


def local_gain() -> float:
    """Soundboard volume on this PC's speakers/headphones (sound_route.json "local", default 1.0)."""
    try:
        g = float(json.loads(SND_ROUTE.read_text(encoding="utf-8")).get("local", 1.0))
    except (OSError, ValueError, TypeError):
        g = 1.0
    return max(0.05, min(1.0, g))


def _save_route(**kw):
    d = {"discord": sound_route(), "gain": discord_gain(), "local": local_gain(), **kw}
    SND_ROUTE.write_text(json.dumps(d), encoding="utf-8")


def set_sound_route(on: bool) -> dict:
    global _np_ver
    _save_route(discord=bool(on))
    with _np_lock:
        _np_ver += 1
    return {"ok": True, "sbr": sound_state()}


def _play_on(dev, data, rate: int, gen: int, gain: float = 1.0):
    import sounddevice as sd
    if gain < 1.0:
        data = (data.astype("float32") * gain).astype("int16")
    try:
        with sd.OutputStream(device=dev, samplerate=rate, channels=data.shape[1], dtype="int16") as st:
            for i in range(0, len(data), 2048):
                if _snd_gen[0] != gen:
                    return
                st.write(data[i:i + 2048])
    except Exception as e:
        print(f"[deck] sound on device {dev}: {e}", flush=True)


def play_sound(idx: int):
    """Plays on the PC's speakers and, with "To Discord" on, into VB-CABLE too (Discord's input = CABLE Output).
    A new sound stops the last one. MP3s play on the speakers only."""
    if IS_MAC:
        s = list_sounds()
        mac.play_file(s[idx]["file"] if 0 <= idx < len(s) else None, local_gain())
        return
    if not IS_WIN:
        return
    import ctypes
    _snd_gen[0] += 1
    gen = _snd_gen[0]
    mci = ctypes.windll.winmm.mciSendStringW
    mci("close deck_snd", None, 0, None)
    if idx < 0:
        return
    s = list_sounds()
    if idx >= len(s):
        return
    f = s[idx]["file"]
    import numpy as np
    if f.suffix.lower() != ".wav":
        try:
            import miniaudio                              # MP3 -> 16-bit PCM, no ffmpeg needed
            snd = miniaudio.decode_file(str(f), output_format=miniaudio.SampleFormat.SIGNED16)
            ch, sw, rate, raw = snd.nchannels, 2, snd.sample_rate, snd.samples.tobytes()
        except Exception:
            mci(f'open "{f}" type mpegvideo alias deck_snd', None, 0, None)
            mci("play deck_snd", None, 0, None)
            return
    else:
        import wave
        with wave.open(str(f), "rb") as w:
            ch, sw, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            raw = w.readframes(w.getnframes())
    if sw != 2:
        import winsound
        winsound.PlaySound(str(f), winsound.SND_FILENAME | winsound.SND_ASYNC)
        return
    data = np.frombuffer(raw, dtype=np.int16).reshape(-1, ch)
    devs = [None]                                     # None = Windows' default speakers
    cab = cable_device() if sound_route() else None
    if cab is not None:
        devs.append(cab)
    for d in devs:
        threading.Thread(target=_play_on, args=(d, data, rate, gen, local_gain() if d is None else discord_gain()), daemon=True).start()


# ---------- On Air: Windows records which app is using the mic / camera right now (Settings > Privacy)

_air: dict = {"on": 0, "app": "", "cam": 0, "t": ""}


AIR_IGNORE = {"lghub_agent.exe", "nvcontainer.exe", "steam.exe", "steamwebhelper.exe", "nvidia overlay.exe",
              "nvidia broadcast.exe", "voicemeeter.exe", "obs64.exe"}


def _air_ignored(key: str) -> bool:
    """Background helpers and games (their voice chat keeps the mic open) don't count as being on a call."""
    path = key.replace("#", "\\").lower()
    return path.rsplit("\\", 1)[-1] in AIR_IGNORE or any(g in path for g in GAME_PATHS)


def _caps_in_use(cap: str) -> list:
    import winreg
    base = "Software\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\" + cap
    found = []

    def walk(key):
        i = 0
        while True:
            try:
                name = winreg.EnumKey(key, i)
            except OSError:
                return
            i += 1
            try:
                with winreg.OpenKey(key, name) as sub:
                    if name == "NonPackaged":
                        walk(sub)
                        continue
                    try:
                        start = winreg.QueryValueEx(sub, "LastUsedTimeStart")[0]
                        stop = winreg.QueryValueEx(sub, "LastUsedTimeStop")[0]
                    except OSError:
                        continue
                    if start and not stop and not _air_ignored(name) and not (_talk["s"] and any(x in name.lower() for x in ("claude", "python"))):
                        found.append(name)
            except OSError:
                continue

    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, base) as k:
                walk(k)
        except OSError:
            pass
    return found


def _cap_app_name(key: str) -> str:
    if "#" in key:                                   # NonPackaged: C:#Program Files#...#brave.exe
        exe = key.rsplit("#", 1)[-1].lower()
        return APP_NAMES.get(exe) or (exe[:-4] if exe.endswith(".exe") else exe).capitalize()
    return key.split("_", 1)[0].rsplit(".", 1)[-1]   # Microsoft.WindowsCamera_8wekyb3d8bbwe -> WindowsCamera


def _air_thread():
    global _np_ver
    while True:
        try:
            mic, cam = _caps_in_use("microphone"), _caps_in_use("webcam")
            on = bool(mic or cam)
            app = _cap_app_name((mic or cam)[0]) if on else ""
            cur = {"on": int(on), "app": app, "cam": int(bool(cam)),
                   "t": (_air["t"] if _air["on"] and on else time.strftime("%H:%M")) if on else ""}
            if cur != _air:
                with _np_lock:
                    _air.clear(); _air.update(cur); _np_ver += 1
        except Exception:
            pass
        time.sleep(1)


# ---------- Interview: next interview from JobMail (+ its Meet link), "Get ready", how it went

_iv: dict = {"meet": ""}
IV_LOG = HERE / "interview_log.json"


def interview_ready() -> dict:
    """Pause music, open the Meet link (the panel turns the desk lights on itself)."""
    try:
        if (_np.get("s") == "playing"):
            music_control("play_pause")
    except Exception:
        pass
    if _iv.get("meet"):
        run_spec({"browser": _iv["meet"]})
    return {"ok": True, "meet": bool(_iv.get("meet"))}


def interview_rate(n: int, company: str = "") -> dict:
    try:
        log = json.loads(IV_LOG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log = []
    log.append({"company": _iv.get("company", company), "at": _iv.get("at", ""), "rating": ["bad", "ok", "great"][max(0, min(2, n))],
                "logged": time.strftime("%Y-%m-%d %H:%M")})
    IV_LOG.write_text(json.dumps(log, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True}


# ---------- JobMail (deck.yaml `jobmail: http://server`): new job-mail updates for the header chip + popup ----------

_jm: dict = {}                                    # summary sent to the panel as "jm" in /layout
_jm_raw: dict = {}                                # last /api/data from JobMail
JM_SEEN = HERE / "jobmail_seen.json"              # {"seen": ts, "prev": ts}: when the popup was opened
JM_CATS = {"interview": 0, "under_review": 1, "declined": 2}


def _jm_seen() -> dict:
    try:
        return json.loads(JM_SEEN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        t = time.time() - 86400                   # first run: only the last day counts as new
        return {"seen": t, "prev": t}


def _jm_ts(s) -> float:
    from datetime import datetime
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.astimezone()).timestamp()
    except ValueError:
        return 0.0


def _jm_when(ts: float) -> str:
    lt, now = time.localtime(ts), time.localtime()
    if lt.tm_yday == now.tm_yday and lt.tm_year == now.tm_year:
        return time.strftime("%H:%M", lt)
    if time.time() - ts < 6 * 86400:
        return time.strftime("%a", lt)
    return time.strftime("%d %b", lt).lstrip("0")


_JM_FREEMAIL = {"gmail", "googlemail", "outlook", "hotmail", "live", "yahoo", "icloud", "walla", "proton", "protonmail"}
_JM_HOSTS = {"greenhouse", "lever", "workday", "myworkdayjobs", "smartrecruiters", "comeet", "ashbyhq", "calendly",
             "google", "linkedin", "indeed", "glassdoor", "jobvite", "icims", "bamboohr", "teamtailor", "recruitee"}


def _jm_company(m: dict) -> str:
    """Who the update is from: company, else the sender's name, else the sender's company domain, else the subject.
    (Interview invites often come from a recruiter or a scheduling tool, without a company.)"""
    for k in ("company", "company_name", "employer", "org", "organization"):
        if str(m.get(k) or "").strip():
            return str(m[k]).strip()
    sender = ""
    for k in ("from_name", "sender_name", "from", "sender", "organizer", "organizer_name"):
        v = m.get(k)
        if isinstance(v, dict):
            v = v.get("name") or v.get("email") or ""
        if str(v or "").strip():
            sender = str(v).strip()
            break
    name, email = sender, ""
    mm = re.match(r'^\s*"?([^"<]*?)"?\s*<([^>]+)>\s*$', sender)
    if mm:
        name, email = mm.group(1).strip(), mm.group(2).strip()
    elif "@" in sender:
        name, email = "", sender
    if name and "@" not in name and name.lower().split()[0] not in _JM_HOSTS \
            and not re.search(r"no.?reply|notification|calendar", name, re.I):
        return name
    dom = email.rsplit("@", 1)[-1].lower().split(".") if "@" in email else []
    for part in dom[:-1]:                          # careers.acme.co.il -> Acme (skip mail/job-board hosts)
        if part not in _JM_FREEMAIL and part not in _JM_HOSTS and part not in ("mail", "careers", "jobs", "hr", "co", "com", "email", "notifications"):
            return part.capitalize()
    subj = str(m.get("subject") or "").strip()
    return subj[:40] or "?"


def _jm_summary(d: dict) -> dict:
    seen = _jm_seen()
    mails = [m for m in d.get("emails", []) if m.get("category") in JM_CATS]
    for m in mails:
        m["_ts"] = _jm_ts(m.get("received_at"))
    mails.sort(key=lambda m: m["_ts"], reverse=True)
    now = time.time()
    ivs = sorted(((t, m) for m in d.get("emails", []) if m.get("category") == "interview"
                  for t in [_jm_ts(m.get("interview_at")) if m.get("interview_at") else 0] if t >= now - 7200),
                 key=lambda x: x[0])              # by time only: two mails can share one interview time
    iv, ivx = "", {}
    if ivs:
        t, m = ivs[0]
        iv = f"{_jm_company(m)} · {time.strftime('%a %d %b, %H:%M', time.localtime(t))}"
        meet = ""
        for e in d.get("events", []):                  # the calendar event at that time carries the Meet link
            if e.get("meet") and abs(_jm_ts(e.get("start")) - t) < 1800:
                meet = e["meet"]
                break
        _iv.update(meet=meet, company=_jm_company(m), at=m.get("interview_at") or "")
        ivx = {"ivt": int(t), "ivc": _jm_company(m)[:30], "ivr": (m.get("role") or "")[:60],
               "ivm": int(bool(meet)), "ivh": time.strftime("%H:%M", time.localtime(t))}
    cnt = {k: sum(1 for m in mails if m["category"] == k) for k in JM_CATS}
    st = d.get("state") or {}
    err = ""
    if st.get("signin_needed"):
        err = "JobMail needs you to sign in to Google again"
    elif st.get("error") or st.get("calendar_error"):
        err = "JobMail: " + str(st.get("error") or st.get("calendar_error"))[:80]
    return {
        "n": sum(1 for m in mails if m["_ts"] > seen["seen"]),
        "t": len(mails),
        "iv": iv,
        "sy": ("Synced " + time.strftime("%H:%M", time.localtime(st["last_run"]))) if st.get("last_run") else "",
        "c": f"Applied {cnt['under_review']} · Interview {cnt['interview']} · Declined {cnt['declined']}",
        "r": [[_jm_company(m)[:40], (m.get("role") or m.get("subject") or "")[:70], JM_CATS[m["category"]],
               _jm_when(m["_ts"]), int(m["_ts"] > seen["prev"])] for m in mails[:6]],
        "e": err,
        **ivx,
    }


def _jm_publish(summary: dict):
    global _np_ver
    with _np_lock:
        if summary != _jm:
            _jm.clear(); _jm.update(summary); _np_ver += 1


def jm_mark_seen():
    s = _jm_seen()
    JM_SEEN.write_text(json.dumps({"seen": time.time(), "prev": s["seen"]}), encoding="utf-8")
    if _jm_raw:
        _jm_publish(_jm_summary(_jm_raw))


_jm_wake = threading.Event()          # set -> fetch JobMail now instead of waiting the 2 minutes
_jm_scan_path = None                   # JobMail "scan now" path that worked (auto-detected once)
JM_SCAN_PATHS = ["/api/scan", "/api/sync", "/api/refresh", "/api/check", "/api/fetch", "/scan", "/sync", "/refresh"]


def jm_refresh() -> dict:
    """Panel's refresh button: ask JobMail to scan the mailbox now, then pull fresh data (now and again in 20 s)."""
    global _jm_scan_path
    import urllib.request
    import urllib.error
    cfg = _cache.get("cfg") or {}
    url = str(cfg.get("jobmail") or "").rstrip("/")
    if not url:
        return {"ok": False, "error": "no jobmail in deck.yaml"}
    paths = [cfg["jobmail_scan"]] if cfg.get("jobmail_scan") else ([_jm_scan_path] if _jm_scan_path else JM_SCAN_PATHS)
    used = None
    for path in paths:
        try:
            req = urllib.request.Request(url + "/" + str(path).lstrip("/"), data=b"{}", method="POST",
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=8) as r:
                if 200 <= r.status < 300:
                    used = path
                    break
        except urllib.error.HTTPError as e:
            if e.code not in (404, 405):        # exists but failed: stop guessing
                used = None
                break
        except Exception:                       # noqa: BLE001  server busy scanning / unreachable
            break
    if used and not cfg.get("jobmail_scan"):
        _jm_scan_path = used
    _jm_wake.set()
    threading.Timer(20, _jm_wake.set).start()   # scans take a while: pull again shortly
    return {"ok": True, "scan": used or ""}


def _jobmail_thread():
    """Every 2 minutes: JobMail /api/data -> small summary for the panel (the full answer is ~200 KB)."""
    import urllib.request
    while True:
        try:
            load_tiles()                          # re-reads deck.yaml when it changed
        except Exception:
            pass
        url = str((_cache.get("cfg") or {}).get("jobmail") or "").rstrip("/")
        if url:
            try:
                with urllib.request.urlopen(url + "/api/data", timeout=15) as r:
                    d = json.load(r)
                _jm_raw.clear(); _jm_raw.update(d)
                _jm_publish(_jm_summary(d))
            except Exception as e:
                s = dict(_jm) or {"n": 0, "t": 0, "iv": "", "sy": "", "c": "", "r": []}
                s["e"] = f"JobMail is not reachable ({type(e).__name__})"
                _jm_publish(s)
        _jm_wake.wait(120)
        _jm_wake.clear()


def agent_name() -> str:
    """Name shown on the panel's PC switch: deck.yaml / pc_name.txt override, else the computer's name."""
    import socket
    name = ""
    f = HERE / "pc_name.txt"
    if f.exists():
        name = f.read_text(encoding="utf-8").strip()
    name = name or str(((load_tiles().get("cfg") or {}).get("pc") or {}).get("name") or "")
    if not name and IS_MAC:
        try:
            name = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=3).stdout.strip()
        except Exception:  # noqa: BLE001
            name = ""
    name = name or socket.gethostname().split(".")[0]
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-")[:20] or "PC"


def _discovery_thread(port: int):
    """Every 5 s broadcast 'SDK1 <ip> <port> <hmac>' on each network, so the panel follows IP changes
    (DHCP) by itself. The HMAC (key = pc_token) lets the panel ignore anyone else."""
    import socket
    key = (Handler.token or "").encode()
    name = agent_name()
    print(f"[deck] announcing this computer to the panel as '{name}'", flush=True)
    while True:
        for ip in _local_ipv4s():
            # SDK1 = for the panel (pc_token); SDKR = same, signed with pc_remote_token, for the home server
            # SDK2 = same with this computer's name (the panel lists every PC it hears); SDK1 for older panels
            packets = [(f"SDK2 {ip} {port} {name}", key), (f"SDK1 {ip} {port}", key)] + \
                ([(f"SDKR {ip} {port}", Handler.remote_token.encode())] if Handler.remote_token else [])
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    s.bind((ip, 0))
                    for msg, k in packets:
                        data = f"{msg} {hmac.new(k, msg.encode(), hashlib.sha256).hexdigest()}".encode()
                        for dst in ("255.255.255.255", ip.rsplit(".", 1)[0] + ".255"):
                            s.sendto(data, (dst, DISCOVERY_PORT))
            except OSError:
                pass
        time.sleep(5)


def _supervise() -> int:
    """The background agent: runs the real one and starts it again whenever it stops, with the reason in agent.log."""
    wait = 2
    while True:
        t = time.monotonic()
        code = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--child"], cwd=str(HERE)).returncode
        if code == 0:
            return 0
        ran = time.monotonic() - t
        wait = 2 if ran > 60 else min(60, wait * 2)
        _agent_log(f"agent stopped after {ran / 60:.0f} min (code {code & 0xFFFFFFFF:#x}), starting it again in {wait} s")
        time.sleep(wait)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--install", action="store_true", help="start automatically at login (Windows or macOS)")
    ap.add_argument("--test", metavar="NAME", help="run one pc tile locally by name (or id)")
    ap.add_argument("--windows", metavar="EXE", help="diagnose: list a program's open windows, e.g. --windows brave.exe")
    ap.add_argument("--buddy", action="store_true", help="show what the desk buddy would say in the morning, with today's plan")
    ap.add_argument("--say", metavar="TEXT", help="buddy's voice: say this on the output chosen in the editor")
    ap.add_argument("--locked", action="store_true", help="diagnose: does the agent think this computer is locked?")
    ap.add_argument("--setup", action="store_true", help="open the page that sets up a new panel")
    ap.add_argument("--outputs", action="store_true", help="list the sound outputs (JSON)")
    ap.add_argument("--mics", action="store_true", help="list the microphones (JSON)")
    ap.add_argument("--home", action="store_true", help="talk to Home Assistant from here: say something, see (and hear) the answer")
    ap.add_argument("--mic", help=argparse.SUPPRESS)
    ap.add_argument("--mic-wait", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--play-on", metavar="OUTPUT", help=argparse.SUPPRESS)
    ap.add_argument("--make-speech", help=argparse.SUPPRESS)
    ap.add_argument("--wav", help=argparse.SUPPRESS)
    ap.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--gain", type=float, default=0.7, help=argparse.SUPPRESS)
    ap.add_argument("--jobmail-fields", action="store_true", help="diagnose: field names JobMail sends per update (no content)")
    ap.add_argument("--editor", action="store_true", help="open SmartDeck Editor (the agent must be running)")
    a = ap.parse_args()
    if a.install:
        return install_autostart()
    if a.editor:
        return open_editor()
    if a.setup:
        return open_editor("setup")
    if a.locked:
        print("locked" if pc_locked() else "not locked")
        return
    if a.outputs:
        print(json.dumps(list(dict.fromkeys(n for _, n in _outputs())), ensure_ascii=True))
        return
    if a.mics:
        import sounddevice as sd
        apis = [i for i, x in enumerate(sd.query_hostapis()) if not IS_WIN or "WASAPI" in x["name"]]
        print(json.dumps(list(dict.fromkeys(d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0 and d["hostapi"] in apis))))
        return
    if a.mic is not None:
        sys.exit(record_mic(a.mic, a.mic_wait))
    if a.home:
        load_tiles()
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # answers can be in Hebrew
        try:
            r = home_turn(home_cfg(), None, threading.Event(), lambda what, heard="": print(
                "Listening. Say something..." if what == "listen" else f"Heard: {heard}" if heard else "Thinking...", flush=True), show=True)
        except HomeError as e:
            sys.exit(f"Didn't work: {e}")
        if not r:
            sys.exit("Didn't work: 30 seconds without an end. Is this the right microphone?")
        print("Answer:", r["text"] or "Done.")
        if voice_cfg()["out"]:
            err = say(r["text"] or "Done.")
            print(f"(not spoken: {err})" if err else "", end="")
        return
    if a.play_on:
        sys.exit(play_on_output(a.play_on, a.wav, a.gain))
    if a.make_speech is not None:
        out = {}
        try:
            out["secs"] = _make_speech(a.make_speech, a.wav)
        except Exception as e:  # noqa: BLE001
            out["err"] = f"{type(e).__name__}: {e}"[:200]
        out["note"] = _voice_note["t"]
        print(json.dumps(out), flush=True)
        return
    if a.say:
        print(say(a.say) or "ok", _voice_note["t"] and f"(offline voice used: {_voice_note['t']})")
        return
    if a.buddy:
        import urllib.request
        cfg = load_tiles().get("cfg") or {}
        with urllib.request.urlopen(str(cfg.get("jobmail") or "").rstrip("/") + "/api/data", timeout=15) as r:
            d = json.load(r)
        x = hezi_morning(time.time(), hezi_agenda(time.time(), d), 0, str(cfg.get("greeting_name") or ""))
        print(x["s"])
        for _, k, v in x["w"]:
            print(f"  {k:8} {v}")
        ev = d.get("events", [])
        print(f"({len(ev)} calendar events from JobMail; fields: {', '.join(sorted({k for e in ev for k in e})) or '-'})")
        return
    if a.jobmail_fields:
        import urllib.request
        url = str((load_tiles().get("cfg") or {}).get("jobmail") or "").rstrip("/")
        with urllib.request.urlopen(url + "/api/data", timeout=15) as r:
            d = json.load(r)
        mails = [m for m in d.get("emails", []) if m.get("category") in JM_CATS]
        mails.sort(key=lambda m: _jm_ts(m.get("received_at")), reverse=True)
        for m in mails[:6]:
            print(m.get("category"), "| filled:", ", ".join(k for k, v in m.items() if v not in (None, "", [], {})),
                  "| shown as:", _jm_company(m)[:3] + "...")
        return
    if a.windows:
        import ctypes
        wins = _app_windows(a.windows)
        print(f"{len(wins)} window(s) of {a.windows}:")
        for w in wins:
            n = _user32().GetWindowTextLengthW(w); b = ctypes.create_unicode_buffer(n + 1)
            ctypes.windll.user32.GetWindowTextW(ctypes.c_void_p(w), b, n + 1)
            print("  ", b.value)
        return
    c = load_tiles()
    if a.test:
        lay = {t.get("name", "").lower(): t for t in load_layout()["tiles"]}
        if a.test.lower() in lay:
            time.sleep(1.5)
            print(run_spec(lay[a.test.lower()]["action"]) or "done")
            return
        tid = c["names"].get(a.test.lower(), a.test)
        if tid not in c["tiles"]:
            sys.exit(f"No pc tile named '{a.test}'. Known: {', '.join(n for n, _ in c['tiles'].values())}")
        time.sleep(1.5)  # time to focus the target window
        return run_spec(c["tiles"][tid][1])
    Handler.token = load_token()
    Handler.remote_token = load_remote_token()
    pc = c["cfg"].get("pc") or {}
    port = agent_port()
    if IS_WIN and not a.child and Path(sys.executable).stem.lower() == "pythonw":
        sys.exit(_supervise())
    if a.child:                                           # no window to print to: keep crashes and errors in a file
        import faulthandler
        crash = (HERE / "agent_crash.log").open("a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=crash)
        sys.stderr = crash
        _agent_log("agent started")
    print(f"SmartDeck PC agent on port {port} - {len(load_layout()['tiles'])} shortcut(s). "
          f"Editor: http://127.0.0.1:{port}/edit  (Ctrl+C to stop)", flush=True)
    threading.Thread(target=_hezi_thread, name="buddy", daemon=True).start()
    if IS_MAC:
        threading.Thread(target=mac.now_playing_loop, args=(_np_update,), name="now-playing", daemon=True).start()
        threading.Thread(target=mac.volume_loop, args=(_vol_publish, _vol_push), name="volume", daemon=True).start()
        threading.Thread(target=_stats_thread, name="pc-stats", daemon=True).start()
        if mac.AppKit is not None:
            threading.Thread(target=_mode_thread, name="modes", daemon=True).start()
    if IS_WIN:
        threading.Thread(target=_np_thread, name="now-playing", daemon=True).start()
        threading.Thread(target=_vol_thread, name="volume", daemon=True).start()
        threading.Thread(target=_stats_thread, name="pc-stats", daemon=True).start()
        threading.Thread(target=_mode_thread, name="modes", daemon=True).start()
        threading.Thread(target=_air_thread, name="on-air", daemon=True).start()
    threading.Thread(target=_discovery_thread, args=(port,), name="discovery", daemon=True).start()
    threading.Thread(target=_jobmail_thread, name="jobmail", daemon=True).start()
    with contextlib.suppress(HomeError, OSError):         # talking to Home Assistant is set up: be ready for the first tap
        _Mic.prepare(home_cfg()["mic"])
    threading.Thread(target=_signalrgb_thread, name="signalrgb", daemon=True).start()
    if deck_features.PUBLIC:
        deck_features._changed = _bump
        threading.Thread(target=deck_features.thread, name="home", daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
