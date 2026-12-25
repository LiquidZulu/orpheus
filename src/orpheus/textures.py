"""Deterministic ambient texture synthesis (vinyl, tape, rain).

Generated directly in numpy from seeded PCG64 streams: same seed, same
noise, every time, on every machine. Each texture is a seamless loop, so
one short render serves a song of any length, read from anywhere.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from . import rng as orng
from .constants import SR

LOOP = 1 << 21  # frames, about 48 s; a power of two keeps the FFTs fast


def _gen(seed_labels: tuple, name: str) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(orng.seed_int(*seed_labels, "texture", name)))


def _noise(g: np.random.Generator, lo_hz: float, hi_hz: float,
           tilt: float) -> np.ndarray:
    """Peak-normalized noise in a band with soft edges; tilt<0 darkens
    (1/f-style). Shaped by FFT, which makes it wrap around without a seam."""
    x = g.standard_normal((LOOP, 2), dtype=np.float32)
    freqs = np.fft.rfftfreq(LOOP, 1.0 / SR)
    gain = 1.0 / (1.0 + np.exp(-(freqs - lo_hz) / (lo_hz * 0.25 + 1.0)))
    gain *= 1.0 / (1.0 + np.exp((freqs - hi_hz) / (hi_hz * 0.25 + 1.0)))
    with np.errstate(divide="ignore"):
        gain *= np.where(freqs > 20.0, (freqs / 1000.0) ** tilt, 0.0)
    out = np.fft.irfft(np.fft.rfft(x, axis=0) * gain[:, None].astype(np.float32),
                       n=LOOP, axis=0)
    return out / np.max(np.abs(out))


def _scatter(kernel: np.ndarray, at: np.ndarray, amps: np.ndarray) -> np.ndarray:
    """Copies of a mono `kernel` at frames `at`, with (left, right) `amps`,
    wrapping around the loop's end."""
    out = np.zeros((LOOP + len(kernel), 2), dtype=np.float32)
    for p, a in zip(at, amps):
        out[p:p + len(kernel)] += kernel[:, None] * a
    out[:len(kernel)] += out[LOOP:]
    return out[:LOOP]


def vinyl(g: np.random.Generator) -> np.ndarray:
    hiss = _noise(g, 200, 4200, tilt=-0.8)
    n = int(LOOP / SR * 7)
    amps = g.uniform(0.15, 1.0, (n, 1)) ** 2 * g.uniform(0.3, 1.0, (n, 2))
    t = np.arange(220)
    pop = np.exp(-t / 30.0) * np.cos(t * 0.9)
    return hiss * 0.3 + _scatter(pop, g.integers(0, LOOP, n), amps) * 0.8


def tape(g: np.random.Generator) -> np.ndarray:
    return _noise(g, 80, 5500, tilt=-1.0)


def rain(g: np.random.Generator) -> np.ndarray:
    bed = _noise(g, 500, 4500, tilt=-0.4)
    # slow swells so it breathes: whole ones, for the loop
    phase = 2 * np.pi * 2 * np.arange(LOOP) / LOOP + g.uniform(0, 6.28)
    bed *= (0.75 + 0.25 * np.sin(phase)).astype(np.float32)[:, None]
    n = int(LOOP / SR * 25)
    side = g.integers(0, 2, n)
    amps = g.uniform(0.05, 0.5, (n, 1)) ** 2 * np.stack([side == 0, side == 1], axis=1)
    t = np.arange(140)
    drop = np.exp(-t / 18.0) * np.sin(t * 0.6)
    return bed * 0.8 + _scatter(drop, g.integers(0, LOOP, n), amps)


TEXTURES = {"vinyl": vinyl, "tape": tape, "rain": rain}


def write_loop(kind: str, labels: tuple, path: Path) -> None:
    """Render a texture as raw interleaved f32 stereo with an RMS of 1, so a
    gain on it is a level."""
    x = TEXTURES[kind](_gen(labels, kind))
    x = x / np.sqrt(np.mean(np.square(x, dtype=np.float64)))
    x.astype("<f4").tofile(path)
