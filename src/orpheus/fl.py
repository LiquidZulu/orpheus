"""Optional: the sounds of someone's own copy of FL Studio (docs/FL.md).

Like the aux backend, this may not be there, and nothing assumes it is. A part whose doc
says `"fl_sound": "<name>"` plays that sound if it was imported; if not, its `instrument`,
which it always has.

`orpheus fl-import` (fl_import.py) reads an installed FL Studio and writes <repo>/fl/, which
git ignores: a soundfont for each sound, and catalog.json saying what there is.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from . import paths


def folder() -> Path:
    return paths.root() / "fl"


def catalog() -> dict[str, dict]:
    """What was imported: name -> {"file", "family", "kit", "from"}."""
    file = folder() / "catalog.json"
    return _read(file, file.stat().st_mtime_ns) if file.exists() else {}


@lru_cache(maxsize=2)
def _read(file: Path, _changed: int) -> dict[str, dict]:
    try:
        return json.loads(file.read_text(encoding="utf-8"))["sounds"]
    except (ValueError, KeyError):
        return {}


def available() -> bool:
    return bool(catalog())


def families(role: str) -> dict[str, list[str]]:
    """What a part with this role can have, by family, both alphabetical."""
    out: dict[str, list[str]] = {}
    for name, about in catalog().items():
        if about["kit"] == (role == "drums"):
            out.setdefault(about["family"], []).append(name)
    return {family: sorted(names) for family, names in sorted(out.items())}


def names(role: str) -> list[str]:
    return sorted(name for found in families(role).values() for name in found)


def soundfont(name: str, role: str) -> Path | None:
    """The soundfont of a sound, where it is program 0 or the standard kit; None if there
    is no such sound for this role."""
    about = catalog().get(name)
    if about is None or about["kit"] != (role == "drums"):
        return None
    path = folder() / about["file"]
    return path if path.exists() else None
