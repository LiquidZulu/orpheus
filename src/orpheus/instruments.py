"""What a part can be played with: the instruments of General MIDI, which are in the song's
soundfont, and those of the crate, which come with orpheus. Drums have kits instead."""

from __future__ import annotations

from pathlib import Path

from . import crate, gm

# For choosing: families and the instruments in them.
FAMILIES: dict[str, list[str]] = {**crate.FAMILIES, **gm.FAMILIES}
KITS: list[str] = ["", *crate.KITS]  # "": the soundfont's own


def names(role: str) -> list[str]:
    return KITS if role == "drums" else sorted({*gm.PROGRAMS, *crate.INSTRUMENTS})


def check(name: str, role: str) -> None:
    """Raises a ValueError that says what would be right, if a part with this role cannot
    have it."""
    if role == "drums":
        if name not in KITS:
            raise ValueError(f"unknown kit '{name}'. It is one of {', '.join(crate.KITS)}, or \"\" for "
                             "the soundfont's own")
    elif name not in crate.INSTRUMENTS:
        gm.program(name)


def find(name: str, role: str, song: Path) -> tuple[Path, int]:
    """The soundfont it is in, and which program there. `song` is the song's own."""
    check(name, role)
    if name in crate.INSTRUMENTS or name in crate.KITS:
        return crate.soundfont(name), 0
    return song, 0 if role == "drums" else gm.program(name)
