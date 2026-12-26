"""orpheus command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import paths, schema


def cmd_render(args) -> int:
    from .render import render_video
    render_video(args.video, cue_id=args.cue,
                 out_dir=Path(args.out) if args.out else None,
                 stems=args.stems or args.dry, dry=args.dry)
    return 0


def cmd_aux_build(args) -> int:
    from .aux_build import aux_build
    aux_build(args.checkout)
    return 0


def cmd_fl_import(args) -> int:
    from .fl_import import fl_import
    fl_import(args.install, agreed=args.i_own_fl_studio)
    return 0


def cmd_serve(args) -> int:
    from . import server
    server.serve(port=args.port)
    return 0


def cmd_mcp(args) -> int:
    from . import mcp
    mcp.bridge(port=args.port)
    return 0


def cmd_check(args) -> int:
    from .composer import plan
    ok = True
    for name in args.files:
        p = Path(name)
        try:
            doc = schema.load_json(p) if p.exists() else None
            if doc is None:
                raise FileNotFoundError(name)
            if "cues" in doc:
                video = schema.load_video(str(p))
                for cue in video["cues"]:
                    spec, resolved, warnings = schema.resolve_cue(video, cue["id"])
                    if spec["automation"]:  # are its knobs there, does its code run
                        plan(spec, resolved, str(video.get("seed", video.get("title", ""))), warnings)
                    for w in warnings:
                        print(f"  warn [{cue['id']}]: {w}")
                print(f"OK  {name} ({len(video['cues'])} cues)")
            else:
                merged = schema.deep_merge(schema.GENRE_DEFAULTS, doc)
                warnings: list[str] = []
                checked = schema.resolve_choices(
                    schema.deep_merge(merged, {}), ("check",))
                schema._sanitize(checked, warnings)
                from . import instruments
                for pname, part in merged["parts"].items():
                    inst = part.get("instrument")
                    for iname in (inst if isinstance(inst, list) else [inst]):
                        if iname:
                            instruments.check(iname, part.get("role", pname))
                for w in warnings:
                    print(f"  warn: {w}")
                print(f"OK  {name} (genre '{merged.get('name', '?')}')")
        except Exception as e:
            ok = False
            print(f"FAIL {name}: {e}")
    return 0 if ok else 1


def cmd_list(args) -> int:
    print("genres:")
    for f in sorted(paths.genres_dir().glob("*.json")):
        try:
            d = schema.load_json(f)
            print(f"  {f.stem:20s} {d.get('description', '')[:70]}")
        except ValueError:
            print(f"  {f.stem:20s} (invalid JSON)")
    print("videos:")
    for f in sorted(paths.videos_dir().glob("*.json")):
        try:
            d = schema.load_json(f)
            cues = d.get("cues", [])
            print(f"  {f.stem:20s} {len(cues)} cues: "
                  + ", ".join(str(c.get("id")) for c in cues[:8]))
        except ValueError:
            print(f"  {f.stem:20s} (invalid JSON)")
    print("soundfonts:")
    for name, p in paths.soundfonts().items():
        print(f"  {name:20s} {p}")
    from . import backends
    if backends.aux_available():
        patches = sorted(f.stem for f in backends.patch_dir().glob("*.js"))
        print(f"aux backend: installed ({len(patches)} patches: "
              + (", ".join(patches) or "none") + ")")
    else:
        print("aux backend: not installed (optional; see docs/AUX.md) — "
              "GM instruments used everywhere")
    from . import fl
    if fl.available():
        print(f"FL Studio sounds: imported ({len(fl.names(''))} instruments, {len(fl.names('drums'))} kits)")
    else:
        print("FL Studio sounds: none (optional; see docs/FL.md)")
    return 0


def cmd_instruments(args) -> int:
    from . import gm, instruments
    from .composer.drums import STYLE_NAMES
    for family, names in instruments.FAMILIES.items():
        print(f"{family}:")
        for name in names:
            print(f"  {gm.PROGRAMS.get(name, ''):3}  {name}")
    print("\nkits, as the `instrument` of drums: " + ", ".join(filter(None, instruments.KITS)))
    from . import fl
    for family, names in {**fl.families(""), **fl.families("drums")}.items():
        print(f"\n{family}, as `fl_sound`: " + ", ".join(names))
    print("\ndrum styles: " + ", ".join(STYLE_NAMES))
    return 0


_TEMPLATES = {
    "genre": {
        "$docs": "LLM authors: run `orpheus prompt genre` for the schema + theory guides (docs/AUTHORING.md, docs/THEORY.md)",
        "orpheus": 1,
        "name": "CHANGE-ME",
        "description": "One line describing the vibe this genre produces.",
        "soundfont": "generaluser",
        "tempo": {"min": 72, "max": 96},
        "swing": 0.5,
        "key": {"roots": ["C", "D", "F"], "modes": ["minor", "dorian"]},
        "energy_curve": "arc",
        "harmony": {
            "progressions": [["i7", "VI", "III", "VII"],
                             ["i", "iv7", "VI", "V"]],
            "bars_per_chord": 2, "extensions": 0.5, "voicing": "close",
        },
        "parts": {
            "chords": {"instrument": "electric_piano_1", "pattern": "sustained"},
            "pad": {"instrument": "warm_pad"},
            "bass": {"instrument": "acoustic_bass", "pattern": "root"},
            "melody": {"instrument": "acoustic_grand_piano", "density": 0.5},
            "drums": {"style": "lofi_hiphop", "intensity": 0.7},
            "texture": {"type": "none", "gain": 0.18},
        },
        "fx": {"master": {"lowpass_hz": 16000, "reverb": 0.15,
                          "compress": 0.35, "pump": 0.0}},
    },
    "video": {
        "$docs": "LLM authors: run `orpheus prompt video` for the schema guide + current genre catalog",
        "orpheus": 1,
        "title": "CHANGE-ME",
        "seed": "any-string-change-to-reroll-everything",
        "cues": [
            {"id": "intro", "genre": "lofi-study", "duration": 60,
             "energy": 0.4, "tension": 0.2, "brightness": 0.6,
             "notes": "what this part of the video needs", "overrides": {}},
        ],
    },
}


def cmd_new(args) -> int:
    kind = args.kind
    target_dir = paths.genres_dir() if kind == "genre" else paths.videos_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    p = target_dir / f"{args.name}.json"
    if p.exists():
        print(f"refusing to overwrite existing {p}", file=sys.stderr)
        return 1
    doc = json.loads(json.dumps(_TEMPLATES[kind]))
    doc["name" if kind == "genre" else "title"] = args.name
    with open(p, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")
    print(f"created {p}")
    print(f"to have an LLM fill it in properly, run:  orpheus prompt {kind}")
    print(f"(that prints a full prompt incl. the schema + theory guides)")
    return 0


_PROMPT_HEADER = {
    "genre": """\
You are writing a GENRE DESIGN DOC for orpheus, a deterministic music
generation engine. Your job: analyse the artist/genre/style the user
names (from your knowledge of it, or from reference material they
provide) and distill HOW IT SOUNDS into one JSON document the engine can
perform. You are not transcribing songs; you are encoding a style's
statistical fingerprint: mode colors, chord dialect, groove, timbres,
production character, and how arrangements build.

Follow the two guides below exactly. Use ONLY vocabulary they define
(mode names, roman-numeral spellings, instrument names, drum styles,
schema keys). THE THEORY COOKBOOK IS NOT OPTIONAL: ground every choice
(modes, progressions, harmonic rhythm, swing, activation ladder) in it.

Output: a single JSON object, nothing else. It will be saved as
genres/<name>.json. Choose a short kebab-case "name" not already taken.
""",
    "video": """\
You are writing a VIDEO CUE SHEET for orpheus, a deterministic music
generation engine. Your job: read the user's video script/edit notes and
break the video into music cues — one per emotional section — choosing
for each an existing genre, a duration in seconds, and vibe macros
(energy / tension / brightness, each 0..1) that track the narrative.

Prefer vibe macros over overrides; only add "overrides" when a section
truly needs a departure from its genre (e.g. drop drums for a eulogy).
Choose energy for what the MUSIC should do in that section, not to make
room for the voice: the editor sets music levels and ducking under
narration in their NLE, so never lower energy (or loudness) just because
someone is talking. Use the schema reference below; the "notes" field is
for the human editor.

Output: a single JSON object, nothing else. It will be saved as
videos/<name>.json.
""",
}


def cmd_prompt(args) -> int:
    docs = paths.root() / "docs"
    sections = [_PROMPT_HEADER[args.kind]]
    if args.kind == "video":
        lines = ["## Available genres (use these exact names)\n"]
        for f in sorted(paths.genres_dir().glob("*.json")):
            try:
                d = schema.load_json(f)
                lines.append(f"- `{f.stem}`: {d.get('description', '(no description)')}")
            except ValueError:
                continue
        sections.append("\n".join(lines) + "\n")
    else:
        taken = ", ".join(sorted(f.stem for f in paths.genres_dir().glob("*.json")))
        if taken:
            sections.append(f"Already-taken genre names: {taken}\n")
    for doc in ("AUTHORING.md",) if args.kind == "video" else ("AUTHORING.md", "THEORY.md"):
        p = docs / doc
        if p.exists():
            sections.append(f"\n{'=' * 60}\n{p.read_text(encoding='utf-8')}")
    from . import effects
    sections.append(f"\n{'=' * 60}\n## Effects, for a part's `chain`\n\n"
                    "Numbers are shown as default (lowest..highest), words with the default first. "
                    "Levels are relative: 0 dB is how loud the track usually is.\n\n" + effects.guide())
    patches = _patch_catalog()
    if patches:
        sections.append(f"\n{'=' * 60}\n## Installed aux patches and their knobs\n\n"
                        "For `aux_patch`, and for `synth` as knob: value. Shown as "
                        "default (lowest..highest).\n\n" + patches)
    from . import fl
    if fl.available():
        sections.append(f"\n{'=' * 60}\n## Installed sounds of FL Studio, for `fl_sound`\n\n" + "\n".join(
            f"- {family}: {', '.join(names)}" for role in ("", "drums") for family, names in fl.families(role).items()))
    print("\n".join(sections))
    return 0


def _patch_catalog() -> str:
    from . import desk
    try:
        return desk.catalog_text()
    except Exception as e:  # the prompt is useful without it
        print(f"note: could not list the aux patches: {e}", file=sys.stderr)
        return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="orpheus",
        description="Deterministic programmatic music for video essays.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("render", help="render a video doc's cues to build/")
    r.add_argument("video", help="video name (videos/<name>.json) or path")
    r.add_argument("--cue", help="render only this cue id")
    r.add_argument("-o", "--out", help="output directory")
    r.add_argument("--stems", action="store_true",
                   help="also write each part to its own WAV; together they are the song")
    r.add_argument("--dry", action="store_true",
                   help="stems without the master effects, to mix them yourself")
    r.set_defaults(fn=cmd_render)

    s = sub.add_parser("serve", help="start the dial-tweaking web UI")
    s.add_argument("-p", "--port", type=int, default=7700)
    s.set_defaults(fn=cmd_serve)

    m = sub.add_parser("mcp", help="let an LLM agent work in the running studio (docs/AGENTS.md)")
    m.add_argument("-p", "--port", type=int, default=7700, help="where the studio is")
    m.set_defaults(fn=cmd_mcp)

    x = sub.add_parser("aux-build",
                       help="rebuild the aux renderer after updating auxlang")
    x.add_argument("checkout", nargs="?",
                   help="path to the auxlang repo (remembered after the first time)")
    x.set_defaults(fn=cmd_aux_build)

    f = sub.add_parser("fl-import",
                       help="play the sounds of your own FL Studio (docs/FL.md)")
    f.add_argument("install", help="the folder FL Studio is installed in")
    f.add_argument("--i-own-fl-studio", action="store_true",
                   help="do not ask: I have a license, and have read what it says about this")
    f.set_defaults(fn=cmd_fl_import)

    c = sub.add_parser("check", help="validate genre/video docs")
    c.add_argument("files", nargs="+")
    c.set_defaults(fn=cmd_check)

    l = sub.add_parser("list", help="list genres, videos and soundfonts")
    l.set_defaults(fn=cmd_list)

    i = sub.add_parser("instruments", help="list instrument names & drum styles")
    i.set_defaults(fn=cmd_instruments)

    n = sub.add_parser("new", help="scaffold a genre or video doc")
    n.add_argument("kind", choices=["genre", "video"])
    n.add_argument("name")
    n.set_defaults(fn=cmd_new)

    p = sub.add_parser(
        "prompt",
        help="print a ready-to-paste LLM prompt for authoring a doc")
    p.add_argument("kind", choices=["genre", "video"])
    p.set_defaults(fn=cmd_prompt)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
