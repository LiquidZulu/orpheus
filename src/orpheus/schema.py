"""Loading, merging and resolving genre docs, video docs and overrides.

Merge order (later wins):
    built-in defaults < genre doc < cue.overrides < UI/live overrides
then the cue's vibe macros (energy / tension / brightness) scale the result
deterministically. Numeric values are clamped, unknown keys produce
warnings rather than errors, so imperfect LLM output degrades gracefully.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from . import automation, paths, rng
from .composer import grid

GENRE_DEFAULTS: dict[str, Any] = {
    "orpheus": 1,
    "name": "unnamed",
    "description": "",
    "soundfont": "generaluser",
    "tempo": {"min": 72, "max": 96},
    "swing": 0.5,
    "swing_grid": "8th",  # or "16th": which notes swing moves
    "key": {"roots": ["C"], "modes": ["minor"]},
    "energy_curve": "arc",
    "sections": [],  # what the song is made of, if not one of FORMS
    "harmony": {
        "progressions": [["i", "VI", "III", "VII"]],
        "bars_per_chord": 2,
        "extensions": 0.5,
        "voicing": "close",
        "contrast": 0.6,
    },
    "parts": {
        "chords": {
            "enabled": True, "instrument": "electric_piano_1", "octave": 4,
            "pattern": "sustained", "velocity": 64, "humanize": 0.015,
            "gain": 0.8, "reverb": 0.25, "activation": 0.15,
        },
        "pad": {
            "enabled": True, "instrument": "warm_pad", "octave": 3,
            "velocity": 50, "gain": 0.45, "reverb": 0.5, "activation": 0.0,
        },
        "bass": {
            "enabled": True, "instrument": "acoustic_bass", "octave": 2,
            "pattern": "root", "velocity": 80, "humanize": 0.01,
            "gain": 0.9, "reverb": 0.0, "activation": 0.2,
        },
        "melody": {
            "enabled": True, "instrument": "acoustic_grand_piano", "octave": 5,
            "density": 0.5, "rest": 0.3, "motif_bars": 2, "variation": 0.4,
            "range": 14, "velocity": 72, "humanize": 0.02,
            "gain": 0.75, "reverb": 0.3, "activation": 0.45,
        },
        "arp": {
            "enabled": False, "instrument": "vibraphone", "octave": 5,
            "rate": "8th", "span": 12, "pattern": "updown", "variation": 0.5,
            "velocity": 56,
            "humanize": 0.01, "gain": 0.5, "reverb": 0.4, "activation": 0.55,
        },
        "drums": {
            "enabled": True, "instrument": "", "style": "lofi_hiphop", "intensity": 0.7,
            "humanize": 0.02, "fills": 0.4, "gain": 0.9, "reverb": 0.08,
            "activation": 0.3,
        },
        "texture": {"type": "none", "gain": 0.18},
    },
    "fx": {
        "master": {
            "highpass_hz": 35, "lowpass_hz": 16000, "reverb": 0.15,
            "compress": 0.35, "saturation": 0.12, "wow_flutter": 0.0,
            "pump": 0.0,
        },
    },
    "mix": {"master_gain": 0.9, "target_rms_db": -17.0},
}

CUE_DEFAULTS: dict[str, Any] = {
    "genre": "",
    "duration": 60,
    "energy": 0.6,
    "tension": 0.3,
    "brightness": 0.5,
    "seed": "",
    "notes": "",
    "overrides": {},
}

# what a cue has at its top level, and overrides too
MACROS = ("energy", "tension", "brightness", "duration", "seed", "genre")

# What a section can be, and how much of the song's energy it plays with.
SECTION_TYPES: dict[str, float] = {
    "intro": 0.55, "build": 0.8, "rise": 0.85, "peak": 1.0, "break": 0.5, "body": 1.0,
    "ease": 0.8, "calm": 0.6, "outro": 0.65, "custom": 1.0}  # that one may have a `name`
MOODS = ("energy", "tension", "brightness")  # a section may have its own of these
MAX_SECTIONS = 24
# What may be different about a part in one section, and which parts have it
# (None: all with notes), by their role.
SECTION_PART: dict[str, tuple[str, ...] | None] = {
    "enabled": None, "instrument": None, "aux_patch": None, "fl_sound": None,
    "gain": None, "octave": ("pad", "chords", "bass", "arp", "melody"),
    "pattern": ("chords", "bass", "arp"), "style": ("drums",)}


def _form(*sections: tuple) -> list[dict]:
    return [dict(zip(("type", "share", "level"), s)) for s in sections]


# `energy_curve` -> its sections
FORMS: dict[str, list[dict]] = {
    "flat": _form(("intro", 1, 0.7), ("body", 6), ("outro", 1, 0.8)),
    "arc": _form(("intro", 1), ("build", 2), ("peak", 3), ("outro", 1)),
    "rise": _form(("intro", 1, 0.5), ("build", 2, 0.7), ("rise", 2), ("peak", 3)),
    "fall": _form(("peak", 3), ("ease", 2), ("calm", 2), ("outro", 1, 0.5)),
    # build, drop-in, mid-piece breakdown, return: the classic electronic
    # score shape (and LEMMiNO's measured one)
    "arc_break": _form(("intro", 1), ("build", 2), ("peak", 2), ("break", 1), ("peak", 2),
                       ("outro", 1, 0.6)),
}

# Switches for how the engine works, in a cue's `toggles`. They are for the odd song
# that needs one: docs/AUTHORING.md tells authors to leave them alone. What each
# is for is in desk.TOGGLES.
TOGGLES: dict[str, bool] = {"skip_aux_silence": True, "exact_sections": False, "plain_trims": False}

# The parts with notes that every song has. Others can be added, under any name: their
# `role` is the one of these that they play like.
PLAYED = ["pad", "chords", "bass", "arp", "melody", "drums"]
MAX_ADDED = 16

SWING_GRIDS = ("8th", "16th")

# modes ordered bright -> dark, used by the tension macro
_MODE_DARKNESS = ["lydian", "major", "ionian", "mixolydian", "dorian",
                  "melodic_minor", "minor", "aeolian", "harmonic_minor",
                  "phrygian"]

_CLAMPS: dict[str, tuple[float, float]] = {
    "swing": (0.5, 0.8),
    "harmony.extensions": (0.0, 1.0),
    "harmony.contrast": (0.0, 1.0),
    "harmony.bars_per_chord": (1, 4),
    "fx.master.highpass_hz": (20, 400),
    "fx.master.lowpass_hz": (500, 20000),
    "fx.master.reverb": (0.0, 1.0),
    "fx.master.compress": (0.0, 1.0),
    "fx.master.saturation": (0.0, 1.0),
    "fx.master.wow_flutter": (0.0, 1.0),
    "fx.master.pump": (0.0, 1.0),
    "mix.master_gain": (0.0, 2.0),
    "mix.target_rms_db": (-30.0, -8.0),
}
_PART_CLAMPS: dict[str, tuple[float, float]] = {
    "octave": (0, 8), "velocity": (1, 127), "humanize": (0.0, 0.1),
    "gain": (0.0, 2.0), "reverb": (0.0, 1.0), "activation": (0.0, 1.0),
    "density": (0.05, 1.0), "rest": (0.0, 0.9), "motif_bars": (1, 4),
    "variation": (0.0, 1.0), "range": (5, 36), "span": (5, 24),
    "intensity": (0.05, 1.0), "fills": (0.0, 1.0),
}
# a part's channel strip: key -> (default, lowest, highest)
STRIP: dict[str, tuple[float, float, float]] = {
    "drive": (0.0, 0.0, 1.0),
    "low_cut_hz": (0, 0, 2000),
    "high_cut_hz": (20000, 200, 20000),
    "pan": (0.0, -1.0, 1.0),
    "width": (1.0, 0.0, 2.0),
}
# a band of an `eq`, in a part's strip or fx.master
EQ_TYPES = ("peak", "low_shelf", "high_shelf")
EQ_BAND: dict[str, tuple[float, float, float]] = {
    "hz": (1000, 20, 20000), "db": (0.0, -24.0, 24.0), "q": (0.7, 0.1, 12.0)}
EQ_MAX_BANDS = 8


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        # a drum grid is one drawing: never half of one and half of another
        if k != "grid" and isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def merge_overrides(base: dict, override: dict) -> dict:
    """deep_merge for docs: a part given another `aux_patch` also loses its
    `synth` settings, which were for the knobs of the old one."""
    base = copy.deepcopy(base)
    parts = override.get("parts")
    for name, part in (parts.items() if isinstance(parts, dict) else ()):
        old = (base.get("parts") or {}).get(name)
        if (isinstance(part, dict) and isinstance(old, dict) and "aux_patch" in part
                and (part["aux_patch"] or "") != (old.get("aux_patch") or "")):
            old.pop("synth", None)
    return deep_merge(base, override)


def added(spec: dict) -> list[str]:
    """The parts that not every song has. In an order that only depends on their names,
    since the order things are mixed in shows in the last bit."""
    return sorted(set(spec["parts"]) - {*PLAYED, "texture"})


def played(spec: dict) -> list[str]:
    """All parts with notes of a resolved spec."""
    return [*PLAYED, *added(spec)]


def role(spec: dict, name: str) -> str:
    return spec["parts"][name].get("role", name)


def can_be_added(name: str) -> bool:
    return bool(re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name)) and name not in (*PLAYED, "texture")


def blank_part(role: str) -> dict:
    """An added part that nothing was said about. It is off, but where a section wants it."""
    part = {**copy.deepcopy(GENRE_DEFAULTS["parts"][role]), "enabled": False, "role": role}
    _sanitize_sound(role, part, [])
    return {**part, "chain": [], "look": {}}


def _complete_added(spec: dict, warnings: list[str]) -> None:
    for i, name in enumerate(added(spec)):
        part = spec["parts"][name]
        like = part.get("role") if isinstance(part, dict) else None
        if like in PLAYED and can_be_added(name) and i < MAX_ADDED:
            spec["parts"][name] = deep_merge(blank_part(like), part)
            continue
        if like != "":  # that is one that was removed
            warnings.append(f"parts.{name}: " + (
                f"only {MAX_ADDED} parts can be added" if i >= MAX_ADDED else
                "a part's name has only a-z, 0-9 and _" if like in PLAYED else
                f"there is no such part; to add it, give it a `role`: {', '.join(PLAYED)}"))
        del spec["parts"][name]


def _default_at(dotted: str) -> Any:
    node: Any = GENRE_DEFAULTS
    for p in dotted.split("."):
        if not isinstance(node, dict) or p not in node:
            return None
        node = node[p]
    return node


def _clamp_path(spec: dict, dotted: str, lo: float, hi: float,
                warnings: list[str]) -> None:
    node: Any = spec
    parts = dotted.split(".")
    for p in parts[:-1]:
        node = node.get(p)
        if not isinstance(node, dict):
            return
    key = parts[-1]
    v = node.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        if v is not None:
            default = _default_at(dotted)
            fallback = default if isinstance(default, (int, float)) else lo
            warnings.append(
                f"{dotted}: expected a number, got {v!r}; using {fallback}")
            node[key] = fallback
        return
    if v < lo or v > hi:
        warnings.append(f"{dotted}: {v} clamped to [{lo}, {hi}]")
        node[key] = min(hi, max(lo, v))


def _sanitize(spec: dict, warnings: list[str]) -> dict:
    from . import effects, instruments  # effects needs the composer, which needs this
    for dotted, (lo, hi) in _CLAMPS.items():
        _clamp_path(spec, dotted, lo, hi, warnings)
    master = spec["fx"]["master"]
    master["eq"] = _eq(master.get("eq"), "fx.master.eq", warnings)
    _complete_added(spec, warnings)
    for pname, part in spec.get("parts", {}).items():
        if not isinstance(part, dict):
            warnings.append(f"parts.{pname}: expected an object; ignoring")
            spec["parts"][pname] = {}
            continue
        for key, (lo, hi) in _PART_CLAMPS.items():
            if key in part:
                _clamp_path(spec, f"parts.{pname}.{key}", lo, hi, warnings)
        _sanitize_sound(pname, part, warnings)
        part["chain"] = effects.clean(part.get("chain"), f"parts.{pname}.chain", pname,
                                      played(spec), warnings)
        part["look"] = automation.look(part.get("look"), f"parts.{pname}.look", warnings)
        if part.get("role", pname) == "drums" and (kit := part.get("instrument") or "") not in instruments.KITS:
            warnings.append(f"parts.{pname}.instrument: there is no kit '{kit}'; using the soundfont's")
            part["instrument"] = ""
    t = spec.get("tempo", {})
    if isinstance(t, dict):
        t["min"] = min(220, max(40, float(t.get("min", 72))))
        t["max"] = min(220, max(t["min"], float(t.get("max", 96))))
        held = t.get("bpm")  # by a ripple edit, so that the rest of the song stays as it is
        if held is not None and (isinstance(held, bool) or not isinstance(held, (int, float))
                                 or not 30 <= held <= 260):
            warnings.append(f"tempo.bpm: expected a number from 30 to 260, got {held!r}")
            held = None
        t["bpm"] = held
    if spec["swing_grid"] not in SWING_GRIDS:
        warnings.append(f"swing_grid: it is one of {', '.join(SWING_GRIDS)}, not {spec['swing_grid']!r}")
        spec["swing_grid"] = SWING_GRIDS[0]
    spec["sections"] = _sections(spec.get("sections"), warnings, roles(spec))
    progs = spec.get("harmony", {}).get("progressions")
    if not progs or not isinstance(progs, list):
        warnings.append("harmony.progressions missing; using default")
        spec["harmony"]["progressions"] = copy.deepcopy(
            GENRE_DEFAULTS["harmony"]["progressions"])
    return spec


def roles(spec: dict) -> dict[str, str]:
    """The parts with notes, and what each plays like."""
    return {name: role(spec, name) for name in played(spec)}


def _sections(given: Any, warnings: list[str], parts_: dict[str, str]) -> list[dict]:
    """A song's own sections, complete and in range; none if it has a form."""
    if given is None:
        return []
    if not isinstance(given, list) or not all(isinstance(s, dict) for s in given):
        warnings.append("sections: expected a list of objects")
        return []
    if len(given) > MAX_SECTIONS:
        warnings.append(f"sections: only the first {MAX_SECTIONS} are used")

    def number(where: str, v: Any, lo: float, hi: float) -> float | None:
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            warnings.append(f"{where}: expected a number, got {v!r}")
            return None
        if not lo <= v <= hi:
            warnings.append(f"{where}: {v} clamped to [{lo:g}, {hi:g}]")
        return min(hi, max(lo, v))

    out = []
    for i, section in enumerate(given[:MAX_SECTIONS]):
        where = f"sections[{i}]"
        kind = section.get("type", "body")
        if kind not in SECTION_TYPES:
            warnings.append(f"{where}: type is one of {', '.join(SECTION_TYPES)}, not {kind!r}")
            kind = "body"
        for key in set(section) - {"type", "share", "bars", "written", "level", "id", "parts", *MOODS, *(["name"] if kind == "custom" else [])}:
            warnings.append(f"{where}: a section has no '{key}'")
        named = {"name": str(section["name"])[:40]} if kind == "custom" and section.get("name") else {}
        clean = {"type": kind, **named, "share": number(f"{where}.share", section.get("share"), 1e-4, 1e4)}
        for key in ("bars", "written"):
            if (v := number(f"{where}.{key}", section.get(key), 1, 2000)) is not None:
                clean[key] = round(v)
        for key in ("level", *MOODS):
            if (v := number(f"{where}.{key}", section.get(key), 0.0, 1.0)) is not None:
                clean[key] = v
        if section.get("id"):
            clean["id"] = str(section["id"])
        if parts := section_parts(section.get("parts"), f"{where}.parts", warnings, parts_):
            clean["parts"] = parts
        out.append(clean)
    said = [s["share"] for s in out if s["share"] is not None]
    for s in out:
        if s["share"] is None:  # as long as the others usually are
            s["share"] = sum(said) / len(said) if said else 1
    return out


def section_parts(given: Any, where: str, warnings: list[str],
                  parts_: dict[str, str]) -> dict[str, dict]:
    """What is different about the parts in a section, without what is wrong. `parts_`:
    those of the song (`roles`)."""
    from . import instruments
    from .composer import drums, parts
    if given is None:
        return {}
    if not isinstance(given, dict):
        warnings.append(f"{where}: expected an object of part: settings")
        return {}
    options = {"pattern": lambda p: parts.PATTERNS[p], "style": lambda p: drums.STYLE_NAMES}
    out: dict[str, dict] = {}
    for name, like in parts_.items():  # in one order, whatever the doc's
        if (part := given.get(name)) is None:
            continue
        if not isinstance(part, dict):
            warnings.append(f"{where}.{name}: expected an object")
            continue
        clean = {}
        for key, whose in SECTION_PART.items():
            v = part.get(key)
            if v is None:
                continue
            at, wrong = f"{where}.{name}.{key}", None
            if whose and like not in whose:
                wrong = f"there is no such setting for {name}"
            elif key == "enabled":
                wrong = None if isinstance(v, bool) else f"expected true or false, got {v!r}"
            elif key == "instrument":
                try:
                    instruments.check(v, like)
                except ValueError as e:
                    wrong = str(e)
            elif key in ("aux_patch", "fl_sound"):
                wrong = None if isinstance(v, str) else f"expected a name, got {v!r}"
            elif key in options:
                known = options[key](like)
                wrong = None if v in known else f"it is one of {', '.join(known)}, not {v!r}"
            else:
                lo, hi = _PART_CLAMPS[key]
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    wrong = f"expected a number, got {v!r}"
                elif not lo <= v <= hi:
                    warnings.append(f"{at}: {v} clamped to [{lo:g}, {hi:g}]")
                    v = min(hi, max(lo, v))
            if wrong:
                warnings.append(f"{at}: {wrong}")
            else:
                clean[key] = v
        for key in set(part) - set(SECTION_PART):
            warnings.append(f"{where}.{name}: '{key}' cannot differ in a section; only "
                            f"{', '.join(SECTION_PART)} can")
        if clean:
            out[name] = clean
    for name in set(given) - set(parts_):
        warnings.append(f"{where}: there is no part '{name}'")
    return out


def section_ids(entries: list[dict]) -> list[str]:
    """What the random choices of each section go by: its `id`, or else its type and
    which of those it is."""
    seen: dict[str, int] = {}
    out = []
    for s in entries:
        if "id" not in s:
            seen[s["type"]] = seen.get(s["type"], 0) + 1
        out.append(s.get("id") or f"{s['type']}/{seen[s['type']]}")
    return out


def identified(entries: list[dict]) -> list[dict]:
    """The same with their ids written down, so that they keep their music when
    others come, go or trade places. Those with `"id": None` are new."""
    ids = section_ids([s for s in entries if "id" not in s or s["id"]])
    taken, old, out = set(ids), iter(ids), []
    for s in entries:
        if "id" in s and not s["id"]:
            n = next(n for n in range(1, len(entries) + len(taken) + 2) if f"{s['type']}/{n}" not in taken)
            name = f"{s['type']}/{n}"
            taken.add(name)
        else:
            name = next(old)
        out.append({**s, "id": name})
    return out


def sections(spec: dict) -> list[dict]:
    """What a resolved spec is made of: its own sections, or its form's."""
    return spec["sections"] or FORMS.get(spec.get("energy_curve"), FORMS["arc"])


def _eq(bands: Any, where: str, warnings: list[str]) -> list[dict]:
    """An equalizer's bands, complete and in range."""
    if bands is None:
        return []
    if not isinstance(bands, list) or not all(isinstance(b, dict) for b in bands):
        warnings.append(f"{where}: expected a list of bands")
        return []
    if len(bands) > EQ_MAX_BANDS:
        warnings.append(f"{where}: only the first {EQ_MAX_BANDS} bands are used")
    out = []
    for band in bands[:EQ_MAX_BANDS]:
        shape = band.get("type", "peak")
        if shape not in EQ_TYPES:
            warnings.append(f"{where}: type is one of {', '.join(EQ_TYPES)}, not {shape!r}")
            shape = "peak"
        clean = {"type": shape}
        for key, (default, lo, hi) in EQ_BAND.items():
            v = band.get(key, default)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                warnings.append(f"{where}: {key}: expected a number, got {v!r}")
                v = default
            clean[key] = min(hi, max(lo, v))
        out.append(clean)
    return out


def _sanitize_sound(pname: str, part: dict, warnings: list[str]) -> None:
    """`strip` complete and in range; `synth` a dict of numbers; a valid `grid`."""
    given = part.get("strip")
    given = given if isinstance(given, dict) else {}
    for key in set(given) - set(STRIP) - {"eq"}:
        warnings.append(f"parts.{pname}.strip: no control called '{key}'")
    part["strip"] = {}
    for key, (default, lo, hi) in STRIP.items():
        v = given.get(key, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            warnings.append(f"parts.{pname}.strip.{key}: expected a number, got {v!r}")
            v = default
        part["strip"][key] = min(hi, max(lo, v))
    part["strip"]["eq"] = _eq(given.get("eq"), f"parts.{pname}.strip.eq", warnings)

    synth = part.get("synth")
    synth = synth if isinstance(synth, dict) else {}
    part["synth"] = {}
    for key, v in synth.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            warnings.append(f"parts.{pname}.synth.{key}: expected a number, got {v!r}")
        else:
            part["synth"][key] = v

    if part.get("grid") is not None:
        if isinstance(part["grid"], dict):
            grid.parse(part["grid"], warnings)
        else:
            warnings.append(f"parts.{pname}.grid: expected an object of drum: steps")
            part["grid"] = None


def _toggles(cue: Any, live: Any, warnings: list[str]) -> dict[str, bool]:
    """All of them: as they are by default, in the cue, or changed since."""
    out = dict(TOGGLES)
    for given in (cue, live):
        if given is not None and not isinstance(given, dict):
            warnings.append(f"toggles: expected an object, got {given!r}")
            continue
        for name, on in (given or {}).items():
            if name not in TOGGLES:
                warnings.append(f"toggles: there is no '{name}'")
            elif not isinstance(on, bool):
                warnings.append(f"toggles.{name}: expected true or false, got {on!r}")
            else:
                out[name] = on
    return out


def load_json(path: Path) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path}: invalid JSON ({e})") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path}: top level must be a JSON object")
    return data


def genre_path(name: str) -> Path:
    p = Path(name)
    if p.suffix == ".json" and p.exists():
        return p
    return paths.genres_dir() / f"{name}.json"


def load_genre(name: str) -> dict:
    p = genre_path(name)
    if not p.exists():
        known = sorted(f.stem for f in paths.genres_dir().glob("*.json"))
        raise FileNotFoundError(
            f"genre '{name}' not found. Known genres: {', '.join(known) or '(none)'}")
    return load_json(p)


def video_path(name: str) -> Path:
    p = Path(name)
    if p.suffix == ".json" and p.exists():
        return p
    return paths.videos_dir() / f"{name}.json"


def load_video(name: str) -> dict:
    p = video_path(name)
    if not p.exists():
        known = sorted(f.stem for f in paths.videos_dir().glob("*.json"))
        raise FileNotFoundError(
            f"video '{name}' not found. Known videos: {', '.join(known) or '(none)'}")
    doc = load_json(p)
    if "cues" not in doc or not isinstance(doc["cues"], list) or not doc["cues"]:
        raise ValueError(f"{p}: video doc needs a non-empty 'cues' array")
    seen = set()
    for i, cue in enumerate(doc["cues"]):
        if not isinstance(cue, dict) or "id" not in cue:
            raise ValueError(f"{p}: cue #{i} needs an 'id'")
        if cue["id"] in seen:
            raise ValueError(f"{p}: duplicate cue id '{cue['id']}'")
        seen.add(cue["id"])
    return doc


def apply_vibes(spec: dict, cue: dict) -> dict:
    """Deterministically scale the resolved spec by the cue's vibe macros."""
    energy = min(1.0, max(0.0, float(cue.get("energy", 0.6))))
    tension = min(1.0, max(0.0, float(cue.get("tension", 0.3))))
    brightness = min(1.0, max(0.0, float(cue.get("brightness", 0.5))))

    spec["_derived"] = {
        "energy": energy, "tension": tension, "brightness": brightness,
    }

    # scales are applied downstream (composer/pipeline) so the doc values —
    # and the dials showing them — stay WYSIWYG
    return spec


def density_scale(energy: float) -> float:
    return 0.6 + 0.8 * energy


def drum_scale(energy: float) -> float:
    return 0.55 + 0.9 * energy


def lowpass_scale(brightness: float) -> float:
    return 0.55 + 0.9 * brightness


def chromatic(tension: float) -> float:
    return 0.25 * tension


def mode_for(modes: list[str], tension: float) -> str:
    """Tension picks darker modes from the genre's list."""
    ranked = sorted(
        modes,
        key=lambda m: _MODE_DARKNESS.index(m) if m in _MODE_DARKNESS else 5,
    )
    return ranked[round(tension * (len(ranked) - 1))]


# keys outside `parts` that may also be given as a list of options
_CHOICE_PATHS = (("energy_curve",), ("soundfont",), ("harmony", "voicing"),
                 ("harmony", "bars_per_chord"))


def resolve_choices(spec: dict, labels: tuple) -> dict:
    """Genre docs may give a list of options for any part setting (e.g.
    "instrument": ["celesta", "vibraphone"]) and for the keys above; each
    cue picks one, seeded by (video seed, cue id, cue seed, path), so
    cues sharing a genre still differ while staying reproducible."""
    def pick(node: dict, key: str, path: str) -> None:
        v = node.get(key)
        if isinstance(v, list):
            node[key] = (rng.stream(*labels, "choice", path).choice(v)
                         if v else _default_at(path))

    for pname, part in (spec.get("parts") or {}).items():
        if isinstance(part, dict):
            for key in set(part) - {"chain"}:  # that is a list by itself
                pick(part, key, f"parts.{pname}.{key}")
    for path in _CHOICE_PATHS:
        node = spec
        for k in path[:-1]:
            node = node.get(k) if isinstance(node, dict) else None
        if isinstance(node, dict):
            pick(node, path[-1], ".".join(path))
    return spec


def resolve_cue(video: dict, cue_id: str,
                live_overrides: dict | None = None) -> tuple[dict, dict, list[str]]:
    """Return (resolved_spec, resolved_cue, warnings) for one cue."""
    warnings: list[str] = []
    cue_raw = next((c for c in video["cues"] if c.get("id") == cue_id), None)
    if cue_raw is None:
        ids = [c.get("id") for c in video["cues"]]
        raise KeyError(f"cue '{cue_id}' not in video. Cues: {', '.join(map(str, ids))}")
    cue = deep_merge(CUE_DEFAULTS, cue_raw)
    live = copy.deepcopy(live_overrides or {})
    # vibe macros may be overridden live, at the top level of overrides
    for macro in MACROS:
        if macro in live:
            cue[macro] = live.pop(macro)
    toggles = _toggles(cue.get("toggles"), live.pop("toggles", None), warnings)

    if not cue.get("genre"):
        raise ValueError(f"cue '{cue_id}' has no 'genre'")
    genre = load_genre(cue["genre"])

    spec = deep_merge(GENRE_DEFAULTS, genre)
    spec = merge_overrides(spec, cue.get("overrides") or {})
    spec = merge_overrides(spec, live)
    video_seed = str(video.get("seed", video.get("title", "")))
    spec = resolve_choices(spec, (video_seed, cue_id, cue.get("seed", "")))
    spec = _sanitize(spec, warnings)
    spec = apply_vibes(spec, cue)
    spec["toggles"] = toggles

    cue["duration"] = min(1200.0, max(5.0, float(cue.get("duration", 60))))
    spec["automation"] = automation.clean(spec.get("automation"), cue["duration"], warnings)
    return spec, cue, warnings
