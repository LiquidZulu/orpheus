"""What the sounds of the crate are made with: waves, noise, filters and some dirt.
Signals are mono arrays at SR; times are in seconds."""

from __future__ import annotations

import numpy as np

from ..constants import SR

TAU = 2 * np.pi


def stream(name: str) -> np.random.Generator:
    """The random numbers of one sound: the same each time, whatever else is made."""
    return np.random.Generator(np.random.PCG64([ord(c) for c in name]))


def time(length: float) -> np.ndarray:
    return np.arange(round(length * SR)) / SR


def noise(r: np.random.Generator, length: float) -> np.ndarray:
    return r.standard_normal(round(length * SR))


def decay(t: np.ndarray, to_60db: float, attack: float = 0.0) -> np.ndarray:
    """Falls by 60 dB in that time, after a straight rise."""
    env = np.exp(-6.908 * np.maximum(0, t - attack) / to_60db)
    return env * np.minimum(1, t / attack) if attack else env


def sweep(t: np.ndarray, start: float, end: float, within: float) -> np.ndarray:
    """The sine of a pitch that falls from `start` to `end` Hz, most of it `within` a time."""
    fall = (start - end) * within * (1 - np.exp(-t / within))
    return np.sin(TAU * (end * t + fall))


# ---- filters: analog ones, by their response, so they ring after a sound and not before it
def shape(x: np.ndarray, *responses) -> np.ndarray:
    """Through filters, each a function of s = j * Hz."""
    n = 1 << int(np.ceil(np.log2(len(x) + SR // 10)))
    s = 1j * np.fft.rfftfreq(n, 1 / SR)
    h = np.ones_like(s)
    for response in responses:
        h = h * response(s)
    return np.fft.irfft(np.fft.rfft(x, n) * h, n)[:len(x)]


def low(hz: float, q: float = 0.707):
    return lambda s: 1 / ((s / hz) ** 2 + s / hz / q + 1)


def high(hz: float, q: float = 0.707):
    return lambda s: (s / hz) ** 2 / ((s / hz) ** 2 + s / hz / q + 1)


def band(hz: float, q: float = 1.0):
    return lambda s: (s / hz / q) / ((s / hz) ** 2 + s / hz / q + 1)


def bell(hz: float, db: float, q: float = 1.0):
    a = 10 ** (db / 40)
    return lambda s: ((s / hz) ** 2 + s / hz * a / q + 1) / ((s / hz) ** 2 + s / hz / a / q + 1)


def sweep_low(x: np.ndarray, cutoff: np.ndarray, q: float = 0.707, steps: int = 9) -> np.ndarray:
    """A low-pass whose cutoff moves: a blend of still ones."""
    at = np.log2(cutoff)
    marks = np.linspace(at.min(), at.max(), steps) if np.ptp(at) > 1e-6 else at[:1]
    where = np.interp(at, marks, np.arange(len(marks)))
    out = np.zeros_like(x)
    for i, mark in enumerate(marks):
        weight = np.maximum(0, 1 - np.abs(where - i))
        if weight.any():
            out += shape(x, low(2 ** mark, q)) * weight
    return out


# ---- dirt
def drive(x: np.ndarray, amount: float) -> np.ndarray:
    """Tape or a hot input: rounds what is loud. `amount` times over is where it starts."""
    peak = np.abs(x).max() or 1.0
    return np.tanh(x / peak * amount) / np.tanh(amount) * peak


def crunch(x: np.ndarray, rate: float = 26040, bits: int = 12) -> np.ndarray:
    """An old sampler: a low rate with nothing done about the aliases, and few bits."""
    peak = np.abs(x).max() or 1.0
    held = np.floor(np.arange(len(x)) * rate / SR) * SR / rate
    steps = 2 ** (bits - 1)
    return np.round(np.interp(held, np.arange(len(x)), x) / peak * steps) / steps * peak


def room(x: np.ndarray, r: np.random.Generator, length: float, amount: float, tone: float = 3500) -> np.ndarray:
    """A small room around it."""
    t = time(length)
    tail = shape(noise(r, length) * decay(t, length) * (t > 0.004), low(tone), high(180))
    tail *= amount / np.sqrt((tail ** 2).sum())
    n = len(x) + len(tail)
    wet = np.fft.irfft(np.fft.rfft(x, n) * np.fft.rfft(tail, n), n)
    return np.pad(x, (0, len(tail))) + wet


# ---- held sounds
def cycle(length: float, partials, wobble=None) -> np.ndarray:
    """A sound that can repeat without a seam. `partials`: (Hz, level, phase); each is moved to
    the nearest pitch that fits the length a whole number of times. `wobble(t)` bends all by so
    many octaves, and must itself fit."""
    t = time(length)
    bend = 0.0
    if wobble is not None:
        by = 2 ** wobble(t) - 1
        by -= by.mean()
        bend = np.concatenate([[0], np.cumsum(by)[:-1]]) / SR
    out = np.zeros(len(t))
    for hz, level, phase in partials:
        if hz < SR * 0.42 and level > 1e-5:
            out += level * np.sin(TAU * round(hz * length) / length * (t + bend) + phase)
    return out


def rolled(x: np.ndarray, *responses) -> np.ndarray:
    """`shape` for something that repeats: the filters ring over the seam."""
    s = 1j * np.fft.rfftfreq(len(x), 1 / SR)
    h = np.ones_like(s)
    for response in responses:
        h = h * response(s)
    return np.fft.irfft(np.fft.rfft(x) * h, len(x))


def hz(key: float) -> float:
    return 440 * 2 ** ((key - 69) / 12)


# ---- levels
def loudness(x: np.ndarray, window: float = 0.3) -> float:
    """The RMS of the loudest stretch, with the lows counted less, as the ear does."""
    y = shape(np.pad(x, (0, max(0, round(window * SR) - len(x)))), high(90), bell(3000, 4, 0.5)) ** 2
    n = round(window * SR)
    total = np.concatenate([[0], np.cumsum(y)])
    return float(np.sqrt((total[n:] - total[:-n]).max() / n))


def levelled(x: np.ndarray, db: float, window: float = 0.3) -> np.ndarray:
    """Brought to a loudness."""
    return fitted(x * 10 ** (db / 20) / max(loudness(x, window), 1e-9))


def fitted(x: np.ndarray, knee: float = 0.6) -> np.ndarray:
    """With its peaks rounded where they would not fit: up to 5 dB of that sounds like a
    louder hit. The rest it is turned down."""
    x = x * min(1.0, 1.75 / max(np.abs(x).max(), 1e-9))
    over = np.maximum(np.abs(x) - knee, 0)
    return np.where(over > 0, np.sign(x) * (knee + (0.98 - knee) * np.tanh(over / (0.98 - knee))), x)


def trimmed(x: np.ndarray, floor_db: float = -66) -> np.ndarray:
    """Without what can no longer be heard, and let down gently where it was cut."""
    loud = np.nonzero(np.abs(x) > np.abs(x).max() * 10 ** (floor_db / 20))[0]
    x = x[:min(len(x), int(loud[-1]) + 64)].copy() if len(loud) else x[:64].copy()
    n = min(round(len(x) * 0.15), round(0.2 * SR))
    x[len(x) - n:] *= np.linspace(1, 0, n) ** 2
    return x
