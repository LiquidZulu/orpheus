"""External renderers: running them, and fluidsynth (MIDI -> wav)."""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

from . import paths
from .constants import SR

# Stems and cues render concurrently; this keeps it to one process per core.
_slots = threading.Semaphore(os.cpu_count() or 4)


class RenderError(RuntimeError):
    pass


def run_tool(cmd: list, what: str, env: dict | None = None) -> None:
    cmd = [str(c) for c in cmd]
    with _slots:
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=600, env=env)
        except subprocess.TimeoutExpired as e:
            raise RenderError(f"{what} timed out: {' '.join(cmd)}") from e
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise RenderError(f"{what} failed (exit {proc.returncode}):\n{tail}")


def render_midi(midi_path: Path, sf2: Path, out_wav: Path,
                gain: float = 0.5) -> None:
    """Offline (faster-than-realtime) deterministic render via fluidsynth."""
    fluid = paths.require_tool("fluidsynth")
    run_tool([
        fluid, "-ni",
        "-F", out_wav,
        "-r", str(SR),
        "-g", f"{gain:.3f}",
        "-o", "synth.reverb.active=no",
        "-o", "synth.chorus.active=no",
        "-o", "player.reset-synth=no",
        sf2, midi_path,
    ], "fluidsynth")
    if not out_wav.exists() or out_wav.stat().st_size < 128:
        raise RenderError(f"fluidsynth produced no audio for {midi_path.name}")
