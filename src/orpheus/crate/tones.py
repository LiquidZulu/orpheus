"""The crate's pitched sounds, each from a model of what it is: a tine before a pickup, a
string and its body, a throat. No recordings."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from .. import soundfont as sf
from ..constants import SR
from . import dsp
from .dsp import band, bell, cycle, decay, drive, high, hz, low, noise, rolled, shape, sweep, time

SOFT = (0, 78)  # velocities of the softer of two layers
HARD = (79, 127)


@dataclass
class Tone:
    """How an instrument is laid out: a sample every `step` keys from `lowest` to `highest`."""
    make: Callable  # (key, random, hard) -> its sound; twice as long and folded, if it loops
    lowest: int
    highest: int
    step: int = 5
    db: float = -19.0
    layers: bool = False  # another sample for hard notes
    loops: bool = False  # it is one round of a loop
    wide: bool = False  # two takes of it, one to each side
    flat: bool = False  # judge its level with the lows in full, as for a bass
    dull: bool = False  # nothing above 9 kHz, so half the rate will do
    envelope: tuple[float, float, float, float] = (0.001, 100, 0, 0.12)  # s, s, dB down, s
    extra: tuple = ()  # more generators


# ------------------------------------------------------------------ struck and plucked
def rhodes(key, r, hard):
    """A tine swinging before a pickup, which hears it bend the field and not the tine."""
    f = hz(key)
    t = time(3.6)
    ring = 5.2 * 2 ** (-(key - 48) / 26)
    reach = (0.62 if hard else 0.3) * 2 ** (-(key - 60) / 60)
    tine = reach * np.sin(dsp.TAU * f * t) * decay(t, ring)
    tine += reach * (0.16 if hard else 0.07) * np.sin(dsp.TAU * f * 6.27 * t) * decay(t, 0.28)
    field = 1 / (1 + ((tine - 0.32) / 0.5) ** 2)
    x = np.gradient(field) * SR / f / 6
    x += 0.05 * shape(noise(r, len(t) / SR) * decay(t, 0.02), band(900, 0.6))  # the hammer
    x *= np.minimum(1, t / 0.0015)
    x = shape(drive(x, 1.5), low(3900 if hard else 2600, 0.6), high(70), bell(240, 2, 0.7))
    return dsp.room(x, r, 0.12, 0.12, 2500)


def piano(key, r, hard):
    """Strings a hair apart, on a tape that has been played a lot."""
    f = hz(key)
    t = time(3.6)
    ring = 6.5 * 2 ** (-(key - 40) / 20)
    stiff = 2.6e-4 * 2 ** ((key - 48) / 14)
    x = np.zeros(len(t))
    for n in range(1, 26):
        at = n * f * np.sqrt(1 + stiff * n * n)
        if at > 7000:
            break
        level = abs(np.sin(np.pi * n / 8.3)) / n ** (0.75 if hard else 1.25)
        for apart in (-0.6, 0.7):
            x += level * np.sin(dsp.TAU * at * 2 ** (apart / 1200) * t + r.uniform(0, 0.4)) * (
                0.7 * decay(t, ring / (1 + 0.34 * n)) + 0.3 * decay(t, ring * 1.8 / (1 + 0.2 * n)))
    x += 0.5 * shape(noise(r, len(t) / SR) * decay(t, 0.05), low(420), high(60))
    x = shape(drive(x * np.minimum(1, t / 0.0012), 1.7), low(3600 if hard else 2500, 0.6), high(85), bell(350, 2.5, 0.7))
    return dsp.room(dsp.crunch(x, 30000, 12), r, 0.2, 0.22, 2400)


def glass(key, r, hard):
    f = hz(key)
    t = time(2.6)
    ring = 2.8 * 2 ** (-(key - 60) / 30)
    push = (2.6 if hard else 1.3) * decay(t, 0.9) + 0.25
    x = np.sin(dsp.TAU * f * t + push * np.sin(dsp.TAU * 3.5 * f * t)) * decay(t, ring, 0.001)
    x += 0.35 * np.sin(dsp.TAU * f * 2.003 * t + 0.8 * decay(t, 0.3) * np.sin(dsp.TAU * 7 * f * t)) * decay(t, ring * 0.6, 0.001)
    return dsp.room(shape(x, low(7000)), r, 0.25, 0.25, 5000)


def vibes(key, r, hard):
    f = hz(key)
    t = time(3.4)
    ring = 4.4 * 2 ** (-(key - 60) / 28)
    x = np.sin(dsp.TAU * f * t) * decay(t, ring, 0.001)
    x += (0.24 if hard else 0.12) * np.sin(dsp.TAU * f * 3.98 * t) * decay(t, ring * 0.22)
    x += (0.12 if hard else 0.04) * np.sin(dsp.TAU * f * 10.1 * t) * decay(t, 0.09)
    x *= 1 - 0.22 * (1 - np.cos(dsp.TAU * 5.1 * t)) / 2 * np.minimum(1, t / 0.4)
    x += 0.06 * shape(noise(r, len(t) / SR) * decay(t, 0.016), band(700, 0.7))
    return dsp.room(shape(drive(x, 1.3), low(4200, 0.6)), r, 0.2, 0.2, 2800)


def plucked(f, t, r, *, ring, where, dull, stiff=4e-5, most=5000, scoop=0.0):
    """A string: `where` along it is it plucked, and how fast do its overtones die (`dull`)?"""
    x = np.zeros(len(t))
    bend = scoop * 0.03 * (1 - np.exp(-t / 0.03))  # it starts a little sharp
    for n in range(1, 60):
        at = n * f * np.sqrt(1 + stiff * n * n)
        if at > most:
            break
        x += np.sin(np.pi * n * where) / n * np.sin(dsp.TAU * at * (t + bend) + r.uniform(-0.2, 0.2)) * decay(
            t, ring / (1 + dull * (n - 1) + 0.02 * n * n), 0.002)
    return x


def upright(key, r, hard):
    """A double bass played with the finger: more wood than string."""
    t = time(2.2)
    x = plucked(hz(key), t, r, ring=2.3 * 2 ** (-(key - 36) / 22), where=0.21, dull=0.55, scoop=0.02,
                most=2600 if hard else 1700)
    thump = shape(noise(r, len(t) / SR) * decay(t, 0.05, 0.003), band(210, 0.8), low(900))
    x += 0.22 * thump / np.abs(thump).max() * np.abs(x).max()
    x = shape(x, bell(98, 4, 1.1), bell(215, 3, 1.2), bell(620, 2, 1.0), low(2100 if hard else 1300, 0.6), high(34))
    return dsp.room(drive(x, 1.8), r, 0.1, 0.12, 1500)


def fingered(key, r, hard):
    """An electric bass, flat strings, tone rolled off."""
    t = time(2.6)
    x = plucked(hz(key), t, r, ring=3.4 * 2 ** (-(key - 36) / 26), where=0.16, dull=0.32, most=3200 if hard else 2100, scoop=0.01)
    return shape(drive(x, 2.2), bell(85, 3, 0.9), bell(700, 2.5, 1.1), low(2300 if hard else 1500, 0.6), high(32))


def sub(key, r, hard):
    """A kick that was let ring until it was a bass, and pushed until small speakers have it."""
    f = hz(key)
    t = time(2.6)
    x = sweep(t, f * 3.2, f, 0.014) * decay(t, 3.0, 0.001)
    x = shape(drive(x, 2.6 if hard else 1.7), low(1500, 0.6))
    x += 0.05 * shape(noise(r, len(t) / SR) * decay(t, 0.012), band(2200, 0.8))
    return x * np.minimum(1, (t[-1] - t) / 0.3)


def guitar(key, r, hard):
    """A hollow body through the neck pickup, tone at two."""
    t = time(3.0)
    x = plucked(hz(key), t, r, ring=3.6 * 2 ** (-(key - 48) / 24), where=0.27, dull=0.26, most=4200 if hard else 2800)
    x += 0.03 * shape(noise(r, len(t) / SR) * decay(t, 0.02), band(1900, 0.8))
    x = shape(drive(x, 1.6), bell(420, 3, 0.8), low(2700 if hard else 1900, 0.6), high(90))
    return dsp.room(x, r, 0.16, 0.16, 2500)


def together(r, count: int, cents: float) -> np.ndarray:
    """How far each of several players is off, but not all of them as one: in octaves."""
    off = r.normal(0, cents, count)
    return (off - off.mean()) / 1200


# ------------------------------------------------------------------ voices
VOWELS = {  # formants: (Hz, dB, Hz wide)
    "ah": ((760, 0, 90), (1180, -4, 110), (2550, -15, 170), (3500, -20, 220)),
    "oh": ((480, 0, 80), (860, -6, 90), (2500, -22, 170), (3400, -26, 220)),
    "eh": ((560, 0, 80), (1780, -8, 120), (2520, -13, 170), (3550, -20, 220)),
    "oo": ((330, 0, 70), (790, -12, 90), (2300, -28, 170), (3300, -34, 220)),
}


def throat(at, vowel):
    """How loud a mouth in this shape lets through these pitches."""
    out = np.zeros(np.shape(at))
    for f, db, wide in VOWELS[vowel]:
        out = out + 10 ** (db / 20) / np.sqrt(1 + ((at - f) / (wide * 0.9)) ** 2)
    return out


def chop(vowels, key=62, length=0.42):
    """One sung syllable, cut out of a record: from one mouth shape to another, with a scoop."""
    def make(_, r, hard):
        t = time(length + 0.16)
        scoop = -1.6 * np.exp(-t / 0.035) + 0.16 * np.sin(dsp.TAU * 5.8 * t) * np.minimum(1, t / 0.3)
        phase = np.cumsum(hz(key) * 2 ** (scoop / 12)) / SR
        turn = np.clip((t - 0.03) / 0.13, 0, 1)
        x = np.zeros(len(t))
        for n in range(1, 24):
            f = n * hz(key)
            if f > 5200:
                break
            mouth = throat(f, vowels[0]) * (1 - turn) + throat(f, vowels[1]) * turn
            x += mouth / n ** 0.55 * np.sin(dsp.TAU * n * phase + r.uniform(0, 1))
        x += 0.09 * shape(noise(r, len(t) / SR), band(1500, 0.6), high(600)) * (0.4 + decay(t, 0.12))
        x *= np.minimum(1, t / 0.012) * np.minimum(1, np.maximum(0, (length + 0.12 - t)) / 0.12)
        x = shape(drive(x, 2.0), high(170), low(4600, 0.6))
        return dsp.crunch(dsp.room(x, r, 0.22, 0.3, 3000), 26040, 12)
    return make


def choir(vowel, voices=5, length=2.4):
    def make(key, r, hard):
        x = np.zeros(round(length * SR))
        for off in together(r, voices, 7):
            f = hz(key) * 2 ** off
            shake, turns = r.uniform(0, 6.28), r.integers(11, 14)
            level = r.uniform(0.7, 1)
            x += cycle(length, [(n * f, level * throat(n * f, vowel) / n ** 0.5, r.uniform(0, 6.28))
                                for n in range(1, 30) if n * f < 5500],
                       lambda t: (0.14 * np.sin(dsp.TAU * turns * t / length + shake)) / 12)
        breath = rolled(noise(r, length), band(1700, 0.5), high(500))
        return rolled(x / np.abs(x).max() + 0.05 * breath / np.abs(breath).max(), low(4800), high(110))
    return make


# ------------------------------------------------------------------ held
def strings(key, r, hard, voices=6, length=2.6):
    """A section off an old soul record: narrow, no top, never quite together."""
    x = np.zeros(round(length * SR))
    for off in together(r, voices, 8):
        f = hz(key) * 2 ** off
        shake, turns = r.uniform(0, 6.28), r.integers(12, 16)
        x += cycle(length, [(n * f, 1 / n, np.pi * n + r.uniform(-0.6, 0.6)) for n in range(1, 40) if n * f < 6500],
                   lambda t: 0.11 / 12 * np.sin(dsp.TAU * turns * t / length + shake))
    x = rolled(x, bell(290, 3, 1.5), bell(1150, 3, 1), low(3300, 0.6), high(150))
    return drive(x, 1.5)


def haze(key, r, hard, length=3.0):
    """Three oscillators, slightly out, behind frosted glass."""
    f = hz(key)
    osc = [(n * f * tune, level / n, r.uniform(0, 6.28)) for tune, level, odd in (
        (0.9965, 1.0, False), (1.0042, 0.9, False), (0.5012, 0.8, True))
        for n in range(1, 40) if (n % 2 or not odd) and n * f * tune < 5000]
    x = cycle(length, osc, lambda t: 0.05 / 12 * np.sin(dsp.TAU * 2 * t / length))
    dark, light = (rolled(x, low(c, 0.8)) for c in (650, 1700))
    turn = 0.5 - 0.5 * np.cos(dsp.TAU * np.arange(len(x)) / len(x))
    air = rolled(noise(r, length), band(2500, 0.4), low(5000))
    return dark * (1 - turn) + light * turn + 0.02 * air * np.abs(dark).max() / np.abs(air).max()


def flute(key, r, hard, length=2.4):
    f = hz(key)
    x = cycle(length, [(n * f, level, r.uniform(0, 6.28)) for n, level in enumerate((1, 0.42, 0.2, 0.07, 0.03), 1)],
              lambda t: 0.17 / 12 * np.sin(dsp.TAU * 12 * t / length))
    x *= 1 + 0.12 * np.sin(dsp.TAU * 12 * np.arange(len(x)) / len(x) - 0.8)
    breath = rolled(noise(r, length), band(min(f * 2.2, 3500), 1.1), high(500))
    return rolled(x + 0.16 * breath / np.abs(breath).max(), low(5200, 0.6))


def hollow(key, r, hard, length=1.5):
    """A square and a sine: the first thing anyone makes with three oscillators."""
    f = hz(key)
    square = [(n * f * tune, 0.5 / n, 0) for tune in (0.9985, 1.002) for n in range(1, 40, 2) if n * f < 6000]
    return rolled(cycle(length, [*square, (f / 2, 0.35, 0)]), low(2600, 0.8))


# ------------------------------------------------------------------ stabs
def horns(key, r, hard):
    """A few horns hitting one note: the brighter the harder they blow."""
    t = time(1.3)
    x = np.zeros(len(t))
    blow = np.minimum(1, t / 0.028) * (0.5 + 0.5 * np.exp(-t / 0.16)) * np.exp(-t / 0.75)
    for off in together(r, 4, 6):
        f = hz(key) * 2 ** off
        late = r.uniform(0, 0.012)
        scoop = np.cumsum(f * 2 ** (-0.7 * np.exp(-t / 0.022) / 12)) / SR
        env = np.interp(t - late, t, blow, left=0)
        for n in range(1, 26):
            if n * f > 7000:
                break
            x += env ** (0.8 + 0.13 * n) / n ** 0.62 * np.sin(dsp.TAU * n * scoop + 0.5 * n)
    x = shape(drive(x, 1.6), bell(620, 3, 0.9), bell(1500, 3, 1.2), low(4200 if hard else 2700, 0.6), high(130))
    return dsp.room(x, r, 0.22, 0.25, 3000)


def soul(key, r, hard):
    """A bar of someone else's record under one key: strings, horns, voices and a piano at once."""
    t = time(1.5)
    n = len(t)
    held = strings(key, r, hard, 4)
    sung = choir("ah", 3)(key + 12, r, hard)
    x = held[:n] / np.abs(held).max() * 0.8 + sung[:n] / np.abs(sung).max() * 0.55
    x *= np.minimum(1, t / 0.006) * np.exp(-t / 0.7)
    for part, level in ((horns(key, r, True), 0.55), (piano(key, r, True), 0.8)):
        part = part[:n] / np.abs(part).max()
        x[:len(part)] += level * part
    x *= np.minimum(1, (t[-1] - t) / 0.2)
    return shape(dsp.crunch(drive(x, 2.0), 22050, 12), low(4300, 0.6), high(140), bell(900, 2, 0.8))


# ------------------------------------------------------------------ the instruments
_CHOPS = [chop(v) for v in (("ah", "ah"), ("oh", "ah"), ("eh", "eh"), ("oo", "oh"))]
_PAD = (0.35, 100, 0, 0.7)
TONES: dict[str, Tone] = {
    "dusty_rhodes": Tone(rhodes, 34, 94, layers=True, dull=True, db=-13, envelope=(0.001, 100, 0, 0.22)),
    "tape_piano": Tone(piano, 30, 90, layers=True, dull=True, db=-12.5, envelope=(0.001, 100, 0, 0.2)),
    "glass_bell": Tone(glass, 48, 98, 7, db=-12, envelope=(0.001, 100, 0, 0.5)),
    "tape_vibes": Tone(vibes, 48, 93, layers=True, dull=True, db=-11.5, envelope=(0.001, 100, 0, 0.5)),
    "upright_thump": Tone(upright, 24, 59, layers=True, dull=True, db=-9.5, flat=True, envelope=(0.001, 100, 0, 0.09)),
    "finger_bass": Tone(fingered, 24, 59, layers=True, dull=True, db=-9.5, flat=True, envelope=(0.001, 100, 0, 0.08)),
    "sub_808": Tone(sub, 21, 57, 6, layers=True, dull=True, db=-9.5, flat=True, envelope=(0.001, 100, 0, 0.12)),
    "dusty_guitar": Tone(guitar, 36, 86, layers=True, dull=True, db=-13, envelope=(0.001, 100, 0, 0.14)),
    "vox_chop": Tone(_CHOPS[0], 62, 62, dull=True, db=-14, envelope=(0.001, 100, 0, 0.06)),
    "vox_oohs": Tone(choir("oo"), 45, 85, 6, loops=True, wide=True, dull=True, db=-13, envelope=(0.16, 100, 0, 0.45)),
    "vox_aahs": Tone(choir("ah"), 45, 85, 6, loops=True, wide=True, dull=True, db=-15, envelope=(0.12, 100, 0, 0.4)),
    "vinyl_strings": Tone(strings, 36, 91, 7, loops=True, wide=True, dull=True, db=-14.5, envelope=(0.14, 100, 0, 0.4)),
    "haze_pad": Tone(haze, 36, 84, 8, loops=True, wide=True, dull=True, db=-16.5, envelope=_PAD),
    "breath_flute": Tone(flute, 55, 96, 6, loops=True, dull=True, db=-11, envelope=(0.045, 100, 0, 0.16)),
    "hollow_lead": Tone(hollow, 45, 93, 8, loops=True, dull=True, db=-8.5, envelope=(0.006, 1.4, 5, 0.12),
                        extra=((sf.VIBRATO, 14), (sf.VIBRATO_DELAY, sf.seconds(0.25)), (sf.VIBRATO_RATE, sf.hertz(5.4)))),
    "horn_stab": Tone(horns, 43, 88, 6, layers=True, dull=True, db=-12.5, envelope=(0.001, 100, 0, 0.1)),
    "soul_stab": Tone(soul, 43, 83, 5, dull=True, db=-14, envelope=(0.001, 100, 0, 0.07)),
}


def halved(x: np.ndarray) -> np.ndarray:
    """At half the rate."""
    x = np.pad(x, (0, len(x) % 2))
    spectrum = np.fft.rfft(x)[:len(x) // 4 + 1]
    return np.fft.irfft(spectrum, len(x) // 2) / 2


def zones(name: str) -> list[sf.Zone]:
    tone = TONES[name]
    attack, fall, sustain, release = tone.envelope
    envelope = {sf.ATTACK: sf.seconds(attack), sf.DECAY: sf.seconds(fall), sf.SUSTAIN: round(sustain * 10),
                sf.RELEASE: sf.seconds(release), **dict(tone.extra)}
    if name == "vox_chop":
        return _syllables(tone, envelope)
    layout = []
    roots = list(range(tone.lowest, tone.highest + 1, tone.step))
    for i, root in enumerate(roots):
        lowest = 0 if i == 0 else (roots[i - 1] + root) // 2 + 1
        highest = 127 if i == len(roots) - 1 else (root + roots[i + 1]) // 2
        for velocities, hard in ((SOFT, False), (HARD, True)) if tone.layers else (((0, 127), True),):
            for side in (-280, 280) if tone.wide else (0,):
                layout.append((root, hard, side, (lowest, highest), velocities))

    def zone(root: int, hard: bool, side: int, keys: tuple, velocities: tuple) -> sf.Zone:
        x = tone.make(root, dsp.stream(f"{name}/{root}/{hard}/{side}"), hard)
        label = f"{name[:12]}{root}{'h' if hard else 's'}{'LCR'[(side > 0) + (side >= 0)]}"
        return sf.Zone(_sample(label, x, root, tone), keys, velocities, {**envelope, sf.PAN: side})

    with ThreadPoolExecutor() as pool:  # numpy lets go of the lock while it works
        return list(pool.map(lambda entry: zone(*entry), layout))


def _syllables(tone: Tone, envelope: dict) -> list[sf.Zone]:
    """The same few syllables under all keys, faster the higher, as a sampler does it: each
    next key says another."""
    said = [_sample(f"vox_chop{i}", make(62, dsp.stream(f"vox_chop/{i}"), True), 62, tone)
            for i, make in enumerate(_CHOPS)]
    return [sf.Zone(said[key * 3 % len(said)], (key, key), (0, 127), envelope) for key in range(30, 104)]


def _sample(label: str, x: np.ndarray, root: float, tone: Tone) -> sf.Sample:
    x = dsp.levelled(x if tone.loops else dsp.trimmed(x), tone.db) if not tone.flat else _by_power(dsp.trimmed(x), tone.db)
    rate = SR
    if tone.dull:
        x, rate = halved(x), SR // 2
    if not tone.loops:
        return sf.Sample(label, x, root, rate)
    # a few frames of the next and the last round, for who looks past the edges of a loop
    return sf.Sample(label, np.concatenate([x[-8:], x, x[:8]]), root, rate, (8, 8 + len(x)))


def _by_power(x: np.ndarray, db: float) -> np.ndarray:
    n = min(len(x), round(0.3 * SR))
    return dsp.fitted(x * 10 ** (db / 20) / np.sqrt((x[:n] ** 2).mean()))
