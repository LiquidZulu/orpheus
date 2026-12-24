"""fluidsynth: General MIDI notes to audio.

Called as a library rather than through its command line, so that a loaded
soundfont serves one section after another.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import shutil
import threading
from array import array
from collections import defaultdict
from ctypes import POINTER, c_char_p, c_double, c_float, c_int, c_void_p
from dataclasses import dataclass
from pathlib import Path

from .automation import Curve
from .constants import SR

# conservative: dense stems must never clip inside fluidsynth
GAIN = 0.35
# Notes take effect at the start of a step. Renders that start on a multiple
# of it are identical wherever they overlap.
STEP = 64
MOVE = 2  # steps between the moves of a knob that follows a curve
FLUID_WARN = 2  # a fluid_log_level

Note = tuple[int, int, int, int]  # on, off (frames), pitch, velocity


@dataclass(frozen=True)
class Knob:
    """A control on a soundfont instrument: an offset to one of its SF2
    generators, `scale` units for each unit of the knob."""
    name: str
    default: float
    min: float
    max: float
    generator: int
    scale: float


# Offsets, so 0 is always "as the instrument is". Times are in octaves.
KNOBS = [
    Knob("brightness", 0, -1, 1, 8, 4800),  # filter cutoff, cents
    Knob("resonance", 0, 0, 1, 9, 240),  # filter Q, centibels
    Knob("attack", 0, 0, 6, 34, 1200),  # volume envelope, timecents
    Knob("decay", 0, -4, 4, 36, 1200),
    Knob("release", 0, -4, 4, 38, 1200),
    Knob("vibrato", 0, 0, 1, 6, 60),  # vibrato LFO to pitch, cents
    Knob("detune", 0, -1, 1, 52, 100),  # fine tune, cents
]

Generators = tuple[tuple[int, float], ...]


def generators(settings: dict) -> Generators:
    """Knob settings as SF2 generator offsets, without those left alone."""
    out = []
    for k in KNOBS:
        if isinstance(settings.get(k.name), Curve):
            continue
        value = min(k.max, max(k.min, float(settings.get(k.name, k.default))))
        if value != k.default:
            out.append((k.generator, value * k.scale))
    return tuple(out)


Moving = list[tuple[int, float, Curve]]


def moving(settings: dict) -> Moving:
    """The knobs that follow a curve: (generator, scale, curve)."""
    return [(k.generator, k.scale, settings[k.name]) for k in KNOBS
            if isinstance(settings.get(k.name), Curve)]


class RenderError(RuntimeError):
    pass


class _SoundFont:
    """A loaded soundfont. Not to be shared between threads."""

    def __init__(self, sf2: Path):
        lib = self._lib = _library()
        # neither is ever freed: they live in the pool until the process ends
        self._settings = lib.new_fluid_settings()
        lib.fluid_settings_setnum(self._settings, b"synth.sample-rate", float(SR))
        lib.fluid_settings_setnum(self._settings, b"synth.gain", GAIN)
        for effect in (b"synth.reverb.active", b"synth.chorus.active"):
            lib.fluid_settings_setint(self._settings, effect, 0)
        loader = lib.new_fluid_synth(self._settings)
        n = lib.fluid_synth_sfload(loader, os.fsencode(sf2), 0)
        if n < 0:
            raise RenderError(f"fluidsynth could not load {sf2}")
        self._font = lib.fluid_synth_get_sfont_by_id(loader, n)
        lib.fluid_synth_remove_sfont(loader, self._font)
        lib.delete_fluid_synth(loader)

    def render(self, notes: list[Note], start: int, frames: int,
               program: int, channel: int, gens: Generators, curves: Moving) -> array:
        # A new synth each time: one that has played before, even when reset,
        # rounds differently, and renders must repeat bit for bit. It is the
        # soundfont that takes long to load.
        lib = self._lib
        synth = lib.new_fluid_synth(self._settings)
        lib.fluid_synth_add_sfont(synth, self._font)
        try:
            return self._play(synth, notes, start, frames, program, channel, gens, curves)
        finally:
            lib.fluid_synth_remove_sfont(synth, self._font)
            lib.delete_fluid_synth(synth)

    def _play(self, synth: c_void_p, notes: list[Note], start: int, frames: int,
              program: int, channel: int, gens: Generators, curves: Moving) -> array:
        lib = self._lib
        lib.fluid_synth_program_reset(synth)
        if channel != 9:
            lib.fluid_synth_program_change(synth, channel, program)
        for generator, offset in gens:
            lib.fluid_synth_set_gen(synth, channel, generator, offset)
        # (step, offs before ons, pitch, velocity)
        events = [(on // STEP, 1, pitch, vel) for on, _, pitch, vel in notes]
        events += [(max(off // STEP, on // STEP + 1), 0, pitch, 0)
                   for on, off, pitch, _ in notes]
        # from the first note still heard, so it has its attack behind it
        begin = min([start // STEP, *(on // STEP for on, *_ in notes)])
        end = -(-(start + frames) // STEP)
        if curves:  # moves come before the notes of their step
            events += [(step, -1, 0, 0) for step in range(begin, end)
                       if step % MOVE == 0 or step == begin]
        events.sort()
        out = array("f", bytes((end - begin) * STEP * 8))
        address = out.buffer_info()[0]
        at = begin
        for step, is_on, pitch, vel in [*events, (end, 0, 0, 0)]:
            step = min(step, end)
            if step > at:
                buf = ctypes.cast(address + (at - begin) * STEP * 8, POINTER(c_float))
                lib.fluid_synth_write_float(synth, (step - at) * STEP,
                                            buf, 0, 2, buf, 1, 2)
                at = step
            if step == end:
                break
            if is_on < 0:
                seconds = (step - step % MOVE) * STEP / SR
                for generator, scale, curve in curves:
                    lib.fluid_synth_set_gen(synth, channel, generator, curve.at(seconds) * scale)
            elif is_on:
                lib.fluid_synth_noteon(synth, channel, pitch, vel)
            else:
                lib.fluid_synth_noteoff(synth, channel, pitch)
        first = (start - begin * STEP) * 2
        return out[first:first + frames * 2]


_idle: dict[Path, list[_SoundFont]] = defaultdict(list)
_idle_lock = threading.Lock()


def render(sf2: Path, notes: list[Note], start: int, frames: int,
           program: int, channel: int, gens: Generators, curves: Moving, out: Path) -> None:
    """Frames `start`.. of a stem, as raw f32 stereo. `notes` are those heard
    in them, however early they began."""
    with _idle_lock:
        font = _idle[sf2].pop() if _idle[sf2] else None
    font = font or _SoundFont(sf2)
    with open(out, "wb") as f:
        font.render(notes, start, frames, program, channel, gens, curves).tofile(f)
    with _idle_lock:
        _idle[sf2].append(font)


_lib: ctypes.CDLL | None = None
_lib_lock = threading.Lock()


def _library() -> ctypes.CDLL:
    global _lib
    with _lib_lock:
        if _lib is None:
            _lib = _load_library()
        return _lib


def _load_library() -> ctypes.CDLL:
    # beside the command, else wherever the system keeps libraries
    names = []
    if exe := shutil.which("fluidsynth"):
        names = [str(p) for p in
                 Path(exe).resolve().parent.parent.glob("lib*/libfluidsynth.so*")]
    if env := os.environ.get("ORPHEUS_FLUIDSYNTH_LIB"):
        names = [env]
    names += filter(None, [ctypes.util.find_library("fluidsynth")])
    for name in names:
        try:
            lib = ctypes.CDLL(name)
            break
        except OSError:
            continue
    else:
        raise RenderError("libfluidsynth not found. Enter the dev shell first "
                          "(cd into the repo with direnv, or `nix develop`).")
    p = c_void_p
    for name, result, args in (
            ("fluid_set_log_function", p, [c_int, p, p]),
            ("new_fluid_settings", p, []),
            ("fluid_settings_setnum", c_int, [p, c_char_p, c_double]),
            ("fluid_settings_setint", c_int, [p, c_char_p, c_int]),
            ("new_fluid_synth", p, [p]),
            ("fluid_synth_sfload", c_int, [p, c_char_p, c_int]),
            ("fluid_synth_get_sfont_by_id", p, [p, c_int]),
            ("fluid_synth_add_sfont", c_int, [p, p]),
            ("fluid_synth_remove_sfont", c_int, [p, p]),
            ("fluid_synth_program_reset", c_int, [p]),
            ("delete_fluid_synth", None, [p]),
            ("fluid_synth_program_change", c_int, [p, c_int, c_int]),
            ("fluid_synth_set_gen", c_int, [p, c_int, c_int, c_float]),
            ("fluid_synth_noteon", c_int, [p, c_int, c_int, c_int]),
            ("fluid_synth_noteoff", c_int, [p, c_int, c_int]),
            ("fluid_synth_write_float", c_int,
             [p, c_int, p, c_int, c_int, p, c_int, c_int])):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
    # detaching a soundfont warns about every channel that used it
    lib.fluid_set_log_function(FLUID_WARN, None, None)
    return lib
