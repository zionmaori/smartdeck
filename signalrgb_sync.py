"""The "SignalRGB" theme: panel colours that follow the effect SignalRGB is showing.

The add-on in device/signalrgb/SmartDeck.js sends the colours of the SignalRGB canvas to UDP 127.0.0.1:8767, five times
a second. Follower turns them into a dark theme: the strongest hue becomes the accent, the backgrounds get a hint of it
and the text stays readable. Moving effects are averaged, and the panel gets a new theme at most every GAP seconds,
because each one makes it redraw the whole screen.
"""
from __future__ import annotations

import colorsys
import math
import socket
import time

PORT = 8767
MAGIC = b"SDC1"
BINS = 36                       # hue histogram, 10 degrees each
TAU = 2.0                       # seconds of averaging
GAP = 10.0                      # shortest time between two themes


def _hex(h: float, light: float, sat: float) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, c)) * 255):02X}" for c in colorsys.hls_to_rgb(h % 1, light, sat))


def _lum(color: str) -> float:
    c = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4 for v in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def contrast(a: str, b: str) -> float:
    x, y = sorted((_lum(a), _lum(b)), reverse=True)
    return (x + .05) / (y + .05)


def palette(hue: float | None, sat: float = 1.0, second: float | None = None) -> dict:
    """A full panel theme. hue None = white lights: neutral greys."""
    if hue is None:
        hue, sat = 0.6, 0.0
    second = hue + 0.11 if second is None else second
    tint = min(sat, 1.0)
    th = {"bg": _hex(hue, .028, .45 * tint), "tile": _hex(hue, .09, .32 * tint), "border": _hex(hue, .19, .30 * tint),
          "text": _hex(hue, .955, .45 * tint), "muted": _hex(hue, .66, .16 * tint), "side": _hex(hue, .06, .42 * tint),
          "key": _hex(hue, .90, .45 * tint), "on": _hex(hue, .06, .5 * tint)}
    light = .56 if tint else .88
    while light < .85 and contrast(_hex(hue, light, tint), th["tile"]) < 6:       # blue and purple: lighter until readable
        light += .02
    th["accent"] = _hex(hue, light, tint)
    th["hz"] = _hex(hue, max(.6, light), tint)
    th["hz2"] = _hex(second, .62, tint)
    return {**th, "chip": th["tile"], "tb": th["border"]}


class Follower:
    def __init__(self):
        self.hist = [0.0] * BINS                # colour strength per hue
        self.sats = [0.0] * BINS                # the same times saturation
        self.white = 0.0                        # strength of colourless light
        self.t = None
        self.shown = None                       # (hue, sat, second) now on the panel
        self.shown_t = -1e9

    def feed(self, rgb: bytes, now: float) -> None:
        keep = 0.0 if self.t is None else math.exp(-max(0.0, now - self.t) / TAU)
        self.t = now
        n = len(rgb) // 3
        hist, sats, white = [0.0] * BINS, [0.0] * BINS, 0.0
        for i in range(n):
            h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb[i * 3:i * 3 + 3]))
            b = int(h * BINS) % BINS
            hist[b] += s * s * v / n
            sats[b] += s * s * s * v / n
            white += (1 - s) * v / n
        self.hist = [a * keep + b * (1 - keep) for a, b in zip(self.hist, hist)]
        self.sats = [a * keep + b * (1 - keep) for a, b in zip(self.sats, sats)]
        self.white = self.white * keep + white * (1 - keep)

    def _peak(self, around: float | None = None, skip: float | None = None) -> tuple:
        """Strongest hue (circular average over 5 bins) and its strength. The hue already shown gets a head start."""
        best = (0.0, None, 0.0)
        for b in range(BINS):
            mid = (b + .5) / BINS
            if skip is not None and _apart(mid, skip) < 45 / 360:
                continue
            near = [(b + d) % BINS for d in range(-2, 3)]
            w = sum(self.hist[k] for k in near)
            score = w * (1.3 if around is not None and _apart(mid, around) < 15 / 360 else 1)
            if score > best[0]:
                best = (score, b, w)
        _, b, w = best
        if b is None or w <= 0:
            return None, 0.0, 0.0
        near = [(b + d) % BINS for d in range(-2, 3)]
        x = sum(self.hist[k] * math.cos((k + .5) / BINS * math.tau) for k in near)
        y = sum(self.hist[k] * math.sin((k + .5) / BINS * math.tau) for k in near)
        return math.atan2(y, x) / math.tau % 1, w, sum(self.sats[k] for k in near) / w

    def current(self) -> tuple | None:
        """(hue or None for white, saturation, second hue or None), or None while the lights are off."""
        old = self.shown
        total = sum(self.hist)
        if total + self.white < .02:
            return None
        if total < .15 * self.white:
            return None, 0.0, None
        hue, w, sat = self._peak(around=old[0] if old else None)
        second, w2, _ = self._peak(around=old[2] if old else None, skip=hue)
        return hue, sat, second if w2 >= .35 * w else None

    def update(self, now: float) -> dict | None:
        """A new theme when the colours really changed, else None."""
        cur = self.current()
        if cur is None or now - self.shown_t < GAP or not _differs(cur, self.shown):
            return None
        self.shown, self.shown_t = cur, now
        return palette(*cur)


def _apart(a: float, b: float) -> float:
    d = abs(a - b) % 1
    return min(d, 1 - d)


def _differs(a: tuple, b: tuple | None) -> bool:
    if b is None or (a[0] is None) != (b[0] is None):
        return True
    if a[0] is None:
        return False
    if _apart(a[0], b[0]) > 10 / 360 or abs(a[1] - b[1]) > .2 or (a[2] is None) != (b[2] is None):
        return True
    return a[2] is not None and _apart(a[2], b[2]) > 25 / 360


def listen(on_theme, log=lambda msg: None) -> None:
    """Runs for good: calls on_theme(colours) for every new theme."""
    f, waiting = Follower(), True
    while True:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.bind(("127.0.0.1", PORT))                 # this computer only
                while True:
                    data = s.recv(4096)
                    if not data.startswith(MAGIC) or len(data) < 7:
                        continue
                    now = time.monotonic()
                    if waiting or (f.t is not None and now - f.t > 30):
                        log("SignalRGB connected: colours are coming in")
                        waiting = False
                    first = f.t is None
                    f.feed(data[len(MAGIC):], now)
                    if first:
                        settle = now + 1.0
                    if now >= settle and (th := f.update(now)):
                        on_theme(th)
        except OSError as e:
            log(f"SignalRGB colours: port {PORT} not available ({e}), trying again in 30 s")
            time.sleep(30)
