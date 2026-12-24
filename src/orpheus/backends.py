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
  $ <render-cmd> --serve
stays running and renders sections of jobs, asked for on stdin. A job
describes bpm, duration and the note events of one stem.
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess
import threading
from collections import deque
from concurrent.futures import Future
from pathlib import Path

from . import paths
from .automation import Curve, Setting
from .constants import SR
from .midi import Note
from .scheduler import WORKERS
from .errors import RenderError

JOB_FORMAT = "orpheus-aux-stem"
JOB_VERSION = 1
PROTOCOL = 4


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
              duration_s: float, tail_s: float, is_drums: bool,
              params: dict | None = None, curves: dict | None = None) -> bytes:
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
    if params:
        job["params"] = params
    if curves:
        job["curves"] = curves
    return json.dumps(job, sort_keys=True, separators=(",", ":")).encode("utf-8")


class AuxRenderer:
    """The running aux renderer (`<render-cmd> --serve`, docs/AUX.md): one
    process with a thread per worker, asked for sections of stems."""

    def __init__(self) -> None:
        cmd = aux_render_cmd()
        if cmd is None:
            raise RenderError("aux backend not available (see docs/AUX.md)")
        env = {**os.environ, "ORPHEUS_AUX_PATCH_DIR": str(patch_dir())}
        self._proc = subprocess.Popen(
            [*cmd, "--serve", "--threads", str(WORKERS)], env=env, text=True, bufsize=1,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._lock = threading.Lock()
        self._ids = itertools.count()
        self._waiting: dict[int, Future] = {}
        self._errors: deque[str] = deque(maxlen=20)
        self._stderr = threading.Thread(target=self._read_errors, daemon=True)
        self._stderr.start()
        try:
            hello = json.loads(self._proc.stdout.readline())
            protocol, self.build = hello["protocol"], hello["build"]
        except (ValueError, KeyError, TypeError):
            protocol = None
        if protocol != PROTOCOL:
            self._proc.kill()
            raise RenderError(
                "the aux renderer is an old build or did not start. "
                "Run `orpheus aux-build` (docs/MAINTENANCE.md). " + self._last_words())
        threading.Thread(target=self._read_replies, daemon=True).start()

    @property
    def alive(self) -> bool:
        return self._proc.poll() is None

    def render(self, job: Path, start: int, frames: int, preroll: int,
               out: Path) -> None:
        """Frames `start`.. of a job, as raw f32 stereo. Blocks until done."""
        self._ask(job=str(job), start=start, frames=frames, preroll=preroll,
                  out=str(out))

    def describe(self, patch: str) -> dict:
        """A patch's knobs ("params") and, for a kit, the GM percussion keys it
        plays ("keys", else None)."""
        return self._ask(describe=patch)

    def _ask(self, **request) -> dict:
        future: Future = Future()
        with self._lock:
            n = next(self._ids)
            self._waiting[n] = future
            try:
                self._proc.stdin.write(json.dumps({"id": n, **request}) + "\n")
            except OSError:
                self._waiting.pop(n, None)
                raise RenderError(f"the aux renderer died. {self._last_words()}") from None
        return future.result(timeout=600)

    def _read_replies(self) -> None:
        for line in self._proc.stdout:
            reply = json.loads(line)
            with self._lock:
                future = self._waiting.pop(reply["id"])
            if "error" in reply:
                future.set_exception(RenderError(f"aux patch: {reply['error']}"))
            else:
                future.set_result(reply)
        self._proc.wait()
        self._stderr.join(timeout=1)
        with self._lock:
            lost, self._waiting = self._waiting, {}
        for future in lost.values():
            future.set_exception(RenderError(f"the aux renderer died. {self._last_words()}"))

    def _read_errors(self) -> None:
        for line in self._proc.stderr:
            self._errors.append(line)

    def _last_words(self) -> str:
        return "".join(self._errors).strip()[-800:]


_renderer: AuxRenderer | None = None
_renderer_lock = threading.Lock()


def renderer() -> AuxRenderer:
    """The aux renderer, started on first use and again if it died."""
    global _renderer
    with _renderer_lock:
        if _renderer is None or not _renderer.alive:
            _renderer = AuxRenderer()
        return _renderer


_descriptions: dict[tuple[Path, int], dict] = {}


def describe_patch(patch: Path) -> dict:
    """AuxRenderer.describe, remembered until the patch file changes."""
    key = (patch, patch.stat().st_mtime_ns)
    if key not in _descriptions:
        _descriptions[key] = renderer().describe(patch.stem)
    return _descriptions[key]


def patch_settings(patch: Path, knobs: dict) -> dict[str, Setting]:
    """The settings among `knobs` that this patch has and that change it."""
    out = {}
    for p in describe_patch(patch)["params"]:
        value = knobs.get(p["name"], p["default"])
        if isinstance(value, Curve):
            out[p["name"]] = value
            continue
        value = min(p["max"], max(p["min"], float(value)))
        if value != p["default"]:
            out[p["name"]] = value
    return out
