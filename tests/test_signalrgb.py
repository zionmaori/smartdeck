"""python tests/test_signalrgb.py"""
import colorsys
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import signalrgb_sync as s


def rgb(h, sat=1.0, v=1.0):
    return bytes(round(c * 255) for c in colorsys.hsv_to_rgb(h % 1, sat, v))


def run(frame, secs, f=None, start=0.0):
    f, out = f or s.Follower(), []
    for i in range(int(secs * 5)):
        t = start + i / 5
        f.feed(frame(t), t)
        if t >= start + 1 and (th := f.update(t)):
            out.append((round(t - start, 1), th))
    return f, out


def hue(c):
    return colorsys.rgb_to_hls(*(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)))[0]


# readable for every hue
for d in range(0, 360, 5):
    p = s.palette(d / 360)
    assert s.contrast(p["accent"], p["tile"]) >= 5.9 and s.contrast(p["text"], p["tile"]) > 10, d
    assert s.contrast(p["muted"], p["tile"]) > 4.5 and s.contrast(p["accent"], p["on"]) > 4.5, d
    assert len({p[k] for k in ("text", "muted", "accent", "bg")}) == 4
# a still effect: one theme, right hue
f, out = run(lambda t: rgb(0) * 160, 60)
assert len(out) == 1 and s._apart(hue(out[0][1]["accent"]), 0) < .03, out
# switched to blue: follows within a few seconds, once
_, out = run(lambda t: rgb(.62) * 160, 60, f, 60)
assert len(out) in (1, 2) and out[0][0] <= 5 and s._apart(hue(out[-1][1]["accent"]), .62) < .04, out
# two colours
_, out = run(lambda t: (rgb(.9) * 100 + rgb(.5) * 60), 20)
assert len(out) == 1 and s._apart(hue(out[0][1]["hz2"]), .5) < .04, out
# moving rainbow wave over the whole canvas: no flicker
_, out = run(lambda t: b"".join(rgb(i / 160 + t / 5) for i in range(160)), 120)
print("rainbow wave, 2 min:", len(out), "themes")
assert len(out) <= 3
# slow colour cycle: at most one per GAP
_, out = run(lambda t: rgb(t / 60) * 160, 120)
assert 6 <= len(out) <= 13, len(out)
# breathing keeps its colour; lights off keep the last theme; white = neutral
import math
_, out = run(lambda t: rgb(.33, 1, abs(math.sin(t))) * 160, 60)
assert len(out) == 1, out
f, out = run(lambda t: bytes(480), 30)
assert not out
_, out = run(lambda t: b"\xff" * 480, 30)
assert len(out) == 1 and out[0][1]["accent"][1:3] == out[0][1]["accent"][3:5]
print("ok")
