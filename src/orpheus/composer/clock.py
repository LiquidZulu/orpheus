"""When each beat falls: evenly, unless the tempo is automated."""

from __future__ import annotations

from bisect import bisect_right

from .. import rng
from ..automation import STEP, Automation, Curve
from ..constants import SR
from ..midi import Note

BEATS_PER_BAR = 4


class Clock:
    """`bpm` is the tempo, or the average of one that moves."""

    def __init__(self, bpm: float, bars: int, moving: Curve | None = None):
        self.bpm, self.bars = bpm, bars
        self.moves = moving is not None
        self.key = f"{bpm}/{moving.key if moving else ''}"  # for cache keys
        if moving is not None:
            # beats gone by at each of the curve's samples
            self._beats = [0.0]
            for a, b in zip(moving.samples, moving.samples[1:]):
                self._beats.append(self._beats[-1] + (a + b) / 2 / 60 * STEP / SR)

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
    return max(4, round(beats / BEATS_PER_BAR / 4.0) * 4)
