"""A take: one render of one cue, made of blocks that finish in any order.

The song is cut into fixed 10 s blocks, each mixed on its own from the stems
around it (native/src/block.rs), and aux stems into sections of about the
same length. What gets rendered never depends on the playhead, only when, so
a take can be played while it renders and still ends up byte-identical.

    MIDI -> fluidsynth -> stem.wav -> levels
    job  -> aux sections -> trim (one section's loudness against the levels)
    stems + trims + texture -> blocks -> loudness gain, on playback or export

Everything is content-addressed under build/cache, so turning a dial redoes
only what the dial touches.
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
from collections.abc import Iterator
from pathlib import Path

from . import backends, kernel, paths, schema, synth
from .composer import compose
from .constants import SR
from .midi import Note, midi_bytes
from .scheduler import Scheduler, Task

SYNTH_GAIN = 0.35  # conservative: dense stems must never clip inside fluidsynth
PUMP_TARGETS = {"pad", "chords", "arp"}
TEXTURE_KINDS = {"vinyl", "tape", "rain"}  # textures.TEXTURES, without importing numpy

BLOCK_S = 10
TAIL_S = 2  # reverb rings out this long past the music
LEAD_S = 6  # what a block hears before its start (block.rs LEAD)
MARGIN_FRAMES = 128  # ... and past either edge (block.rs MARGIN)

FADE_FRAMES = 440  # overlap of neighbouring aux sections (block.rs SECTION_FADE)
PREROLL_S = 5  # lets a section's envelopes and echoes settle
CUT_REACH_S = 3  # how far a cut may move to avoid sounding notes

ACTIVE_DB = 30.0  # quieter windows than this under the loudest count as rests


def _h(*parts: object) -> str:
    m = hashlib.sha256()
    for p in parts:
        m.update(p if isinstance(p, bytes) else str(p).encode("utf-8"))
        m.update(b"\x1f")
    return m.hexdigest()[:24]


class Take:
    def __init__(self, scheduler: Scheduler, video: dict, cue_id: str,
                 live_overrides: dict | None = None):
        self._scheduler = scheduler
        spec, cue, warnings = schema.resolve_cue(video, cue_id, live_overrides)
        video_seed = str(video.get("seed", video.get("title", "")))
        comp = compose(spec, cue, video_seed)
        sf2 = paths.resolve_soundfont(str(spec.get("soundfont", "generaluser")))
        self.end = int(cue["duration"] * SR)
        self.frames = self.end + TAIL_S * SR
        self.target_rms_db = float(spec["mix"].get("target_rms_db", -17.0))
        self.level = float(spec["mix"].get("master_gain", 0.9))
        self.set_playhead(0.0)

        self._stems = []
        for stem in comp.stems:
            part = spec["parts"].get(stem.name, {})
            patch = _patch_for(stem.name, part, warnings)
            gm = GmStem(scheduler, stem, comp.bpm, sf2)
            self._stems.append(
                AuxStem(scheduler, stem, comp.bpm, cue["duration"], self.frames, patch, gm)
                if patch else gm)

        self._mix = _mix_params(spec, comp.bpm)
        tex = spec["parts"]["texture"]
        self._texture_gain = float(tex.get("gain", 0.18))
        self._texture = _texture_task(
            scheduler, str(tex.get("type", "none")).lower(),
            (video_seed, cue_id, cue.get("seed", ""))) if self._texture_gain > 0 else None

        self.blocks_key = _h(paths.ENGINE_VERSION, "blocks", json.dumps([
            [s.key, s.stem.name, s.stem.gain, s.stem.reverb] for s in self._stems]),
            json.dumps(self._mix, sort_keys=True), self.frames,
            self._texture and [self._texture.target.name, self._texture_gain])
        self.id = _h(self.blocks_key, self.target_rms_db, self.level)
        self._energies: dict[int, float] = {}
        self._make_blocks()

        self.info = {
            "take": self.id,
            "video": video.get("title", ""),
            "cue": cue_id,
            "duration": cue["duration"],
            "bpm": comp.bpm,
            "key": f"{comp.key_root} {comp.mode}",
            "progression": comp.progression,
            "form": comp.form,
            "bars": comp.bars,
            "sections": [{"name": s.name, "start_bar": s.start_bar,
                          "bars": s.bars, "mult": s.mult, "letter": s.letter}
                         for s in comp.sections],
            "stems": {s.stem.name: {
                "notes": len(s.stem.notes), "gain": s.stem.gain,
                "program": s.stem.program, "backend": s.backend}
                for s in self._stems},
            "soundfont": str(sf2),
            "warnings": warnings,
            "sample_rate": SR,
            "frames": self.frames,
            "block_frames": BLOCK_S * SR,
            "level": self.level,
        }

    # --- what to render next ------------------------------------------------
    def set_playhead(self, seconds: float, back: float = 1, forward: float = 2) -> None:
        """Render outward from here, `forward` blocks ahead for every `back` behind."""
        block = int(max(0.0, seconds) // BLOCK_S)
        self._playhead = (block, max(0.0, back), max(0.0, forward))

    def wanted(self) -> Iterator[Task]:
        """The unfinished blocks, most wanted first."""
        start, back, forward = self._playhead
        for i in spread(start, len(self.blocks), back, forward):
            if not self.blocks[i].done:
                yield self.blocks[i]

    def _make_blocks(self) -> None:
        size = BLOCK_S * SR
        self.blocks = [self._block(i, start, min(size, self.frames - start))
                       for i, start in enumerate(range(0, self.frames, size))]

    def _block(self, i: int, start: int, frames: int) -> Task:
        lo = max(0, start - LEAD_S * SR - MARGIN_FRAMES)
        hi = start + frames + MARGIN_FRAMES

        def needs() -> Iterator[Task]:
            for s in self._stems:
                yield from s.needs(lo, hi)
            if self._texture:
                yield self._texture

        def make(tmp: Path) -> None:
            texture = None
            if self._texture:
                texture = (self._texture.target, self._texture_gain * self._music_rms())
            kernel.block(
                tmp, [s.source(lo, hi) for s in self._stems], texture,
                start=start, frames=frames, end=self.end, total=self.frames,
                **self._mix)

        target = paths.cache_dir() / "blocks" / self.blocks_key / f"{i:03d}.f32"
        return self._scheduler.task(target, make, needs)

    # --- loudness -----------------------------------------------------------
    def _music_rms(self) -> float:
        """The stems' combined level before mastering, from their GM renders:
        known long before the song is mixed, whatever order it renders in."""
        return math.sqrt(sum(s.stem.gain ** 2 * _mean(s.levels()) for s in self._stems))

    def _expected(self, i: int) -> float:
        """Block i's energy as the GM renders predict it, in arbitrary units."""
        per_block = int(BLOCK_S / kernel.WINDOW_S)
        return sum(s.stem.gain ** 2 * sum(s.levels()[i * per_block:(i + 1) * per_block])
                   for s in self._stems)

    def gain(self) -> float | None:
        """The gain that brings the song to its target loudness. Until every
        block is measured, the rest are estimated; None before the first."""
        for i, block in enumerate(self.blocks):
            if block.done and i not in self._energies:
                self._energies[i] = _energy(block.target)
        total = sum(self._energies.values())
        if not self._energies:
            return None
        if len(self._energies) < len(self.blocks):
            try:
                expected = [self._expected(i) for i in range(len(self.blocks))]
                share = sum(expected[i] for i in self._energies) / sum(expected)
            except (FileNotFoundError, ZeroDivisionError):  # blocks cached, stems not
                share = len(self._energies) / len(self.blocks)
            total /= max(share, 1e-3)
        rms = math.sqrt(total / (2 * self.frames))
        return 10 ** (self.target_rms_db / 20) / rms if rms > 1e-9 else 1.0

    # --- progress and results -----------------------------------------------
    @property
    def done(self) -> bool:
        return all(b.done for b in self.blocks)

    def error(self) -> Exception | None:
        return next(filter(None, (b.failure() for b in self.blocks)), None)

    def progress(self) -> list[float]:
        """Per block, 0..1; 1 is ready to play."""
        return [round(b.progress(), 2) for b in self.blocks]

    def retry(self) -> None:
        """Plan the blocks again after an error or a cleared cache."""
        for s in self._stems:
            s.plan()
        self._energies.clear()
        self._make_blocks()

    def export(self, out: Path) -> None:
        """The finished song as a WAV. Only when done."""
        kernel.export(out, [b.target for b in self.blocks], self.gain(), self.level)


def spread(start: int, count: int, back: float, forward: float) -> Iterator[int]:
    """0..count-1 outward from `start`, `forward` steps ahead for every `back`
    behind; when one side runs out, the rest of the other."""
    if count <= 0:
        return
    start = min(max(start, 0), count - 1)
    yield start
    if back <= 0 and forward <= 0:
        back = forward = 1
    ahead, behind = start + 1, start - 1
    owed_ahead = owed_behind = 0.0
    while ahead < count or behind >= 0:
        # go wherever has had the least of its share
        go_ahead = behind < 0 or (ahead < count and forward > 0 and (
            back <= 0 or (owed_ahead + 1) / forward <= (owed_behind + 1) / back))
        if go_ahead:
            yield ahead
            ahead, owed_ahead = ahead + 1, owed_ahead + 1
        else:
            yield behind
            behind, owed_behind = behind - 1, owed_behind + 1


# ---------------------------------------------------------------------- stems
class GmStem:
    """A stem through fluidsynth: quick enough to render whole."""

    backend = "fluidsynth"

    def __init__(self, scheduler: Scheduler, stem, bpm: float, sf2: Path):
        self._scheduler, self.stem, self._sf2 = scheduler, stem, sf2
        self._midi = midi_bytes(stem.notes, bpm, program=stem.program,
                                channel=stem.channel, tail_beats=8.0)
        self.key = _h(paths.ENGINE_VERSION, "gm", self._midi, sf2, SYNTH_GAIN)
        self._levels: list[float] | None = None
        self.plan()

    def plan(self) -> None:
        def render(tmp: Path) -> None:
            midi_file = tmp.with_suffix(".mid")
            midi_file.write_bytes(self._midi)
            try:
                synth.render_midi(midi_file, self._sf2, tmp, gain=SYNTH_GAIN)
            finally:
                midi_file.unlink()

        folder = paths.cache_dir() / "stems"
        self.wav = self._scheduler.task(folder / f"{self.key}.wav", render)
        self.measured = self._scheduler.task(
            folder / f"{self.key}.levels",
            lambda tmp: tmp.write_text(json.dumps(kernel.levels(self.wav.target)[1])),
            lambda: [self.wav])

    def levels(self) -> list[float]:
        """Mean square of each half second."""
        if self._levels is None:
            self._levels = json.loads(self.measured.target.read_text())
        return self._levels

    def needs(self, lo: int, hi: int) -> list[Task]:
        return [self.wav, self.measured]

    def source(self, lo: int, hi: int) -> kernel.Stem:
        return self._as_source(1.0, whole=self.wav.target)

    def _as_source(self, trim: float, **where) -> kernel.Stem:
        return kernel.Stem(trim=trim, gain=self.stem.gain, reverb=self.stem.reverb,
                           pumped=self.stem.name in PUMP_TARGETS, **where)


class AuxStem:
    """A stem through its aux patch, in sections.

    Its GM fallback is the loudness reference: the aux stem is trimmed to
    match it, so a part's `gain` means the same on both backends and a hot
    patch can't bury the rest of the mix. The trim is measured on one
    section, the busiest, so it is known as soon as that one is rendered.
    """

    backend = "aux"

    def __init__(self, scheduler: Scheduler, stem, bpm: float, duration: float,
                 frames: int, patch: Path, gm: GmStem):
        self._scheduler, self.stem, self.gm = scheduler, stem, gm
        self._job = backends.build_job(patch.stem, stem.notes, bpm, duration_s=duration,
                                       tail_s=4.0, is_drums=stem.is_drums)
        self.key = _h(paths.ENGINE_VERSION, "aux", self._job, patch.read_bytes(),
                      backends.renderer().build, gm.key)
        length = frames + MARGIN_FRAMES + FADE_FRAMES
        notes = [(n.start * 60 / bpm * SR, (n.start + n.dur) * 60 / bpm * SR, n.vel)
                 for n in stem.notes]
        cuts = [0, *_cuts(notes, length), length]
        # (first frame, frames), each reaching half a fade into its neighbours
        self._spans = [(max(0, a - FADE_FRAMES // 2), b + FADE_FRAMES // 2)
                       for a, b in zip(cuts, cuts[1:])]
        self._busiest = _busiest(notes, cuts)
        self._trim: float | None = None
        self.plan()

    def plan(self) -> None:
        folder = paths.cache_dir() / "stems" / self.key
        self.sections = [
            self._scheduler.task(folder / f"{i:03d}.f32", self._renderer(folder, a, b - a))
            for i, (a, b) in enumerate(self._spans)]
        probe = self.sections[self._busiest]

        def measure(tmp: Path) -> None:
            first, own = kernel.levels(probe.target, self._spans[self._busiest][0])
            reference = self.gm.levels()[first:first + len(own)]
            tmp.write_text(repr(_matching_trim(own, reference)))

        self.trimmed = self._scheduler.task(
            folder / "trim", measure, lambda: [probe, self.gm.measured])

    def _renderer(self, folder: Path, start: int, frames: int):
        def make(tmp: Path) -> None:
            job = folder / "job.json"
            if not job.exists():
                folder.mkdir(parents=True, exist_ok=True)
                own = tmp.with_suffix(".json")
                own.write_bytes(self._job)
                own.replace(job)
            backends.renderer().render(job, start, frames, PREROLL_S * SR, tmp)
        return make

    def levels(self) -> list[float]:
        return self.gm.levels()

    def needs(self, lo: int, hi: int) -> list[Task]:
        # the trim first: every block waits for it
        return [self.trimmed, self.gm.measured, *(
            self.sections[i] for i in self._overlapping(lo, hi))]

    def _overlapping(self, lo: int, hi: int) -> list[int]:
        return [i for i, (a, b) in enumerate(self._spans) if a < hi and b > lo]

    def source(self, lo: int, hi: int) -> kernel.Stem:
        if self._trim is None:
            self._trim = float(self.trimmed.target.read_text())
        return self.gm._as_source(self._trim, sections=[
            (self._spans[i][0], self.sections[i].target)
            for i in self._overlapping(lo, hi)])


def _cuts(notes: list[tuple[float, float, int]], length: int) -> list[int]:
    """Where to cut a stem into sections: near every 10 s, where the fewest
    notes are sounding, just before a note starts if possible. A cut through
    a held note would crossfade two different phases of it."""
    cuts = []
    reach = CUT_REACH_S * SR
    for at in range(BLOCK_S * SR, length - BLOCK_S * SR // 2, BLOCK_S * SR):
        near = [(a, b) for a, b, _ in notes if a < at + reach and b > at - reach]
        spots = [at, *(int(a) - FADE_FRAMES for a, _ in near if abs(a - at) < reach)]
        cuts.append(min(spots, key=lambda c: (
            sum(a < c + FADE_FRAMES / 2 and b > c - FADE_FRAMES / 2 for a, b in near),
            abs(c - at), c)))
    return cuts


def _busiest(notes: list[tuple[float, float, int]], cuts: list[int]) -> int:
    """The section with the most playing in it."""
    def weight(i: int) -> float:
        return sum(vel ** 2 * min(b - a, SR) for a, b, vel in notes
                   if cuts[i] <= a < cuts[i + 1])
    return max(range(len(cuts) - 1), key=lambda i: (weight(i), -i))


def _matching_trim(own: list[float], reference: list[float]) -> float:
    a, b = _active_rms(own), _active_rms(reference)
    return b / a if a > 1e-9 and b > 1e-9 else 1.0


def _active_rms(levels: list[float]) -> float:
    """RMS over the windows where the stem is actually playing."""
    floor = max(levels, default=0.0) * 10 ** (-ACTIVE_DB / 10)
    return math.sqrt(_mean([x for x in levels if x >= floor]))


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _energy(block: Path) -> float:
    """A block's sum of squared samples, which the kernel appends to it."""
    with open(block, "rb") as f:
        f.seek(-8, 2)
        return struct.unpack("<d", f.read(8))[0]


# ------------------------------------------------------------------ the rest
def _patch_for(name: str, part: dict, warnings: list[str]) -> Path | None:
    wanted = str(part.get("aux_patch", "") or "")
    if not wanted:
        return None
    patch = backends.resolve_patch(wanted)
    if backends.aux_available() and patch:
        return patch
    why = (f"patch '{wanted}' not found in aux/patches/" if backends.aux_available()
           else "aux backend not installed")
    warnings.append(f"{name}: aux_patch requested but {why}; "
                    f"using GM '{part.get('instrument', '?')}'")
    return None


def _mix_params(spec: dict, bpm: float) -> dict[str, float]:
    fx = spec["fx"]["master"]
    lowpass = (float(fx.get("lowpass_hz", 16000))
               * float(spec["_derived"].get("lowpass_scale", 1.0)))
    return {
        "bpm": bpm,
        "pump": float(fx.get("pump", 0.0)),
        "saturation": float(fx.get("saturation", 0.0)),
        "wow_flutter": float(fx.get("wow_flutter", 0.0)),
        "highpass_hz": float(fx.get("highpass_hz", 35)),
        "lowpass_hz": min(20000.0, max(500.0, lowpass)),
        "reverb": float(fx.get("reverb", 0.0)),
        "compress": float(fx.get("compress", 0.0)),
    }


def _texture_task(scheduler: Scheduler, kind: str, labels: tuple) -> Task | None:
    if kind not in TEXTURE_KINDS:
        return None

    def make(tmp: Path) -> None:
        from . import textures  # numpy: slow to import, rarely needed
        textures.write_loop(kind, labels, tmp)

    key = _h(paths.ENGINE_VERSION, "texture", kind, *labels)
    return scheduler.task(paths.cache_dir() / "textures" / f"{key}.f32", make)
