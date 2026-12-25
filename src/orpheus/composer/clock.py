"""When each beat falls: evenly, unless the tempo is automated, or sections have
to end at moments that are no bar of an even one."""

from __future__ import annotations

import math
from bisect import bisect_right

from .. import rng, schema
from ..automation import STEP, TAIL_S, Automation, Curve
from ..constants import SR
from ..midi import Note

BEATS_PER_BAR = 4
HELD_WITHIN_S = 0.05
PHRASE = 4  # bars; where a section can end and still sound finished


class Clock:
    """`bpm` is the tempo, or the average of one that moves."""

    def __init__(self, bpm: float, bars: int, moving: Curve | None = None,
                 sections: list[tuple[int, int]] | None = None):
        """`sections`: (which of the song's, its bars), in order."""
        self.bpm, self.bars = bpm, bars
        self.steady = bpm  # what sections bend away from, if they do
        self.sections = sections or []
        self.moving, self.moves = moving, moving is not None
        self.key = f"{bpm}/{moving.key if moving else ''}"  # for cache keys
        if moving is not None:
            # beats gone by at each of the curve's samples
            self._beats = [0.0]
            for a, b in zip(moving.samples, moving.samples[1:]):
                self._beats.append(self._beats[-1] + (a + b) / 2 / 60 * STEP / SR)

    def tempo(self, seconds: float) -> float:
        return self.moving.at(seconds) if self.moving else self.bpm

    def seconds(self, beat: float) -> float:
        if not self.moves:
            return beat * 60 / self.bpm
        i = min(max(bisect_right(self._beats, beat) - 1, 0), len(self._beats) - 2)
        a, b = self._beats[i], self._beats[i + 1]
        return (i + (beat - a) / (b - a)) * STEP / SR  # past the end, on at the last tempo

    def beat(self, seconds: float) -> float:
        if not self.moves:
            return seconds * self.bpm / 60
        x = seconds * SR / STEP
        i = min(int(x), len(self._beats) - 2)
        a, b = self._beats[i], self._beats[i + 1]
        return a + (b - a) * (x - i)

    def evened(self, note: Note) -> Note:
        """The note in beats of the average tempo, which is what the renderers
        count in."""
        start, end = (self.seconds(b) * self.bpm / 60 for b in (note.start, note.start + note.dur))
        return Note(start, end - start, note.pitch, note.vel)

    def beats(self) -> Curve | None:
        """Beats gone by, as a curve, if the tempo moves."""
        return Curve(self._beats) if self.moves else None


def plan_clock(spec: dict, cue: dict, video_seed: str, automation: Automation) -> Clock:
    """The tempo and how many bars each section has. They end with a whole phrase;
    or, with the `exact_sections` toggle, after exactly their share of the
    seconds, which takes a slightly different tempo in each."""
    entries, duration = schema.sections(spec), float(cue["duration"])
    shares = [s["share"] for s in entries]
    held = None if any(automation.curves.get(f"tempo.{end}") for end in ("min", "max")) else (
        spec["tempo"].get("bpm"))
    exact = spec["toggles"]["exact_sections"]
    bars = [s.get("bars") for s in entries]
    # Rippled: the tempo stays, and so do the bars of each section. Only for as long
    # as they are what the song's length says, or it was set by hand since.
    if held and not exact and all(bars) and abs(
            sum(bars) * BEATS_PER_BAR * 60 / held - duration) < HELD_WITHIN_S:
        return Clock(held, sum(bars), None, list(enumerate(bars)))
    clock = Clock(held, 0) if held and exact else _even_clock(spec, cue, video_seed, automation)
    if exact:
        return _exact(clock, shares, duration)
    clock.sections = [(i, n * PHRASE) for i, n in lay_out(shares, clock.bars // PHRASE)]
    return clock


def lay_out(shares: list[float], units: int) -> list[tuple[int, int]]:
    """(which, how many units) for each, at least one. Every border is rounded by
    itself, so moving one leaves the others where they are. With too few units
    the smallest are left out."""
    kept = _largest(shares, units)
    total, so_far, ends = sum(shares[i] for i in kept), 0.0, [0]
    for k, i in enumerate(kept):
        so_far += shares[i]
        end = math.floor(so_far / total * units + 0.5)
        ends.append(min(max(end, ends[-1] + 1), units - (len(kept) - 1 - k)))
    return [(i, b - a) for i, a, b in zip(kept, ends, ends[1:])]


def _largest(shares: list[float], count: int) -> list[int]:
    order = sorted(range(len(shares)), key=lambda i: (-shares[i], i))
    return sorted(order[:max(1, count)])


def _exact(even: Clock, shares: list[float], duration: float) -> Clock:
    kept = list(range(len(shares)))
    while True:
        total, so_far, ends = sum(shares[i] for i in kept), 0.0, [0.0]
        for i in kept:
            so_far += shares[i]
            ends.append(so_far / total * duration)
        beats = [even.beat(b) - even.beat(a) for a, b in zip(ends, ends[1:])]
        if len(kept) == 1 or min(beats) >= BEATS_PER_BAR / 2:
            break
        kept.remove(min(kept, key=lambda i: (shares[i], -i)))  # too short for a bar
    bars = [max(1, round(b / BEATS_PER_BAR)) for b in beats]
    sections = list(zip(kept, bars))
    faster = [n * BEATS_PER_BAR / b for n, b in zip(bars, beats)]
    if all(abs(f - 1) < 1e-4 for f in faster):
        return Clock(even.bpm, sum(bars), even.moving, sections)  # as even as it was
    samples, k = [], 0
    for i in range(int((duration + TAIL_S) * SR) // STEP + 2):
        t = i * STEP / SR
        while k < len(kept) - 1 and t >= ends[k + 1]:
            k += 1
        samples.append(even.tempo(t) * faster[k])
    clock = Clock(round(sum(bars) * BEATS_PER_BAR * 60 / duration, 3), sum(bars), Curve(samples),
                  sections)
    clock.steady = even.bpm
    return clock


def _even_clock(spec: dict, cue: dict, video_seed: str, automation: Automation) -> Clock:
    """Pick a bar count near the requested duration, then bend the bpm so the
    piece ends exactly on the cue length whenever the genre's tempo range
    allows it. Musical endings that land on the edit point beat fade-outs."""
    jitter = rng.stream(video_seed, cue["id"], cue.get("seed", ""), "tempo").uniform(-3, 3)
    t, energy = spec["tempo"], spec["_derived"]["energy"]
    duration = float(cue["duration"])

    def hint(lo: float, hi: float) -> float:
        hi = max(lo, hi)
        return min(hi, max(lo, lo + (hi - lo) * energy + jitter))

    low, high = (automation.get(f"tempo.{end}", t[end]) for end in ("min", "max"))
    moving = (low.map(hint, high) if isinstance(low, Curve) else
              high.map(lambda hi, lo: hint(lo, hi), low) if isinstance(high, Curve) else None)
    if moving is None:
        bpm_hint = hint(t["min"], t["max"])
        nbars = _bars(duration / 60.0 * bpm_hint)
        bpm_exact = nbars * BEATS_PER_BAR * 60.0 / duration
        if t["min"] * 0.92 <= bpm_exact <= t["max"] * 1.08:
            return Clock(round(bpm_exact, 3), nbars)
        return Clock(round(bpm_hint, 1), nbars)
    beats = Clock(1, 1, moving).beat(duration)
    nbars = _bars(beats)
    bend = nbars * BEATS_PER_BAR / beats
    if not 0.87 <= bend <= 1.15:
        bend = 1.0
    return Clock(round(beats * bend * 60 / duration, 3), nbars, moving.map(lambda bpm: bpm * bend))


def _bars(beats: float) -> int:
    return max(PHRASE, round(beats / BEATS_PER_BAR / PHRASE) * PHRASE)
