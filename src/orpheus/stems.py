"""Stems in sections: about 6 s each, rendered in any order.

A stem is cut where the fewest of its notes are sounding. Each section starts
from silence a little early, so that whatever still rings at the cut is
there, and fades into the next one (native/src/block.rs). A `Track` is a stem
after its own effects, which is what gets mixed.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

from . import automation, backends, effects, kernel, paths, synth
from .automation import Automation, Curve, Setting
from .composer import Clock
from .constants import SR
from .hashing import digest
from .scheduler import Scheduler, Task
from .schema import STRIP

SECTION_S = 6
FADE_FRAMES = 440  # overlap of neighbouring sections (block.rs SECTION_FADE)
MARK_REACH_S = 0.25  # the same where a section of the song begins
CUT_REACH_S = 2  # how far a cut may move to avoid sounding notes

RELEASE_S = 8  # how long a note may ring after its end

FRAME_BYTES = 8  # f32 stereo
AUX_BLOCK = 128  # frames the aux engine renders at a time
AUX_PREROLL_S = 4  # lets a section's envelopes settle; patches ask for more (rings)
AUX_RINGS_S = 60  # the longest that a patch may say it rings (MAX_RING in the renderer)
ACTIVE_DB = 30.0  # quieter windows than this under the loudest count as rests


class SectionedStem:
    """What both kinds share: where the cuts are, and how loud each part of
    the song should be, judging by the notes."""

    def __init__(self, scheduler: Scheduler, stem, bpm: float, frames: int, marks: tuple[int, ...]):
        """`marks`: the frames where sections of the song begin. Stems are cut anew from
        each, so that one that moves is still cut in the same places."""
        self.scheduler, self.stem, self.bpm = scheduler, stem, bpm
        beat = SR * 60 / bpm
        self.notes: list[synth.Note] = [
            (round(n.start * beat), round((n.start + n.dur) * beat),
             n.pitch, min(127, max(1, int(n.vel))))
            for n in stem.notes if 0 <= n.pitch <= 127]
        cuts = [0, *_cuts(tuple(self.notes), frames, marks), frames]
        # [first frame, last frame), each reaching half a fade into its neighbours
        self.spans = [(max(0, a - FADE_FRAMES // 2), b + FADE_FRAMES // 2)
                      for a, b in zip(cuts, cuts[1:])]
        weights = self.loudness_profile(cuts)
        self.busiest = max(range(len(weights)), key=lambda i: (weights[i], -i))
        self._busiest_weight = weights[self.busiest]

    def loudness_profile(self, edges: list[int]) -> list[float]:
        """The energy of the notes starting between each pair of frames, in
        arbitrary units."""
        out = [0.0] * (len(edges) - 1)
        i = 0
        for on, off, _, vel in sorted(self.notes):
            while i < len(out) - 1 and on >= edges[i + 1]:
                i += 1
            out[i] += vel ** 4 * min(off - on, 4 * SR)
        return out

    def folder(self) -> Path:
        return paths.cache_dir() / "stems" / self.key

    def folders(self) -> list[Path]:
        return [self.folder()]

    def overlapping(self, lo: int, hi: int) -> list[int]:
        return [i for i, (a, b) in enumerate(self.spans) if a < hi and b > lo]

    def audio(self, i: int) -> kernel.Section:
        return kernel.Section(self.spans[i][0], self.sections[i].target)


class GmStem(SectionedStem):
    """A stem through fluidsynth."""

    backend = "fluidsynth"
    trim = 1.0

    def __init__(self, scheduler: Scheduler, stem, bpm: float, frames: int, marks: tuple[int, ...],
                 sf2: Path, program: int, knobs: dict):
        super().__init__(scheduler, stem, bpm, frames, marks)
        self._sf2, self.program = sf2, program
        self._generators = synth.generators(knobs)
        self._moving = synth.moving(knobs)
        self.key = digest(paths.ENGINE_VERSION, "gm", json.dumps(self.notes), frames, marks,
                          program, stem.channel, sf2, synth.GAIN,
                          self._generators, *((g, scale, c.key) for g, scale, c in self._moving))
        self.plan()

    def plan(self) -> None:
        folder = self.folder()
        self.sections = [
            self.scheduler.task(folder / f"{i:03d}.f32", self._renderer(a, b))
            for i, (a, b) in enumerate(self.spans)]
        probe = self.sections[self.busiest]
        self.measured = self.scheduler.task(
            folder / "levels",
            lambda tmp: tmp.write_text(json.dumps(
                kernel.levels(self.audio(self.busiest)))), lambda: [probe])
        self._levels: list[float] | None = None

    def _renderer(self, a: int, b: int):
        def make(tmp: Path) -> None:
            heard = [n for n in self.notes if n[0] < b and n[1] > a - RELEASE_S * SR]
            synth.render(self._sf2, heard, a, b - a, self.program,
                         self.stem.channel, self._generators, self._moving, tmp)
        return make

    def levels(self) -> list[float]:
        """The busiest section's mean square, per half second."""
        if self._levels is None:
            self._levels = json.loads(self.measured.target.read_text())
        return self._levels

    def usual_rms(self) -> float:
        """How loud the stem is while it plays: what `drive` works around."""
        return _active_rms(self.levels())

    def expected_energy(self, edges: list[int]) -> list[float]:
        """The stem's energy between each pair of frames: the busiest
        section's, scaled by the notes."""
        if not self._busiest_weight:
            return [0.0] * (len(edges) - 1)
        a, b = self.spans[self.busiest]
        unit = mean(self.levels()) * (b - a) / self._busiest_weight
        return [w * unit for w in self.loudness_profile(edges)]

    def needs(self, lo: int, hi: int) -> list[Task]:
        return [self.measured, *(self.sections[i] for i in self.overlapping(lo, hi))]


class AuxStem(SectionedStem):
    """A stem through its aux patch.

    Its GM fallback is the loudness reference: the aux stem is trimmed to
    match it, so a part's `gain` means the same on both backends and a hot
    patch can't bury the rest of the mix. Both are measured on one section,
    the busiest, so the trim is known as soon as that one is rendered. It is
    always measured with the patch's own settings: turning a knob must be heard
    for what it does, not be levelled out again.
    """

    backend = "aux"

    def __init__(self, scheduler: Scheduler, stem, bpm: float, duration: float,
                 frames: int, marks: tuple[int, ...], patch: Path, gm: GmStem, knobs: dict,
                 skip_silence: bool = True):
        """`skip_silence`: start a section at its first note, if nothing can be
        heard before that. Phases and noise then start elsewhere."""
        super().__init__(scheduler, stem, bpm, frames, marks)
        self._gm, self.program = gm, gm.program
        self._skip_silence = skip_silence
        self._as_written = AuxStem(scheduler, stem, bpm, duration, frames, marks, patch,
                                   gm, {}, skip_silence) if knobs else self
        self._job = backends.build_job(patch.stem, stem.notes, bpm, duration_s=duration,
                                       tail_s=4.0, is_drums=stem.is_drums,
                                       params={k: v for k, v in knobs.items()
                                               if not isinstance(v, Curve)},
                                       curves={k: v.points() for k, v in knobs.items()
                                               if isinstance(v, Curve)})
        self.key = digest(paths.ENGINE_VERSION, "aux", self._job, patch.read_bytes(),
                          backends.renderer().build, gm.key,
                          *(["skips silence"] if skip_silence else []))
        self.expected_energy = gm.expected_energy
        self.usual_rms = gm.usual_rms
        self.plan()

    def plan(self) -> None:
        if self._as_written is self:
            self._gm.plan()
        else:
            self._as_written.plan()
        folder = self.folder()
        self.sections = [
            self.scheduler.task(folder / f"{i:03d}.f32", self._renderer(folder, a, b - a))
            for i, (a, b) in enumerate(self.spans)]
        if self._as_written is not self:
            self.trimmed = self._as_written.trimmed
            self.measured = self._gm.measured
            self._trim = None
            return
        probe = self.sections[self.busiest]

        def measure(tmp: Path) -> None:
            own = kernel.levels(self.audio(self.busiest))
            tmp.write_text(repr(_matching_trim(own, self._gm.levels())))

        self.trimmed = self.scheduler.task(
            folder / "trim", measure, lambda: [probe, self._gm.measured])
        self.measured = self._gm.measured
        self._trim: float | None = None

    def _renderer(self, folder: Path, start: int, frames: int):
        def make(tmp: Path) -> None:
            job = folder / "job.json"
            if not job.exists():
                folder.mkdir(parents=True, exist_ok=True)
                own = tmp.with_suffix(".json")
                own.write_bytes(self._job)
                own.replace(job)
            begin = max(0, start - AUX_PREROLL_S * SR)
            if self._skip_silence:
                begin = max(begin, self._first_heard(start, start + frames))
            first = min(max(start, begin), start + frames)
            if first == start:
                return backends.renderer().render(job, start, frames, start - begin, tmp)
            with open(tmp, "wb") as out:
                out.write(bytes((first - start) * FRAME_BYTES))
                if first == start + frames:
                    return
                sound = tmp.with_suffix(".part")
                try:
                    backends.renderer().render(job, first, start + frames - first, 0, sound)
                    out.write(sound.read_bytes())
                finally:
                    sound.unlink(missing_ok=True)
        return make

    def _first_heard(self, start: int, end: int) -> int:
        """Where the first note begins that may be heard between these frames;
        `end` if there is none."""
        first = min((on for on, off, *_ in self.notes
                     if on < end and off > start - AUX_RINGS_S * SR), default=end)
        # a little early, and where the renderer's own blocks begin
        return end if first == end else max(0, first - 64) // AUX_BLOCK * AUX_BLOCK

    def folders(self) -> list[Path]:
        return [self.folder(), self._as_written.folder(), self._gm.folder()]

    @property
    def trim(self) -> float:
        if self._trim is None:
            self._trim = float(self.trimmed.target.read_text())
        return self._trim

    def needs(self, lo: int, hi: int) -> list[Task]:
        # these first: every block waits for them
        return [self._gm.measured, self.trimmed, *(self.sections[i] for i in self.overlapping(lo, hi))]


@lru_cache(maxsize=256)  # most dials leave the notes alone
def _cuts(notes: tuple[synth.Note, ...], frames: int, marks: tuple[int, ...]) -> tuple[int, ...]:
    """Where to cut a stem: at the marks, and near every 6 s from there, where the fewest notes are
    sounding, just before one starts if possible. A cut through a held aux
    note would crossfade two different phases of it."""
    cuts = []
    spots_at = []
    for a, b in zip((0, *marks), (*marks, frames)):
        spots_at += [(a, int(MARK_REACH_S * SR))] if a else []
        spots_at += [(at, CUT_REACH_S * SR) for at in range(
            a + SECTION_S * SR, b - SECTION_S * SR // 2, SECTION_S * SR)]
    for at, reach in spots_at:
        near = [(a, b) for a, b, *_ in notes if a < at + reach and b > at - reach]
        spots = [at, *(a - FADE_FRAMES for a, _ in near if abs(a - at) < reach)]
        cuts.append(min(set(spots), key=lambda c: (
            sum(a < c + FADE_FRAMES // 2 and b > c - FADE_FRAMES // 2 for a, b in near),
            abs(c - at), c)))
    return tuple(cuts)


def _matching_trim(own: list[float], reference: list[float]) -> float:
    a, b = _active_rms(own), _active_rms(reference)
    return b / a if a > 1e-9 and b > 1e-9 else 1.0


def _active_rms(levels: list[float]) -> float:
    """RMS over the windows where the stem is actually playing."""
    floor = max(levels, default=0.0) * 10 ** (-ACTIVE_DB / 10)
    return math.sqrt(mean([x for x in levels if x >= floor]))


def mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


class Track:
    """A stem with its own effects, ready to mix: in pieces that meet exactly.
    Gain and pump belong to the mix, so changing them leaves this alone."""

    def __init__(self, stem: GmStem | AuxStem, strip: dict, chain: list[dict],
                 stems: dict[str, GmStem | AuxStem], curves: Automation, clock: Clock,
                 frames: int, end: int, piece_s: int):
        """`stems`: all of the song's by name, for the effects that listen to
        another one. They hear it dry, or two could wait for each other."""
        self.source = stem
        self.name, self.part, self.role = stem.stem.name, stem.stem.part, stem.stem.role
        path = f"parts.{self.part}"
        reverb = self._reverb = curves.get(f"{path}.reverb", stem.stem.reverb)
        self._frames = frames
        self._size = piece_s * SR
        self._eq = curves.eq(f"{path}.strip.eq", strip["eq"])
        # those that do something
        self._strip = {k: v for k, v in curves.over(f"{path}.strip", strip).items()
                       if k in STRIP and v != STRIP[k][0]}
        # enough for the filters and the reverb to settle
        most = automation.highest(reverb)
        after = int(SR * reverb_s(most * 70, 40 + most * 50))
        self._clock = clock
        # one that listens to a part that is not there does nothing
        self._chain = [e for e in effects.ready(chain, f"{path}.chain", curves, clock, frames, end)
                       if e.part is None or e.part in stems]
        self._keys = [stems[e.part] if e.part else None for e in self._chain]
        self._settle = int(SR * 0.3) + after
        self._rooms = {"rooms": "/".join(map(repr, reverb.rooms()))} if isinstance(reverb, Curve) else {}
        self.key = digest(paths.ENGINE_VERSION, "track", stem.key, frames, piece_s,
                          automation.key([reverb, self._strip, self._eq]), self._chain_key(len(self._chain)))
        self.plan()

    def plan(self) -> None:
        self._measure()
        self.pieces = [self._piece(i, start, min(self._size, self._frames - start))
                       for i, start in enumerate(range(0, self._frames, self._size))]

    def folder(self) -> Path:
        return paths.cache_dir() / "tracks" / self.key

    def _piece(self, i: int, start: int, frames: int) -> Task:
        def make(tmp: Path) -> None:
            self._render(tmp, start, frames, len(self._chain), self._strip, self._reverb)

        return self.source.scheduler.task(self.folder() / f"{i:03d}.f32", make,
                                          lambda: self._needs(start, frames, len(self._chain)))

    def _reach(self, start: int, frames: int, effects_on: int) -> tuple[int, int]:
        """The frames of the stem that it takes to make these of the track."""
        lo, hi = max(0, start - self._settle), start + frames
        for e in reversed(self._chain[:effects_on]):
            lo, hi = e.back(lo), e.on(hi)
        return lo, hi

    def _needs(self, start: int, frames: int, effects_on: int) -> list[Task]:
        lo, hi = self._reach(start, frames, effects_on)
        out = [*self._measured.values(), *self.source.needs(lo, hi)]
        for key in self._keys[:effects_on]:
            if key:
                out += key.needs(lo, hi)
        return out

    def _render(self, out: Path, start: int, frames: int, effects_on: int, strip: dict,
                reverb: Setting) -> None:
        """Frames of the track, with the first so many of its effects."""
        lo, hi = self._reach(start, frames, effects_on)
        given = automation.arguments(strip, lo, hi)
        if "drive" in given or effects_on:
            given["level"] = self.source.usual_rms()
        chain = []
        for i, (e, key) in enumerate(zip(self._chain[:effects_on], self._keys)):
            more, sections = {}, []
            if i in self._measured:
                more["gain"] = float(self._measured[i].target.read_text())
            if key:
                more["key_gain"] = key.trim / max(key.usual_rms(), 1e-9)
                sections = [key.audio(k) for k in key.overlapping(lo, hi)]
            chain.append((effects.argument(e, self._clock, lo, hi, more), sections))
        rooms = self._rooms if isinstance(reverb, Curve) else {}
        kernel.track(
            out, [self.source.audio(k) for k in self.source.overlapping(lo, hi)],
            given, [automation.arguments(b, lo, hi) for b in self._eq], chain,
            start=start, frames=frames, lead=start - lo, ahead=hi - start - frames,
            trim=self.source.trim, reverb=automation.argument(reverb, lo, hi), **rooms)

    def _measure(self) -> None:
        """Tasks for the effects that must know how loud the track is by then:
        the busiest section, as it comes out of the effects before them."""
        self._measured: dict[int, Task] = {}
        a, b = self.source.spans[self.source.busiest]
        plain = {k: v for k, v in self._strip.items() if k not in ("pan", "width")}
        for i, e in enumerate(self._chain):
            if e.kind.name != "normalize":
                continue

            def make(tmp: Path, i: int = i, by: str = e.settings["by"]) -> None:
                heard = tmp.with_suffix(".f32")
                try:
                    self._render(heard, a, b - a, i, plain, 0.0)
                    levels = kernel.levels(kernel.Section(a, heard), peak=by == "peak")
                finally:
                    heard.unlink(missing_ok=True)
                own = max(levels) if by == "peak" else _active_rms(levels)
                usual = self.source.usual_rms()
                tmp.write_text(repr(usual / own if own > 1e-9 else 1.0))

            # planned one after another: each may need those before it
            task = self.source.scheduler.task(self.folder() / f"gain-{i}", make,
                                              lambda i=i: self._needs(a, b - a, i))
            self._measured[i] = task

    def _chain_key(self, count: int) -> str:
        """The first so many effects, for a cache key."""
        return digest(automation.key([e.key() for e in self._chain[:count]]),
                      *(k.key for k in self._keys[:count] if k),
                      # what is in time with the music moves with it
                      self._clock.key if any(e.slice for e in self._chain[:count]) else "")

    def overlapping(self, lo: int, hi: int) -> range:
        return range(lo // self._size, min(len(self.pieces), (hi - 1) // self._size + 1))

    def audio(self, i: int) -> kernel.Section:
        return kernel.Section(i * self._size, self.pieces[i].target)


def reverb_s(reverberance: float, room: float) -> float:
    """How long the kernel's reverb (fx.rs) takes to fall by 90 dB."""
    if reverberance < 0.5:
        return 0.0
    a = -1 / math.log(1 - 0.3)
    b = 100 / (math.log(1 - 0.98) * a + 1)
    feedback = 1 - math.exp((reverberance - b) / (a * b))
    longest = 1617 / SR * (room / 100 * 0.9 + 0.1)
    return longest * math.log(10 ** (-90 / 20)) / math.log(feedback)
