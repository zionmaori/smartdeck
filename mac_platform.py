"""macOS side of the SmartDeck PC agent (Apple Silicon or Intel, macOS 12+).

pc_agent.py calls these when it runs on a Mac; the Windows code paths are untouched.

Works with plain Python + the tools every Mac has (osascript, open, afplay, launchctl). Installing PyObjC makes
keys, typing and media keys faster and lets typing handle Hebrew:

    pip3 install pyyaml psutil pyobjc-framework-Quartz pyobjc-framework-Cocoa

macOS asks once for permission: System Settings > Privacy & Security > Accessibility (keys, typing, lock)
-> allow the Python / Terminal that runs the agent.
"""
from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

try:                                    # optional, faster + Unicode typing + media keys
    import Quartz                       # type: ignore
except Exception:                       # noqa: BLE001
    Quartz = None
try:
    import AppKit                       # type: ignore
except Exception:                       # noqa: BLE001
    AppKit = None


def osa(*lines: str, timeout: float = 5) -> str:
    """Run AppleScript lines, return stdout ('' on error)."""
    args = ["osascript"]
    for ln in lines:
        args += ["-e", ln]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip()
    except Exception:                   # noqa: BLE001
        return ""


def _q(s: str) -> str:
    """AppleScript string literal."""
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


# ------------------------------------------------------------------ keyboard
# US-ANSI virtual key codes (Carbon kVK_*)
KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
    "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
    "enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "esc": 53, "escape": 53,
    "delete": 117, "del": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126, "capslock": 57,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109,
    "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113, "f16": 106, "f17": 64, "f18": 79, "f19": 80,
    "f20": 90,
}
# Windows names map to the Mac key in the same place: ctrl -> control, alt -> option, win -> command
MODS = {"cmd": 0x100000, "command": 0x100000, "win": 0x100000, "meta": 0x100000,
        "ctrl": 0x40000, "control": 0x40000, "alt": 0x80000, "option": 0x80000, "opt": 0x80000,
        "shift": 0x20000, "fn": 0x800000}
OSA_MODS = {0x100000: "command down", 0x40000: "control down", 0x80000: "option down", 0x20000: "shift down"}
# media keys = NX_KEYTYPE_* (sent as system-defined events)
MEDIA = {"play_pause": 16, "next": 17, "prev": 18, "previous": 18, "volume_up": 0, "volume_down": 1, "mute": 7}
# without PyObjC: what the media keys do instead
_MEDIA_FALLBACK = {"play_pause": "playpause", "next": "next track", "prev": "previous track", "previous": "previous track"}


def known_key(k: str) -> bool:
    return k in KEYCODES or k in MODS or k in MEDIA


def _post_key(code: int, flags: int):
    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
        Quartz.CGEventSetFlags(ev, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.01)


def _post_media(key: int):
    for down in (True, False):
        ev = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            14, (0, 0), 0xA00 if down else 0xB00, 0, 0, 0, 8, (key << 16) | ((0xA if down else 0xB) << 8), -1)
        Quartz.CGEventPost(0, ev.CGEvent())


def press_combo(combo: str):
    """'cmd+shift+4', 'ctrl+c' (= control on a Mac), sequences 'cmd+c, cmd+v', media keys 'play_pause'."""
    for part in [p.strip() for p in combo.split(",") if p.strip()]:
        keys = [k.strip().lower() for k in part.split("+")]
        flags, main = 0, None
        for k in keys:
            if k in MODS:
                flags |= MODS[k]
            elif k in KEYCODES or k in MEDIA:
                main = k
            else:
                raise ValueError(f"unknown key '{k}' in '{combo}'")
        if main in MEDIA:
            media_key(main)
        elif main is None:
            raise ValueError(f"'{part}' has no key besides modifiers")
        elif Quartz is not None:
            _post_key(KEYCODES[main], flags)
        else:
            using = ", ".join(v for m, v in OSA_MODS.items() if flags & m)
            osa(f'tell application "System Events" to key code {KEYCODES[main]}' + (f" using {{{using}}}" if using else ""))
        time.sleep(0.03)


def media_key(name: str):
    if Quartz is not None and AppKit is not None:
        _post_media(MEDIA[name])
        return
    if name in ("volume_up", "volume_down"):
        v, _ = get_volume()
        set_volume(max(0, min(100, v + (6 if name == "volume_up" else -6))))
    elif name == "mute":
        speaker_mute("toggle")
    else:
        player_command(_MEDIA_FALLBACK[name])


def type_text(text: str):
    if Quartz is not None:
        for ch in text:                     # one character per event: Hebrew and emoji work
            for down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                Quartz.CGEventKeyboardSetUnicodeString(ev, len(ch.encode("utf-16-le")) // 2, ch)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.004)
        return
    osa(f'tell application "System Events" to keystroke {_q(text)}')


# ------------------------------------------------------------------ lock
def locked() -> bool:
    if Quartz is not None:
        try:
            d = Quartz.CGSessionCopyCurrentDictionary() or {}
            return bool(d.get("CGSSessionScreenIsLocked", 0))
        except Exception:               # noqa: BLE001
            return False
    return False


def input_idle() -> float:
    """Seconds since the last key press / mouse move (0 without PyObjC)."""
    if Quartz is None:
        return 0
    return float(Quartz.CGEventSourceSecondsSinceLastEventType(Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType))


def lock() -> dict:
    """Lock Screen (control+command+Q, same as the Apple menu item)."""
    try:
        if Quartz is not None:
            _post_key(KEYCODES["q"], MODS["ctrl"] | MODS["cmd"])
        else:
            osa('tell application "System Events" to keystroke "q" using {control down, command down}')
        time.sleep(0.6)
        return {"ok": True, "locked": True}
    except Exception:                   # noqa: BLE001
        subprocess.run(["pmset", "displaysleepnow"], check=False)   # locks if "require password" is on
        return {"ok": True, "locked": locked()}


# ------------------------------------------------------------------ sound
def get_volume() -> tuple[int, int]:
    """(output volume 0-100, muted 0/1); (-1, -1) if unknown."""
    out = osa("set v to get volume settings",
              'return ((output volume of v) as text) & "," & ((output muted of v) as text)')
    m = re.match(r"(\d+|missing value),(true|false|missing value)", out)
    if not m or not m.group(1).isdigit():
        return -1, -1
    return int(m.group(1)), int(m.group(2) == "true")


def set_volume(pct: int):
    pct = max(0, min(100, int(pct)))
    osa(f"set volume output volume {pct}", "set volume output muted false")


def speaker_mute(mode: str = "toggle") -> bool:
    _, mu = get_volume()
    new = {"mute": True, "unmute": False}.get(mode, not bool(mu))
    osa(f"set volume output muted {'true' if new else 'false'}")
    return new


_MIC_FILE = Path(__file__).resolve().parent / ".mic_level"


def mic_mute(mode: str = "toggle", device: str = "") -> bool:
    """System-wide mic mute = input volume 0 (macOS has no mute switch for inputs); unmute restores the level."""
    cur = osa("input volume of (get volume settings)")
    level = int(cur) if cur.isdigit() else 0
    muted = level == 0
    new = {"mute": True, "unmute": False}.get(mode, not muted)
    if new and not muted:
        _MIC_FILE.write_text(str(level))
        osa("set volume input volume 0")
    elif not new and muted:
        try:
            back = int(_MIC_FILE.read_text().strip())
        except (OSError, ValueError):
            back = 75
        osa(f"set volume input volume {max(10, back)}")
    return new


# ------------------------------------------------------------------ apps, files, URLs
def default_browser_bundle() -> str:
    """Bundle id of the default browser (System Settings > Desktop & Dock > Default web browser)."""
    f = Path.home() / "Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"
    try:
        for h in plistlib.loads(f.read_bytes()).get("LSHandlers", []):
            if h.get("LSHandlerURLScheme") == "https":
                return h.get("LSHandlerRoleAll") or ""
    except Exception:                   # noqa: BLE001
        pass
    return "com.apple.safari"


def open_url(url: str):
    subprocess.Popen(["open", url])


def open_browser(url: str = ""):
    """With a URL: open it in the default browser. Without: bring the browser to the front (start it if needed)."""
    if url:
        open_url(url)
    else:
        subprocess.Popen(["open", "-b", default_browser_bundle()])


def open_target(target: str, args: list | None = None, cwd: str | None = None):
    """App name ('Slack', 'Visual Studio Code'), .app path, file/folder, URL or a command on PATH.
    `open -a` brings an app that is already running to the front instead of starting it again."""
    args = [str(a) for a in (args or [])]
    t = os.path.expanduser(str(target).strip())
    if re.match(r"^[a-z][a-z0-9+.-]*:", t) and not os.path.exists(t):        # https:, mailto:, slack:, ...
        subprocess.Popen(["open", t])
    elif t.endswith(".app") or t.endswith(".app/"):
        subprocess.Popen(["open", "-a", t] + (["--args"] + args if args else []))
    elif os.path.exists(t):
        subprocess.Popen(["open", t] if not args else [t] + args, cwd=cwd)
    elif shutil.which(t):
        subprocess.Popen([shutil.which(t)] + args, cwd=cwd)
    else:
        subprocess.Popen(["open", "-a", t] + (["--args"] + args if args else []))


def run(cmd: str, cwd: str | None = None):
    subprocess.Popen(cmd, shell=True, cwd=cwd, executable="/bin/zsh" if os.path.exists("/bin/zsh") else None)


def front_app() -> tuple[str, str]:
    """(app name, bundle path) of the app in front, lower case."""
    if AppKit is not None:
        try:
            a = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
            if a is not None:
                return str(a.localizedName() or "").lower(), str(a.bundleURL().path() if a.bundleURL() else "").lower()
        except Exception:               # noqa: BLE001
            pass
    return "", ""


def browse_file() -> str:
    """Native 'Choose' dialog (apps start in /Applications)."""
    p = osa('POSIX path of (choose file with prompt "Choose an app or file for this button" '
            'default location (path to applications folder))', timeout=300)
    return p.rstrip("/") if p else ""


def open_editor(url: str):
    subprocess.Popen(["open", url])


# ------------------------------------------------------------------ now playing (Spotify / Apple Music)
_PLAYERS = (("Spotify", "Spotify"), ("Music", "Music"))


def _running(app: str) -> bool:
    return subprocess.run(["pgrep", "-x", app], capture_output=True, check=False).returncode == 0


def now_playing() -> dict:
    """Title/artist/state from Spotify or Apple Music (browsers aren't visible to macOS scripting)."""
    for proc, app in _PLAYERS:
        if not _running(proc):
            continue
        out = osa(f'tell application "{app}"',
                  'set s to player state as text',
                  'if s is "stopped" then return "stopped"',
                  'return s & linefeed & (name of current track) & linefeed & (artist of current track)',
                  'end tell')
        lines = out.split("\n")
        if not lines or lines[0] in ("", "stopped"):
            continue
        st = {"playing": "playing", "paused": "paused"}.get(lines[0], "none")
        return {"t": (lines[1] if len(lines) > 1 else "")[:120], "a": (lines[2] if len(lines) > 2 else "")[:80],
                "s": st, "app": app}
    return {"t": "", "a": "", "s": "none", "app": ""}


def player_command(cmd: str) -> bool:
    """'playpause' | 'next track' | 'previous track' to Spotify / Music, whichever is playing (else the first open)."""
    open_players = [app for proc, app in _PLAYERS if _running(proc)]
    if not open_players:
        return False
    target = next((app for app in open_players
                   if osa(f'tell application "{app}" to return player state as text') == "playing"), open_players[0])
    osa(f'tell application "{target}" to {cmd}')
    return True


def music_control(cmd: str):
    media_key({"play_pause": "play_pause", "next": "next", "prev": "prev"}[cmd])


# ------------------------------------------------------------------ soundboard
_snd = {"p": None}


def play_file(path: str | None, gain: float = 1.0):
    """afplay (built in); a new sound stops the last one; None = just stop."""
    p = _snd["p"]
    if p is not None and p.poll() is None:
        p.terminate()
    _snd["p"] = subprocess.Popen(["afplay", "-v", f"{max(0.05, min(1.0, gain)):.2f}", str(path)]) if path else None


# ------------------------------------------------------------------ autostart (LaunchAgent) + editor shortcut
LABEL = "com.smartdeck.agent"


def install(agent: Path, here: Path, port: int):
    plist = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
    plist.parent.mkdir(parents=True, exist_ok=True)
    log = str(here / "agent.log")
    plist.write_bytes(plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [sys.executable, str(agent)],
        "WorkingDirectory": str(here),
        "RunAtLoad": True,
        "KeepAlive": True,                       # restarted if it ever exits
        "ProcessType": "Interactive",            # keystrokes need the logged-in user's session
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }))
    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LABEL}"], capture_output=True, check=False)
    r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist)], capture_output=True, text=True, check=False)
    # Editor shortcut: double-click opens it in the browser (also findable with Spotlight)
    apps = Path.home() / "Applications"
    apps.mkdir(exist_ok=True)
    webloc = apps / "SmartDeck Editor.webloc"
    webloc.write_bytes(plistlib.dumps({"URL": f"http://127.0.0.1:{port}/edit"}))
    print(f"Installed: {plist}" + ("" if r.returncode == 0 else f"  (launchctl: {(r.stderr or '').strip()})"))
    print(f"Editor shortcut: {webloc}")
    print("It starts at every login, restarts if it stops, and is running now in the background.")
    print(f"Check it: open http://localhost:{port}/health   -   log: {log}")
    print(f"Remove: launchctl bootout gui/{uid}/{LABEL} && rm {plist}")
    print("First key press: macOS asks for Accessibility access - System Settings > Privacy & Security >\n"
          f"Accessibility -> allow {sys.executable}")
    print("If macOS asks whether Python may accept incoming network connections, click Allow.")


# ------------------------------------------------------------------ first-run buttons for a Mac
def default_tiles() -> list:
    t = lambda name, icon, color, action: {"name": name, "sub": "", "icon": icon, "color": color, "action": action}
    return [
        t("Lock Mac", "monitor-lock", "#A78BFA", {"keys": "ctrl+cmd+q"}),
        t("Terminal", "console", "#F472B6", {"open": "Terminal"}),
        t("Finder", "folder", "#60A5FA", {"open": "Finder"}),
        t("Screenshot", "monitor-screenshot", "#A78BFA", {"keys": "cmd+shift+4"}),
        t("Mute sound", "volume-off", "#F87171", {"speaker": "toggle"}),
        t("Mission Control", "view-dashboard", "#34D399", {"keys": "ctrl+up"}),
        t("Play / Pause", "play-pause", "#FBBF24", {"keys": "play_pause"}),
        t("Previous", "skip-previous", "#FBBF24", {"keys": "prev"}),
        t("Next", "skip-next", "#FBBF24", {"keys": "next"}),
        t("Claude", "si:claude", "#D97757", {"open": "Claude"}),
        t("ChatGPT", "chat-processing-outline", "#10A37F", {"browser": "https://chatgpt.com"}),
        t("VS Code", "microsoft-visual-studio-code", "#3B9FE8", {"open": "Visual Studio Code"}),
        t("Slack", "slack", "#E01E5A", {"open": "Slack"}),
        t("Browser", "web", "#60A5FA", {"browser": ""}),
        t("Volume -", "volume-minus", "#FBBF24", {"keys": "volume_down"}),
        t("Volume +", "volume-plus", "#FBBF24", {"keys": "volume_up"}),
        t("Mute mic", "microphone-off", "#F87171", {"mic": "toggle"}),
        t("Spotlight", "magnify", "#9AA3B2", {"keys": "cmd+space"}),
    ]


# ------------------------------------------------------------------ background readers (started by pc_agent)
def volume_loop(publish, push):
    """Follows the Mac's output volume once a second and pushes changes to the panel."""
    sent = None
    while True:
        v, mu = get_volume()
        publish(v, mu)
        if (v, mu) != sent:
            sent = (v, mu)
            push()
        time.sleep(1.0)


def now_playing_loop(update):
    while True:
        try:
            update(now_playing())
        except Exception:               # noqa: BLE001
            pass
        time.sleep(2.0)
