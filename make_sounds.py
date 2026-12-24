#!/usr/bin/env python3
"""Generates the default soundboard clips into sounds/ (synthesised, no samples - free to share).

    python make_sounds.py            # writes the 12 defaults, keeps files you added
Drop your own .wav / .mp3 files into sounds/ too: the file name is the button name
("07_bruh.mp3" -> "Bruh"; the number only sets the order). The panel shows the first 12.
"""
import math
import random
import struct
import wave
from pathlib import Path

RATE = 44100
OUT = Path(__file__).resolve().parent / "sounds" / "generated"   # move clips up into sounds/ to use them


def save(name, samples):
    OUT.mkdir(parents=True, exist_ok=True)
    peak = max(1e-9, max(abs(s) for s in samples))
    with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(struct.pack("<h", int(s / peak * 26000)) for s in samples))


def env(i, n, a=0.01, r=0.1):
    t, d = i / RATE, n / RATE
    return min(1.0, t / a if a else 1.0) * min(1.0, (d - t) / r if r else 1.0)


def tone(f, dur, wave_fn=math.sin, a=0.01, r=0.08, vib=0.0, glide=0.0):
    n = int(dur * RATE)
    out, ph = [], 0.0
    for i in range(n):
        ff = f * (1 + glide * i / n) * (1 + vib * math.sin(2 * math.pi * 5.5 * i / RATE))
        ph += 2 * math.pi * ff / RATE
        out.append(wave_fn(ph) * env(i, n, a, r))
    return out


saw = lambda p: ((p / math.pi) % 2) - 1
sq = lambda p: 1.0 if math.sin(p) >= 0 else -1.0


def mix(*parts):
    n = max(len(p) for p in parts)
    return [sum(p[i] for p in parts if i < len(p)) for i in range(n)]


def seq(*parts):
    return [s for p in parts for s in p]


def noise(dur, decay=20.0, lp=0.0):
    n, out, prev = int(dur * RATE), [], 0.0
    for i in range(n):
        v = random.uniform(-1, 1)
        prev = prev * lp + v * (1 - lp)
        out.append(prev * math.exp(-decay * i / RATE))
    return out


def silence(d):
    return [0.0] * int(d * RATE)


random.seed(7)
horn = lambda: mix(*(tone(f, 0.55, saw, 0.02, 0.05) for f in (392, 494, 587)))
save("01_air_horn", seq(horn(), silence(0.08), horn(), silence(0.08), tone(392, 1.1, saw, 0.02, 0.3)))
kick = lambda: [math.sin(2 * math.pi * (110 - 60 * i / 4000) * i / RATE) * math.exp(-i / 2500) for i in range(9000)]
snare = lambda: mix(noise(0.18, 18, 0.2), tone(190, 0.12, a=0.001, r=0.1))
save("02_rimshot", seq(snare(), silence(0.12), kick(), silence(0.05), mix(noise(0.9, 4, 0.0), [0] * 10)))
save("03_sad_trombone", seq(*(tone(f, d, saw, 0.03, 0.08, vib=v) for f, d, v in
                              ((392, .45, 0), (370, .45, 0), (349, .45, 0), (330, 1.3, .03)))))
chirp = lambda: seq(*(tone(4300, 0.03, a=0.003, r=0.01) + silence(0.025) for _ in range(3)))
save("04_crickets", seq(*(chirp() + silence(random.uniform(0.25, 0.6)) for _ in range(6))))
clap = lambda: noise(0.09, 45, 0.3)
app = [0.0] * int(2.6 * RATE)
for _ in range(260):
    st = int(random.uniform(0, 2.4) * RATE)
    for j, v in enumerate(clap()):
        if st + j < len(app):
            app[st + j] += v * random.uniform(0.3, 1.0) * (1 - st / len(app)) ** 0.5
save("05_applause", app)
roll = []
for k in range(70):
    roll += [v * (0.4 + 0.6 * k / 70) for v in noise(0.03, 60, 0.15)]
save("06_drumroll", seq(roll, mix(noise(1.0, 3, 0.0), tone(98, 0.6, a=0.001, r=0.5))))
save("07_bruh", tone(118, 0.6, sq, 0.02, 0.2, glide=-0.25))
save("08_wow", seq(tone(300, 0.7, saw, 0.05, 0.25, glide=0.9, vib=0.02)))
bell = lambda f, d: mix(tone(f, d, a=0.002, r=d * 0.9), [v * 0.4 for v in tone(f * 2.76, d * 0.6, a=0.002, r=d * 0.5)])
save("09_ding", bell(1318, 1.4))
save("10_laser", tone(1800, 0.35, sq, 0.001, 0.05, glide=-0.85))
save("11_fail", seq(tone(196, 0.35, saw, 0.01, 0.05), silence(0.06), tone(147, 0.9, saw, 0.01, 0.3, vib=0.02)))
save("12_victory", seq(*(tone(f, d, sq, 0.005, 0.04) for f, d in
                         ((523, .14), (659, .14), (784, .14), (1047, .3), (784, .14), (1047, .7)))))
print(f"wrote 12 clips to {OUT}")
