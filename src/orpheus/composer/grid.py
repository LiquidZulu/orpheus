"""Drum patterns drawn by hand (or by an LLM): one line of text per drum.

    "grid": {"kick":       "x... ..x. x... ....",
             "snare":      ".... x... .... x..o",
             "hat_closed": "7.5. 7.5. 7.5. 7.57"}

Sixteen steps to a bar. `.` is silence, `o` soft, `x` normal, `X` loud, or a
digit 1-9 for a finer choice; spaces and `|` are only for reading. Lines may
run over several bars, and shorter ones repeat.
"""

from __future__ import annotations

from .. import gm

STEPS = 16  # per bar
MAX_BARS = 4
_LETTERS = {"o": 0.5, "x": 0.8, "X": 1.0}
_SILENT = ".-_0"

Grid = dict[str, list[float]]  # drum -> a velocity, 0..1, per step


def parse(rows: dict, warnings: list[str] | None = None) -> Grid:
    """The grid, every row as long as the longest one (in whole bars)."""
    warnings = warnings if warnings is not None else []
    parsed: Grid = {}
    for drum, text in rows.items():
        if drum not in gm.DRUMS:
            warnings.append(f"parts.drums.grid: no drum called '{drum}'")
            continue
        steps = [_velocity(c) for c in str(text or "") if c not in " |"]
        if None in steps:
            warnings.append(f"parts.drums.grid.{drum}: use only . o x X and 1-9")
            steps = [s or 0.0 for s in steps]
        steps = steps[:MAX_BARS * STEPS]
        steps += [0.0] * (-len(steps) % STEPS)
        if steps:
            parsed[drum] = steps
    length = max(map(len, parsed.values()), default=STEPS)
    if length == 3 * STEPS and any(len(r) == 2 * STEPS for r in parsed.values()):
        length = 4 * STEPS  # nothing else both fit into
    return {drum: (row * (length // len(row) + 1))[:length]
            for drum, row in parsed.items()}


def _velocity(c: str) -> float | None:
    if c in _SILENT:
        return 0.0
    return int(c) / 9 if c.isdigit() else _LETTERS.get(c)


def write(grid: Grid) -> dict[str, str]:
    """The same grid as text."""
    return {drum: "".join(str(max(1, round(v * 9))) if v else "." for v in row)
            for drum, row in grid.items()}
