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
from ctypes import c_char_p, c_double, c_float, c_int, c_void_p
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .automation import Curve
from .constants import SR
from .errors import RenderError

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


MOVED, OFF, ON = -1, 0, 1  # in the order they go within a step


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
        # from the first note still heard, so it has its attack behind it
        begin = min([start // STEP, *(on // STEP for on, *_ in notes)])
        end = -(-(start + frames) // STEP)
        # (step, kind, pitch or generator, velocity or value): moves, then offs, then ons
        events = [(on // STEP, ON, pitch, vel) for on, _, pitch, vel in notes]
        events += [(max(off // STEP, on // STEP + 1), OFF, pitch, 0)
                   for on, off, pitch, _ in notes]
        for generator, scale, curve in curves:
            last = None
            for step in range(begin - begin % MOVE, end, MOVE):
                value = curve.at(step * STEP / SR) * scale
                if value != last:
                    events.append((max(step, begin), MOVED, generator, value))
                    last = value
        events.sort()
        out = array("f", bytes((end - begin) * STEP * 8))
        listed = (_Event * len(events))(*(
            ((step - begin) * STEP, 2 if kind == MOVED else kind, what, value)
            for step, kind, what, value in events))
        _player()(ctypes.byref(_functions(lib)), synth, channel, listed, len(events),
                  out.buffer_info()[0], (end - begin) * STEP)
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


class _Event(ctypes.Structure):  # as in native/src/player.rs
    _fields_ = [("at", c_int), ("kind", c_int), ("what", c_int), ("value", c_float)]


class _Functions(ctypes.Structure):
    _fields_ = [(name, c_void_p) for name in ("note_on", "note_off", "set_gen", "write")]


@lru_cache
def _functions(lib: ctypes.CDLL) -> _Functions:
    return _Functions(*(ctypes.cast(getattr(lib, f"fluid_synth_{name}"), c_void_p)
                        for name in ("noteon", "noteoff", "set_gen", "write_float")))


@lru_cache
def _player():
    from . import kernel  # it builds itself, which not everyone needs
    play = ctypes.CDLL(str(kernel.player())).orpheus_play
    play.restype = None
    play.argtypes = [c_void_p, c_void_p, c_int, c_void_p, ctypes.c_size_t, c_void_p, c_int]
    return play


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
            # called by native/src/player.rs
            ("fluid_synth_noteon", c_int, [p, c_int, c_int, c_int]),
            ("fluid_synth_noteoff", c_int, [p, c_int, c_int]),
            ("fluid_synth_write_float", c_int,
             [p, c_int, p, c_int, c_int, p, c_int, c_int])):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
    # detaching a soundfont warns about every channel that used it
    lib.fluid_set_log_function(FLUID_WARN, None, None)
    return lib
