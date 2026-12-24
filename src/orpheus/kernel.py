"""The native audio kernel (native/, Rust): every step that touches samples.

`orpheus-dsp` is built with cargo on first use and again whenever its
source changes, so there is no separate build step to remember.
"""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .synth import RenderError

_build_lock = threading.Lock()
_ready: Path | None = None


def build() -> Path:
    """The kernel's path, built first if it is missing or out of date."""
    global _ready
    env = os.environ.get("ORPHEUS_DSP", "").strip()
    if env:
        return Path(env)
    with _build_lock:
        if _ready is None:
            _ready = _cargo_build()
        return _ready


def _cargo_build() -> Path:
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


@dataclass(frozen=True)
class Section:
    """A stretch of a stem, in raw f32 stereo, and its first frame."""
    start: int
    file: Path

    def __str__(self) -> str:
        return f"{self.start}:{self.file}"


def levels(section: Section) -> list[float]:
    """The mean square of each half second of a section."""
    out = _run([build(), "levels", f"section={section}"], "measuring loudness")
    return [float(v) for v in out.split()]


def track(out: Path, sections: list[Section], strip: dict, eq: list[dict],
          **params: float) -> None:
    """A stretch of one stem with its own effects. `strip` and `params` are the
    numeric fields of `Strip` and `Track` in native/src/block.rs."""
    _run([build(), "track", f"out={out}", *_numbers(params), *_numbers(strip),
          *_bands(eq), *(f"section={s}" for s in sections)], "track effects")


def block(out: Path, channels: list[tuple[float, bool, list[Section]]],
          texture: tuple[Path, float] | None, eq: list[dict], **params: float) -> None:
    """Mix and master one stretch of a song from its tracks: (gain, pumped,
    pieces). `params` are the numeric fields of `Block` in block.rs."""
    cmd = [build(), "block", f"out={out}", *_numbers(params), *_bands(eq)]
    for gain, pumped, pieces in channels:
        cmd.append(f"channel={float(gain)!r}:{int(pumped)}")
        cmd += [f"section={p}" for p in pieces]
    if texture is not None:
        path, gain = texture
        cmd.append(f"texture={gain!r}:{path}")
    _run(cmd, "mixing")


def _numbers(values: dict[str, float]) -> list[str]:
    return [f"{k}={v!r}" for k, v in values.items()]


def _bands(eq: list[dict]) -> list[str]:
    return [f"eq={b['type']}:{b['hz']!r}:{b['db']!r}:{b['q']!r}" for b in eq]


def export(out: Path, blocks: list[Path], gain: float, level: float) -> None:
    """Finished blocks to a 24-bit wav."""
    _run([build(), "export", f"out={out}", f"gain={gain!r}", f"level={level!r}",
              *(f"in={b}" for b in blocks)], "export")


def _run(cmd: list, what: str) -> str:
    """Run the kernel; returns its stdout."""
    proc = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RenderError(f"{what} failed (exit {proc.returncode}): "
                          f"{proc.stderr.strip()[-800:]}")
    return proc.stdout
