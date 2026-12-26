"""`orpheus fl-import`: make the sounds of an installed FL Studio playable here.

FL Studio keeps its samples as files anyone can open: WAV (often with Ogg Vorbis inside),
WavPack and FLAC. This decodes them, works out which key each one is and which drum, and
lays them out as soundfonts in <repo>/fl/. Nothing is unlocked or taken apart: presets,
plugins and the closed FLEX packs are left alone, so what a key sounds like is heard from
the sample, not read out of FL's own formats. The demo projects' content, which Image-Line
does not clear for use, is never touched.
"""

from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import fl, gm, paths
from . import soundfont as sf
from .constants import SR
from .crate import drums, dsp
from .crate.build import HATS
from .hashing import digest

TERMS = """\
These sounds belong to Image-Line and those who made them for it.

- FL Studio's manual ("Copyright Clearance") says that what comes with it, other than the
  demo projects and their content, is free to use in your own music. Only that is imported.
- Its Terms of Use are stricter: the content is "for your use only with the Software", and
  using it "as a sound library for any kind of (software) synthesizer, virtual instrument,
  sample library" is prohibited. Playing it in orpheus may well be that. It has not been
  cleared with Image-Line, so ask them, above all before you publish music made this way.
- A trial version is for private use only.
- Never pass on the files that this writes. git ignores them.

The crate (docs/AUTHORING.md) has sounds of the same kind with no strings attached.
"""
AUDIO = (".wav", ".wv", ".flac", ".ogg", ".mp3")
LONGEST_S = 7.0  # of a note that does not loop
LONGEST_LOOP_S = 14.0
EVERY = 3  # keys between samples, for a piano with all 88
LAYERS = 3
TWINS = 2  # kits made of a pack with many of each drum
KIND = {"Bass": "bass", "Guitar": "guitar", "Keyboard": "keys", "Orchestral": "orchestral"}


@dataclass
class Sound:
    """A decoded file."""
    path: Path
    data: np.ndarray  # frames x channels, at SR
    loop: tuple[int, int] | None  # frames


@dataclass
class Found:
    name: str
    family: str
    kit: bool
    source: str  # the folder it came from
    zones: list[sf.Zone]


def fl_import(install: str, agreed: bool = False) -> None:
    packs = find_packs(Path(install).expanduser())
    print(TERMS)
    if not agreed and not _agrees():
        print("Nothing was imported.")
        return
    paths.require_tool("ffmpeg")
    out = fl.folder()
    out.mkdir(exist_ok=True)
    print(f"reading {packs}")
    sounds: dict[str, dict] = {}
    for found in [*instruments(packs), *kits(packs)]:
        file = _write(out, found)
        sounds[found.name] = {"file": file.name, "family": found.family, "kit": found.kit, "from": found.source}
        print(f"  {found.name:28s} {found.family:18s} {found.source}", flush=True)
    if not sounds:
        raise RuntimeError(f"no sounds found in {packs}")
    (out / "catalog.json").write_text(json.dumps({"sounds": sounds}, indent=1) + "\n", encoding="utf-8")
    for old in set(out.glob("*.sf2")) - {out / about["file"] for about in sounds.values()}:
        old.unlink()
    kit = sum(about["kit"] for about in sounds.values())
    print(f"{len(sounds) - kit} instruments and {kit} kits in {out}\n"
          'Parts play them by "fl_sound": "<name>", or pick them in the studio.')


def _agrees() -> bool:
    if not sys.stdin.isatty():
        raise RuntimeError("to import without being asked, say that you own FL Studio and have "
                           "read this: --i-own-fl-studio")
    return input("I own FL Studio, and it is up to me to keep to its terms [y/N] ").strip().lower() in ("y", "yes")


def find_packs(install: Path) -> Path:
    """Where the samples are, given any folder around them."""
    for inside in ("", "Data/Patches/Packs", "Patches/Packs", "Packs",
                   "Contents/Resources/FL/Data/Patches/Packs"):  # the last on a Mac
        packs = install / inside
        if packs.name == "Packs" and (packs / "Drums").is_dir():
            return packs.resolve()
    raise FileNotFoundError(f"{install} is not an FL Studio folder: it has no Data/Patches/Packs")


def _write(out: Path, found: Found) -> Path:
    file = out / f"{found.name}.part"
    sf.write(file, found.name, "From an installed FL Studio. Not to be passed on.",
             [sf.Preset(found.name, 0, found.zones, kit=found.kit)])
    # its version is in its name, since renders are remembered by that
    final = out / f"{found.name}-{digest(file.read_bytes())[:10]}.sf2"
    file.replace(final)
    return final


# ------------------------------------------------------------------ files
def _audio(folder: Path) -> list[Path]:
    def order(p: Path) -> list:  # 2 before 10
        return [int(s) if s.isdigit() else s.lower() for s in re.split(r"(\d+)", p.name)]
    return sorted((p for p in folder.iterdir() if p.suffix.lower() in AUDIO), key=order) if folder.is_dir() else []


def read(path: Path) -> Sound | None:
    """None if it cannot be read, or is silent."""
    blob = path.read_bytes()
    rate, loop = SR, None
    if blob[:4] == b"RIFF":
        chunks = _chunks(blob)
        kind, _, rate = struct.unpack("<HHI", chunks.get(b"fmt ", b"\1\0\1\0" + struct.pack("<I", SR))[:8])
        about = chunks.get(b"smpl", b"")
        if len(about) >= 52 and struct.unpack("<I", about[28:32])[0]:
            loop = struct.unpack("<II", about[44:52])
        if (at := blob.find(b"OggS")) >= 0 and kind != 1:  # an Ogg file in a WAV one
            blob = _first_stream(blob, at)
    done = subprocess.run(
        [paths.require_tool("ffmpeg"), "-v", "error", "-i", "pipe:0", "-map", "0:a:0", "-ac", "2", "-ar", str(SR),
         "-f", "f32le", "-"], input=blob, capture_output=True)
    data = np.frombuffer(done.stdout[:len(done.stdout) // 8 * 8], "<f4").reshape(-1, 2).astype(float)
    if len(data) < 64 or np.abs(data).max() < 1e-4:
        return None
    if loop:
        first, last = (round(v * SR / rate) for v in loop)
        loop = (first, last + 1) if 0 <= first < last - 32 and last < len(data) else None
    return Sound(path, data, loop)


def _first_stream(blob: bytes, at: int) -> bytes:
    """An Ogg file without what else runs along in it, such as FL's own copy of the frames
    around a loop, which ffmpeg cannot name and stops at."""
    pages, first = [], blob[at + 14:at + 18]
    while blob[at:at + 4] == b"OggS" and at + 27 <= len(blob):
        segments = blob[at + 26]
        end = at + 27 + segments + sum(blob[at + 27:at + 27 + segments])
        if blob[at + 14:at + 18] == first:
            pages.append(blob[at:end])
        at = end
    return b"".join(pages)


def _chunks(blob: bytes) -> dict[bytes, bytes]:
    out: dict[bytes, bytes] = {}
    at = 12
    while at + 8 <= len(blob):
        size = struct.unpack("<I", blob[at + 4:at + 8])[0]
        out.setdefault(blob[at:at + 4], blob[at + 8:at + 8 + size])
        at += 8 + size + size % 2
    return out


def _read_all(files: list[Path]) -> list[Sound]:
    with ThreadPoolExecutor() as pool:
        return [s for s in pool.map(read, files) if s]


# ------------------------------------------------------------------ pitched sounds
def instruments(packs: Path) -> Iterator[Found]:
    # sets of samples up the keyboard
    sets = [(folder, KIND.get(folder.parent.name, "more"), "") for folder in _folders(packs / "Instruments", 2)]
    legacy = packs / "Legacy" / "Instruments"
    sets += [(folder, "legacy", "legacy ") for depth in (2, 3) for folder in _folders(legacy, depth)]
    for folder, kind, prefix in sets:
        files = _audio(folder)
        if len(files) < 4:
            continue
        name = folder.name if kind in ("keys", "orchestral", "legacy", "more") or kind in folder.name.lower() else (
            f"{folder.name} {kind}")
        if zones := _across_keys(_read_all(files), bass="bass" in str(folder.relative_to(packs)).lower()):
            yield Found(_slug(prefix + name), f"FL {kind}", False, str(folder.relative_to(packs)), zones)
    # and single samples, for all keys
    for folder in _folders(legacy, 1):
        named: dict[str, list[Path]] = defaultdict(list)  # the same at two pitches is one
        for path in _audio(folder):
            named[_slug(re.sub(r"_[A-G]#?\d$", "", path.stem))].append(path)
        for name, files in named.items():
            if zones := _across_keys(_read_all(files), bass=folder.name == "Bass"):
                yield Found(name, f"FL {folder.name.lower()}", False, str(files[0].relative_to(packs)), zones)


def _folders(top: Path, depth: int) -> list[Path]:
    return sorted(p for p in top.glob("/".join("*" * depth)) if p.is_dir())


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _words(name)).strip("_")


def _words(name: str) -> str:
    """`FLS_HatCl 01` -> "fls hat cl 01"."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).replace("_", " ").lower()


def _across_keys(sounds: list[Sound], bass: bool) -> list[sf.Zone]:
    by_key: dict[int, list[tuple[float, Sound]]] = defaultdict(list)
    for sound in sounds:
        root = _root(sound, several=len(sounds) > 1)
        if root is not None:
            by_key[round(root)].append((root, sound))
    keys: list[int] = []
    for key in sorted(by_key):
        if not keys or key - keys[-1] >= EVERY:
            keys.append(key)
    out = []
    for i, key in enumerate(keys):
        reach = (0 if i == 0 else (keys[i - 1] + key) // 2 + 1, 127 if i == len(keys) - 1 else (key + keys[i + 1]) // 2)
        # several for one key: played softer and louder
        layers = _spread(sorted(by_key[key], key=lambda s: dsp.loudness(s[1].data.mean(1))), LAYERS)
        for (root, sound), velocities in zip(layers, _velocities(len(layers))):
            out += _sides(sound, root, reach, velocities, bass)
    return out


def _spread(items: list, most: int) -> list:
    if len(items) <= most:
        return items
    return [items[round(i * (len(items) - 1) / (most - 1))] for i in range(most)]


def _velocities(count: int) -> list[tuple[int, int]]:
    edges = {1: [0, 128], 2: [0, 84, 128], 3: [0, 62, 98, 128]}[count]
    return [(a, b - 1) for a, b in zip(edges, edges[1:])]


def _sides(sound: Sound, root: float, keys: tuple[int, int], velocities: tuple[int, int], bass: bool) -> list[sf.Zone]:
    x, loop = sound.data, sound.loop
    if loop and loop[1] > LONGEST_LOOP_S * SR:
        loop = None
    x = x[:loop[1] + 8] if loop else x[:round(LONGEST_S * SR)]
    mid = x.mean(1)
    level = -9.5 if bass else -13.0
    gain = 10 ** (level / 20) / max(np.sqrt((mid[:round(0.3 * SR)] ** 2).mean()) if bass else dsp.loudness(mid), 1e-6)
    wide = np.square(x[:, 0] - x[:, 1]).sum() > 0.02 * np.square(x).sum()
    generators = {sf.ATTACK: sf.seconds(0.001), sf.RELEASE: sf.seconds(0.3 if loop else 0.16)}
    out = []
    for side, channel in ((-500, x[:, 0]), (500, x[:, 1])) if wide else ((0, mid),):
        y = dsp.fitted(channel * gain)
        if not loop:
            y = dsp.trimmed(y)
        sample = sf.Sample(f"{sound.path.stem[-16:]}{'LCR'[(side > 0) + (side >= 0)]}", y, root, SR, loop)
        out.append(sf.Zone(sample, keys, velocities, {**generators, sf.PAN: side}))
    return out


def _root(sound: Sound, several: bool) -> float | None:
    """The key a sample sounds like, by ear: files that say it do not agree on which octave
    is which. One of `several` without a pitch is better left out."""
    heard, clarity = pitch(sound.data.mean(1))
    if heard is not None and clarity >= 0.6 and 0 < (key := 69 + 12 * np.log2(heard / 440)) < 127:
        return key
    return None if several else 60.0


def pitch(x: np.ndarray) -> tuple[float | None, float]:
    """Its pitch in Hz a moment after it was struck, and how clear that is, 0..1: the
    shortest shift at which it lies on itself nearly as well as at the best one."""
    loud = int(np.argmax(np.abs(x) > 0.3 * np.abs(x).max()))
    x = x[loud + SR // 20:][:SR // 3]
    n = len(x)
    if n < SR // 20:
        return None, 0.0
    x = x - x.mean()
    size = 1 << int(np.ceil(np.log2(2 * n)))
    same = np.fft.irfft(np.abs(np.fft.rfft(x, size)) ** 2)[:n]
    power = np.concatenate([[0], np.cumsum(x ** 2)])
    lags = np.arange(n)
    score = 2 * same / np.maximum(power[n - lags] + power[n] - power[lags], 1e-12)
    most = min(n // 2, SR // 24)
    # past the first dip, or no shift at all would win
    start = int(np.argmax(score[:most] < 0))
    if score[start] >= 0:
        return None, 0.0
    peaks = [i for i in range(max(start, 8), most - 1) if score[i - 1] < score[i] >= score[i + 1]]
    if not peaks:
        return None, 0.0
    best = max(score[i] for i in peaks)
    i = next(i for i in peaks if score[i] >= 0.92 * best)
    a, b, c = score[i - 1:i + 2]
    return _in_tune(x, SR / (i + 0.5 * (a - c) / (a - 2 * b + c))), float(best)


def _in_tune(x: np.ndarray, near: float) -> float:
    """The pitch to the cent, by its first partials: those of a piano's strings are
    sharp, and more so the higher, which pulls on the shift."""
    size = 1 << 18
    spectrum = np.abs(np.fft.rfft(x * np.hanning(len(x)), size))
    tries = near * 2 ** (np.arange(-60, 61) / 1200)
    score = sum(np.interp(n * tries * size / SR, np.arange(len(spectrum)), spectrum) / n ** 0.5 for n in range(1, 5))
    return float(tries[np.argmax(score)])


# ------------------------------------------------------------------ drums
# How drums are called, looked for in this order in the words of a file's name.
_NAMES = [(drum, re.compile(words)) for drum, words in (
    ("", r"\brev|half|flam|fx|\bride\b.*choke"),
    ("ride_bell", r"ride ?bell"), ("ride", r"\bride"), ("crash", r"crash|splash|cymbal|\bcy\b|\becym"),
    ("hat_open", r"\bo ?(hi )?hat|\bohh|\boh\b|open.*hat|hat ?op|hh open"),
    ("hat_pedal", r"hat ?pd|pedal|hat ?foot"),
    ("hat_closed", r"hat|\bhh\b|\bch\b|cl ?hh|h close"),
    ("rim", r"\brim|sd ?st|side ?stick"), ("snare", r"snare|\bsnr|\bsd\b"), ("clap", r"clap"),
    ("kick", r"kick|\bbd\b"),
    ("tom_low", r"tom ?f\b|floor|low ?tom|tom ?(low|l)\b|\bl tom"),
    ("tom_high", r"hi(gh)? ?tom|tom ?(high|n)\b|\bh tom"), ("tom_mid", r"\bm(id)? ?tom|tom ?(mid|m)\b|\btom\b"),
    ("cabasa", r"cabasa"), ("shaker", r"shake|\begg|\bma\b"), ("tambourine", r"tamb"), ("cowbell", r"cow ?b|\bcb\b"),
    ("conga_high", r"\bhc\b"), ("conga_low", r"\blc\b|conga"), ("claves", r"\bclav|\bcl\b"),
    ("triangle_mute", r"tri ?mute"), ("triangle_open", r"triangle"), ("woodblock_high", r"wood ?bl|\bwood\b"))]
NEEDED = ("kick", "snare", "hat_closed")  # to call it a kit


def _drum(path: Path) -> tuple[str, str]:
    """Which drum a file is, "" if none, and the words before that: whose it is."""
    words = re.sub(r"(ogg)?$", "", _words(path.stem))
    for drum, name in _NAMES:
        if at := name.search(words):
            return drum, re.sub(r"[^a-z0-9 ]|\b[co]$", "", words[:at.start()].strip()).strip()
    return "", ""


def kits(packs: Path) -> Iterator[Found]:
    # packs that sort drums by kind: a kit is what has the same name in all of them
    for pack in (packs / "Drums", packs / "Drums (ModeAudio)"):
        sets: dict[str, dict[str, list[Path]]] = defaultdict(lambda: defaultdict(list))
        for kind in _folders(pack, 1):
            for path in _audio(kind) if kind.name != "Kits" else []:
                drum, whose = _drum(path)
                if drum:
                    sets[whose][drum].append(path)
        for whose, found in sorted(sets.items()):
            if not whose or not all(found.get(d) for d in NEEDED):
                continue
            twins = min(TWINS, *(len(found[d]) for d in NEEDED)) if min(len(found[d]) for d in NEEDED) > 3 else 1
            for i in range(twins):  # one of each, from different places in the list
                picked = {d: [files[i * len(files) // twins]] for d, files in found.items()}
                yield _kit(f"{whose} kit" + (f" {i + 1}" if twins > 1 else ""), "FL kits" if pack.name == "Drums" else
                           "FL ModeAudio kits", f"{pack.name}/*/{whose}*", picked)
    # and folders that are kits, where several of one drum are played softer and louder
    for top, prefix in ((packs / "Drums" / "Kits", ""), (packs / "Legacy" / "Drums" / "Kits", "legacy "),
                        (packs / "Legacy" / "Drums", "legacy ")):
        for folder in _folders(top, 1):
            if folder.name == "Kits":
                continue
            found = defaultdict(list)
            for path in [*_audio(folder), *(f for sub in _folders(folder, 1) for f in _audio(sub))]:
                if drum := _drum(path)[0]:
                    found[drum].append(path)
            if all(found.get(d) for d in NEEDED):
                alike = top.name == "Kits" and not prefix
                picked = {d: files if alike else files[:1] for d, files in found.items()}
                name = re.sub(r"\bkit\b", "", folder.name, flags=re.I)
                yield _kit(f"{prefix}{name} kit", "FL kits" if alike else "FL legacy kits",
                           str(folder.relative_to(packs)), picked)


def _kit(name: str, family: str, source: str, files: dict[str, list[Path]]) -> Found:
    sounds = {drum: _read_all(paths_) for drum, paths_ in files.items()}
    for near, far, by in (("tom_low", "tom_mid", -4), ("tom_high", "tom_mid", 4), ("tom_mid", "tom_low", 4),
                          ("conga_high", "conga_low", 4), ("woodblock_low", "woodblock_high", -5)):
        if not sounds.get(near) and sounds.get(far):  # one drum, tuned
            sounds[near] = [Sound(s.path, _tuned(s.data, by), None) for s in sounds[far][:1]]
    for near, far in (("snare_soft", "snare"), ("kick_soft", "kick"), ("hat_pedal", "hat_closed")):
        sounds[near] = sounds.get(near) or sounds.get(far, [])
    zones = []
    ours = _ours()  # for what it does not have
    for drum, key in gm.DRUMS.items():
        layers = _spread(sorted(sounds.get(drum) or [], key=lambda s: dsp.loudness(s.data.mean(1), 0.05)), LAYERS)
        generators = {sf.KEY_TRACKING: 0, sf.RELEASE: sf.seconds(12), sf.ATTACK: sf.seconds(0.001),
                      **({sf.EXCLUSIVE: 1} if drum in HATS else {})}
        heard = [dsp.levelled(dsp.trimmed(s.data.mean(1)[:round(4 * SR)]), drums.level(drum), 0.05) for s in layers] or [ours[drum]]
        for x, velocities in zip(heard, _velocities(len(heard))):
            zones.append(sf.Zone(sf.Sample(f"{drum}{velocities[0]}", x, key), (key, key), velocities, generators))
    return Found(_slug(name), family, True, source, zones)


@lru_cache
def _ours() -> dict[str, np.ndarray]:
    return drums.kit("knock_kit")


def _tuned(x: np.ndarray, semitones: float) -> np.ndarray:
    at = np.arange(0, len(x) - 1, 2 ** (semitones / 12))
    return np.stack([np.interp(at, np.arange(len(x)), channel) for channel in x.T], 1)
