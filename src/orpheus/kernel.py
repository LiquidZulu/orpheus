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
from .errors import RenderError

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


def player() -> Path:
    """The library that plays events on a synth (native/src/player.rs)."""
    return build().parent / "liborpheus_player.so"


def _cargo_build() -> Path:
    crate = paths.root() / "native"
    if not crate.is_dir():  # ORPHEUS_ROOT may be a data-only directory
        crate = Path(__file__).resolve().parents[2] / "native"
    binary = crate / "target" / "release" / "orpheus-dsp"
    sources = [crate / "Cargo.toml", crate / ".cargo" / "config.toml",
               *(crate / "src").rglob("*.rs")]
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


def levels(section: Section, peak: bool = False) -> list[float]:
    """The mean square, or the peak, of each half second of a section."""
    out = _run([build(), "levels", f"section={section}", f"peak={int(peak)}"], "measuring loudness")
    return [float(v) for v in out.split()]


def track(out: Path, sections: list[Section], strip: dict, eq: list[dict],
          effects: list[tuple[str, list[Section]]], **params: float | str) -> None:
    """A stretch of one stem with its own effects. `strip` and `params` are the
    fields of `Strip` and `Track` in native/src/block.rs. Here and in `block`,
    a setting that moves is given as text (automation.Curve.window). `effects`
    come from effects.argument, each with the sections it listens to."""
    _run([build(), "track", f"out={out}", *_numbers(params), *_numbers(strip),
          *_bands(eq), *(f"section={s}" for s in sections),
          *(a for given, keys in effects for a in (f"fx={given}", *(f"key={k}" for k in keys)))],
         "track effects")


def block(out: Path, channels: list[tuple[float | str, bool, list[Section]]],
          texture: tuple[Path, float | str] | None, eq: list[dict], **params: float | str) -> None:
    """Mix and master one stretch of a song from its tracks: (gain, pumped,
    pieces). `params` are the numeric fields of `Block` in block.rs."""
    cmd = [build(), "block", f"out={out}", *_numbers(params), *_bands(eq)]
    for gain, pumped, pieces in channels:
        cmd.append(f"channel={_number(gain)}:{int(pumped)}")
        cmd += [f"section={p}" for p in pieces]
    if texture is not None:
        path, gain = texture
        cmd.append(f"texture={_number(gain)}:{path}")
    _run(cmd, "mixing")


def _number(value: float | str) -> str:
    return value if isinstance(value, str) else repr(value)


def _numbers(values: dict[str, float | str]) -> list[str]:
    return [f"{k}={_number(v)}" for k, v in values.items()]


def _bands(eq: list[dict]) -> list[str]:
    return [":".join([f"eq={b['type']}", *(_number(b[k]) for k in ("hz", "db", "q"))])
            for b in eq]


def export(out: Path, blocks: list[Path], gain: float, level: float) -> None:
    """Finished blocks to a 24-bit wav."""
    _run([build(), "export", f"out={out}", f"gain={gain!r}", f"level={level!r}",
              *(f"in={b}" for b in blocks)], "export")


def _run(cmd: list, what: str) -> str:
    """Run the kernel; returns its stdout."""
    cmd = [str(c) for c in cmd]
    lines = None
    if sum(map(len, cmd)) > 100_000:  # Linux takes 128 kB in one argument
        cmd, lines = [*cmd[:2], "-"], "\n".join(cmd[2:])
    proc = subprocess.run(cmd, input=lines, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RenderError(f"{what} failed (exit {proc.returncode}): "
                          f"{proc.stderr.strip()[-800:]}")
    return proc.stdout
