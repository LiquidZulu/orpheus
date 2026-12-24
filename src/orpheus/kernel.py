"""The native audio kernel (native/, Rust): every step that touches samples.

`orpheus-dsp` is built with cargo on first use and again whenever its
source changes, so there is no separate build step to remember.
"""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

from . import paths
from .synth import run_tool

_build_lock = threading.Lock()
_ready: Path | None = None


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


def finish_stem(raw: Path, out: Path, reverb: float,
                match: Path | None = None) -> None:
    """Raw synth output -> cached stem: reverb, then for aux stems the gain
    that matches the loudness of `match`."""
    cmd = [_binary(), "stem", raw, out, f"reverb={reverb!r}"]
    if match is not None:
        cmd.append(f"match={match}")
    run_tool(cmd, "stem processing")


def mix(out: Path, stems: list[tuple[Path, float, bool]],
        texture: tuple[Path, float] | None, **params: float) -> None:
    """Stems (wav, gain, pumped) -> finished cue. `params` are the numeric
    fields of `Mix` in native/src/mix.rs."""
    cmd = [_binary(), "mix", f"out={out}"]
    cmd += [f"{k}={float(v)!r}" for k, v in params.items()]
    cmd += [f"stem={float(gain)!r}:{int(pumped)}:{wav}" for wav, gain, pumped in stems]
    if texture is not None:
        path, level = texture
        cmd.append(f"texture={float(level)!r}:{path}")
    run_tool(cmd, "mixdown")
