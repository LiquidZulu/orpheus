"""The native audio kernel (native/, Rust): every step that touches samples.

`orpheus-dsp` is built with cargo on first use and again whenever its
source changes, so there is no separate build step to remember.
"""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import paths
from .synth import run_tool

_build_lock = threading.Lock()
_ready: Path | None = None

BLOCK_THREADS = 3  # blocks already run side by side


def _binary() -> Path:
    """The kernel's path, built first if it is missing or out of date."""
    global _ready
    env = os.environ.get("ORPHEUS_DSP", "").strip()
    if env:
        return Path(env)
    with _build_lock:
        if _ready is None:
            _ready = _build()
        return _ready


def _build() -> Path:
    crate = paths.root() / "native"
    if not crate.is_dir():  # ORPHEUS_ROOT may be a data-only directory
        crate = Path(__file__).resolve().parents[2] / "native"
    binary = crate / "target" / "release" / "orpheus-dsp"
    sources = [crate / "Cargo.toml", crate / ".cargo" / "config.toml",
               *(crate / "src").glob("*.rs")]
    if binary.exists():
        built = binary.stat().st_mtime
        if all(s.stat().st_mtime <= built for s in sources):
            return binary
    print("  building the audio kernel (first run or changed source) ...")
    cargo = paths.require_tool("cargo")
    proc = subprocess.run([cargo, "build", "--release", "--quiet"],
                          cwd=crate, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"building native/ failed:\n{proc.stderr.strip()[-2000:]}")
    os.utime(binary)  # cargo leaves it alone when nothing needed relinking
    return binary


WINDOW_S = 0.5  # of `levels` (native/src/levels.rs)


@dataclass(frozen=True)
class Stem:
    """One stem as `block` reads it: a whole wav, or sections with their
    first frames."""
    trim: float
    gain: float
    reverb: float
    pumped: bool
    whole: Path | None = None
    sections: list[tuple[int, Path]] = field(default_factory=list)


def levels(audio: Path, start: int = 0) -> tuple[int, list[float]]:
    """The mean square of every half second of a stem, or of a section that
    starts at frame `start`; and which half second of the song is first."""
    first, *values = run_tool([_binary(), "levels", audio, f"start={start}"],
                              "measuring loudness").split()
    return int(first), [float(v) for v in values]


def block(out: Path, stems: list[Stem], texture: tuple[Path, float] | None,
          **params: float) -> None:
    """Mix and master one stretch of a song. `params` are the numeric fields
    of `Block` in native/src/block.rs."""
    cmd = [_binary(), "block", f"out={out}", f"threads={BLOCK_THREADS}"]
    cmd += [f"{k}={v!r}" for k, v in params.items()]
    for s in stems:
        cmd.append(f"stem={s.trim!r}:{float(s.gain)!r}:{float(s.reverb)!r}:"
                   f"{int(s.pumped)}:{s.whole or ''}")
        cmd += [f"section={start}:{path}" for start, path in s.sections]
    if texture is not None:
        path, gain = texture
        cmd.append(f"texture={gain!r}:{path}")
    run_tool(cmd, "mixing")


def export(out: Path, blocks: list[Path], gain: float, level: float) -> None:
    """Finished blocks to a 24-bit wav."""
    run_tool([_binary(), "export", f"out={out}", f"gain={gain!r}", f"level={level!r}",
              *(f"in={b}" for b in blocks)], "export")
