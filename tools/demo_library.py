"""Make a small fictional audio library, to try Mnemosyne without any music of your own.

    uv run python tools/demo_library.py <folder>

Then start the app on it, with its own data folder and port, so nothing of yours is touched:

    BOUNCE_AUDIO_ROOT=<folder> BOUNCE_DATA=<empty folder> BOUNCE_VAULT=<empty folder> \\
      BOUNCE_ABLETON_ROOT=<empty folder> BOUNCE_PORT=8461 ./run.sh

It writes about 60 short files (10–30 s each, some 40 MB in all) in half a minute or so. Every title is invented
and every sound is synthesised here with numpy, so nothing is borrowed from anybody's music. The same command
always makes the same library. It only writes files named in LIBRARY below, so an existing folder keeps
whatever else is in it.

What's in it, and what the app does with it:
  - songs with 2–6 versions (v1, newdrums, remix, final…) that share audio, so they join into families
  - "tin orchard": a mix with its stems, and a wav with an mp3 twin
  - "cellar stairs": stems with no mix
  - pairs that might be the same song ("lantern ferry" twice, "psc" / "parade of small clocks"…) for the
    "Same song?" queue
  - single sketches, in a spread of sounds (pads, drums, plucks, choirs, rain, bells…) for the map
  - dates from 2019 to 2022, in the file names, for the timeline
"""
import re
import sys
import zlib
from pathlib import Path

import numpy as np
import soundfile as sf

SR = 44100
LONGEST = 30                      # seconds; every layer is made this long, then cut to the version
N = SR * LONGEST
TAU = 2 * np.pi

# A song: title, bpm, key, and its files. A file: path, seconds, arrangement. An arrangement is a list of layers:
#   house          the instrument of that name (the functions under "instruments")
#   house2         the same instrument with other notes and sounds (new drums, say)
#   house@4        comes in at bar 4
#   house@4-8      … and leaves at bar 8
#   house*0.5      at half level
# A layer sounds the same in every file of its song: that's the audio the versions share.
LIBRARY = [
    # ---- songs with several versions
    ("tin orchard", 124, "Amin", [
        ("20201107_tin orchard_124bpm_Amin_v1.mp3", 20, "stabs house@3"),
        ("20201115_tin orchard_124bpm_Amin_v2.mp3", 25, "stabs house@2 acid@5"),
        ("20210206_tin orchard_124bpm_Amin_v3 newdrums.mp3", 27, "stabs house2@2 acid@4 choir@8*0.8"),
        ("20210918_tin orchard_124bpm_Amin_v4.wav", 29, "house2@1 acid@3 stabs2@5 choir@7-13 mallets@9"),
        ("20210918_tin orchard stems/20210918_tin orchard_124bpm_Amin_v4_ drums.mp3", 29, "house2@1"),
        ("20210918_tin orchard stems/20210918_tin orchard_124bpm_Amin_v4_ bass.mp3", 29, "acid@3"),
        ("20210918_tin orchard stems/20210918_tin orchard_124bpm_Amin_v4_ chords.mp3", 29, "stabs2@5"),
        ("20210918_tin orchard stems/20210918_tin orchard_124bpm_Amin_v4_ voices.mp3", 29, "choir@7-13"),
        ("20210918_tin orchard stems/20210918_tin orchard_124bpm_Amin_v4_ marimba.mp3", 29, "mallets@9"),
        ("20220122_tin orchard_remix.mp3", 28, "choir mallets@2 breaks@4 acid@8*0.7"),
        ("20220319_tin orchard_124bpm_Amin_final.wav", 30, "stabs2*0.8 house2@2-12 acid@4-13 choir@6 mallets@9"),
        ("20220319_tin orchard_124bpm_Amin_final.mp3", 30, "stabs2*0.8 house2@2-12 acid@4-13 choir@6 mallets@9"),
    ]),
    ("glasshouse weather", 70, "Dmaj", [
        ("20190914_glasshouse weather_Dmaj.mp3", 26, "pads"),
        ("20191102_glasshouse weather_Dmaj_v2.mp3", 30, "pads rain@1*0.5"),
        ("20200405_glasshouse weather_Dmaj_v3.mp3", 30, "pads choir@3*0.7 rain@1*0.35"),
        ("20210110_glasshouse weather_final.mp3", 30, "pads choir@2-6*0.7 bells@4*0.5 rain*0.25"),
    ]),
    ("moth arithmetic", 172, "F#min", [
        ("20200223_moth arithmetic_dnb_172bpm_F#min_v1.mp3", 18, "breaks"),
        ("20200301_moth arithmetic_dnb_172bpm_F#min_v2.mp3", 22, "breaks sub@4"),
        ("20200627_moth arithmetic_dnb_172bpm_F#min_v3.mp3", 25, "pads*0.5 breaks@4 sub@6"),
        ("20201212_moth arithmetic_dnb_172bpm_F#min_v4 edit.mp3", 27, "pads*0.6 breaks@4-9 breaks2@9 sub@5 chip@12*0.4"),
    ]),
    ("salt ledger", 112, "Cmin", [
        ("20190620_salt ledger_dub_112bpm_Cmin_v1.mp3", 24, "dub crackle*0.6"),
        ("20190713_salt ledger_dub_112bpm_Cmin_v2.mp3", 27, "dub dubkick@3 crackle*0.6"),
        ("20200118_salt ledger_dub_112bpm_Cmin_v3 final.mp3", 29, "crackle*0.5 dub@1 dubkick@4 sub@6*0.7"),
    ]),
    ("kelp telegraph", 96, "Gmaj", [
        ("20210509_kelp telegraph_96bpm_Gmaj_v1.mp3", 20, "mallets"),
        ("20210516_kelp telegraph_96bpm_Gmaj_v2.mp3", 24, "mallets kalimba@3"),
        ("20210711_kelp telegraph_96bpm_Gmaj_v3.mp3", 27, "mallets kalimba@2 shaker@4"),
        ("20220205_kelp telegraph_96bpm_Gmaj_v4 mix.mp3", 29, "kalimba mallets@2 shaker@3 sub@5*0.5"),
    ]),
    ("paper submarine", 64, "Ebmaj", [
        ("20210326_paper submarine_vocal.mp3", 22, "choir"),
        ("20210402_paper submarine_vocal_v2.mp3", 27, "choir voice@2"),
        ("20210820_paper submarine_vocal_v3.mp3", 30, "choir voice@2 waves*0.4"),
    ]),
    # ---- songs with two
    ("velvet turbine", 142, "Emin", [
        ("20220108_velvet turbine_trap_142bpm_Emin_v1.mp3", 20, "trap sub"),
        ("20220115_velvet turbine_trap_142bpm_Emin_v2.mp3", 25, "bells*0.6 trap@2 sub@2"),
    ]),
    ("cloud receipts", 150, "Cmaj", [
        ("20200808_cloud receipts_150bpm_Cmaj_v1.mp3", 18, "chip"),
        ("20200809_cloud receipts_150bpm_Cmaj_v2.mp3", 23, "chip chipdrums@4"),
    ]),
    ("borrowed lighthouse", 84, "Dmin", [
        ("20191019_borrowed lighthouse_guitar.mp3", 21, "guitar"),
        ("20191027_borrowed lighthouse_guitar_v2.mp3", 27, "guitar waves@1*0.5"),
    ]),
    # ---- is it the same song? nothing but the titles says so
    ("lantern ferry", 78, "Bbmaj", [
        ("20200502_lantern ferry_78bpm_Bbmaj_v1.mp3", 20, "piano"),
        ("20200510_lantern ferry_78bpm_Bbmaj_v2.mp3", 24, "piano crackle*0.4"),
        ("20200607_lantern ferry_78bpm_Bbmaj_v3.mp3", 28, "piano pads@2*0.5 crackle*0.3"),
    ]),
    ("lantern ferry (again)", 82, "Gmin", [
        ("20210904_lantern ferry piano.mp3", 22, "piano"),
        ("20210912_lantern ferry piano vox.mp3", 27, "piano voice@2*0.7"),
    ]),
    ("copper weathervane", 118, "Fmin", [
        ("20190803_copper weathervane_118bpm_Fmin_v1.mp3", 21, "house stabs@2"),
        ("20190810_copper weathervane_118bpm_Fmin_v2.mp3", 25, "house stabs@2 acid@4"),
    ]),
    ("weathervane", 109, "Fmin", [
        ("20210130_weathervane dub.mp3", 26, "dub dubkick@2 crackle*0.5"),
    ]),
    ("slow cartographer", 90, "Amaj", [
        ("20200920_slow cartographer_guitar_90bpm.mp3", 23, "guitar mallets@3*0.5"),
    ]),
    ("slow cartografer", 90, "Amaj", [
        ("20201004_slow cartografer_beat_90bpm.mp3", 22, "guitar boombap@1"),
    ]),
    ("parade of small clocks", 105, "Cmaj", [
        ("20211113_parade of small clocks.mp3", 24, "bells kalimba@3*0.6"),
    ]),
    ("psc", 101, "Cmaj", [
        ("20211120_psc_idea2.mp3", 20, "bells glitch@2*0.6"),
    ]),
    # ---- stems whose mix is lost
    ("cellar stairs", 88, "Gmin", [
        ("20200715_cellar stairs stems/20200715_cellar stairs_88bpm_Gmin_ drums.mp3", 22, "boombap"),
        ("20200715_cellar stairs stems/20200715_cellar stairs_88bpm_Gmin_ keys.mp3", 22, "piano"),
        ("20200715_cellar stairs stems/20200715_cellar stairs_88bpm_Gmin_ bass.mp3", 22, "sub"),
    ]),
    # ---- single sketches
    ("gutter rain at four", 60, "Cmaj", [("20190407_gutter rain at four.wav", 18, "rain")]),
    ("attic wind", 60, "Dmin", [("20191208_attic wind_noise.mp3", 25, "wind")]),
    ("pebble beach radio", 60, "Gmaj", [("20200712_pebble beach radio.mp3", 28, "waves hiss*0.3")]),
    ("fridge at midnight", 60, "Bmin", [("20210221_fridge at midnight_drone.mp3", 30, "drone")]),
    ("kettle choir", 58, "Fmaj", [("20220416_kettle choir.mp3", 24, "choir wind*0.4")]),
    ("brass doorknob", 66, "Emin", [("20190525_brass doorknob.mp3", 22, "bells")]),
    ("staircase drums", 131, "Amin", [("20210606_staircase drums_131bpm.mp3", 16, "house")]),
    ("marrow break", 165, "Emin", [("20191123_marrow break_165bpm.mp3", 14, "breaks")]),
    ("dustpan beat", 86, "Cmin", [("20220227_dustpan beat_86bpm.mp3", 20, "boombap crackle*0.6")]),
    ("broken abacus", 120, "Cmin", [("20201018_broken abacus_glitch.mp3", 17, "glitch")]),
    ("modem lullaby", 138, "Amin", [("20220514_modem lullaby_138bpm.mp3", 19, "chip glitch@3*0.5")]),
    ("thumbtack kalimba", 92, "Emaj", [("20210418_thumbtack kalimba.mp3", 12, "kalimba")]),
]

MAJOR, MINOR = (0, 2, 4, 5, 7, 9, 11), (0, 2, 3, 5, 7, 8, 10)
NOTES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


# ---------- tools ----------
def rng_for(*parts):
    return np.random.default_rng(zlib.crc32("|".join(map(str, parts)).encode()))


def shape(x, curve):
    """Filter x with a gain curve: curve(frequencies) → gains."""
    n = x.shape[-1]
    return np.fft.irfft(np.fft.rfft(x) * curve(np.fft.rfftfreq(n, 1 / SR)), n)


def lowpass(x, hz, order=2):
    return shape(x, lambda f: 1 / np.sqrt(1 + (f / hz) ** (2 * order)))


def highpass(x, hz, order=2):
    return shape(x, lambda f: 1 / np.sqrt(1 + (hz / np.maximum(f, 1e-3)) ** (2 * order)))


def bandpass(x, lo, hi, order=2):
    return highpass(lowpass(x, hi, order), lo, order)


def secs(t):
    return np.arange(int(t * SR)) / SR


def fade(x, a, r):
    """Attack and release, in seconds."""
    n, na, nr = x.shape[-1], max(1, int(a * SR)), max(1, int(r * SR))
    e = np.minimum(1, np.arange(n) / na) * np.minimum(1, np.arange(n)[::-1] / nr)
    return x * e


def saw(f, t, phase=0.0):
    return 2 * ((f * t + phase) % 1) - 1


def put(buf, at, x, pan=0.0, gain=1.0):
    """Add the mono sound x to the stereo buffer at `at` seconds."""
    i = int(at * SR)
    if i < 0 or i >= buf.shape[1]:
        return
    x = x[: buf.shape[1] - i] * gain
    buf[0, i:i + len(x)] += x * np.cos((pan + 1) * np.pi / 4)
    buf[1, i:i + len(x)] += x * np.sin((pan + 1) * np.pi / 4)


def empty():
    return np.zeros((2, N))


def reverb(x, r, seconds=2.0, mix=0.3, dark=4000):
    n = int(seconds * SR)
    ir = r.standard_normal((2, n)) * np.exp(-6.9 * np.arange(n) / n)
    ir = lowpass(ir, dark)
    ir /= np.sqrt((ir ** 2).sum(1, keepdims=True))
    size = x.shape[1] + n
    wet = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[:, : x.shape[1]]
    return (1 - mix) * x + mix * wet


def echo(x, time, feedback=0.55, dark=2200, times=7):
    """Tape-like echoes: each one quieter, darker and on the other side."""
    out, tap, d = x.copy(), x, int(time * SR)
    for _ in range(times):
        tap = lowpass(np.pad(tap, ((0, 0), (d, 0)))[:, : x.shape[1]][::-1], dark, 1) * feedback
        out += tap
    return out


class Song:
    """What the instruments need to know: the beat, the scale, and a chord for each bar."""

    def __init__(self, title, bpm, key):
        self.title, self.bpm, self.beat = title, bpm, 60 / bpm
        self.bar = 4 * self.beat
        r = rng_for(title, "song")
        letter, acc, mode = re.fullmatch(r"([A-G])([#b]?)(min|maj)", key).groups()
        self.root = 48 + NOTES[letter] + {"#": 1, "b": -1, "": 0}[acc]
        self.scale = MINOR if mode == "min" else MAJOR
        self.tune = 2 ** (r.uniform(-0.4, 0.4) / 12)      # no two songs are in quite the same tuning
        loop = r.choice([(0, 5, 2, 6), (0, 3, 5, 4), (0, 2, 5, 3), (0, 5, 3, 4), (0, 6, 3, 5)])
        self.degrees = [int(loop[b % 4]) if r.random() > 0.2 else int(r.choice(loop)) for b in range(40)]

    def note(self, degree, octave=0):
        o, d = divmod(int(degree), 7)
        return self.root + 12 * (o + octave) + self.scale[d]

    def hz(self, midi):
        return 440 * 2 ** ((midi - 69) / 12) * self.tune

    def chord(self, bar, size=4):
        return [self.note(self.degrees[bar % 40] + 2 * k) for k in range(size)]

    def bars(self):
        return range(int(LONGEST / self.bar) + 1)

    def melody(self, r, per_bar=8, rest=0.35, span=9, octave=1):
        """(time, midi, length) of a wandering line that follows the chords and never quite repeats."""
        d, step = int(r.integers(0, 5)), self.bar / per_bar
        for b in self.bars():
            for k in range(per_bar):
                if r.random() < rest:
                    continue
                d = int(np.clip(d + r.choice([-2, -1, -1, 0, 1, 1, 2, 3]), -2, span))
                if k == 0:
                    d = self.degrees[b % 40] + int(r.choice([0, 2, 4]))
                yield b * self.bar + k * step + r.uniform(0, 0.012), self.note(d, octave), step * r.choice([1, 1, 2])


# ---------- single sounds ----------
def kick(r, deep=48, punch=150, length=0.42):
    t = secs(length)
    f = deep + punch * np.exp(-t * 32)
    body = np.tanh(1.7 * np.sin(TAU * np.cumsum(f) / SR)) * np.exp(-t * 8)
    return body + 0.25 * r.standard_normal(len(t)) * np.exp(-t * 400)


def snare(r, tone=190, length=0.24, bright=6500):
    t = secs(length)
    body = np.sin(TAU * tone * t) * np.exp(-t * 28)
    return 0.6 * body + 0.8 * bandpass(r.standard_normal(len(t)), 1200, bright) * np.exp(-t * 17)


def clap(r):
    t = secs(0.26)
    e = sum(np.where(t >= d, np.exp(-(t - d) * 90), 0) for d in (0, 0.011, 0.023)) + 0.5 * np.exp(-t * 16)
    return bandpass(r.standard_normal(len(t)), 900, 4200) * e


def hat(r, length=0.05, lo=7500):
    t = secs(length * 4)
    return highpass(r.standard_normal(len(t)), lo, 3) * np.exp(-t / length)


def struck(f, partials, decays, length, levels):
    """A struck thing: partials at multiples of f, each with its own level and decay."""
    t = secs(length)
    return sum(a * np.sin(TAU * f * p * t) * np.exp(-t * d)
               for p, d, a in zip(partials, decays, levels) if f * p < 18000)


def string(r, f, length, damp=0.996):
    """Karplus–Strong: a burst of noise going round a loop the length of one wave, a period at a time."""
    p = max(2, int(round(SR / f)))
    cur = lowpass(r.uniform(-1, 1, p), 5200, 1)
    out = np.empty((int(length * SR) // p + 1, p))
    for i in range(len(out)):
        out[i] = cur
        cur = damp * (0.5 * cur + 0.5 * np.roll(cur, 1))
    return fade(out.ravel(), 0.001, 0.05)


VOWELS = {"ah": (730, 1090, 2440), "oh": (570, 840, 2410), "oo": (300, 870, 2240), "eh": (530, 1840, 2480)}


def sung(r, f0, length, vowel, vibrato=0.012):
    """One sung note: a buzzing source with vibrato, through the resonances of a vowel."""
    t = secs(length)
    wobble = np.minimum(1, t / 0.6) * np.sin(TAU * r.uniform(4.6, 5.8) * t + r.uniform(0, 6))
    drift = 1 + vibrato * wobble + r.uniform(-0.004, 0.004)
    phase = np.cumsum(f0 * drift) / SR
    src = 2 * (phase % 1) - 1 + 0.05 * r.standard_normal(len(t))
    F = VOWELS[vowel]
    return shape(src, lambda f: sum(a / (1 + ((f - c) / b) ** 2) for a, c, b in zip((1, 0.6, 0.25), F, (90, 110, 170))))


# ---------- instruments: (song, random numbers) → 30 s of stereo ----------
def pads(s, r):
    out = empty()
    for b in s.bars():
        for m in s.chord(b) + [s.chord(b)[0] - 12]:
            if r.random() < 0.15:
                m += 12
            t = secs(s.bar * 1.5)
            for side in (-0.7, 0.7):
                f = s.hz(m) * (1 + side * r.uniform(0.002, 0.005))
                put(out, b * s.bar, fade(saw(f, t, r.random()), s.bar * 0.45, s.bar * 0.6), side, 0.1)
    return reverb(lowpass(out, r.uniform(800, 1500)), r, 4.5, 0.55)


def drone(s, r):
    t = np.arange(N) / SR
    out = empty()
    for k in (0.5, 1, 1.5, 2, 3, 4.02, 5):
        for side in (0, 1):
            swell = 0.6 + 0.4 * np.sin(TAU * r.uniform(0.04, 0.15) * t + r.uniform(0, 6))
            out[side] += np.sin(TAU * s.hz(s.root - 12) * k * r.uniform(0.997, 1.003) * t) * swell / (1 + k)
    return np.tanh(1.5 * out) * 0.5 + 0.12 * lowpass(r.standard_normal((2, N)), 260)


def choir(s, r):
    out = empty()
    for b in s.bars():
        vowel = r.choice(["ah", "oh", "oo", "ah"])
        for m in s.chord(b, 3) + [s.chord(b, 3)[int(r.integers(0, 3))] + 12]:
            for _ in range(2):
                x = fade(sung(r, s.hz(m + 5 if m < 52 else m), s.bar * 1.15, vowel), s.bar * 0.2, s.bar * 0.3)
                put(out, b * s.bar + r.uniform(0, 0.05), x, r.uniform(-0.9, 0.9), 0.2)
    return reverb(out, r, 3.8, 0.5)


def voice(s, r):
    out = empty()
    for at, m, length in s.melody(r, 4, 0.3, 6, 1):
        x = sung(r, s.hz(m), max(0.5, length * 1.05), r.choice(list(VOWELS)), 0.02)
        put(out, at, fade(x, 0.06, 0.16), r.uniform(-0.15, 0.15), 0.5)
    return reverb(out, r, 2.2, 0.3)


def piano(s, r):
    out = empty()

    def key(at, m, vel, length):
        f, k = s.hz(m), np.arange(1, 13)
        part = k * np.sqrt(1 + 0.0004 * k ** 2)
        x = struck(f, part, 0.7 + 0.45 * k * (f / 260) ** 0.6, length, vel / k ** (1.9 - 0.6 * vel))
        x = fade(x, 0.002, 0.2)
        n = int(0.03 * SR)
        x[:n] += 0.05 * vel * lowpass(r.standard_normal(n), 1800) * np.linspace(1, 0, n)
        put(out, at, x, np.clip((m - 62) / 30, -0.7, 0.7), 0.35)

    for b in s.bars():
        c = s.chord(b)
        key(b * s.bar, c[0] - 12, 0.7, s.bar * 1.1)
        for k, m in enumerate(r.permutation(c[1:] + [c[0] + 12])):
            key(b * s.bar + (k + 1) * s.beat * 0.5 + r.uniform(0, 0.02), int(m), r.uniform(0.35, 0.6), s.bar)
    for at, m, length in s.melody(r, 8, 0.62, 8, 2):
        key(at, m, r.uniform(0.5, 0.95), 1.8)
    return reverb(out, r, 1.8, 0.25)


def guitar(s, r):
    out = empty()
    for b in s.bars():
        c = s.chord(b)
        notes = [c[0] - 12, c[1], c[2], c[0] + 12, c[1] + 12, c[2], c[3], c[1]]
        for k, m in enumerate(notes):
            if k and r.random() < 0.2:
                m = int(r.choice(c)) + 12
            put(out, b * s.bar + k * s.beat / 2 + r.uniform(0, 0.018), string(r, s.hz(m), 1.9), r.uniform(-0.3, 0.3),
                r.uniform(0.5, 0.9))
    return reverb(out, r, 1.2, 0.18)


def mallets(s, r):
    """Marimba: a low bar's fundamental, and its short overtones two octaves and more above."""
    out = empty()
    for at, m, _ in s.melody(r, 16, 0.42, 9, 1):
        x = struck(s.hz(m), (1, 3.93, 9.2), (6.5, 16, 40), 0.9, (1, 0.28, 0.12))
        put(out, at, x, np.clip((m - 66) / 16, -0.8, 0.8), r.uniform(0.35, 0.8))
    return reverb(out, r, 1.1, 0.2)


def kalimba(s, r):
    out = empty()
    for at, m, _ in s.melody(r, 8, 0.3, 10, 2):
        x = struck(s.hz(m), (1, 2.01, 5.42, 8.6), (3.2, 5, 18, 30), 1.4, (1, 0.15, 0.3, 0.1))
        put(out, at, x, r.uniform(-0.6, 0.6), r.uniform(0.35, 0.8))
    return reverb(out, r, 1.6, 0.28)


def bells(s, r):
    out = empty()
    ratios = np.array([0.5, 1, 1.19, 1.56, 2, 2.66, 3.01, 4.1, 5.43]) * r.uniform(0.985, 1.015, 9)
    for at, m, _ in s.melody(r, 4, 0.45, 8, 1):
        x = struck(s.hz(m), ratios, 0.5 + 0.55 * ratios, 4.5, 0.6 / (0.6 + np.arange(9) * 0.35))
        put(out, at, fade(x, 0.001, 0.5), r.uniform(-0.7, 0.7), r.uniform(0.15, 0.4))
    return reverb(out, r, 3.5, 0.35, 7000)


def stabs(s, r):
    """Short filtered house chords, off the beat."""
    out, pattern = empty(), sorted(r.choice([1, 3, 4, 6, 7, 10, 11, 14], 4, replace=False))
    for b in s.bars():
        for k in pattern:
            at, t = b * s.bar + k * s.beat / 4 + r.uniform(0, 0.006), secs(0.34)
            for m in s.chord(b):
                x = saw(s.hz(m), t, r.random()) + saw(s.hz(m) * 1.006, t, r.random())
                x = lowpass(x, r.uniform(1300, 3400)) * np.exp(-t * 9)
                put(out, at, fade(x, 0.003, 0.05), r.uniform(-0.5, 0.5), 0.16)
    return reverb(out, r, 1.3, 0.25)


def dub(s, r):
    """One dark minor chord every bar or so, and its echoes."""
    out = empty()
    for b in s.bars():
        for k in r.choice([0, 3, 6, 10, 13], 2, replace=False):
            t = secs(0.3)
            for m in s.chord(b if r.random() < 0.5 else 0):
                x = saw(s.hz(m), t, r.random()) + saw(s.hz(m) * 1.008, t, r.random())
                x = fade(lowpass(x, r.uniform(600, 1500)) * np.exp(-t * 11), 0.004, 0.05)
                put(out, b * s.bar + k * s.beat / 4, x, r.uniform(-0.3, 0.3), 0.2)
    return reverb(echo(out, s.beat * 0.75, 0.62), r, 2.6, 0.3, 2500)


def acid(s, r):
    """A saw bass whose filter opens on every note."""
    out, riff = empty(), [int(x) for x in r.choice([0, 0, 0, 7, 2, 4, 6], 16)]
    for b in s.bars():
        for k in range(16):
            if r.random() < 0.35:
                continue
            m = s.note(s.degrees[b % 40] + riff[k], -1)
            t = secs(s.beat / 4 * r.choice([0.9, 1.5]))
            x, e = saw(s.hz(m), t), np.exp(-t * r.uniform(12, 25))
            x = np.tanh(2 * (lowpass(x, 260) + e * lowpass(x, 1900)))
            put(out, b * s.bar + k * s.beat / 4, fade(x, 0.003, 0.02), 0, 0.4)
    return out


def sub(s, r):
    """808-style: a long sine that falls into its note."""
    out = empty()
    for b in s.bars():
        for k in sorted({0, *[int(x) for x in r.choice([3, 6, 7, 10, 11, 14], 2)]}):
            t = secs(s.beat * r.uniform(1, 1.9))
            f = s.hz(s.note(s.degrees[b % 40], -1) if s.root < 54 else s.note(s.degrees[b % 40], -2))
            x = np.tanh(2.4 * np.sin(TAU * np.cumsum(f * (1 + 0.9 * np.exp(-t * 30))) / SR) * np.exp(-t * 1.8))
            put(out, b * s.bar + k * s.beat / 4, fade(x, 0.003, 0.06), 0, 0.6)
    return out


def chip(s, r):
    """Old game console: square-wave arpeggios over a blocky bass."""
    out = empty()
    for b in s.bars():
        c, up = s.chord(b, 3), r.permutation(3)
        for k in range(16):
            t = secs(s.beat / 4)
            m = c[up[k % 3]] + 12 * (1 + (k // 3) % 2)
            duty = r.choice([0.125, 0.25, 0.5])
            x = np.where(s.hz(m) * t % 1 < duty, 1.0, -1.0)
            put(out, b * s.bar + k * s.beat / 4, fade(x, 0.001, 0.02), 0.3, 0.2)
        for k in range(8):
            t = secs(s.beat / 2 * 0.8)
            x = np.round(4 * np.abs(saw(s.hz(c[0] - 12), t))) / 2 - 1
            put(out, b * s.bar + k * s.beat / 2, fade(x, 0.001, 0.01), -0.2, 0.4)
    for at, m, length in s.melody(r, 8, 0.4, 8, 2):
        t = secs(length)
        put(out, at, fade(np.sign(np.sin(TAU * s.hz(m) * (1 + 0.006 * np.sin(TAU * 6 * t)) * t)), 0.002, 0.03), 0, 0.2)
    return lowpass(out, 9000, 1)


def drums(hits, swing=0.0, loose=0.004, room=0.12):
    """A drum part: hits(song, r) gives the kit and a pattern for each bar."""
    def play(s, r):
        out = empty()
        kit, pattern = hits(s, r)
        for b in s.bars():
            for name, k, vel in pattern(b):
                at = b * s.bar + (k + (swing if k % 2 == 1 else 0)) * s.beat / 4 + r.uniform(0, loose)
                x, pan = kit[name]
                put(out, at, x, pan, vel * r.uniform(0.85, 1))
        return reverb(out, r, 0.7, room, 6000)
    return play


def _house(s, r):
    kit = {"k": (kick(r, r.uniform(44, 54), r.uniform(120, 200)), 0), "c": (clap(r), 0.05),
           "h": (hat(r, r.uniform(0.02, 0.04)), 0.3), "o": (hat(r, r.uniform(0.07, 0.12), 6500), -0.2),
           "p": (struck(r.uniform(300, 700), (1, 1.5), (25, 40), 0.2, (1, 0.5)), -0.5)}
    perc = [int(x) for x in r.choice(16, 3, replace=False)]

    def pattern(b):
        yield from (("k", k, 1.0) for k in (0, 4, 8, 12))
        yield from (("c", k, 0.55) for k in (4, 12))
        yield from (("o", k, 0.3) for k in (2, 6, 10, 14))
        yield from (("h", k, 0.22) for k in range(16) if r.random() < 0.7)
        yield from (("p", k, 0.35) for k in perc if r.random() < 0.8)
    return kit, pattern


def _breaks(s, r):
    kit = {"k": (kick(r, r.uniform(55, 70), 180, 0.26), 0), "s": (snare(r, r.uniform(180, 230), 0.22, 8000), 0.05),
           "g": (snare(r, 240, 0.1, 5000), -0.1), "h": (hat(r, 0.035, 6000), 0.35), "r": (hat(r, 0.14, 5000), -0.3)}

    def pattern(b):
        late = int(r.choice([10, 10, 11, 9]))
        yield from (("k", k, 1.0) for k in (0, 2, late))
        yield from (("s", k, 0.95) for k in ((4, 12) if b % 4 != 3 else (4, 12, 14, 15)))
        yield from (("g", k, 0.35) for k in (7, 9, 13, 15) if r.random() < 0.5)
        yield from (("h", k, 0.35) for k in range(0, 16, 2))
        yield from (("r", k, 0.2) for k in (0, 8) if r.random() < 0.5)
    return kit, pattern


def _trap(s, r):
    kit = {"k": (kick(r, 46, 130, 0.35), 0), "s": (clap(r) + 0.5 * snare(r, 210, 0.26), 0),
           "h": (hat(r, 0.022, 8500), 0.25)}

    def pattern(b):
        yield from (("k", k, 1.0) for k in (0, int(r.choice([5, 6, 7])), int(r.choice([10, 11]))))
        yield ("s", 8, 0.9)
        for k in range(0, 16, 2):
            roll = int(r.choice([1, 1, 2, 3, 4]))
            yield from (("h", k + 2 * j / roll, 0.35) for j in range(roll))
    return kit, pattern


def _boombap(s, r):
    kit = {"k": (lowpass(kick(r, 60, 110, 0.3), 2500), 0), "s": (lowpass(snare(r, 170, 0.28, 5000), 4500), 0),
           "h": (lowpass(hat(r, 0.04, 5000), 8000), 0.2)}

    def pattern(b):
        yield from (("k", k, 1.0) for k in (0, int(r.choice([7, 10])), int(r.choice([9, 11]))))
        yield from (("s", k, 0.85) for k in (4, 12))
        yield from (("h", k, 0.3) for k in range(0, 16, 2) if r.random() < 0.9)
    return kit, pattern


def _chipdrums(s, r):
    n = np.repeat(r.choice([-1.0, 1.0], 2000), 8)
    crush = lambda length, rate: fade(n[: int(length * SR)] * np.exp(-secs(length) * rate), 0.001, 0.01)  # noqa: E731
    kit = {"k": (np.sign(kick(r, 60, 260, 0.14)) * 0.6, 0), "s": (crush(0.14, 22), 0), "h": (crush(0.03, 90), 0.2)}

    def pattern(b):
        yield from (("k", k, 0.8) for k in (0, 8, 10))
        yield from (("s", k, 0.5) for k in (4, 12))
        yield from (("h", k, 0.3) for k in range(0, 16, 2))
    return kit, pattern


def _dubkick(s, r):
    kit = {"k": (lowpass(kick(r, 45, 60, 0.4), 400), 0), "h": (hat(r, 0.03, 8000), 0.4)}

    def pattern(b):
        yield from (("k", k, 0.9) for k in (0, 4, 8, 12))
        yield from (("h", k, 0.12) for k in (2, 6, 10, 14))
    return kit, pattern


def _shaker(s, r):
    t = secs(0.09)
    kit = {"s": (bandpass(r.standard_normal(len(t)), 4000, 9500) * np.sin(np.pi * t / 0.09) ** 2, 0.3),
           "t": (struck(820, (1, 1.48, 2.1), (22, 30, 45), 0.2, (1, 0.6, 0.3)), -0.4)}

    def pattern(b):
        yield from (("s", k, 0.5 if k % 4 == 0 else 0.25) for k in range(16))
        yield from (("t", k, 0.4) for k in (3, 6, 11, 14) if r.random() < 0.7)
    return kit, pattern


def rain(s, r):
    """A hush of far-off drops, and some thousands of near ones."""
    out = bandpass(r.standard_normal((2, N)), 700, 7000, 1) * 0.16
    for _ in range(9000):
        t = secs(r.uniform(0.003, 0.012))
        x = r.standard_normal(len(t)) * 0.6 + np.sin(TAU * r.uniform(900, 4500) * t)
        at = r.uniform(0, LONGEST - 0.1)
        put(out, at, x * np.exp(-t * r.uniform(300, 900)), r.uniform(-1, 1), r.exponential(0.13))
    return out


def wind(s, r):
    t, out = np.arange(N) / SR, empty()
    for lo, hi in ((150, 420), (400, 800), (750, 1500)):
        gust = np.interp(t, np.linspace(0, LONGEST, 26), r.uniform(0, 1, 26) ** 2)
        for side in (0, 1):
            out[side] += bandpass(r.standard_normal(N), lo, hi, 4) * gust
    return out


def waves(s, r):
    t, out, at = np.arange(N) / SR, empty(), -1.0
    noise = r.standard_normal((2, N))
    near, far = bandpass(noise, 500, 7000, 1), lowpass(noise, 450)
    swell = np.full(N, 0.12)
    while at < LONGEST:
        rise, fall = r.uniform(1.4, 2.4), r.uniform(2.5, 4)
        swell += np.where(t < at + rise, np.clip((t - at) / rise, 0, 1) ** 3, np.exp(-(t - at - rise) / fall * 3))
        at += r.uniform(4, 6.5)
    return 0.5 * near * swell + 0.9 * far * (0.4 + 0.6 * swell)


def hiss(s, r):
    return 0.12 * highpass(r.standard_normal((2, N)), 2500, 1)


def crackle(s, r):
    """The run-in groove of an old record."""
    out = 0.015 * bandpass(r.standard_normal((2, N)), 300, 6000, 1)
    for _ in range(420):
        t = secs(0.004)
        at = r.uniform(0, LONGEST - 0.1)
        put(out, at, r.standard_normal(len(t)) * np.exp(-t * 1500), r.uniform(-0.6, 0.6), r.exponential(0.14))
    return out


def glitch(s, r):
    """Clicks, sine blips and stuttered grains on a jumpy grid."""
    out, at = empty(), 0.0
    while at < LONGEST:
        kind, rep, gap = r.integers(0, 3), int(r.choice([1, 1, 2, 4, 8])), s.beat / r.choice([8, 12, 16, 24])
        t = secs(r.uniform(0.006, 0.05))
        if kind == 0:
            x = np.sin(TAU * r.uniform(300, 7000) * t)
        elif kind == 1:
            x = r.standard_normal(len(t)) * np.exp(-t * 300)
        else:
            x = np.sign(np.sin(TAU * r.uniform(60, 900) * t)) * 0.5
        pan = r.uniform(-1, 1)
        for k in range(rep):
            put(out, at + k * gap, fade(x, 0.001, 0.002), pan, 0.5 * 0.9 ** k)
        at += rep * gap + r.choice([0, 0, 0.5, 1]) * s.beat / 2
    return out


INSTRUMENTS = {f.__name__: f for f in (pads, drone, choir, voice, piano, guitar, mallets, kalimba, bells, stabs, dub,
                                       acid, sub, chip, rain, wind, waves, hiss, crackle, glitch)}
INSTRUMENTS |= {
    "house": drums(_house), "breaks": drums(_breaks), "trap": drums(_trap, room=0.06), "shaker": drums(_shaker, 0.15),
    "boombap": drums(_boombap, 0.3, 0.012), "chipdrums": drums(_chipdrums, room=0.0), "dubkick": drums(_dubkick, room=0.25)}
LEVEL = {"house": 1.0, "breaks": 1.0, "trap": 1.0, "boombap": 1.0, "chipdrums": 0.6, "dubkick": 0.9, "shaker": 0.45,
         "sub": 0.75, "acid": 0.5, "bells": 0.7, "crackle": 0.35, "hiss": 0.3, "rain": 0.6, "wind": 0.7, "waves": 0.7}
LAYER = re.compile(r"([a-z]+)(\d?)(?:@(\d+))?(?:-(\d+))?(?:\*([\d.]+))?")


# ---------- putting a file together ----------
def layer(song, name, variant, cache):
    """30 s of one instrument, at an even level. Same song, name and variant: same sound."""
    if (name, variant) not in cache:
        x = INSTRUMENTS[name](song, rng_for(song.title, name, variant))
        cache[name, variant] = x * LEVEL.get(name, 0.8) * 0.16 / (np.sqrt((x ** 2).mean()) + 1e-9)
    return cache[name, variant]


def render(song, arrangement, seconds, cache):
    n = int(seconds * SR)
    t, out = np.arange(n) / SR, np.zeros((2, n))
    for part in arrangement.split():
        name, variant, start, end, gain = LAYER.fullmatch(part).groups()
        x = layer(song, name, variant, cache)[:, :n] * float(gain or 1)
        if start:
            x = x * np.clip((t - int(start) * song.bar) / 0.02 + 1, 0, 1)
        if end:
            x = x * np.clip((int(end) * song.bar - t) / 0.02, 0, 1)
        out += x
    out = fade(out, 0.01, 1.2)
    return (np.tanh(1.3 * out / max(1.0, np.abs(out).max() / 1.4)) * 0.85).T


def main():
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        sys.exit("usage: uv run python tools/demo_library.py <folder>")
    root = Path(sys.argv[1]).expanduser()
    total = sum(len(files) for *_, files in LIBRARY)
    done = size = 0
    for title, bpm, key, files in LIBRARY:
        song, cache = Song(title, bpm, key), {}
        for name, seconds, arrangement in files:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            sf.write(path, render(song, arrangement, seconds, cache), SR)
            done, size = done + 1, size + path.stat().st_size
        print(f"[{done}/{total}] {title}", flush=True)
    print(f"{done} files, {size / 1e6:.0f} MB → {root}")


if __name__ == "__main__":
    main()
