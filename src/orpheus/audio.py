"""WAV I/O and numpy DSP: mixdown, pump, saturation, wow, loudness."""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np

from .constants import SR


def read_wav(path) -> np.ndarray:
    """Read a PCM wav as float32 stereo (n, 2) in [-1, 1]."""
    with wave.open(str(path), "rb") as w:
        ch, width, sr = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if width == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        i = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8)
             | (b[:, 2].astype(np.int32) << 16))
        i = np.where(i >= 1 << 23, i - (1 << 24), i)
        x = i.astype(np.float32) / float(1 << 23)
    elif width == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / float(1 << 31)
    else:
        raise ValueError(f"{path}: unsupported sample width {width}")
    x = x.reshape(-1, ch)
    if ch == 1:
        x = np.repeat(x, 2, axis=1)
    elif ch > 2:
        x = x[:, :2]
    if sr != SR:
        # linear resample (only hit if a user drops odd-rate assets in)
        n = int(round(x.shape[0] * SR / sr))
        t = np.linspace(0, x.shape[0] - 1, n)
        x = np.stack([np.interp(t, np.arange(x.shape[0]), x[:, c])
                      for c in range(2)], axis=1).astype(np.float32)
    return np.ascontiguousarray(x)


def write_wav(path, x: np.ndarray, width: int = 3) -> None:
    """Write float stereo (n, 2) as 16- or 24-bit PCM wav."""
    x = np.clip(x, -1.0, 1.0)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(width)
        w.setframerate(SR)
        if width == 2:
            w.writeframes((x * 32767.0).astype("<i2").tobytes())
        else:
            i = (x * float((1 << 23) - 1)).astype("<i4")
            w.writeframes(i.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())


def active_rms(x: np.ndarray, window_s: float = 0.5, floor_db: float = 30.0) -> float:
    """RMS over the windows where the stem is actually playing (within
    `floor_db` of its loudest window), so long rests don't skew the level."""
    mono = x.mean(axis=1) if x.ndim == 2 else x
    w = max(1, int(window_s * SR))
    n = len(mono) // w * w
    if n == 0:
        return 0.0
    r = np.sqrt(np.mean(np.square(mono[:n].reshape(-1, w), dtype=np.float64), axis=1))
    top = float(r.max())
    if top <= 0.0:
        return 0.0
    act = r[r >= top * 10 ** (-floor_db / 20)]
    return float(np.sqrt(np.mean(np.square(act))))


def match_level_gain(x: np.ndarray, reference: np.ndarray) -> float:
    """Gain that brings `x` to the active loudness of `reference`, limited so
    the result never clips (peak <= -1 dBFS). 1.0 if either is silent."""
    lx, lr = active_rms(x), active_rms(reference)
    if lx <= 1e-9 or lr <= 1e-9:
        return 1.0
    g = lr / lx
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > 0.0:
        g = min(g, 0.891 / peak)
    return g


def mix(stems: list[tuple[np.ndarray, float]], length: int) -> np.ndarray:
    out = np.zeros((length, 2), dtype=np.float32)
    for x, gain in stems:
        n = min(length, x.shape[0])
        out[:n] += x[:n] * gain
    return out


def pump_envelope(length: int, bpm: float, depth: float) -> np.ndarray:
    """Sidechain-style duck at every beat; depth 0..1."""
    beat_len = 60.0 / bpm
    t = np.arange(length, dtype=np.float32) / SR
    phase = (t / beat_len) % 1.0
    env = 1.0 - (0.75 * depth) * np.exp(-phase * beat_len / 0.09)
    return env.astype(np.float32)[:, None]


def saturate(x: np.ndarray, amount: float) -> np.ndarray:
    if amount <= 0:
        return x
    drive = 1.0 + 4.0 * amount
    return (np.tanh(x * drive) / math.tanh(drive)).astype(np.float32)


def wow_flutter(x: np.ndarray, amount: float) -> np.ndarray:
    """Tape-style slow pitch drift via a modulated read position."""
    if amount <= 0:
        return x
    n = x.shape[0]
    t = np.arange(n, dtype=np.float64)
    dev = (amount * SR * (0.0018 * np.sin(2 * np.pi * 0.45 * t / SR)
                          + 0.0005 * np.sin(2 * np.pi * 5.3 * t / SR)))
    pos = np.clip(t + dev, 0, n - 1)
    out = np.stack([np.interp(pos, t, x[:, c]) for c in range(2)], axis=1)
    return out.astype(np.float32)


def fade(x: np.ndarray, fade_in: float = 0.01, fade_out: float = 0.5) -> np.ndarray:
    n = x.shape[0]
    fi = min(n, max(1, int(fade_in * SR)))
    fo = min(n, max(1, int(fade_out * SR)))
    x = x.copy()
    x[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
    x[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
    return x


def normalize(x: np.ndarray, target_rms_db: float = -17.0) -> np.ndarray:
    rms = float(np.sqrt(np.mean(np.square(x)))) if x.size else 0.0
    if rms < 1e-9:
        return x
    gain = (10.0 ** (target_rms_db / 20.0)) / rms
    x = x * gain
    # soft-knee peak protection, then hard ceiling at -1 dBFS
    over = np.abs(x) > 0.92
    x[over] = np.sign(x[over]) * (0.92 + np.tanh((np.abs(x[over]) - 0.92) * 2.0) * 0.07)
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    ceiling = 10.0 ** (-1.0 / 20.0)
    if peak > ceiling:
        x = x * (ceiling / peak)
    return x.astype(np.float32)


def trim_or_pad(x: np.ndarray, seconds: float, tail: float = 1.5) -> np.ndarray:
    """Fit audio to the cue duration, letting up to `tail` seconds of
    reverb ring out past the musical end, faded to silence."""
    want = int(seconds * SR)
    total = min(x.shape[0], want + int(tail * SR))
    if x.shape[0] < total:
        x = np.vstack([x, np.zeros((total - x.shape[0], 2), dtype=np.float32)])
    else:
        x = x[:total]
    if total > want:
        x = x.copy()
        k = total - want
        x[want:] *= np.linspace(1.0, 0.0, k, dtype=np.float32)[:, None]
    return x
