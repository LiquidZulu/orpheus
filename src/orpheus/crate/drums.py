"""The crate's drum kits, each voice made from scratch: heads and shells as falling sines,
wires and brushes as shaped noise, metal as clusters of squares. No recordings."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from ..constants import SR
from . import dsp
from .dsp import band, bell, decay, drive, high, low, noise, shape, sweep, time

# The six squares of an analog drum machine's cymbals: no two in tune.
METAL = (205.3, 304.4, 369.6, 522.7, 540.0, 800.0)


def kick(r, pitch=54, drop=3.0, within=0.018, length=0.32, click=0.3, thud=0.0, tone=5000, push=1.4):
    """`pitch` Hz after falling from `drop` times that; `thud` is the shell, an octave up."""
    t = time(length * 1.3 + 0.05)
    x = sweep(t, pitch * drop, pitch, within) * decay(t, length, 0.0008)
    if thud:
        x += thud * sweep(t, pitch * drop * 1.3, pitch * 1.75, within * 0.8) * decay(t, length * 0.36, 0.0008)
    beater = shape(noise(r, len(t) / SR) * decay(t, 0.018), band(2600, 0.7), low(tone))
    x = drive(x, push) + click * beater / (np.abs(beater).max() or 1)
    return shape(x, low(tone), high(24))


def snare(r, pitch=190, length=0.17, wires=0.8, tone=6500, body=0.7, crack=0.4, wires_at=1900):
    t = time(length * 1.5 + 0.05)
    head = (sweep(t, pitch * 1.5, pitch, 0.009) * decay(t, length * 0.75, 0.0006)
            + 0.6 * sweep(t, pitch * 2.3, pitch * 1.74, 0.008) * decay(t, length * 0.5, 0.0006))
    rattle = shape(noise(r, len(t) / SR), high(700), bell(wires_at, 5, 0.8), low(tone))
    rattle *= 0.65 * decay(t, length, 0.0015) + 0.35 * decay(t, length * 0.35)
    snap = shape(noise(r, len(t) / SR) * decay(t, 0.014), band(3200, 0.8))
    x = body * head + wires * rattle / np.abs(rattle).max() + crack * snap / np.abs(snap).max()
    return shape(x, low(tone * 1.3), high(90))


def clap(r, length=0.16, tone=1500, hands=4, tight=0.0105):
    t = time(length * 1.6 + 0.1)
    env = sum(decay(np.maximum(t - i * tight, 0), 0.02 if i < hands - 1 else length) * (t >= i * tight)
              * (0.75 + 0.25 * r.random()) for i in range(hands))
    return shape(noise(r, len(t) / SR) * env, band(tone, 1.3), high(500), bell(tone * 1.9, 5, 1.2), low(9000))


def rim(r, pitch=1720, length=0.045):
    t = time(length * 2)
    x = np.sin(dsp.TAU * pitch * t) * decay(t, length) + 0.9 * np.sin(dsp.TAU * pitch * 0.29 * t) * decay(t, length * 1.2)
    return x + 0.35 * shape(noise(r, len(t) / SR) * decay(t, 0.008), high(1500))


def hat(r, length=0.05, tone=8000, metal=0.6, dark=14000, scale=1.0, slow=0.0):
    """`metal`: how much of it is squares rather than noise."""
    t = time(length * 1.4 + 0.03)
    ring = sum(np.sign(np.sin(dsp.TAU * f * scale * t + p)) for f, p in zip(METAL, r.uniform(0, 6.28, 6)))
    sizzle = noise(r, len(t) / SR)
    x = metal * shape(ring, high(tone, 0.9), high(tone * 0.7)) / 1.6 + (1 - metal) * shape(sizzle, high(tone, 0.8))
    return shape(x, low(dark)) * (0.7 * decay(t, length, slow) + 0.3 * decay(t, length * 0.3))


def cymbal(r, length=1.6, lowest=420, highest=11500, count=90, ping=0.0, wash=0.5, dark=12000):
    """Many partials that agree on nothing, high ones dying first."""
    t = time(length)
    x = np.zeros(len(t))
    for f in lowest * (highest / lowest) ** np.sort(r.random(count)):
        x += np.sin(dsp.TAU * f * t + r.uniform(0, 6.28)) * decay(t, length * (0.35 + 0.65 * (lowest / f) ** 0.35), 0.001) * r.uniform(0.3, 1)
    x /= np.sqrt(count) * 0.6
    x += wash * shape(noise(r, len(t) / SR), high(4500)) * decay(t, length * 0.45, 0.002)
    if ping:
        x += ping * sum(np.sin(dsp.TAU * f * t) * decay(t, 0.35) for f in (2310, 3480, 5120))
    return shape(x, high(350), low(dark))


def tom(r, pitch=110, length=0.4, skin=0.25):
    t = time(length * 1.3)
    x = sweep(t, pitch * 1.6, pitch, 0.03) * decay(t, length, 0.001) + 0.35 * np.sin(dsp.TAU * pitch * 1.59 * t) * decay(t, length * 0.4)
    return x + skin * shape(noise(r, len(t) / SR) * decay(t, 0.03), band(900, 0.6))


def shaker(r, length=0.09, tone=6200, attack=0.022):
    t = time(length * 1.6)
    return shape(noise(r, len(t) / SR), band(tone, 0.6), high(3000)) * decay(t, length, attack)


def jingles(r, length=0.22, lowest=5200, highest=11500, count=26, hits=(0.0, 0.017, 0.031)):
    t = time(length * 1.3 + 0.04)
    x = np.zeros(len(t))
    for at in hits:
        for f in r.uniform(lowest, highest, count):
            later = np.maximum(t - at, 0)
            x += np.sin(dsp.TAU * f * later) * decay(later, length * r.uniform(0.4, 1)) * r.uniform(0.2, 1)
    return x


def bell_of(r, pitches, length, square=False, filters=()):
    """A few pitches struck together: cowbells, triangles, blocks."""
    t = time(length * 1.2)
    x = sum(level * (np.sign(s) if square else s) * decay(t, length * long, 0.0004)
            for f, level, long in pitches for s in [np.sin(dsp.TAU * f * t)])
    return shape(x, *filters) if filters else x


def skin(r, pitch=220, length=0.22, slap=0.25):
    """Congas and bongos."""
    t = time(length * 1.4)
    return (sweep(t, pitch * 1.12, pitch, 0.02) * decay(t, length, 0.001) + 0.3 * np.sin(dsp.TAU * pitch * 1.56 * t) * decay(t, length * 0.3)
            + slap * shape(noise(r, len(t) / SR) * decay(t, 0.012), band(1800, 0.7)))


# What every kit has, unless it has its own: drum -> (how loud, how it is made)
Voice = tuple[float, Callable]
_ALL: dict[str, Voice] = {
    "tom_low": (-9, lambda r: tom(r, 88)), "tom_mid": (-9, lambda r: tom(r, 122, 0.36)),
    "tom_high": (-9, lambda r: tom(r, 165, 0.3)),
    "ride": (-19, lambda r: cymbal(r, 1.7, 700, 10500, 60, ping=0.5, wash=0.25)),
    "ride_bell": (-18, lambda r: cymbal(r, 1.5, 900, 9000, 24, ping=1.6, wash=0.05)),
    "crash": (-16, lambda r: cymbal(r, 2.0)),
    "tambourine": (-19, jingles), "shaker": (-21, shaker),
    "cabasa": (-21, lambda r: shaker(r, 0.05, 7600, 0.008)),
    "cowbell": (-17, lambda r: bell_of(r, ((562, 1, 1), (845, 0.8, 0.8)), 0.24, True, (band(900, 0.7), low(6000)))),
    "triangle_open": (-22, lambda r: bell_of(r, ((1210, 0.4, 1), (3050, 1, 1), (5480, 0.7, 0.7), (7900, 0.4, 0.5)), 1.1)),
    "triangle_mute": (-22, lambda r: bell_of(r, ((1210, 0.3, 1), (3050, 1, 1), (5480, 0.7, 0.8)), 0.09)),
    "conga_low": (-12, lambda r: skin(r, 185, 0.28)), "conga_high": (-12, lambda r: skin(r, 245, 0.2)),
    "bongo_low": (-13, lambda r: skin(r, 330, 0.15)), "bongo_high": (-13, lambda r: skin(r, 440, 0.11)),
    "claves": (-18, lambda r: bell_of(r, ((2480, 1, 1), (4900, 0.15, 0.5)), 0.07)),
    "woodblock_high": (-16, lambda r: bell_of(r, ((1180, 1, 1), (2010, 0.5, 0.6)), 0.06)),
    "woodblock_low": (-16, lambda r: bell_of(r, ((790, 1, 1), (1430, 0.5, 0.6)), 0.075)),
}


def _dusty(name: str, x: np.ndarray, r) -> np.ndarray:
    """Off a record, through an old sampler: a room, a dull top, aliases."""
    x = dsp.room(x, r, 0.13, 0.32, 2600)
    metal = name.startswith(("hat", "ride", "crash", "shaker", "tamb", "cabasa", "triangle"))
    x = shape(dsp.crunch(drive(x, 1.6)), low(9000 if metal else 7600, 0.6), bell(320, 1.5, 0.7))
    return x


def _clean(name: str, x: np.ndarray, r) -> np.ndarray:
    return x


KITS: dict[str, tuple[dict[str, Voice], Callable]] = {
    "dusty_kit": ({
        "kick": (-8.5, lambda r: kick(r, 60, 2.6, 0.016, 0.27, click=0.42, thud=0.7, tone=5500, push=1.9)),
        "kick_soft": (-12, lambda r: kick(r, 58, 2.0, 0.02, 0.2, click=0.05, thud=0.6, tone=1500)),
        "snare": (-8, lambda r: snare(r, 205, 0.3, wires=0.85, tone=6200, body=0.3, crack=0.34, wires_at=1300)),
        "snare_soft": (-15, lambda r: snare(r, 198, 0.12, wires=0.8, tone=4500, body=0.22, crack=0.1)),
        "rim": (-14, lambda r: rim(r, 1480, 0.05)), "clap": (-10.5, lambda r: clap(r, 0.14, 1250)),
        "hat_closed": (-19, lambda r: hat(r, 0.13, 5200, 0.25, 9000)),
        "hat_pedal": (-21, lambda r: hat(r, 0.085, 4300, 0.2, 7500, slow=0.004)),
        "hat_open": (-18.5, lambda r: hat(r, 0.34, 4800, 0.3, 9000)),
    }, _dusty),
    "boom_kit": ({
        "kick": (-7.5, lambda r: kick(r, 49, 2.6, 0.012, 0.85, click=0.1, tone=3800, push=1.5)),
        "kick_soft": (-11, lambda r: kick(r, 52, 2.0, 0.014, 0.4, click=0.05, tone=2500, push=1.2)),
        "snare": (-8.5, lambda r: snare(r, 178, 0.2, wires=0.75, tone=9500, body=0.75, crack=0.25, wires_at=3600)),
        "snare_soft": (-15, lambda r: snare(r, 178, 0.12, wires=0.6, tone=8000, body=0.4, crack=0.1)),
        "rim": (-14, rim), "clap": (-9.5, clap),
        "hat_closed": (-19, lambda r: hat(r, 0.065, 7600, 0.95)),
        "hat_pedal": (-20.5, lambda r: hat(r, 0.1, 7200, 0.95)),
        "hat_open": (-18.5, lambda r: hat(r, 0.42, 7400, 0.95)),
    }, _clean),
    "knock_kit": ({
        "kick": (-7.5, lambda r: kick(r, 51, 4.4, 0.011, 0.3, click=0.45, thud=0.3, tone=7500, push=2.4)),
        "kick_soft": (-11, lambda r: kick(r, 51, 3.2, 0.012, 0.22, click=0.15, thud=0.2, tone=4500, push=1.6)),
        "snare": (-8, lambda r: _layered(snare(r, 215, 0.15, wires=0.7, tone=9000, body=0.55, crack=0.7, wires_at=2700),
                                          0.5 * clap(r, 0.11, 1700, 3, 0.008))),
        "snare_soft": (-15, lambda r: snare(r, 230, 0.08, wires=0.7, tone=7500, body=0.35, crack=0.3)),
        "rim": (-13.5, lambda r: rim(r, 1950, 0.035)), "clap": (-9.5, lambda r: clap(r, 0.14, 1700, 4, 0.0085)),
        "hat_closed": (-19, lambda r: hat(r, 0.045, 8200, 0.45, 15000, 1.35)),
        "hat_pedal": (-21, lambda r: hat(r, 0.06, 7000, 0.4, 12000, 1.35)),
        "hat_open": (-18.5, lambda r: hat(r, 0.32, 7600, 0.5, 15000, 1.35)),
    }, _clean),
}


def level(drum: str) -> float:
    """How loud a drum is in a kit: here, and so in any other."""
    return {**_ALL, **KITS["knock_kit"][0]}[drum][0]


def _layered(*sounds: np.ndarray) -> np.ndarray:
    out = np.zeros(max(map(len, sounds)))
    for x in sounds:
        out[:len(x)] += x / np.abs(x).max()
    return out


def kit(name: str) -> dict[str, np.ndarray]:
    """Drum -> its sound, as loud as it is in the kit."""
    own, finish = KITS[name]
    out = {}
    for drum, (db, make) in {**_ALL, **own}.items():
        r = dsp.stream(f"{name}/{drum}")
        x = finish(drum, make(r), r)
        # judged over a short time, or a longer tail would make the hit itself softer
        out[drum] = dsp.levelled(dsp.trimmed(x), db, 0.05)
    return out
