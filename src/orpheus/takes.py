"""A take: one render of one cue, made of blocks that finish in any order.

The song is cut into blocks of a few seconds, each mixed on its own from the
stems' tracks around it (stems.py, native/src/block.rs). What gets rendered never
depends on the playhead, only when, so a take can be played while it renders
and still ends up byte-identical.

    notes -> fluidsynth or aux -> sections -> trims (loudness of one section)
    sections + trim + a part's own effects -> its track
    tracks + texture + master effects -> blocks -> loudness gain, on playback

Everything is content-addressed under build/cache, so turning a dial redoes
only what the dial touches.
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Iterator
from pathlib import Path

from . import backends, cache, kernel, paths, schema, synth
from .composer import compose
from .constants import SR
from .hashing import digest
from .scheduler import Scheduler, Task
from .stems import AuxStem, GmStem, Track, reverb_s

# Block energy after mastering over `_expected`: the median of 45 takes. Their
# spread is 1.5 dB, so it only steadies the first moments of playback.
TYPICAL_RATIO = 9.4

PUMP_TARGETS = {"pad", "chords", "arp"}
TEXTURE_KINDS = {"vinyl", "tape", "rain"}  # textures.TEXTURES, without importing numpy

CHUNK_S = 2.0  # a block, unless the studio asks for another size
CHUNK_LIMITS = (0.5, 30.0)
PIECE_S = 6
TAIL_S = 2  # reverb rings out this long past the music
SETTLE_S = 2.0  # for the compressor and filters, at the start of a block
MARGIN_FRAMES = 128  # what a block hears past its edges (block.rs MARGIN)


class Take:
    def __init__(self, scheduler: Scheduler, video: dict, cue_id: str,
                 live_overrides: dict | None = None, like: Take | None = None,
                 chunk_s: float = CHUNK_S, solo: frozenset[str] = frozenset(),
                 piece_s: int = PIECE_S):
        """`like`: an earlier take of the same cue, to judge loudness by until
        this one is finished. `chunk_s`: the length of a block. `solo`: mix only
        these parts, as loud as they are in the whole song. `piece_s`: the length
        of the pieces that a part's track is made in."""
        self._scheduler = scheduler
        spec, cue, warnings = schema.resolve_cue(video, cue_id, live_overrides)
        self.spec = spec
        video_seed = str(video.get("seed", video.get("title", "")))
        comp = compose(spec, cue, video_seed)
        sf2 = paths.resolve_soundfont(str(spec.get("soundfont", "generaluser")))
        self.end = int(cue["duration"] * SR)
        self.frames = self.end + TAIL_S * SR
        chunk_s = min(CHUNK_LIMITS[1], max(CHUNK_LIMITS[0], chunk_s))
        self.block_frames = int(chunk_s * SR)
        self.target_rms_db = float(spec["mix"].get("target_rms_db", -17.0))
        self.level = float(spec["mix"].get("master_gain", 0.9))
        self.set_playhead(0.0)

        self._stems = []
        for stem in comp.stems:
            part = spec["parts"].get(stem.name, {})
            patch = _patch_for(stem.name, part, warnings)
            # meant for the patch, so not for the soundfont standing in for it
            knobs = {} if part.get("aux_patch") and not patch else part["synth"]
            _check_knobs(stem.name, knobs, patch, warnings)
            gm = GmStem(scheduler, stem, comp.bpm, self.frames + MARGIN_FRAMES, sf2,
                        {} if patch else knobs)
            self._stems.append(
                AuxStem(scheduler, stem, comp.bpm, cue["duration"],
                        self.frames + MARGIN_FRAMES, patch, gm,
                        backends.patch_settings(patch, knobs))
                if patch else gm)
        self.tracks = {
            s.stem.name: Track(s, spec["parts"][s.stem.name]["strip"], s.stem.reverb,
                               self.frames + MARGIN_FRAMES, piece_s)
            for s in self._stems}
        self._audible = [t for name, t in self.tracks.items() if not solo or name in solo]

        self._mix = _mix_params(spec, comp.bpm)
        self._eq = [b for b in spec["fx"]["master"]["eq"] if b["db"]]
        tex = spec["parts"]["texture"]
        self._texture_gain = float(tex.get("gain", 0.18))
        self._texture = _texture_task(
            scheduler, str(tex.get("type", "none")).lower(),
            (video_seed, cue_id, cue.get("seed", ""))
        ) if self._texture_gain > 0 and not solo else None
        self._lead = int(SR * (SETTLE_S + reverb_s(self._mix["reverb"] * 45, 60)))

        self.blocks_key = digest(paths.ENGINE_VERSION, "blocks", json.dumps([
            [t.key, t.name, t.source.stem.gain] for t in self._audible]),
            json.dumps([self._mix, self._eq], sort_keys=True), self.frames, self.block_frames,
            self._texture and [self._texture.target.name, self._texture_gain])
        # Alone, a part must not be brought up to the loudness of a whole song.
        self._fixed_gain = like.gain() if solo and like else None
        self.id = digest(self.blocks_key, self.target_rms_db, self.level,
                         self._fixed_gain)
        self._energies: dict[int, float] = {}
        self._expected_energies: list[float] | None = None
        ratio = like.loudness_ratio() if like else None
        self._guess = (ratio, 30) if ratio else (TYPICAL_RATIO, 10)
        self._make_blocks()
        cache.touch(self.folders())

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
            "block_frames": self.block_frames,
            "track_frames": piece_s * SR,
            "tracks_made": {name: t.key for name, t in self.tracks.items()},
            "solo": sorted(solo),
            "level": self.level,
        }

    # --- what to render next ------------------------------------------------
    def set_playhead(self, seconds: float, back: float = 1, forward: float = 2,
                     loop: tuple[float, float] | None = None) -> None:
        """Render outward from here, `forward` blocks ahead for every `back`
        behind. A `loop` (start, end) comes before everything else, in the
        order it plays."""
        def block(s: float) -> int:
            return int(max(0.0, s) * SR) // self.block_frames

        self._playhead = (block(seconds), max(0.0, back), max(0.0, forward))
        self._loop: list[int] = []
        if loop:
            blocks = range(block(loop[0]), block(loop[1] - 1e-3) + 1)
            at = min(max(self._playhead[0], blocks[0]), blocks[-1])
            self._loop = [*range(at, blocks[-1] + 1), *range(blocks[0], at)]

    def wanted(self) -> Iterator[Task]:
        """The unfinished blocks, most wanted first. While any of the loop is
        missing, nothing else: other work would only slow it down."""
        looped = [self.blocks[i] for i in self._loop if i < len(self.blocks)]
        if not all(b.done for b in looped):
            yield from (b for b in looped if not b.done)
            return
        start, back, forward = self._playhead
        for i in spread(start, len(self.blocks), back, forward):
            if not self.blocks[i].done:
                yield self.blocks[i]

    def _make_blocks(self) -> None:
        self._edges = [*range(0, self.frames, self.block_frames), self.frames]
        self.blocks = [self._block(i, a, b - a) for i, (a, b) in
                       enumerate(zip(self._edges, self._edges[1:]))]

    def _block(self, i: int, start: int, frames: int) -> Task:
        lo = max(0, start - self._lead - MARGIN_FRAMES)
        hi = start + frames + MARGIN_FRAMES

        def needs() -> Iterator[Task]:
            for t in self._audible:
                yield from (t.pieces[k] for k in t.overlapping(lo, hi))
            if self._texture:
                yield self._texture
                yield from (s.measured for s in self._stems)  # for its level

        def make(tmp: Path) -> None:
            texture = None
            if self._texture:
                texture = (self._texture.target, self._texture_gain * self._music_rms())
            kernel.block(
                tmp, [(t.source.stem.gain, t.name in PUMP_TARGETS,
                       [t.audio(k) for k in t.overlapping(lo, hi)])
                      for t in self._audible], texture, self._eq,
                start=start, frames=frames, end=self.end, total=self.frames,
                lead=self._lead, **self._mix)

        target = paths.cache_dir() / "blocks" / self.blocks_key / f"{i:04d}.f32"
        return self._scheduler.task(target, make, needs)

    # --- loudness -----------------------------------------------------------
    def _expected(self) -> list[float]:
        """Each block's energy before mastering, judging by the notes and by
        one section of each stem: known before the song is mixed, and the
        same whatever order it renders in."""
        if self._expected_energies is None:
            self._expected_energies = self._judge_energies()
        return self._expected_energies

    def _judge_energies(self) -> list[float]:
        per_stem = [[s.stem.gain ** 2 * e for e in s.expected_energy(self._edges)]
                    for s in self._stems]
        return [sum(block) for block in zip(*per_stem)]

    def _music_rms(self) -> float:
        return math.sqrt(sum(self._expected()) / self.frames)

    def gain(self) -> float | None:
        """The gain that brings the song to its target loudness. Until every
        block is measured, the rest are estimated; None before the first."""
        if self._fixed_gain is not None:
            return self._fixed_gain
        self._measure()
        if not self._energies:
            return None
        total = sum(self._energies.values())
        if len(self._energies) < len(self.blocks):
            total = self._estimated_total(total)
        rms = math.sqrt(total / (2 * self.frames))
        return 10 ** (self.target_rms_db / 20) / rms if rms > 1e-9 else 1.0

    def _measure(self) -> None:
        for i, block in enumerate(self.blocks):
            if block.done and i not in self._energies:
                self._energies[i] = _energy(block.target)

    def _estimated_total(self, measured: float) -> float:
        try:
            expected = self._expected()
        except FileNotFoundError:  # blocks still cached, their stems not
            return measured * len(self.blocks) / len(self._energies)
        done = sum(expected[i] for i in self._energies)
        # the blocks measured so far, and a guess that counts as `seconds` more
        ratio, seconds = self._guess
        weight = sum(expected) * seconds * SR / self.frames
        if done + weight <= 0:
            return measured
        ratio = (measured + ratio * weight) / (done + weight)
        return measured + ratio * (sum(expected) - done)

    def loudness_ratio(self) -> float | None:
        """This take's own TYPICAL_RATIO, once finished."""
        try:
            self._measure()
            expected = sum(self._expected())
        except FileNotFoundError:
            return None
        if not self.done or expected <= 0:
            return None
        return sum(self._energies.values()) / expected

    def notes(self) -> dict[str, list[list[float]]]:
        """Each part's notes as [start, length, pitch, velocity], in seconds."""
        return {s.stem.name: [[round(on / SR, 3), round((off - on) / SR, 3), pitch, vel]
                              for on, off, pitch, vel in s.notes]
                for s in self._stems}

    def folders(self) -> list[Path]:
        """Everything in the cache this take is made of."""
        return [paths.cache_dir() / "blocks" / self.blocks_key,
                *(t.folder() for t in self._audible),
                *(f for s in self._stems for f in s.folders())]

    # --- progress and results -----------------------------------------------
    @property
    def done(self) -> bool:
        return all(b.done for b in self.blocks)

    def error(self) -> Exception | None:
        return next(filter(None, (b.failure() for b in self.blocks)), None)

    def progress(self) -> list[float]:
        """Per block, 0..1; 1 is ready to play."""
        return [round(b.progress(), 2) for b in self.blocks]

    def plan_again(self) -> None:
        """Look at what the cache still has: it may have been pruned."""
        for s in self._stems:
            s.plan()
        for t in self.tracks.values():
            t.plan()
        self._make_blocks()
        cache.touch(self.folders())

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


def _check_knobs(name: str, knobs: dict, patch: Path | None,
                 warnings: list[str]) -> None:
    known = ([p["name"] for p in backends.describe_patch(patch)["params"]] if patch
             else [k.name for k in synth.KNOBS])
    for knob in knobs:
        if knob not in known:
            warnings.append(f"parts.{name}.synth: {patch.stem if patch else 'a soundfont'}"
                            f" has no '{knob}' (it has {', '.join(known) or 'no knobs'})")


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

    key = digest(paths.ENGINE_VERSION, "texture", kind, *labels)
    return scheduler.task(paths.cache_dir() / "textures" / f"{key}.f32", make)
