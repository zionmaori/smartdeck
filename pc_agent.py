#!/usr/bin/env python3
"""
SmartDeck PC agent - runs the "pc:" tiles from deck.yaml on this Windows PC.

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
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
IS_WIN = sys.platform == "win32"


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
}
for _t in THEMES.values():                      # dark themes: white text, grey secondary text
    _t.setdefault("text", "#F8FAFC")
    _t.setdefault("muted", "#9AA3B2")
_layout_lock = threading.Lock()


def load_layout() -> dict:
    try:
        d = json.loads(LAYOUT_FILE.read_text(encoding="utf-8"))
        d.setdefault("version", 1)
        d.setdefault("tiles", [])
        return d
    except (OSError, ValueError):
        return {"version": 1, "tiles": []}


def save_layout(tiles: list, theme: str | None = None, music: list | None = None,
                grid: dict | None = None, icon: str | None = None) -> dict:
    with _layout_lock:
        d = load_layout()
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
        d = {"version": int(d.get("version", 1)) + 1, "theme": theme, "grid": {"cols": cols, "rows": rows}, "icon": icon,
             "tiles": clean, "music": clean_music}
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
        return it

    g = d.get("grid", {"cols": 6, "rows": 3})
    cap = min(MAX_SLOTS, int(g.get("cols", 6)) * int(g.get("rows", 3)))
    out = [item(t, t.get("sub", "")) for t in d["tiles"][:MAX_SLOTS]]       # panel hides what doesn't fit the grid
    pl = [item(p, "Mix" if "list=RD" in p.get("url", "") else "Playlist") for p in d.get("music", [])[:MAX_PLAYLISTS]]
    return {"v": d["version"], "th": THEMES.get(d.get("theme", "Midnight"), THEMES["Midnight"]), "t": out, "pl": pl,
            "gr": {"c": int(g.get("cols", 6)), "r": int(g.get("rows", 3)), "i": ICON_SIZES.index(d.get("icon", "m"))}}


# ---------------------------------------------------------------- config
_cache = {"mtime": None, "tiles": {}, "names": {}}


class _Loose(yaml.SafeLoader):
    pass


_Loose.add_multi_constructor("!", lambda loader, suffix, node: None)


def load_tiles():
    f = HERE / "deck.yaml"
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
    tok = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("pc_token", "") if f.exists() else ""
    if len(tok) < 16:
        sys.exit("secrets.yaml needs pc_token (16+ chars). Generate one with:\n"
                 "  python -c \"import secrets;print(secrets.token_urlsafe(24))\"")
    return tok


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
EXTENDED = {0x5B, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0xB3, 0xB0, 0xB1, 0xB2, 0xAF, 0xAE, 0xAD}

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
    if not IS_WIN:
        print(f"  (not Windows - would {mode} mic {device!r})")
        return mode != "unmute"
    try:
        import comtypes
        from ctypes import POINTER, cast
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
        vol = cast(target.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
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
_np_ver = 1
_np_lock = threading.Lock()
_np_loop = None             # asyncio loop of the reader thread (WinRT calls are scheduled onto it)
_APP_NAMES = {"brave": "Brave", "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "spotify": "Spotify"}


def _vol_iface():
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    dev = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(0, 1)   # eRender, eMultimedia
    return cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))


def set_volume(pct: int):
    """Windows master volume, 0-100 (call from any thread)."""
    import comtypes
    comtypes.CoInitialize()
    try:
        _vol_iface().SetMasterVolumeLevelScalar(max(0, min(100, int(pct))) / 100.0, None)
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
    """Polls the media session + master volume once a second; bumps _np_ver whenever anything changes."""
    global _np_ver, _np_loop
    import asyncio
    try:
        import comtypes
        comtypes.CoInitialize()
        vol = _vol_iface()
    except Exception:  # noqa: BLE001
        vol = None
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
            try:
                cur["vol"] = round(vol.GetMasterVolumeLevelScalar() * 100) if vol else -1
            except Exception:  # noqa: BLE001  (default device changed)
                cur["vol"] = -1
            with _np_lock:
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
        _has_stats.update(mtime=m, yes=any((x.get("widget") or {}).get("type") == "stats" for x in load_layout()["tiles"]))
    return _has_stats["yes"]


_stats_sent = [0.0]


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


def now_playing(fresh: bool = False) -> dict:
    """Current state; fresh=True re-reads the media session first (after a button press)."""
    global _np_ver
    if fresh and _np_loop is not None:
        import asyncio

        async def read():
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Mgr
            return await _np_read(await Mgr.request_async())
        try:
            cur = asyncio.run_coroutine_threadsafe(read(), _np_loop).result(timeout=2)
            with _np_lock:
                cur["vol"] = _np.get("vol", -1)
                if cur != _np:
                    _np.clear(); _np.update(cur); _np_ver += 1
        except Exception:  # noqa: BLE001
            pass
    with _np_lock:
        return dict(_np)


def music_control(cmd: str):
    """play_pause / next / prev on the current media session; media keys if WinRT isn't available."""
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
    if not IS_WIN:
        print(f"  (not Windows - would {mode} the speakers)")
        return mode != "unmute"
    try:
        import comtypes
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    except ImportError:
        raise RuntimeError("sound tiles need pycaw:  pip install pycaw")
    comtypes.CoInitialize()
    try:
        dev = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(0, 1)   # eRender, eMultimedia
        vol = cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
        new = {"mute": True, "unmute": False}.get(mode, not bool(vol.GetMute()))
        vol.SetMute(int(new), None)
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

    def _panel_ok(self) -> bool:
        return hmac.compare_digest(self.headers.get("X-Deck-Token", ""), self.token)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/health":
            return self._reply(200, {"ok": True, "tiles": len(load_layout()["tiles"])})
        if path == "/layout":                                   # panel polls this every few seconds
            if not self._panel_ok():
                return self._reply(401, {"ok": False})
            q = dict(x.split("=", 1) for x in query.split("&") if "=" in x)
            v_ok = q.get("v", "") == str(load_layout()["version"])
            if "m" not in q:                                    # firmware without the Music screen
                if v_ok:
                    self.send_response(204)
                    self.end_headers()
                    return
                return self._reply(200, panel_layout())
            with _np_lock:
                m_ok = q["m"] == str(_np_ver)
                out = {"m": _np_ver, "np": dict(_np), "st": dict(_stats)}
            if v_ok and m_ok:
                self.send_response(204)
                self.end_headers()
                return
            if not v_ok:
                out.update(panel_layout())                      # tiles/theme/playlists only when they changed
            return self._reply(200, out)
        # ---- editor (this PC only)
        if not self._local():
            return self._reply(403, {"ok": False, "error": "the editor only works on this PC"})
        if path in ("/", "/edit"):
            return self._reply(200, EDITOR_HTML.encode(), "text/html; charset=utf-8")
        if path == "/api/layout":
            return self._reply(200, load_layout())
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
        if path.startswith("/run/slot/"):                       # panel: run the shortcut in slot N
            if not self._panel_ok():
                return self._reply(401, {"ok": False, "error": "bad token"})
            try:
                idx = int(path.rsplit("/", 1)[1])
                tile = load_layout()["tiles"][idx]
            except (ValueError, IndexError):
                return self._reply(404, {"ok": False, "error": "no such slot"})
            if isinstance(tile.get("widget"), dict):              # widgets: now playing = play/pause, others nothing
                if tile["widget"].get("type") == "np":
                    music_control("play_pause")
                    time.sleep(0.35)
                    return self._reply(200, {"ok": True, "np": now_playing(fresh=True)})
                return self._reply(200, {"ok": True})
            return self._run(tile.get("name", f"slot {idx}"), tile["action"])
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
        # ---- editor (this PC only)
        if not self._local():
            return self._reply(403, {"ok": False})
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            return self._reply(400, {"ok": False, "error": "bad JSON"})
        if path == "/api/layout":
            try:
                d = save_layout(data.get("tiles", []), data.get("theme"), data.get("music"), data.get("grid"), data.get("icon"))
            except ValueError as e:
                return self._reply(400, {"ok": False, "error": str(e)})
            print(f"[deck] layout saved (v{d['version']}, {len(d['tiles'])} tiles)", flush=True)
            return self._reply(200, {"ok": True, "version": d["version"]})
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


def open_editor():
    url = f"http://127.0.0.1:{agent_port()}/edit"
    if IS_WIN:
        for exe in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
            if Path(exe).exists():
                subprocess.Popen([exe, f"--app={url}", "--window-size=1280,860"])
                return
    import webbrowser
    webbrowser.open(url)


def agent_port() -> int:
    try:
        return int((load_tiles()["cfg"].get("pc") or {}).get("port", 8765))
    except Exception:  # noqa: BLE001
        return 8765


EDITOR_HTML = (HERE / "deck_editor.html").read_text(encoding="utf-8") if (HERE / "deck_editor.html").exists() else \
    "<h1>deck_editor.html is missing next to pc_agent.py</h1>"


def install_autostart():
    """Start at logon via the user's Startup folder (no admin rights needed), and start it now."""
    if not IS_WIN:
        sys.exit("--install is for Windows")
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = pyw if pyw.exists() else Path(sys.executable)
    startup = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup"
    startup.mkdir(parents=True, exist_ok=True)
    launcher = startup / "SmartDeck PC Agent.cmd"
    # Preferred: a Task Scheduler task at logon - starts right away (Windows holds Startup-folder apps back for
    # minutes), restarts the agent if it dies, no battery / 3-day limits. Falls back to the Startup folder.
    user = f'{os.environ.get("USERDOMAIN", "")}\\{os.environ.get("USERNAME", "")}'.lstrip("\\")
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>SmartDeck PC agent (desk panel shortcuts)</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{user}</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{user}</UserId><LogonType>InteractiveToken</LogonType>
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
  <Actions Context="Author"><Exec><Command>{exe}</Command><Arguments>"{Path(__file__).resolve()}"</Arguments>
    <WorkingDirectory>{HERE}</WorkingDirectory></Exec></Actions>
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
    # start it now, detached from this terminal (no window with pythonw)
    subprocess.Popen([str(exe), str(Path(__file__).resolve())], cwd=str(HERE),
                     creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    # Start Menu shortcut for the editor (opens like an app window)
    programs = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
    lnk = programs / "SmartDeck Editor.lnk"
    ps = (f"$s=(New-Object -COM WScript.Shell).CreateShortcut('{lnk}');"
          f"$s.TargetPath='{exe}';$s.Arguments='\"{Path(__file__).resolve()}\" --editor';"
          f"$s.WorkingDirectory='{HERE}';$s.Description='Edit the SmartDeck PC shortcuts';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False)
    print(f"Start Menu: 'SmartDeck Editor' ({lnk})")
    print(f"Installed: {launcher}")
    print("It starts at every logon and is running now in the background.")
    print("Check it: open http://localhost:8765/health  -  remove: schtasks /Delete /TN \"SmartDeck PC Agent\" /F")
    print("If Windows Firewall asks, allow Python on PRIVATE networks.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--install", action="store_true", help="autostart at Windows logon")
    ap.add_argument("--test", metavar="NAME", help="run one pc tile locally by name (or id)")
    ap.add_argument("--windows", metavar="EXE", help="diagnose: list a program's open windows, e.g. --windows brave.exe")
    ap.add_argument("--editor", action="store_true", help="open SmartDeck Editor (the agent must be running)")
    a = ap.parse_args()
    if a.install:
        return install_autostart()
    if a.editor:
        return open_editor()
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
    pc = c["cfg"].get("pc") or {}
    port = int(pc.get("port", 8765))
    print(f"SmartDeck PC agent on port {port} - {len(load_layout()['tiles'])} shortcut(s). "
          f"Editor: http://127.0.0.1:{port}/edit  (Ctrl+C to stop)", flush=True)
    if IS_WIN:
        threading.Thread(target=_np_thread, name="now-playing", daemon=True).start()
        threading.Thread(target=_stats_thread, name="pc-stats", daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
