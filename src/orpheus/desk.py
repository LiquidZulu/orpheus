"""What the studio shows: the song's dials, and each track with its sound,
channel strip and playing. Declarative; the page renders it generically.

`path` is a dot-path into live overrides. A `curve` above 1 gives a slider
more room at the low end (times and frequencies).
"""

from __future__ import annotations

from pathlib import Path

from . import backends, gm, schema, synth
from .composer import drums, grid


def _slider(path: str, label: str, lo: float, hi: float, step: float,
            **more) -> dict:
    return {"path": path, "label": label, "type": "slider",
            "min": lo, "max": hi, "step": step, **more}


def _select(path: str, label: str, options: list[str]) -> dict:
    return {"path": path, "label": label, "type": "select", "options": options}


SONG = [
    {"group": "Vibe", "items": [
        _slider("energy", "Energy", 0, 1, 0.05),
        _slider("tension", "Tension", 0, 1, 0.05),
        _slider("brightness", "Brightness", 0, 1, 0.05),
        _slider("duration", "Duration (s)", 10, 600, 5),
        {"path": "seed", "label": "Cue seed", "type": "seed"},
    ]},
    {"group": "Time", "items": [
        _slider("swing", "Swing", 0.5, 0.75, 0.01),
        _slider("tempo.min", "Tempo min", 40, 200, 1),
        _slider("tempo.max", "Tempo max", 40, 200, 1),
        _select("energy_curve", "Form", ["arc", "arc_break", "flat", "rise", "fall"]),
    ]},
    {"group": "Harmony", "items": [
        _slider("harmony.bars_per_chord", "Bars per chord", 1, 4, 1),
        _slider("harmony.extensions", "Extensions", 0, 1, 0.05),
        _select("harmony.voicing", "Voicing", ["close", "open", "shell"]),
        _slider("harmony.contrast", "Contrast", 0, 1, 0.05),
        {"path": "soundfont", "label": "Soundfont", "type": "soundfont"},
    ]},
    {"group": "Master", "items": [
        _slider("fx.master.lowpass_hz", "Lowpass (Hz)", 800, 18000, 100),
        _slider("fx.master.highpass_hz", "Highpass (Hz)", 20, 300, 5),
        _slider("fx.master.reverb", "Reverb", 0, 1, 0.05),
        _slider("fx.master.compress", "Compress", 0, 1, 0.05),
        _slider("fx.master.saturation", "Saturation", 0, 1, 0.05),
        _slider("fx.master.wow_flutter", "Wow / flutter", 0, 1, 0.05),
        _slider("fx.master.pump", "Pump", 0, 1, 0.05),
        _slider("mix.target_rms_db", "Loudness (dB)", -28, -10, 1),
        _select("parts.texture.type", "Texture", ["none", "vinyl", "tape", "rain"]),
        _slider("parts.texture.gain", "Texture gain", 0, 0.8, 0.02),
    ]},
]

# part -> how it plays: its own controls, before those every part has
_PLAYING = {
    "pad": [],
    "chords": [("select", "pattern", "Pattern",
                ["sustained", "stabs", "pulse", "arpeggio", "strum"])],
    "bass": [("select", "pattern", "Pattern",
              ["root", "root_fifth", "pulse", "walk", "arp"])],
    "arp": [("select", "pattern", "Pattern",
             ["up", "down", "updown", "pedal", "skip", "random"]),
            ("select", "rate", "Rate", ["8th", "16th"]),
            ("slider", "span", "Span (semitones)", 5, 24, 1),
            ("slider", "variation", "Variation", 0, 1, 0.05)],
    "melody": [("slider", "density", "Density", 0.05, 1, 0.05),
               ("slider", "rest", "Rest", 0, 0.9, 0.05),
               ("slider", "variation", "Variation", 0, 1, 0.05),
               ("slider", "motif_bars", "Motif length (bars)", 1, 4, 1),
               ("slider", "range", "Range (semitones)", 5, 36, 1)],
    "drums": [("select", "style", "Style", drums.STYLE_NAMES),
              ("slider", "intensity", "Intensity", 0.05, 1, 0.05),
              ("slider", "fills", "Fills", 0, 1, 0.05)],
}
PARTS = list(_PLAYING)

# Drums a kit is asked for, in the order a drummer would list them.
_ROWS = ["kick", "kick_soft", "snare", "snare_soft", "clap", "rim", "hat_closed",
         "hat_pedal", "hat_open", "shaker", "tambourine", "ride", "crash",
         "tom_low", "tom_mid", "tom_high", "cowbell", "conga_low", "conga_high",
         "claves", "triangle_mute", "triangle_open"]


def tracks(spec: dict) -> list[dict]:
    """Every part of a resolved spec."""
    return [_track(name, spec) for name in PARTS]


def _track(name: str, spec: dict) -> dict:
    part = spec["parts"][name]
    base = f"parts.{name}"
    patch = (backends.resolve_patch(str(part.get("aux_patch") or ""))
             if backends.aux_available() else None)
    about = backends.describe_patch(patch) if patch else None
    if about:
        knobs = _patch_knobs(base, about)
    else:  # none when the soundfont only stands in for a missing patch
        knobs = [] if part.get("aux_patch") else _soundfont_knobs(base)
    track = {
        "name": name,
        "enabled": bool(part.get("enabled")),
        "sound": patch.stem if patch else (
            "GM kit" if name == "drums" else str(part.get("instrument", ""))),
        "source": _source(name, base),
        "knobs": knobs,
        "strip": [
            _slider(f"{base}.gain", "Volume", 0, 1.5, 0.05),
            _slider(f"{base}.reverb", "Reverb", 0, 1, 0.05),
            _slider(f"{base}.strip.drive", "Drive", 0, 1, 0.01),
            _slider(f"{base}.strip.low_cut_hz", "Low cut (Hz)", 0, 2000, 1, curve=3),
            _slider(f"{base}.strip.high_cut_hz", "High cut (Hz)", 200, 20000, 1, curve=3),
            _slider(f"{base}.strip.pan", "Pan", -1, 1, 0.05),
            _slider(f"{base}.strip.width", "Width", 0, 2, 0.05),
        ],
        "playing": _playing(name, base),
    }
    if name == "drums":
        track["pattern"] = _pattern(part, spec, about)
    return track


def _source(name: str, base: str) -> list[dict]:
    items = []
    if backends.aux_available():
        patches = sorted(p.stem for p in backends.patch_dir().glob("*.js"))
        items.append({**_select(f"{base}.aux_patch", "Synth", ["", *patches]),
                      "labels": {"": "(soundfont)"}})
    if name != "drums":
        items.append({"path": f"{base}.instrument", "label": "Instrument",
                      "type": "instrument"})
    return items


def _patch_knobs(base: str, about: dict) -> list[dict]:
    items = []
    for p in about["params"]:
        lo, hi = p["min"], p["max"]
        wide = lo >= 0 and hi / max(lo, hi / 1000) > 20 and hi != 1
        items.append(_slider(
            f"{base}.synth.{p['name']}", p["label"].capitalize(), lo, hi, 0,
            default=p["default"], **({"curve": 3} if wide else {})))
    return items


def _soundfont_knobs(base: str) -> list[dict]:
    return [_slider(f"{base}.synth.{k.name}", k.name.capitalize(), k.min, k.max, 0.01,
                    default=k.default) for k in synth.KNOBS]


def _playing(name: str, base: str) -> list[dict]:
    items = []
    for kind, key, label, *rest in _PLAYING[name]:
        make = _select if kind == "select" else _slider
        items.append(make(f"{base}.{key}", label, *rest))
    if name != "drums":
        items.append(_slider(f"{base}.octave", "Octave", 0, 8, 1))
        items.append(_slider(f"{base}.velocity", "Velocity", 1, 127, 1))
    if name != "pad":
        items.append(_slider(f"{base}.humanize", "Humanize", 0, 0.1, 0.005))
    items.append(_slider(f"{base}.activation", "Enters at energy", 0, 1, 0.05))
    return items


def _pattern(part: dict, spec: dict, about: dict | None) -> dict:
    """The drum grid: what is drawn, or what the style plays, to draw on."""
    drawn = part.get("grid")
    heard = about["keys"] if about else None
    return {
        "path": "parts.drums.grid",
        "drawn": bool(drawn),
        "grid": grid.write(grid.parse(drawn)) if drawn else drums.style_grid(
            str(part.get("style", "")), drums.scaled_intensity(spec)),
        "steps": grid.STEPS,
        "max_bars": grid.MAX_BARS,
        "rows": [{"drum": d, "label": d.replace("_", " "),
                  "heard": heard is None or gm.DRUMS[d] in heard} for d in _ROWS],
    }


def catalog_text() -> str:
    """The installed patches and their knobs, for an LLM's prompt."""
    if not backends.aux_available():
        return ""
    lines = []
    for patch in sorted(backends.patch_dir().glob("*.js")):
        about = backends.describe_patch(patch)
        knobs = ", ".join(f"{p['name']} {p['default']:g} ({p['min']:g}..{p['max']:g})"
                          for p in about["params"])
        lines.append(f"- `{patch.stem}`: {_first_comment(patch)}\n  knobs: {knobs or 'none'}")
        if about["keys"] is not None:
            played = [d for d, key in gm.DRUMS.items() if key in about["keys"]]
            lines.append(f"  plays: {', '.join(played)}")
    return "\n".join(lines)


def _first_comment(patch: Path) -> str:
    out = []
    for line in patch.read_text(encoding="utf-8").splitlines():
        if not line.startswith("//"):
            break
        out.append(line.strip("/ "))
    return " ".join(out)
