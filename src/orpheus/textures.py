"""Deterministic ambient texture synthesis (vinyl, tape, rain).

Generated directly in numpy from seeded PCG64 streams: same seed, same
noise, every time, on every machine.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import rng as orng
from .constants import SR


def _gen(seed_labels: tuple, name: str) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(orng.seed_int(*seed_labels, "texture", name)))


def _fast_length(n: int) -> int:
    """The next length >= n with no prime factor above 5: an FFT of an
    unlucky length takes several times longer."""
    best = 1 << n.bit_length()
    five = 1
    while five < best:
        three = five
        while three < best:
            m = three
            while m < n:
                m *= 2
            best = min(best, m)
            three *= 3
        five *= 5
    return best


def _shape_spectrum(x: np.ndarray, lo_hz: float, hi_hz: float,
                    tilt: float = 0.0) -> np.ndarray:
    """FFT band-shaping with soft edges; tilt<0 darkens (1/f-style)."""
    n = _fast_length(x.shape[0])
    freqs = np.fft.rfftfreq(n, 1.0 / SR)
    gain = np.ones_like(freqs)
    gain *= 1.0 / (1.0 + np.exp(-(freqs - lo_hz) / (lo_hz * 0.25 + 1.0)))
    gain *= 1.0 / (1.0 + np.exp((freqs - hi_hz) / (hi_hz * 0.25 + 1.0)))
    if tilt != 0.0:
        with np.errstate(divide="ignore"):
            gain *= np.where(freqs > 20.0, (freqs / 1000.0) ** tilt, 0.0)
    gain = gain.astype(np.float32)

    def shape(channel: np.ndarray) -> np.ndarray:
        return np.fft.irfft(np.fft.rfft(channel, n=n) * gain, n=n)[:len(channel)]

    with ThreadPoolExecutor(2) as pool:  # numpy's FFT releases the GIL
        out = np.stack(list(pool.map(shape, x.T.copy())), axis=1)
    peak = float(np.max(np.abs(out))) or 1.0
    return out / peak


def vinyl(length: int, labels: tuple) -> np.ndarray:
    g = _gen(labels, "vinyl")
    hiss = g.standard_normal((length, 2)).astype(np.float32)
    hiss = _shape_spectrum(hiss, 200, 4200, tilt=-0.8) * 0.3
    crackle = np.zeros((length, 2), dtype=np.float32)
    n_pops = max(4, int(length / SR * 7))
    pos = g.integers(0, max(1, length - 400), n_pops)
    amp = g.uniform(0.15, 1.0, n_pops) ** 2
    side = g.uniform(0.3, 1.0, (n_pops, 2))
    kernel = (np.exp(-np.arange(220) / 30.0)
              * np.cos(np.arange(220) * 0.9)).astype(np.float32)
    for p, a, s in zip(pos, amp, side):
        seg = min(220, length - int(p))
        crackle[int(p):int(p) + seg] += (a * kernel[:seg])[:, None] * s
    return hiss + crackle * 0.8


def tape(length: int, labels: tuple) -> np.ndarray:
    g = _gen(labels, "tape")
    x = g.standard_normal((length, 2)).astype(np.float32)
    return _shape_spectrum(x, 80, 5500, tilt=-1.0)


def rain(length: int, labels: tuple) -> np.ndarray:
    g = _gen(labels, "rain")
    bed = g.standard_normal((length, 2)).astype(np.float32)
    bed = _shape_spectrum(bed, 500, 4500, tilt=-0.4)
    # slow swells so it breathes
    t = np.arange(length, dtype=np.float32) / SR
    lfo = 0.75 + 0.25 * np.sin(2 * np.pi * 0.05 * t + float(g.uniform(0, 6.28)))
    drops = np.zeros((length, 2), dtype=np.float32)
    n_drops = int(length / SR * 25)
    if n_drops:
        pos = g.integers(0, max(1, length - 300), n_drops)
        amp = g.uniform(0.05, 0.5, n_drops) ** 2
        kernel = (np.exp(-np.arange(140) / 18.0)
                  * np.sin(np.arange(140) * 0.6)).astype(np.float32)
        ch = g.integers(0, 2, n_drops)
        for p, a, c in zip(pos, amp, ch):
            seg = min(140, length - int(p))
            drops[int(p):int(p) + seg, c] += a * kernel[:seg]
    return bed * lfo[:, None] * 0.8 + drops


TEXTURES = {"vinyl": vinyl, "tape": tape, "rain": rain}


def write_texture(kind: str, length: int, labels: tuple, path: Path) -> None:
    """Render a texture to raw interleaved little-endian float32 stereo."""
    TEXTURES[kind](length, labels).astype("<f4").tofile(path)
