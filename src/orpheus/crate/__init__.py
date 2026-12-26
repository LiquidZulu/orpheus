"""The crate: sounds of orpheus's own, for sample-based music. They are made here from
nothing but numbers (drums.py, tones.py), so anyone may use them for anything.

This only says what there is. Each becomes a soundfont by itself, when it is first played
and again when the code that makes it changes. That takes half a second or so.
"""

from __future__ import annotations

import shutil
import threading
from functools import lru_cache
from pathlib import Path

from .. import paths
from ..hashing import digest

FAMILIES: dict[str, list[str]] = {
    "Crate bass": ["finger_bass", "sub_808", "upright_thump"],
    "Crate chops & stabs": ["horn_stab", "soul_stab", "vox_chop"],
    "Crate keys": ["dusty_guitar", "dusty_rhodes", "glass_bell", "tape_piano", "tape_vibes"],
    "Crate pads & leads": ["breath_flute", "haze_pad", "hollow_lead", "vinyl_strings", "vox_aahs", "vox_oohs"],
}
INSTRUMENTS: list[str] = [name for names in FAMILIES.values() for name in names]
KITS: list[str] = ["boom_kit", "dusty_kit", "knock_kit"]

_lock = threading.Lock()


@lru_cache
def _folder() -> Path:
    """Where the sounds of this version of the code go. Those of others are deleted."""
    here = Path(__file__).parent
    made_by = [*sorted(here.glob("*.py")), here.parent / "soundfont.py"]
    folder = paths.build_dir() / "crate" / digest(*(f.read_bytes() for f in made_by))
    if not folder.exists() and folder.parent.exists():
        for old in folder.parent.iterdir():
            shutil.rmtree(old, ignore_errors=True)
    return folder


def soundfont(name: str) -> Path:
    """One of the sounds as a soundfont of its own, made first if need be. In it, it is
    program 0, or the standard kit."""
    path = _folder() / f"{name}.sf2"
    with _lock:
        if not path.exists():
            from . import build  # numpy: slow to import, rarely needed
            build.build(name, path)
    return path
