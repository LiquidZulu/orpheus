"""The note, as the composer writes it."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Note:
    start: float   # beats
    dur: float     # beats
    pitch: int     # MIDI note number
    vel: int       # 1..127
