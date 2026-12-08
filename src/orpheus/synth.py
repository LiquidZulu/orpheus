"""External renderers: fluidsynth (MIDI -> wav) and sox (effects)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from . import paths
from .constants import SR


class RenderError(RuntimeError):
    pass


def _run(cmd: list[str], what: str) -> None:
    try:
        proc = subprocess.run(
            [str(c) for c in cmd], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired as e:
        raise RenderError(f"{what} timed out: {' '.join(map(str, cmd))}") from e
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise RenderError(f"{what} failed (exit {proc.returncode}):\n{tail}")


def render_midi(midi_path: Path, sf2: Path, out_wav: Path,
                gain: float = 0.5) -> None:
    """Offline (faster-than-realtime) deterministic render via fluidsynth."""
    fluid = paths.require_tool("fluidsynth")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    _run([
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


def stem_reverb(in_wav: Path, out_wav: Path, amount: float) -> None:
    """Per-stem reverb send via sox (freeverb). amount 0..1."""
    sox = paths.require_tool("sox")
    reverberance = round(min(1.0, max(0.0, amount)) * 70)
    room = round(40 + min(1.0, max(0.0, amount)) * 50)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    # -D -R: no dither, repeatable randomness — sox's default dither is
    # seeded from the clock and would break byte-determinism
    _run([sox, "-D", "-R", in_wav, out_wav,
          "reverb", reverberance, "50", room, "100", "12", "0"],
         "sox reverb")


def master_chain(in_wav: Path, out_wav: Path, *, highpass_hz: float,
                 lowpass_hz: float, reverb: float, compress: float) -> None:
    sox = paths.require_tool("sox")
    fx: list[str] = ["highpass", f"{highpass_hz:.0f}"]
    if lowpass_hz < 19000:
        fx += ["lowpass", f"{lowpass_hz:.0f}"]
    if reverb > 0.001:
        fx += ["reverb", str(round(reverb * 45)), "50", "60", "100", "8", "0"]
    if compress > 0.001:
        drop = 8.0 * compress
        fx += ["compand", "0.02,0.20", f"6:-70,-70,-25,-25,0,{-drop:.1f}"]
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    _run([sox, "-D", "-R", in_wav, out_wav, *fx], "sox master chain")


def encode_mp3(in_wav: Path, out_mp3: Path, bitrate: str = "256k") -> None:
    ffmpeg = paths.require_tool("ffmpeg")
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    _run([ffmpeg, "-y", "-loglevel", "error", "-i", in_wav,
          "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
          "-c:a", "libmp3lame", "-b:a", bitrate, out_mp3], "ffmpeg mp3 encode")
