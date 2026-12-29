"""Features page of the editor: Home Assistant, Hezi and voice commands on or off, for the public firmware (deck_public.py).

settings.json keeps the choices. While Home Assistant is on, this PC stays connected to it, sends the chosen devices to the
panel ("hm" in /layout) and passes the panel's taps on (/home/tap/N, /home/hold/N). Off = nothing connects to it.
"""
from __future__ import annotations

import copy
import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILE = HERE / "settings.json"
PUBLIC = (HERE / "firmware" / "info.json").exists()      # installed by SmartDeck Setup, not somebody's own build
MAX_DEVICES = 12
DEFAULTS = {"ha": {"on": False, "url": "", "token": "", "devices": []},
            "hezi": {"on": False, "peek": True, "name": "Hezi", "greeting": ""},
            "voice": {"on": False, "mic": "", "pipeline": ""}, "rev": 0}
DOMAINS = ("light", "switch", "climate", "cover", "lock", "fan", "media_player", "input_boolean", "scene", "script", "button",
           "input_button", "sensor", "binary_sensor", "vacuum", "humidifier", "automation")
_lock = threading.RLock()
_wake = threading.Event()
_states: dict = {}                    # entity -> {"s": state, "a": attributes}, only of the chosen devices
_link = {"ok": False}
_changed = lambda: None               # pc_agent.py: tell the panel there is something new


class HomeProblem(Exception):
    """Already in plain words."""


# ---------------------------------------------------------------- settings
def _read() -> dict:
    s = copy.deepcopy(DEFAULTS)
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        for k in ("ha", "hezi", "voice"):
            s[k].update({n: v for n, v in (d.get(k) or {}).items() if n in s[k]})
        s["rev"] = int(d.get("rev", 0))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError, TypeError):
        print("[deck] settings.json can't be read: features are off", flush=True)
    return s


_now = _read()


def get() -> dict:
    with _lock:
        return copy.deepcopy(_now)


def home_on(s=None) -> bool:
    s = s or _now
    return bool(s["ha"]["on"] and s["ha"]["url"] and s["ha"]["token"])


def talk_on() -> bool:
    return bool(_now["voice"]["on"] and _now["hezi"]["on"] and home_on())


def rev() -> int:
    return _now["rev"] if PUBLIC else 0


def config() -> dict:
    """What a personal install has in deck.yaml, for the rest of the agent."""
    s = get()
    return {"greeting_name": s["hezi"]["greeting"], "idle": {"buddy": s["hezi"]["name"]},
            "assist": {"mic": s["voice"]["mic"], "pipeline": s["voice"]["pipeline"]}}


def clean_url(url: str) -> str:
    url = str(url or "").strip().rstrip("/")[:200]
    if url and "://" not in url:
        url = "http://" + url
    m = re.fullmatch(r"(https?://(?:\[[0-9a-f:]+\]|[\w.-]+)(?::\d{1,5})?)(/.*)?", url, re.I)
    if url and not m:
        raise ValueError("That address doesn't look right. Example: http://homeassistant.local:8123")
    return m[1] if m else ""


def save(d: dict) -> dict:
    global _now
    with _lock:
        s = get()
        ha, hz, vo = (d.get(k) if isinstance(d.get(k), dict) else {} for k in ("ha", "hezi", "voice"))
        if "url" in ha:
            url = clean_url(ha["url"])
            if url != s["ha"]["url"] and not ha.get("token"):
                s["ha"]["token"] = ""                    # never send the old server's key to another address
            s["ha"]["url"] = url
        if ha.get("token"):
            s["ha"]["token"] = str(ha["token"]).strip()[:2000]
        if isinstance(ha.get("devices"), list):
            out = []
            for x in ha["devices"]:
                e = str(x.get("entity", "")) if isinstance(x, dict) else ""
                if re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", e) and e.split(".")[0] in DOMAINS and e not in [o["entity"] for o in out]:
                    out.append({"entity": e, "name": str(x.get("name") or e)[:40]})
            if len(out) > MAX_DEVICES:
                raise ValueError(f"The panel has room for {MAX_DEVICES} devices.")
            s["ha"]["devices"] = out
        if "on" in ha:
            s["ha"]["on"] = bool(ha["on"])
        if s["ha"]["on"] and not (s["ha"]["url"] and s["ha"]["token"]):
            raise ValueError("Home Assistant needs its address and an access token first.")
        for k in ("on", "peek"):
            if k in hz:
                s["hezi"][k] = bool(hz[k])
        if "name" in hz:
            s["hezi"]["name"] = str(hz["name"]).strip()[:14] or "Hezi"
        if "greeting" in hz:
            s["hezi"]["greeting"] = str(hz["greeting"]).strip()[:20]
        if "on" in vo:
            s["voice"]["on"] = bool(vo["on"])
        for k in ("mic", "pipeline"):
            if k in vo:
                s["voice"][k] = str(vo[k])[:120]
        if not (s["hezi"]["on"] and s["ha"]["on"]):
            s["voice"]["on"] = False
        s["rev"] = s["rev"] % 9000 + 1
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(FILE)
        _now = s
    _wake.set()
    _changed()
    return s


def for_page() -> dict:
    """The settings without the access token."""
    s = get()
    s["ha"]["has_token"] = bool(s["ha"].pop("token"))
    return {**s, "public": PUBLIC, "connected": _link["ok"], "max": MAX_DEVICES}


# ---------------------------------------------------------------- Home Assistant
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None                    # the access token must not follow to another address


_open = urllib.request.build_opener(_NoRedirect).open


def _call(url: str, token: str, path: str, body=None, timeout=8):
    req = urllib.request.Request(url + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with _open(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raise HomeProblem("Home Assistant doesn't accept this access token." if e.code in (401, 403) else
                          "This address leads somewhere else. Use Home Assistant's own address." if 300 <= e.code < 400 else
                          f"Home Assistant answered with error {e.code}.") from None
    except (OSError, ValueError):
        raise HomeProblem("I can't reach Home Assistant at this address.") from None


def _server(d: dict) -> tuple:
    """Address and token from the page, or the saved ones where the page left them out."""
    s = get()["ha"]
    try:
        url = clean_url(d.get("url") or s["url"])
    except ValueError as e:
        raise HomeProblem(str(e)) from None
    token = str(d.get("token") or "").strip() or (s["token"] if url == s["url"] else "")
    if not url or not token:
        raise HomeProblem("Fill in the address and the access token first.")
    return url, token


def devices(d: dict) -> list:
    url, token = _server(d)
    out = []
    for x in _call(url, token, "/api/states") or []:
        e = str(x.get("entity_id", ""))
        if e.split(".")[0] in DOMAINS:
            out.append({"entity": e, "name": str((x.get("attributes") or {}).get("friendly_name") or e)[:40]})
    return sorted(out, key=lambda x: (DOMAINS.index(x["entity"].split(".")[0]), x["name"].lower()))


def assistants(d: dict) -> list:
    """Names of the voice assistants that can hear."""
    url, token = _server(d)
    try:
        with _connect(url, token) as ws:
            ws.send(json.dumps({"id": 1, "type": "assist_pipeline/pipeline/list"}))
            while True:
                r = json.loads(ws.recv(timeout=8))
                if r.get("id") == 1:
                    return [str(p["name"]) for p in (r.get("result") or {}).get("pipelines") or [] if p.get("stt_engine")]
    except HomeProblem:
        raise
    except Exception:  # noqa: BLE001 - only a list to choose from
        return []


def _connect(url: str, token: str):
    from websockets.sync.client import connect
    ws = connect(re.sub("^http", "ws", url) + "/api/websocket", open_timeout=8, max_size=None)
    try:
        json.loads(ws.recv(timeout=8))
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(ws.recv(timeout=8)).get("type") != "auth_ok":
            raise HomeProblem("Home Assistant doesn't accept this access token.")
    except BaseException:
        ws.close()
        raise
    return ws


def _apply(ev: dict) -> bool:
    """One subscribe_entities event: a = all of it, c = changes, r = removed."""
    before = json.dumps(tiles())
    for e, x in (ev.get("a") or {}).items():
        _states[e] = {"s": x.get("s"), "a": dict(x.get("a") or {})}
    for e, x in (ev.get("c") or {}).items():
        cur = _states.setdefault(e, {"s": None, "a": {}})
        plus = x.get("+") or {}
        cur["s"] = plus.get("s", cur["s"])
        cur["a"].update(plus.get("a") or {})
        for k in (x.get("-") or {}).get("a") or []:
            cur["a"].pop(k, None)
    for e in ev.get("r") or []:
        _states.pop(e, None)
    return json.dumps(tiles()) != before


def _set_link(ok: bool):
    if _link["ok"] != ok:
        _link["ok"] = ok
        _changed()


def _follow(s: dict):
    """Connected until the settings change or the connection breaks."""
    ids = [x["entity"] for x in s["ha"]["devices"]]
    with _connect(s["ha"]["url"], s["ha"]["token"]) as ws:
        _states.clear()
        if ids:
            ws.send(json.dumps({"id": 1, "type": "subscribe_entities", "entity_ids": ids}))
        _link["ok"] = True
        _changed()
        zone = tz()
        while not _wake.is_set():
            if zone != tz():                             # summer time started or ended
                zone = tz()
                _changed()
            try:
                m = json.loads(ws.recv(timeout=1))
            except TimeoutError:
                continue
            if m.get("type") == "event" and _apply(m.get("event") or {}):
                _changed()


def thread():
    wait, zone = 2, None
    while True:
        _wake.clear()
        s = get()
        if home_on(s):
            t = time.monotonic()
            try:
                _follow(s)
                wait = 2
            except Exception as e:  # noqa: BLE001 - try again, a little later each time
                print(f"[deck] Home Assistant: {type(e).__name__}", flush=True)
                wait = 2 if time.monotonic() - t > 60 else min(60, wait * 2)
        if not home_on() or not _wake.is_set():
            _set_link(False)
        if zone not in (None, tz()):
            _changed()
        zone = tz()
        if not _wake.is_set():
            _wake.wait(wait if home_on() else 60)


def tz() -> int:
    return int(time.localtime().tm_gmtoff)


# ---------------------------------------------------------------- the panel's home tiles
_ICON = {"light": "lightbulb", "switch": "power-socket-eu", "input_boolean": "toggle-switch", "automation": "toggle-switch", "fan": "fan",
         "climate": "thermostat", "cover": "blinds", "media_player": "television", "scene": "movie-open", "script": "gesture-tap-button",
         "button": "gesture-tap-button", "input_button": "gesture-tap-button", "sensor": "eye", "binary_sensor": "shield-home",
         "vacuum": "fan", "humidifier": "water-percent"}
_OPEN = ("door", "window", "garage_door", "opening")


def _icons() -> dict:
    try:
        return json.loads((HERE / "pc_icons.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_glyphs = _icons()


def _tile(dev: dict) -> dict:
    x = _states.get(dev["entity"]) or {"s": "unavailable", "a": {}}
    dom, s, a = dev["entity"].split(".")[0], str(x["s"]), x["a"]
    icon, on, text = _ICON.get(dom, "power-socket-eu"), s == "on", {"on": "On", "off": "Off"}.get(s, s.replace("_", " ").capitalize())
    if dom == "lock":
        icon, on = ("lock-open-variant", True) if s in ("unlocked", "open", "unlocking") else ("lock", False)
    elif dom == "light" and on and a.get("brightness"):
        text = f"On · {round(a['brightness'] / 2.55)}%"
    elif dom == "climate":
        on = s not in ("off", "unavailable", "unknown")
        now, to = a.get("current_temperature"), a.get("temperature")
        text = "Off" if s == "off" else f"{text} · {to:g}°" if isinstance(to, (int, float)) else text
        if isinstance(now, (int, float)):
            text = f"{now:g}° · {text}"
    elif dom == "cover":
        on = s in ("open", "opening")
    elif dom == "media_player":
        on = s in ("on", "playing", "paused", "buffering")
    elif dom == "vacuum":
        on = s in ("cleaning", "returning")
    elif dom in ("scene", "script", "button", "input_button"):
        on, text = dom == "script" and on, "Running" if dom == "script" and on else "Tap to run"
    elif dom == "binary_sensor":
        c = a.get("device_class")
        text = {True: "Open", False: "Closed"}[on] if c in _OPEN and s in ("on", "off") else \
            {True: "Detected", False: "Clear"}[on] if c in ("motion", "occupancy", "smoke", "gas", "moisture", "presence") and s in ("on", "off") else text
    elif dom == "sensor":
        on, unit = False, str(a.get("unit_of_measurement") or "")
        icon = {"temperature": "thermometer", "humidity": "water-percent"}.get(a.get("device_class"), icon)
        try:
            text = f"{round(float(s), 1):g}" + (unit if unit[:1] in ("%", "°") else f" {unit}" if unit else "")
        except ValueError:
            pass
    gone = s in ("unavailable", "unknown") and dom not in ("scene", "script", "button", "input_button") or s == "unavailable"
    return {"n": dev["name"], "s": "Not available" if gone else text[:40], "g": chr(int(_glyphs.get(icon, "F0425"), 16)),
            "a": int(on and not gone), "x": int(gone)}


def tiles() -> list:
    return [_tile(d) for d in _now["ha"]["devices"]] if home_on() else []


def panel(full: bool) -> dict:
    """Added to the /layout answer of a panel with the public firmware."""
    s = get()
    out = {"ho": 0 if not home_on(s) else 1 if _link["ok"] else 2, "tz": tz(), "hm": tiles()}
    if full:
        out["ft"] = {"hz": int(s["hezi"]["on"]), "pk": int(s["hezi"]["peek"]), "tk": int(talk_on()), "n": len(out["hm"]),
                     "gr": s["hezi"]["greeting"]}
    return out


def press(what: str, n: int):
    """A tap or a long press on home tile n. A lock is locked with a tap and only opened with a long press."""
    s = get()
    if not home_on(s) or not 0 <= n < len(s["ha"]["devices"]):
        raise HomeProblem("no such device")
    e = s["ha"]["devices"][n]["entity"]
    dom, now = e.split(".")[0], str((_states.get(e) or {}).get("s"))
    if dom == "lock":
        service = "lock/lock" if what == "tap" else "lock/unlock"
    elif what == "hold" or dom in ("sensor", "binary_sensor"):
        return
    elif dom in ("scene", "script"):
        service = f"{dom}/turn_on"
    elif dom in ("button", "input_button"):
        service = f"{dom}/press"
    elif dom == "vacuum":
        service = "vacuum/return_to_base" if now == "cleaning" else "vacuum/start"
    else:
        service = f"{dom}/toggle"
    _call(s["ha"]["url"], s["ha"]["token"], "/api/services/" + service, {"entity_id": e}, timeout=10)
