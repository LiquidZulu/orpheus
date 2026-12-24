"""Pluggable stem-synthesis backends.

The built-in backend is fluidsynth + GM soundfonts (synth.py). This
module adds an optional second backend: **aux** (auxlang,
https://aux.ldlework.com — text-based modular synthesis compiled to
WASM). When present, any part whose genre doc sets `"aux_patch":
"<name>"` is rendered through an aux patch instead of a GM program;
when absent, the part's required GM `instrument` renders as usual, so
genre docs stay portable for people without the aux code.

Discovery (first match wins):
  1. env var ORPHEUS_AUX_RENDER — a command (resolved on PATH or a path)
  2. <repo>/aux/render            — an executable
Patches live in <repo>/aux/patches/<name>.js.

The renderer contract is documented in docs/AUX.md. In short:
  $ <render-cmd> job.json out.wav
where job.json describes bpm, duration and the note events, and out.wav
must come back as 44.1 kHz stereo PCM, deterministically.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from . import paths
from .constants import SR
from .midi import Note
from .synth import RenderError, run_tool

JOB_FORMAT = "orpheus-aux-stem"
JOB_VERSION = 1


def aux_render_cmd() -> list[str] | None:
    """The aux renderer invocation, or None if the backend is absent."""
    env = os.environ.get("ORPHEUS_AUX_RENDER", "").strip()
    if env:
        parts = env.split()
        exe = shutil.which(parts[0]) or (parts[0] if Path(parts[0]).exists() else None)
        if exe:
            return [exe] + parts[1:]
    local = paths.root() / "aux" / "render"
    if local.exists() and os.access(local, os.X_OK):
        return [str(local)]
    return None


def aux_available() -> bool:
    return aux_render_cmd() is not None


def patch_dir() -> Path:
    return paths.root() / "aux" / "patches"


def resolve_patch(name: str) -> Path | None:
    if not name:
        return None
    p = patch_dir() / f"{name}.js"
    return p if p.exists() else None


def build_job(patch: str, notes: list[Note], bpm: float,
              duration_s: float, tail_s: float, is_drums: bool) -> bytes:
    """Serialize a render job. Stable key order => stable cache hashing."""
    job = {
        "format": JOB_FORMAT,
        "version": JOB_VERSION,
        "sample_rate": SR,
        "bpm": round(float(bpm), 6),
        "duration_seconds": round(float(duration_s), 6),
        "tail_seconds": round(float(tail_s), 6),
        "patch": patch,
        "is_drums": bool(is_drums),
        "notes": [
            {
                "start": round(n.start, 6),   # beats
                "dur": round(n.dur, 6),       # beats
                "pitch": n.pitch,             # MIDI number (GM drum keys on drums)
                "vel": round(min(127, max(1, n.vel)) / 127.0, 4),
            }
            for n in sorted(notes, key=lambda n: (n.start, n.pitch))
        ],
    }
    return json.dumps(job, sort_keys=True, separators=(",", ":")).encode("utf-8")


def render_stem_aux(job_bytes: bytes, out_wav: Path) -> None:
    cmd = aux_render_cmd()
    if cmd is None:
        raise RenderError("aux backend not available (see docs/AUX.md)")
    job_path = out_wav.with_suffix(".json")
    job_path.write_bytes(job_bytes)
    env = dict(os.environ)
    env["ORPHEUS_AUX_PATCH_DIR"] = str(patch_dir())
    run_tool(cmd + [job_path, out_wav], "aux renderer", env=env)
    if not out_wav.exists() or out_wav.stat().st_size < 128:
        raise RenderError("aux renderer produced no audio")
    job_path.unlink()
