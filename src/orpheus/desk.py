"""What the studio shows: the song's dials, and each track with its sound,
channel strip and playing. Declarative; the page renders it generically.

`path` is a dot-path into live overrides. A `curve` above 1 gives a slider
more room at the low end (times and frequencies).

A setting should look like what it does. A `look` draws one as a small picture
that turns like a knob (web/looks.js); settings that make a shape together are
one item that names them all, such as an `envelope` (web/shapes.js). A plain
knob is for what has no picture.
"""

from __future__ import annotations

from pathlib import Path

from . import backends, effects, fl, gm, instruments, paths, schema, synth
from .composer import drums, grid, parts


def _slider(path: str, label: str, lo: float, hi: float, step: float,
            **more) -> dict:
    return {"path": path, "label": label, "type": "slider",
            "min": lo, "max": hi, "step": step, **more}


def _shape(kind: str, label: str, **settings: dict) -> dict:
    first = next(v for v in settings.values() if isinstance(v, dict) and "path" in v)
    return {"type": kind, "label": label, "path": first["path"], **settings}


def _eq(path: str, low: str, high: str) -> dict:
    """An equalizer: `path` holds its bands, `low` and `high` its cuts in Hz."""
    return {"path": path, "label": "Equalizer", "type": "eq",
            "low": _slider(low, "Low cut", *_range(low), 1, curve=3),
            "high": _slider(high, "High cut", *_range(high), 1, curve=3),
            "bands": schema.EQ_MAX_BANDS,
            # the knobs of each band, at `path`.<band>.<name>
            "band": {k: _slider(k, label, *schema.EQ_BAND[k][1:], 0, curve=curve,
                                default=schema.EQ_BAND[k][0])
                     for k, label, curve in (("hz", "Hz", 3), ("db", "dB", 1), ("q", "narrow Q", 3))}}


def _range(path: str) -> tuple[float, float]:
    return (schema.STRIP[path.split(".")[-1]][1:] if ".strip." in path
            else schema._CLAMPS[path])


def _select(path: str, label: str, options: list[str]) -> dict:
    return {"path": path, "label": label, "type": "select", "options": options}


PARTS = schema.PLAYED


def _entries(focus: str | None = None) -> dict:
    """The song's energy over time, and the level at which each part joins."""
    return {**_shape("arrangement", "Arrangement" if not focus else "When it plays",
                     energy=_slider("energy", "Energy", 0, 1, 0.01)),
            "entries": [_slider(f"parts.{p}.activation", p, 0, 1, 0.01)
                        for p in dict.fromkeys([*PARTS, *([focus] if focus else [])])],
            "focus": focus}


SONG = [
    {"group": "Mood", "items": [
        _shape("mood", "Energy and tension", energy=_slider("energy", "Energy", 0, 1, 0.01),
               tension=_slider("tension", "Tension", 0, 1, 0.01)),
        _slider("brightness", "Brightness", 0, 1, 0.01),
        _slider("duration", "Length (s)", 10, 600, 1, still="a song has one length"),
        {"path": "seed", "label": "Cue seed", "type": "seed"},
        _select("energy_curve", "Form", ["arc", "arc_break", "flat", "rise", "fall"]),
        _entries(),
    ]},
    {"group": "Time and harmony", "items": [
        _shape("tempo", "Tempo", low=_slider("tempo.min", "from", 40, 200, 1),
               high=_slider("tempo.max", "to", 40, 200, 1)),
        _slider("swing", "Swing", 0.5, 0.75, 0.01, look="swing"),
        _select("swing_grid", "Swing on", list(schema.SWING_GRIDS)),
        _slider("harmony.bars_per_chord", "Bars per chord", 1, 4, 1, look="chords"),
        _slider("harmony.contrast", "Contrast", 0, 1, 0.05),
        _slider("harmony.extensions", "Extensions", 0, 1, 0.05),
        _select("harmony.voicing", "Voicing", ["close", "open", "shell"]),
        {"path": "soundfont", "label": "Soundfont", "type": "soundfont"},
    ]},
    {"group": "Master", "items": [
        _eq("fx.master.eq", "fx.master.highpass_hz", "fx.master.lowpass_hz"),
        _slider("fx.master.reverb", "Reverb", 0, 1, 0.01, look="reverb", room=[45, 60, 0]),
        _slider("fx.master.compress", "Compress", 0, 1, 0.01, look="compress"),
        _slider("fx.master.saturation", "Saturation", 0, 1, 0.01, look="saturation"),
        _slider("fx.master.pump", "Pump", 0, 1, 0.01, look="pump"),
        _slider("fx.master.wow_flutter", "Wow / flutter", 0, 1, 0.01, look="wobble"),
        _slider("parts.texture.gain", "Texture level", 0, 0.8, 0.01, look="grain"),
        _select("parts.texture.type", "Texture", ["none", "vinyl", "tape", "rain"]),
        _slider("mix.target_rms_db", "Loudness (dB)", -28, -10, 0.5),
    ]},
]

# schema.TOGGLES, as the page shows them: `about` is what one does, `on` and `off` are
# what speaks for each
TOGGLES = [
    {"path": "toggles.skip_aux_silence", "label": "Skip silence in synths", "type": "switch",
     "about": "After a rest, a synth starts rendering at its next note, instead of rendering the "
              "silence before it too.",
     "on": "Faster: about 10% for new notes in a song with many rests. But waves and noise start "
           "elsewhere, so some hits change slightly, and a bass note that comes in together with "
           "a kick can be stronger or weaker.",
     "off": "Slower, with the silence rendered as well. Try it if a hit after a rest sounds thin."},
    {"path": "toggles.exact_sections", "label": "Sections end exactly where put", "type": "switch",
     "about": "Where a section's edge goes when you drag it on the timeline.",
     "on": "Exactly there, to match a cut in the video, or at the nearest beat or bar: a menu for "
           "that appears left of the timeline. The bars of a section still have to fit, so "
           "its tempo is a little faster or slower than its neighbours': a few percent, more in "
           "sections of only a few bars.",
     "off": "The nearest end of a 4-bar phrase, where the music can change without a stumble. The "
            "tempo stays even, but the edge can be up to 2 bars from where you let go."},
    {"path": "toggles.plain_trims", "label": "Trim without a new ending", "type": "switch",
     "about": "What happens to a section that you make shorter with Shift: a ripple. The others stay "
              "as they are either way.",
     "on": "It stops earlier, and what is left is just as it was. The chords may stop half-way "
           "through, and there is no drum fill into the next section.",
     "off": "Its last bars are written again, so that the chords lead on to the next section and the "
            "drum fill comes in time. Usually only a bar or so changes."},
]

# part -> how it plays: its own controls, before those every part has
_PLAYING = {
    "pad": lambda p: [],
    "chords": lambda p: [_select(f"{p}.pattern", "Pattern", parts.PATTERNS["chords"])],
    "bass": lambda p: [_select(f"{p}.pattern", "Pattern", parts.PATTERNS["bass"])],
    "arp": lambda p: [
        _select(f"{p}.pattern", "Pattern", parts.PATTERNS["arp"]),
        _select(f"{p}.rate", "Rate", ["8th", "16th"]),
        _slider(f"{p}.variation", "Variation", 0, 1, 0.05)],
    "melody": lambda p: [
        _slider(f"{p}.density", "Density", 0.05, 1, 0.05, look="density"),
        _slider(f"{p}.rest", "Rest", 0, 0.9, 0.05, look="rest"),
        _slider(f"{p}.motif_bars", "Motif length (bars)", 1, 4, 1, look="motif"),
        _slider(f"{p}.variation", "Variation", 0, 1, 0.05)],
    "drums": lambda p: [
        _select(f"{p}.style", "Style", drums.STYLE_NAMES),
        _slider(f"{p}.intensity", "Intensity", 0.05, 1, 0.05),
        _slider(f"{p}.fills", "Fills", 0, 1, 0.05, look="fills")],
}
# the setting for how far a part reaches, and whether that is to both sides
_REACH = {"arp": ("span", 5, 24, False), "melody": ("range", 5, 36, True)}

# Drums a kit is asked for, in the order a drummer would list them.
_ROWS = ["kick", "kick_soft", "snare", "snare_soft", "clap", "rim", "hat_closed",
         "hat_pedal", "hat_open", "shaker", "tambourine", "ride", "crash",
         "tom_low", "tom_mid", "tom_high", "cowbell", "conga_low", "conga_high",
         "claves", "triangle_mute", "triangle_open"]


def tracks(spec: dict) -> list[dict]:
    """Every part of a resolved spec."""
    return [_track(name, spec) for name in schema.played(spec)]


def _track(name: str, spec: dict) -> dict:
    part, role = spec["parts"][name], schema.role(spec, name)
    base = f"parts.{name}"
    patch = (backends.resolve_patch(str(part.get("aux_patch") or ""))
             if backends.aux_available() else None)
    about = backends.describe_patch(patch) if patch else None
    if about:
        knobs = _patch_knobs(base, about)
    else:  # none when the soundfont only stands in for a missing patch
        knobs = [] if part.get("aux_patch") else _soundfont_knobs(base)
    bought = str(part.get("fl_sound") or "")
    volume = _slider(f"{base}.gain", "Volume", 0, 1.5, 0.01)
    pan = _slider(f"{base}.strip.pan", "Pan", -1, 1, 0.02)
    track = {
        "name": name,
        "role": role,
        "added": name not in PARTS,
        "look": part["look"],
        "enabled": bool(part.get("enabled")),
        "sound": patch.stem if patch else bought if fl.soundfont(bought, role) else str(
            part.get("instrument") or "GM kit"),
        "source": _source(role, base),
        "mix": [volume, pan],
        "groups": {
            "Sound": [_source(role, base), {"type": "waveform", "part": name},
                      *(_pictured(knobs) if about else _pictured_soundfont(knobs))],
            "Channel": [
                _eq(f"{base}.strip.eq", f"{base}.strip.low_cut_hz",
                    f"{base}.strip.high_cut_hz"),
                volume,
                _shape("stereo", "Stereo", pan=pan,
                       width=_slider(f"{base}.strip.width", "Width", 0, 2, 0.02)),
                _slider(f"{base}.reverb", "Reverb", 0, 1, 0.01, look="reverb",
                        room=[70, 40, 50]),
                _slider(f"{base}.strip.drive", "Drive", 0, 1, 0.01, look="drive"),
            ],
            "Effects": [{"type": "chain", "label": "Effects", "path": f"{base}.chain",
                         "most": effects.MAX_EFFECTS, "slow": effects.slow(
                             part["chain"], (spec["tempo"]["min"] + spec["tempo"]["max"]) / 2)}],
            "Playing": _playing(name, role, base),
        },
    }
    if role == "drums":
        track["pattern"] = _pattern(name, spec, about)
    return track


def _source(role: str, base: str) -> dict:
    """One menu for what a part sounds like: a synth, which is its `aux_patch`, a sound of
    FL Studio, its `fl_sound`, or else its `instrument`."""
    patches = (sorted(p.stem for p in backends.patch_dir().glob("*.js"))
               if backends.aux_available() else [])
    return {"type": "sound", "label": "Sound", "path": f"{base}.aux_patch",
            "instrument": f"{base}.instrument", "kits": role == "drums",
            "fl": {"path": f"{base}.fl_sound", "families": fl.families(role)},
            "patches": patches}


def _patch_knobs(base: str, about: dict) -> list[dict]:
    items = []
    for p in about["params"]:
        lo, hi = p["min"], p["max"]
        wide = lo >= 0 and hi / max(lo, hi / 1000) > 20 and hi != 1
        items.append(_slider(
            f"{base}.synth.{p['name']}", p["label"].capitalize(), lo, hi, 0,
            default=p["default"], **({"curve": 3} if wide else {}),
            **({} if p["moves"] else {"still": "it changes how this synth is built"})))
    return items


def _sections(spec: dict) -> dict[str, dict]:
    """What the song is made of, and each section's settings."""
    out = {"sections": {"path": "sections", "type": "sections", "label": "Sections",
                        "roles": schema.roles(spec)}}
    for i, _ in enumerate(schema.sections(spec)):
        base, still = f"sections.{i}", {"still": "it is for the whole section: automate the song's"}
        for control in (
                {**_select(f"{base}.type", "Type", list(schema.SECTION_TYPES))},
                _slider(f"{base}.share", "Share of the song, against the others'", 1e-4, 1e4, 0, **still),
                _slider(f"{base}.bars", "Bars it lasts; to set it is a ripple: all after it move along, "
                        "the song's length follows", 1, 2000, 1, optional=True,
                        unit="null: by its share", **still),
                *(_slider(f"{base}.{mood}", f"Its own {mood}", 0, 1, 0.01, optional=True,
                          unit="null: the song's", **still) for mood in schema.MOODS)):
            out[control["path"]] = control
        out[f"{base}.parts"] = {
            "path": f"{base}.parts", "type": "section_parts", "optional": True,
            "roles": schema.roles(spec),
            "label": 'What is different here, by part: {"melody": {"instrument": "flute", "octave": 6}, '
                     '"drums": {"enabled": false}}. Takes ' + ", ".join(schema.SECTION_PART)}
    return out


def role_setting(name: str) -> dict:
    """What an added part plays like. To give one to a new name adds a part."""
    return _select(f"parts.{name}.role", 'What it plays like; "" removes the part', ["", *PARTS])


def settings(spec: dict) -> dict[str, dict]:
    """Everything that can be set on a resolved spec, by its path: what the page
    has a control for, and what an agent may change (drafts.py)."""
    out: dict[str, dict] = {}

    def look(item: object) -> None:
        if isinstance(item, list):
            for i in item:
                look(i)
        elif isinstance(item, dict):
            kind = item.get("type")
            if kind in ("slider", "select", "seed", "switch"):
                out[item["path"]] = item
            elif kind == "soundfont":
                out[item["path"]] = _select(item["path"], item["label"], sorted(paths.soundfonts()))
            elif kind == "sound":
                out[item["path"]] = _select(item["path"], "Synth (\"\": the instrument)",
                                            ["", *item["patches"]])
                bought = item["fl"]
                out[bought["path"]] = _select(
                    bought["path"], 'Sound of FL Studio ("": the instrument)',
                    ["", *sorted(n for names in bought["families"].values() for n in names)])
                out[item["instrument"]] = _select(
                    item["instrument"], 'Kit ("": the soundfont\'s)' if item["kits"] else "Instrument",
                    instruments.names("drums" if item["kits"] else ""))
            elif kind == "eq":
                look([item["low"], item["high"]])
                out[item["path"]] = item
                for i, _ in enumerate(_at(spec, item["path"]) or []):
                    path = f"{item['path']}.{i}"
                    out[f"{path}.type"] = _select(f"{path}.type", "Shape", list(schema.EQ_TYPES))
                    for name, knob in item["band"].items():
                        out[f"{path}.{name}"] = {**knob, "path": f"{path}.{name}"}
            elif kind == "chain":
                out[item["path"]] = {**item, "parts": schema.played(spec)}
                for i, effect in enumerate(_at(spec, item["path"]) or []):
                    path = f"{item['path']}.{i}"
                    out[f"{path}.off"] = {"path": f"{path}.off", "type": "switch", "label": "Off"}
                    for s in effects.EFFECTS[effect["type"]].settings:
                        control = _effect_control(s, f"{path}.{s.name}")
                        if isinstance(s, effects.Part):  # not to itself
                            control["options"] = [p for p in schema.played(spec) if p != item["path"].split(".")[1]]
                        out[control["path"]] = control
            else:
                look(list(item.values()))

    look([SONG, TOGGLES])
    out |= _sections(spec)
    out["tempo.bpm"] = _slider("tempo.bpm", "Tempo that ripples hold", 30, 260, 0, optional=True,
                               unit="null: by tempo.min, tempo.max and the energy",
                               still="automate tempo.min and tempo.max")
    for track in tracks(spec):
        base = f"parts.{track['name']}"
        if track["added"]:
            out[f"{base}.role"] = role_setting(track["name"])
        out[f"{base}.enabled"] = {"path": f"{base}.enabled", "type": "switch", "label": "Plays"}
        look(track["groups"])
        if "pattern" in track:
            out[track["pattern"]["path"]] = {
                "path": track["pattern"]["path"], "type": "grid", "label": "Drawn pattern"}
        out[f"{base}.look"] = {"path": f"{base}.look", "type": "look", "label": "Name and colour"}
    out["automation"] = {"path": "automation", "type": "automation", "label": "Automation"}
    return out


def knobs(spec: dict) -> dict[str, dict]:
    """Every knob of a resolved spec by its path, which is also how an
    automation names it. A `still` one cannot be automated, and says why."""
    return {path: s for path, s in settings(spec).items() if s["type"] == "slider"}


def _effect_knob(s: effects.Knob, path: str) -> dict:
    return _slider(path, s.label, s.min, s.max, s.step, default=s.default, curve=s.curve,
                   **({"still": s.still} if s.still else {}))


def _effect_control(s: effects.Knob | effects.Choice | effects.Part, path: str) -> dict:
    if isinstance(s, effects.Knob):
        return _effect_knob(s, path)
    if isinstance(s, effects.Part):
        return {**_select(path, s.label, PARTS), "part": True, "default": s.default}
    return {**_select(path, s.label, list(s.options)), "default": s.options[0]}


def effect_table() -> list[dict]:
    """All effects with their controls; the page fills in the paths."""
    return [{"name": e.name, "label": e.label, "group": e.group, "about": e.about,
             "settings": [_effect_control(s, s.name) for s in e.settings]} for e in effects.EFFECTS.values()]


def _at(spec: dict, path: str) -> object:
    node: object = spec
    for key in path.split("."):
        if isinstance(node, list):
            node = node[int(key)] if key.isdigit() and int(key) < len(node) else None
        else:
            node = node.get(key) if isinstance(node, dict) else None
    return node


def value(spec: dict, cue: dict, setting: dict) -> object:
    """What a resolved spec has a setting at; at its own default if at nothing."""
    path = setting["path"]
    if path in schema.MACROS:
        return cue[path]
    found = _at({**spec, "sections": schema.sections(spec)}, path)
    if setting["type"] == "switch":
        return bool(found)
    if setting["type"] == "slider" and not isinstance(found, (int, float)):
        return setting.get("default")
    if found is None and setting["type"] in ("select", "seed"):
        return setting.get("default", "")
    return found


def _pictured(knobs: list[dict]) -> list[dict]:
    """A patch's knobs, those that belong in a picture together put in one,
    going by their names (docs/AUX.md)."""
    left = {k["path"].split(".")[-1]: k for k in knobs}
    out = []

    def take(kind: str, label: str, names: dict[str, str], optional=(), **more) -> None:
        """Make a picture if all of `names` (role -> knob) are there."""
        roles = {r: n for r, n in names.items() if r not in optional or n in left}
        if len(roles) > 1 and all(n in left for n in roles.values()):
            out.append({**_shape(kind, label, **{r: left.pop(n) for r, n in roles.items()}),
                        **more})

    take("filter", "Filter", {"cutoff": "brightness", "resonance": "resonance"})
    take("envelope", "Envelope", {s: s for s in ("attack", "decay", "sustain", "release")})
    take("fm", "Wave", {"harshness": "harshness", "ratio": "metal"})
    take("echo", "Echo", {"mix": "echo", "repeats": "echo_repeats"})
    for drum in [n.removesuffix("_length") for n in left if n.endswith("_length")]:
        take("hit", drum.capitalize(),
             {k: f"{drum}_{k}" for k in ("length", "pitch", "punch", "noise", "harshness", "click")},
             optional=("pitch", "punch", "noise", "harshness", "click"))
    levels = [n for n in left if n.endswith("_level")]
    if len(levels) > 1:
        out.append(_shape("faders", "Kit mix", **{
            n: {**left.pop(n), "label": n.removesuffix("_level")} for n in levels}))
    for name, knob in left.items():
        if name == "harshness" and knob["max"] == 1:
            knob["look"] = "harshness"
        out.append(knob)
    return out


def _pictured_soundfont(knobs: list[dict]) -> list[dict]:
    if not knobs:
        return []
    k = {k["path"].split(".")[-1]: k for k in knobs}
    return [
        {**_shape("filter", "Filter", cutoff=k["brightness"], resonance=k["resonance"]),
         "relative": True},
        _shape("envelope", "Envelope", attack=k["attack"], decay=k["decay"],
               release=k["release"]),
        _shape("pitch", "Pitch", vibrato=k["vibrato"], detune=k["detune"]),
    ]


# what a step of them is, for who cannot hear it
_UNITS = {"brightness": "1 is 4 octaves", "attack": "each 1 doubles the time", "decay": "each 1 doubles the time",
          "release": "each 1 doubles the time", "vibrato": "1 is 60 cents", "detune": "1 is 100 cents, a semitone up"}


def _soundfont_knobs(base: str) -> list[dict]:
    return [_slider(f"{base}.synth.{k.name}", k.name.capitalize(), k.min, k.max, 0.01,
                    default=k.default, unit=_UNITS.get(k.name, "")) for k in synth.KNOBS]


def _playing(name: str, role: str, base: str) -> list[dict]:
    items = _PLAYING[role](base)
    if role != "drums":
        reach = _REACH.get(role)
        octave = _slider(f"{base}.octave", "Octave", 0, 8, 1)
        items.append({
            **(_shape("register", "Register", octave=octave, reach=_slider(
                f"{base}.{reach[0]}", "Range", reach[1], reach[2], 1)) if reach
               else _shape("register", "Register", octave=octave)),
            "part": name, "both_ways": bool(reach and reach[3])})
        items.append(_slider(f"{base}.velocity", "Velocity", 1, 127, 1))
    if role != "pad":
        items.append(_slider(f"{base}.humanize", "Humanize", 0, 0.1, 0.002, look="humanize"))
    items.append(_entries(name))
    return items


def _pattern(name: str, spec: dict, about: dict | None) -> dict:
    """The drum grid: what is drawn, or what the style plays, to draw on."""
    part = spec["parts"][name]
    drawn = part.get("grid")
    heard = about["keys"] if about else None
    return {
        "path": f"parts.{name}.grid",
        "drawn": bool(drawn),
        "grid": grid.write(grid.parse(drawn)) if drawn else drums.style_grid(
            str(part.get("style", "")), drums.scaled_intensity(spec, name)),
        "steps": grid.STEPS,
        "max_bars": grid.MAX_BARS,
        "rows": [{"drum": d, "label": d.replace("_", " "),
                  "heard": heard is None or gm.DRUMS[d] in heard} for d in _ROWS],
    }


def patches() -> list[dict]:
    """The installed patches, and whether each is a drum kit."""
    if not backends.aux_available():
        return []
    out = []
    for patch in sorted(backends.patch_dir().glob("*.js")):
        try:
            kit = backends.describe_patch(patch)["keys"] is not None
        except Exception:  # it says so where it is used
            kit = False
        out.append({"name": patch.stem, "kit": kit})
    return out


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
