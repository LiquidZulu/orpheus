"""Motif-based melody generator.

A short motif is composed once, then developed across the piece:
repeated, transposed to follow the harmony, rhythmically varied, or
rested. Strong beats gravitate to chord tones; phrase ends land long.
This is what makes output sound composed rather than random.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import rng, schema, theory
from ..midi import Note
from .parts import BEATS_PER_BAR, Ctx, _active, _vel


def _rhythm(r, density: float, bars: int) -> list[tuple[float, float]]:
    """Onsets+durations (in beats) for a motif of `bars` bars."""
    grid = 0.5 if density < 0.75 else 0.25
    positions = []
    t = 0.0
    total = bars * BEATS_PER_BAR
    while t < total:
        strong = (t % 2.0) == 0.0
        w = density * (1.35 if strong else 0.8)
        if (t % 1.0) not in (0.0, 0.5):
            w *= 0.55
        if r.random() < min(0.95, w):
            positions.append(t)
        t += grid
    if len(positions) < 2:
        positions = [0.0, 2.0]
    out = []
    for i, p in enumerate(positions):
        nxt = positions[i + 1] if i + 1 < len(positions) else total
        out.append((p, min(nxt - p, 2.0) * 0.92))
    return out


def _nearest(pool: list[int], pitch: int) -> int:
    return min(pool, key=lambda p: (abs(p - pitch), p))


def _motif_pitches(r, ctx: Ctx, rhythm, start_bar: int, how: How) -> list[int]:
    lo, hi, chromatic = how.lo, how.hi, how.chromatic
    scale = theory.scale_pitches(ctx.root_pc, how.mode, lo, hi)
    cur = _nearest(scale, (lo + hi) // 2)
    out = []
    for onset, _ in rhythm:
        bar = start_bar + int(onset // BEATS_PER_BAR)
        chord = ctx.chord_at(bar)
        chord_pool = [p for p in scale if p % 12 in chord.tones_pc()] or scale
        strong = (onset % 2.0) == 0.0
        roll = r.random()
        if strong and roll < 0.75:
            cur = _nearest(chord_pool, cur + r.choice([-2, -1, 0, 1, 2]))
        elif roll < 0.15:
            cur = _nearest(chord_pool, cur + r.choice([-7, -5, 5, 7]))  # leap
        elif roll < 0.15 + chromatic:
            cur = min(hi, max(lo, cur + r.choice([-1, 1])))  # chromatic slip
        else:
            idx = scale.index(_nearest(scale, cur))
            idx = min(len(scale) - 1, max(0, idx + r.choice([-2, -1, -1, 1, 1, 2])))
            cur = scale[idx]
        out.append(cur)
    return out


@dataclass(frozen=True)
class How:
    """What a motif is made by."""
    density: float
    bars: int
    lo: int
    hi: int
    mode: str
    chromatic: float


def _how(ctx: Ctx, bar: int) -> How:
    """The settings as they are by a bar."""
    derived = ctx.spec["_derived"]
    energy = ctx.at("energy", bar, derived["energy"])
    tension = ctx.at("tension", bar, derived["tension"])
    density = min(1.0, ctx.part("melody", "density", bar, 0.5) * schema.density_scale(energy))
    chromatic = schema.chromatic(tension)
    # in steps while they move, or no motif would ever come back
    if bar and density != _how(ctx, 0).density:
        density = round(density * 20) / 20
    octave, span = (ctx.whole("melody", k, bar, d) for k, d in (("octave", 5), ("range", 14)))
    center = 12 * (octave + 1) + ctx.root_pc
    return How(density, max(1, min(4, ctx.whole("melody", "motif_bars", bar, 2))),
               center - span // 2, center + (span + 1) // 2, ctx.mode_at(bar), chromatic)


def gen_melody(ctx: Ctx) -> list[Note]:
    r = rng.stream(*ctx.base_labels, "melody")
    home = _how(ctx, 0)
    if not theory.scale_pitches(ctx.root_pc, home.mode, home.lo, home.hi):
        return []

    rhythm = _rhythm(r, home.density, home.bars)
    pitches = _motif_pitches(r, ctx, rhythm, 0, home)
    # contrasting sections (letters B, C, ...) get their own motif, drawn
    # from a separate stream so the home motif never changes because of them.
    # Settings that move make the same motif over from the same draws, so it
    # stays recognizable.
    motifs = {("A", home): (rhythm, pitches)}
    first_bars = {"A": 0}

    def motif_for(bar: int, how: How):
        sec = ctx.section_at(bar) if ctx.section_at else None
        letter = sec.letter if sec is not None else "A"
        start = first_bars.setdefault(letter, bar)
        if (letter, how) not in motifs:
            own = () if letter == "A" else ("motif", letter)
            rl = rng.stream(*ctx.base_labels, "melody", *own)
            rh = _rhythm(rl, min(1.0, how.density * (1.15 if own else 1)), how.bars)
            motifs[letter, how] = (rh, _motif_pitches(rl, ctx, rh, start, how))
        return motifs[letter, how]

    notes: list[Note] = []
    slot = 0
    bar = 0
    first_active = True
    while bar < ctx.bars - 1:  # leave the final bar for the resolution note
        how = _how(ctx, bar)
        slot_bars = min(how.bars, ctx.bars - 1 - bar)
        if not _active(ctx, "melody", bar) or (
                not first_active and r.random() < ctx.part("melody", "rest", bar, 0.3)):
            r.random()  # keep stream advancement stable-ish across choices
            bar += slot_bars
            slot += 1
            continue
        first_active = False

        variation = ctx.part("melody", "variation", bar, 0.4)
        this_rhythm, base_pitches = motif_for(bar, how)
        this_pitches = list(base_pitches)
        roll = r.random()
        if roll < variation * 0.5:
            # rhythmic variation: drop or echo a note
            if len(this_rhythm) > 2 and r.random() < 0.5:
                k = r.randrange(1, len(this_rhythm))
                this_rhythm = this_rhythm[:k] + this_rhythm[k + 1:]
                this_pitches = this_pitches[:k] + this_pitches[k + 1:]
            else:
                this_pitches = _motif_pitches(r, ctx, this_rhythm, bar, how)
        elif roll < variation:
            # contour transposition: shift into the current chord
            chord = ctx.chord_at(bar)
            scale = theory.scale_pitches(ctx.root_pc, how.mode, how.lo, how.hi)
            pool = [p for p in scale if p % 12 in chord.tones_pc()] or scale
            shift = _nearest(pool, this_pitches[0]) - this_pitches[0]
            this_pitches = [_nearest(scale, p + shift) for p in this_pitches]

        v = _vel(ctx, "melody", bar)
        limit = slot_bars * BEATS_PER_BAR
        for (onset, dur), pitch in zip(this_rhythm, this_pitches):
            if onset >= limit - 0.01:
                continue
            t = ctx.swing_time(bar * BEATS_PER_BAR + onset)
            vv = v if (onset % 2.0) == 0.0 else round(v * 0.88)
            notes.append(Note(t, min(dur, limit - onset), pitch, vv))
        bar += slot_bars
        slot += 1

    # resolution: a long tonic (or fifth) note over the final bar
    if notes and _active(ctx, "melody", max(0, ctx.bars - 4)):
        end = _how(ctx, ctx.bars - 1)
        scale = theory.scale_pitches(ctx.root_pc, end.mode, end.lo, end.hi)
        tonic_pool = [p for p in scale if p % 12 in
                      (ctx.root_pc, (ctx.root_pc + 7) % 12)] or scale
        last_pitch = notes[-1].pitch
        pitch = _nearest(tonic_pool, last_pitch)
        notes.append(Note((ctx.bars - 1) * BEATS_PER_BAR, BEATS_PER_BAR * 0.95,
                          pitch, round(_vel(ctx, "melody", ctx.bars - 1) * 0.9)))
    return notes
