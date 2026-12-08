"""orpheus command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import paths, schema


def cmd_render(args) -> int:
    from . import pipeline
    pipeline.render_video(args.video, cue_id=args.cue,
                          out_dir=Path(args.out) if args.out else None)
    return 0


def cmd_serve(args) -> int:
    from . import server
    server.serve(port=args.port)
    return 0


def cmd_check(args) -> int:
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
                    _, _, warnings = schema.resolve_cue(video, cue["id"])
                    for w in warnings:
                        print(f"  warn [{cue['id']}]: {w}")
                print(f"OK  {name} ({len(video['cues'])} cues)")
            else:
                merged = schema.deep_merge(schema.GENRE_DEFAULTS, doc)
                warnings: list[str] = []
                schema._sanitize(merged, warnings)
                from . import gm
                for pname, part in merged["parts"].items():
                    if "instrument" in part:
                        gm.program(part["instrument"])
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
    return 0


def cmd_instruments(args) -> int:
    from . import gm
    from .composer.drums import STYLE_NAMES
    for i, name in enumerate(gm.PROGRAM_NAMES):
        print(f"  {i:3d}  {name}")
    print("\ndrum styles: " + ", ".join(STYLE_NAMES))
    return 0


_TEMPLATES = {
    "genre": {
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
    print(f"edit it (or have your LLM fill it in; see docs/AUTHORING.md)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="orpheus",
        description="Deterministic programmatic music for video essays.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("render", help="render a video doc's cues to build/")
    r.add_argument("video", help="video name (videos/<name>.json) or path")
    r.add_argument("--cue", help="render only this cue id")
    r.add_argument("-o", "--out", help="output directory")
    r.set_defaults(fn=cmd_render)

    s = sub.add_parser("serve", help="start the dial-tweaking web UI")
    s.add_argument("-p", "--port", type=int, default=7700)
    s.set_defaults(fn=cmd_serve)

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
