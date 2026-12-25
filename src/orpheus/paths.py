"""Repository layout and external resource discovery."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

ENGINE_VERSION = "11"  # bump to invalidate every cache entry


def root() -> Path:
    env = os.environ.get("ORPHEUS_ROOT")
    if env:
        return Path(env)
    # fall back to the package's grandparent (src/orpheus -> repo root)
    return Path(__file__).resolve().parent.parent.parent


def genres_dir() -> Path:
    return root() / "genres"


def videos_dir() -> Path:
    return root() / "videos"


def build_dir() -> Path:
    return root() / "build"


def cache_dir() -> Path:
    return build_dir() / "cache"


def user_soundfont_dir() -> Path:
    return root() / "soundfonts"


def soundfonts() -> dict[str, Path]:
    """Named soundfonts available to genre docs.

    Built-ins come from the nix shell via env vars; any .sf2/.sf3 dropped
    into ./soundfonts/ is picked up under its stem name.
    """
    found: dict[str, Path] = {}
    for name, env in (("fluid", "ORPHEUS_SF2_FLUID"),
                      ("generaluser", "ORPHEUS_SF2_GENERALUSER")):
        p = os.environ.get(env)
        if p and Path(p).exists():
            found[name] = Path(p)
    d = user_soundfont_dir()
    if d.is_dir():
        for f in sorted(d.iterdir()):
            if f.suffix.lower() in (".sf2", ".sf3"):
                found[f.stem] = f
    return found


def resolve_soundfont(name: str) -> Path:
    sfs = soundfonts()
    if name in sfs:
        return sfs[name]
    p = Path(name)
    if p.exists():
        return p
    raise FileNotFoundError(
        f"soundfont '{name}' not found. Known: {', '.join(sorted(sfs)) or '(none - are you inside the nix shell?)'}"
    )


def require_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(
            f"'{name}' is not on PATH. Enter the dev shell first "
            f"(cd into the repo with direnv enabled, or run `nix-shell`)."
        )
    return path
