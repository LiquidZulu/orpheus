"""Pad, chords, bass and arp generators."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .. import rng, theory
from ..midi import Note

BEATS_PER_BAR = 4


@dataclass
class Ctx:
    spec: dict
    bars: int
    sections: list
    timeline: list
    root_pc: int
    mode: str
    swing: float
    energy: float
    base_labels: tuple
    chord_at: Callable
    energy_at: Callable
    swing_time: Callable


def _active(ctx: Ctx, pname: str, bar: int) -> bool:
    part = ctx.spec["parts"][pname]
    return ctx.energy_at(bar) >= float(part.get("activation", 0.0))


def _vel(ctx: Ctx, pname: str, bar: int) -> int:
    part = ctx.spec["parts"][pname]
    base = float(part.get("velocity", 64))
    scale = 0.78 + 0.22 * ctx.energy_at(bar)
    return min(127, max(1, round(base * scale)))


def gen_pad(ctx: Ctx) -> list[Note]:
    """Sustained chord bed, one voicing per chord slot."""
    part = ctx.spec["parts"]["pad"]
    octave = int(part.get("octave", 3))
    notes: list[Note] = []
    prev: list[int] | None = None
    for idx, (start_bar, chord) in enumerate(ctx.timeline):
        end_bar = (ctx.timeline[idx + 1][0]
                   if idx + 1 < len(ctx.timeline) else ctx.bars)
        if not _active(ctx, "pad", start_bar):
            prev = None
            continue
        voiced = theory.voice_chord(chord, octave, "open", prev)
        prev = voiced
        start = start_bar * BEATS_PER_BAR
        dur = (end_bar - start_bar) * BEATS_PER_BAR
        v = _vel(ctx, "pad", start_bar)
        for p in voiced:
            notes.append(Note(start, dur - 0.05, p, v))
    return notes


def gen_chords(ctx: Ctx) -> list[Note]:
    part = ctx.spec["parts"]["chords"]
    pattern = str(part.get("pattern", "sustained"))
    octave = int(part.get("octave", 4))
    voicing = str(ctx.spec["harmony"].get("voicing", "close"))
    r = rng.stream(*ctx.base_labels, "chords")
    notes: list[Note] = []
    prev: list[int] | None = None

    for idx, (start_bar, chord) in enumerate(ctx.timeline):
        end_bar = (ctx.timeline[idx + 1][0]
                   if idx + 1 < len(ctx.timeline) else ctx.bars)
        if not _active(ctx, "chords", start_bar):
            prev = None
            continue
        voiced = theory.voice_chord(chord, octave, voicing, prev)
        prev = voiced
        v = _vel(ctx, "chords", start_bar)
        s0 = start_bar * BEATS_PER_BAR
        span = (end_bar - start_bar) * BEATS_PER_BAR

        if pattern == "sustained":
            for p in voiced:
                notes.append(Note(s0, span - 0.1, p, v))
        elif pattern == "stabs":
            # push on the and-of-2 and and-of-4, classic comp
            for bar in range(start_bar, end_bar):
                for off in (1.5, 3.5):
                    if r.random() < 0.85:
                        t = ctx.swing_time(bar * BEATS_PER_BAR + off)
                        for p in voiced:
                            notes.append(Note(t, 0.6, p, v))
        elif pattern == "pulse":
            for bar in range(start_bar, end_bar):
                for off in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5):
                    t = ctx.swing_time(bar * BEATS_PER_BAR + off)
                    vv = v if off in (0.0, 2.0) else round(v * 0.82)
                    for p in voiced:
                        notes.append(Note(t, 0.42, p, vv))
        elif pattern == "arpeggio":
            seq = voiced + voiced[-2:0:-1] if len(voiced) > 2 else voiced
            k = 0
            t = s0
            while t < s0 + span - 0.01:
                tt = ctx.swing_time(t)
                notes.append(Note(tt, 0.55, seq[k % len(seq)], round(v * 0.9)))
                k += 1
                t += 0.5
        elif pattern == "strum":
            for bar in range(start_bar, end_bar):
                t = bar * BEATS_PER_BAR
                for i, p in enumerate(voiced):
                    notes.append(Note(t + i * 0.035, BEATS_PER_BAR - 0.2, p, v))
        else:  # unknown pattern -> sustained
            for p in voiced:
                notes.append(Note(s0, span - 0.1, p, v))
    return notes


def gen_bass(ctx: Ctx) -> list[Note]:
    part = ctx.spec["parts"]["bass"]
    pattern = str(part.get("pattern", "root"))
    octave = int(part.get("octave", 2))
    r = rng.stream(*ctx.base_labels, "bass")
    scale = theory.scale_pitches(ctx.root_pc, ctx.mode, 24, 60)
    notes: list[Note] = []

    def root_pitch(chord: theory.Chord) -> int:
        return 12 * (octave + 1) + chord.root_pc

    for idx, (start_bar, chord) in enumerate(ctx.timeline):
        end_bar = (ctx.timeline[idx + 1][0]
                   if idx + 1 < len(ctx.timeline) else ctx.bars)
        if not _active(ctx, "bass", start_bar):
            continue
        nxt = (ctx.timeline[idx + 1][1]
               if idx + 1 < len(ctx.timeline) else chord)
        root = root_pitch(chord)
        fifth = root + (chord.intervals[2] if len(chord.intervals) > 2 else 7)
        v = _vel(ctx, "bass", start_bar)

        for bar in range(start_bar, end_bar):
            b0 = bar * BEATS_PER_BAR
            if pattern == "root":
                notes.append(Note(b0, BEATS_PER_BAR - 0.1, root, v))
            elif pattern == "root_fifth":
                notes.append(Note(b0, 1.9, root, v))
                notes.append(Note(b0 + 2, 1.9, fifth, round(v * 0.9)))
            elif pattern == "pulse":
                for off in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5):
                    p = root if off not in (3.0, 3.5) else (
                        root if r.random() < 0.6 else fifth)
                    t = ctx.swing_time(b0 + off)
                    vv = v if off in (0.0, 2.0) else round(v * 0.85)
                    notes.append(Note(t, 0.45, p, vv))
            elif pattern == "walk":
                target = root_pitch(nxt) if bar == end_bar - 1 else root
                steps = [root]
                cur = root
                for _ in range(2):
                    choices = [s for s in scale if abs(s - cur) <= 4 and s != cur]
                    cur = r.choice(choices) if choices else cur
                    steps.append(cur)
                approach = target + (1 if target < cur else -1)
                steps.append(approach if r.random() < 0.5 and bar == end_bar - 1
                             else (r.choice([root, fifth])))
                for i, p in enumerate(steps):
                    notes.append(Note(b0 + i, 0.95, p, round(v * (1 if i == 0 else 0.88))))
            elif pattern == "arp":
                seq = [root, fifth, root + 12, fifth]
                for i, p in enumerate(seq):
                    t = ctx.swing_time(b0 + i)
                    notes.append(Note(t, 0.9, p, round(v * (1 if i == 0 else 0.85))))
            else:
                notes.append(Note(b0, BEATS_PER_BAR - 0.1, root, v))
    return notes


def gen_arp(ctx: Ctx) -> list[Note]:
    part = ctx.spec["parts"]["arp"]
    octave = int(part.get("octave", 5))
    span = int(part.get("span", 12))
    rate = 0.5 if str(part.get("rate", "8th")) == "8th" else 0.25
    pattern = str(part.get("pattern", "updown"))
    r = rng.stream(*ctx.base_labels, "arp")
    notes: list[Note] = []

    for idx, (start_bar, chord) in enumerate(ctx.timeline):
        end_bar = (ctx.timeline[idx + 1][0]
                   if idx + 1 < len(ctx.timeline) else ctx.bars)
        if not _active(ctx, "arp", start_bar):
            continue
        base = 12 * (octave + 1) + chord.root_pc
        pool = sorted({base + i + o for i in chord.intervals[:4]
                       for o in (0, 12) if i + o <= span})
        if pattern == "down":
            seq = list(reversed(pool))
        elif pattern == "updown":
            seq = pool + pool[-2:0:-1]
        elif pattern == "random":
            seq = pool
        else:
            seq = pool
        v = _vel(ctx, "arp", start_bar)
        t = start_bar * BEATS_PER_BAR
        k = 0
        end_t = end_bar * BEATS_PER_BAR
        while t < end_t - 0.01:
            p = (r.choice(seq) if pattern == "random"
                 else seq[k % len(seq)])
            tt = ctx.swing_time(t)
            vv = round(v * (1.0 if (t % 1) == 0 else 0.84))
            notes.append(Note(tt, rate * 0.9, p, vv))
            t += rate
            k += 1
    return notes
