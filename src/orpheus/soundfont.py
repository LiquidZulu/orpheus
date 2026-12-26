"""Writing SF2 soundfonts, which fluidsynth plays: samples laid out over keys and
velocities. As much of the format as the sounds here need (crate/, fl.py)."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .constants import SR

GUARD = 46  # silent frames that must follow each sample
KIT_BANK = 128

# generators (SF2 2.01, 8.1.2)
CUTOFF, PAN, ATTACK, DECAY, SUSTAIN, RELEASE = 8, 17, 34, 36, 37, 38
VIBRATO, VIBRATO_DELAY, VIBRATO_RATE = 6, 23, 24
_INSTRUMENT, _KEYS, _VELOCITIES, _SAMPLE, _MODES, _ROOT = 41, 43, 44, 53, 54, 58
FINE_TUNE, KEY_TRACKING, EXCLUSIVE = 52, 56, 57


def seconds(s: float) -> int:
    """A time as SF2 has it, in timecents."""
    return max(-12000, min(8000, round(1200 * math.log2(max(s, 1e-3)))))


def hertz(hz: float) -> int:
    """A frequency as SF2 has it, in cents above 8.176 Hz."""
    return round(1200 * math.log2(hz / 8.176))


@dataclass(eq=False)
class Sample:
    name: str
    data: np.ndarray  # mono, -1..1
    root: float = 60  # the key it sounds like, with cents after the point
    rate: int = SR
    loop: tuple[int, int] | None = None  # first frame, and the one after the last


@dataclass
class Zone:
    sample: Sample
    keys: tuple[int, int] = (0, 127)
    velocities: tuple[int, int] = (0, 127)
    generators: dict[int, int] = field(default_factory=dict)


@dataclass
class Preset:
    name: str
    program: int
    zones: list[Zone]
    kit: bool = False


def write(path: Path, title: str, about: str, presets: list[Preset]) -> None:
    samples = list(dict.fromkeys(z.sample for p in presets for z in p.zones))
    number = {s: i for i, s in enumerate(samples)}
    pcm, headers, at = [], b"", 0
    for s in samples:
        n = len(s.data)
        pcm += [np.clip(np.round(np.asarray(s.data) * 32767), -32768, 32767).astype("<i2"),
                np.zeros(GUARD, "<i2")]
        begin, end = s.loop or (0, n)
        root = round(s.root)
        headers += struct.pack("<20sIIIIIBbHH", _text(s.name), at, at + n, at + begin, at + end,
                               s.rate, root, round(100 * (root - s.root)), 0, 1)
        at += n + GUARD

    presets = sorted(presets, key=lambda p: (p.kit, p.program))
    phdr = pbag = pgen = inst = ibag = igen = b""
    bags = gens = 0
    for i, p in enumerate(presets):
        phdr += struct.pack("<20sHHHIII", _text(p.name), p.program, KIT_BANK if p.kit else 0, i, 0, 0, 0)
        pbag += struct.pack("<HH", i, 0)
        pgen += struct.pack("<HH", _INSTRUMENT, i)
        inst += struct.pack("<20sH", _text(p.name), bags)
        for z in p.zones:
            ibag += struct.pack("<HH", gens, 0)
            own = [(_KEYS, z.keys[0] | z.keys[1] << 8), (_VELOCITIES, z.velocities[0] | z.velocities[1] << 8),
                   *sorted(z.generators.items()), (_MODES, 1 if z.sample.loop else 0),
                   (_SAMPLE, number[z.sample])]  # which must come last
            for generator, amount in own:
                igen += struct.pack("<HH", generator, amount & 0xFFFF)
            bags, gens = bags + 1, gens + len(own)
    count = len(presets)
    # each list ends with an entry that only says where the last one stops
    phdr += struct.pack("<20sHHHIII", b"EOP", 0, 0, count, 0, 0, 0)
    pbag += struct.pack("<HH", count, 0)
    inst += struct.pack("<20sH", b"EOI", bags)
    ibag += struct.pack("<HH", gens, 0)
    headers += struct.pack("<20sIIIIIBbHH", b"EOS", 0, 0, 0, 0, 0, 0, 0, 0, 0)
    nothing = {"mod": bytes(10), "gen": bytes(4)}

    info = _chunk("ifil", struct.pack("<HH", 2, 1)) + b"".join(
        _chunk(name, _line(text)) for name, text in (("isng", "EMU8000"), ("INAM", title), ("ICMT", about)))
    data = _list("INFO", info) + _list("sdta", _chunk("smpl", b"".join(x.tobytes() for x in pcm))) + _list(
        "pdta", b"".join(_chunk(name, body) for name, body in (
            ("phdr", phdr), ("pbag", pbag), ("pmod", nothing["mod"]), ("pgen", pgen + nothing["gen"]),
            ("inst", inst), ("ibag", ibag), ("imod", nothing["mod"]), ("igen", igen + nothing["gen"]),
            ("shdr", headers))))
    path.parent.mkdir(parents=True, exist_ok=True)
    own = path.with_name(path.name + ".part")
    own.write_bytes(b"RIFF" + struct.pack("<I", len(data) + 4) + b"sfbk" + data)
    own.replace(path)


def _text(name: str) -> bytes:
    return name.encode("ascii", "replace")[:19]


def _line(text: str) -> bytes:
    """Text as the header wants it: ended by a zero, or by two if that makes it even."""
    line = text.encode("ascii", "replace")[:250] + b"\0"
    return line + bytes(len(line) % 2)


def _chunk(name: str, body: bytes) -> bytes:
    return name.encode() + struct.pack("<I", len(body)) + body + bytes(len(body) % 2)


def _list(name: str, body: bytes) -> bytes:
    return _chunk("LIST", name.encode() + body)
