"""Drum pattern engine.

Styles are 1-bar templates on a 16th grid: (instrument, beat, velocity,
weight). A hit plays when its weight <= the part's intensity, so turning
the intensity dial up gradually adds ghost notes, extra hats and
syncopation instead of just getting louder. Fills appear at phrase ends.
A `grid` in the part (grid.py) replaces the style's template.
"""

from __future__ import annotations

from .. import gm, schema
from ..midi import Note
from . import grid as grid_mod
from .parts import BEATS_PER_BAR, Ctx, _active

# (instrument, beat-in-bar, velocity 0-1, weight 0-1[plays if weight<=intensity])
_STYLES: dict[str, list[tuple[str, float, float, float]]] = {
    "lofi_hiphop": [
        ("kick", 0.0, 1.0, 0.0), ("kick", 2.5, 0.85, 0.3), ("kick", 3.75, 0.7, 0.75),
        ("snare", 1.0, 0.9, 0.0), ("snare", 3.0, 0.92, 0.0),
        ("rim", 3.5, 0.5, 0.6),
        ("hat_closed", 0.0, 0.55, 0.2), ("hat_closed", 0.5, 0.75, 0.0),
        ("hat_closed", 1.0, 0.55, 0.2), ("hat_closed", 1.5, 0.75, 0.0),
        ("hat_closed", 2.0, 0.55, 0.2), ("hat_closed", 2.5, 0.75, 0.0),
        ("hat_closed", 3.0, 0.55, 0.2), ("hat_closed", 3.5, 0.75, 0.0),
        ("hat_open", 2.5, 0.5, 0.8), ("shaker", 1.75, 0.4, 0.55),
    ],
    "boom_bap": [
        ("kick", 0.0, 1.0, 0.0), ("kick", 1.75, 0.8, 0.4), ("kick", 2.5, 0.95, 0.0),
        ("snare", 1.0, 1.0, 0.0), ("snare", 3.0, 1.0, 0.0),
        ("snare_soft", 3.75, 0.5, 0.7),
        ("hat_closed", 0.0, 0.8, 0.0), ("hat_closed", 0.5, 0.6, 0.1),
        ("hat_closed", 1.0, 0.8, 0.0), ("hat_closed", 1.5, 0.6, 0.1),
        ("hat_closed", 2.0, 0.8, 0.0), ("hat_closed", 2.5, 0.6, 0.1),
        ("hat_closed", 3.0, 0.8, 0.0), ("hat_closed", 3.5, 0.6, 0.1),
        ("hat_open", 3.5, 0.6, 0.65),
    ],
    "four_floor": [
        ("kick", 0.0, 1.0, 0.0), ("kick", 1.0, 0.95, 0.0),
        ("kick", 2.0, 1.0, 0.0), ("kick", 3.0, 0.95, 0.0),
        ("clap", 1.0, 0.85, 0.25), ("clap", 3.0, 0.85, 0.25),
        ("hat_open", 0.5, 0.7, 0.3), ("hat_open", 1.5, 0.7, 0.3),
        ("hat_open", 2.5, 0.7, 0.3), ("hat_open", 3.5, 0.7, 0.3),
        ("hat_closed", 0.25, 0.4, 0.75), ("hat_closed", 0.75, 0.4, 0.75),
        ("hat_closed", 1.25, 0.4, 0.75), ("hat_closed", 1.75, 0.4, 0.75),
        ("hat_closed", 2.25, 0.4, 0.75), ("hat_closed", 2.75, 0.4, 0.75),
        ("hat_closed", 3.25, 0.4, 0.75), ("hat_closed", 3.75, 0.4, 0.75),
        ("ride", 2.0, 0.5, 0.9),
    ],
    "half_time": [
        ("kick", 0.0, 1.0, 0.0), ("kick", 2.75, 0.8, 0.5),
        ("snare", 2.0, 1.0, 0.0),
        ("hat_closed", 0.0, 0.7, 0.0), ("hat_closed", 0.5, 0.5, 0.3),
        ("hat_closed", 1.0, 0.7, 0.0), ("hat_closed", 1.5, 0.5, 0.3),
        ("hat_closed", 2.0, 0.7, 0.0), ("hat_closed", 2.5, 0.5, 0.3),
        ("hat_closed", 3.0, 0.7, 0.0), ("hat_closed", 3.5, 0.5, 0.3),
        ("hat_closed", 3.75, 0.45, 0.7), ("rim", 1.5, 0.4, 0.8),
    ],
    "downtempo": [
        ("kick", 0.0, 0.95, 0.0), ("kick", 2.25, 0.75, 0.45),
        ("snare_soft", 1.0, 0.7, 0.2), ("snare", 3.0, 0.85, 0.0),
        ("shaker", 0.5, 0.45, 0.3), ("shaker", 1.5, 0.45, 0.3),
        ("shaker", 2.5, 0.45, 0.3), ("shaker", 3.5, 0.45, 0.3),
        ("hat_pedal", 1.75, 0.4, 0.7), ("triangle_mute", 3.75, 0.35, 0.85),
    ],
    "ambient_pulse": [
        ("kick_soft", 0.0, 0.7, 0.0), ("kick_soft", 2.0, 0.6, 0.4),
        ("shaker", 1.0, 0.35, 0.3), ("shaker", 3.0, 0.35, 0.3),
        ("triangle_open", 0.0, 0.3, 0.8),
    ],
    "brush_jazz": [
        ("kick_soft", 0.0, 0.6, 0.3), ("kick_soft", 2.0, 0.5, 0.6),
        ("snare_soft", 1.0, 0.5, 0.2), ("snare_soft", 3.0, 0.55, 0.2),
        ("ride", 0.0, 0.7, 0.0), ("ride", 1.0, 0.7, 0.0),
        ("ride", 1.5, 0.55, 0.25), ("ride", 2.0, 0.7, 0.0),
        ("ride", 3.0, 0.7, 0.0), ("ride", 3.5, 0.55, 0.25),
        ("hat_pedal", 1.0, 0.5, 0.4), ("hat_pedal", 3.0, 0.5, 0.4),
    ],
    "rock_backbeat": [
        ("kick", 0.0, 1.0, 0.0), ("kick", 2.5, 0.9, 0.3),
        ("snare", 1.0, 1.0, 0.0), ("snare", 3.0, 1.0, 0.0),
        ("hat_closed", 0.0, 0.85, 0.0), ("hat_closed", 0.5, 0.65, 0.0),
        ("hat_closed", 1.0, 0.85, 0.0), ("hat_closed", 1.5, 0.65, 0.0),
        ("hat_closed", 2.0, 0.85, 0.0), ("hat_closed", 2.5, 0.65, 0.0),
        ("hat_closed", 3.0, 0.85, 0.0), ("hat_closed", 3.5, 0.65, 0.0),
        ("crash", 0.0, 0.8, 0.9),
    ],
}

STYLE_NAMES = sorted(_STYLES) + ["none"]


def style_grid(style: str, intensity: float) -> dict[str, str]:
    """A style's pattern as a grid, to start drawing from."""
    rows: grid_mod.Grid = {}
    for inst, beat, vel, weight in _STYLES.get(style, []):
        if weight <= intensity:
            row = rows.setdefault(inst, [0.0] * grid_mod.STEPS)
            row[round(beat * 4)] = vel
    return grid_mod.write(rows)


def scaled_intensity(spec: dict, name: str = "drums") -> float:
    """The intensity dial after the cue's energy has had its say."""
    return min(1.0, float(spec["parts"][name].get("intensity", 0.7))
               * schema.drum_scale(spec["_derived"]["energy"]))


def gen_drums(ctx: Ctx, name: str = "drums") -> list[Note]:
    part = ctx.spec["parts"][name]
    grid = _drawn_bars(part.get("grid"))
    base_vel = float(part.get("velocity", 100)) if "velocity" in part else 100.0
    notes: list[Note] = []

    last_bar = ctx.bars - 1
    for bar in range(ctx.bars):
        if not _active(ctx, name, bar):
            continue
        r = ctx.stream(bar, name)
        section, local = ctx.section_at(bar), ctx.local(bar)
        style = ctx.choice(name, "style", bar, "lofi_hiphop")
        # a section with a style of its own does not want the song's drawing
        drawn = [] if section.part(name, "style") else grid
        if style == "none" and not drawn:
            continue
        template = _STYLES.get(style, _STYLES["lofi_hiphop"])
        energy = ctx.mood_at("energy", bar)
        intensity = min(1.0, ctx.part(name, "intensity", bar, 0.7) * schema.drum_scale(energy))
        eff = min(1.0, intensity * (0.7 + 0.3 * (ctx.energy_at(bar) / max(energy, 1e-6))))
        b0 = bar * BEATS_PER_BAR

        is_fill_bar = (local % 8 == 7 or local == section.written - 1 or bar == last_bar - 1) and r.random() < ctx.part(name, "fills", bar, 0.4)
        phrase_start = local % 8 == 0 and bar != 0

        if bar == last_bar:
            # ending: single hit on the downbeat
            notes.append(Note(b0, 1.0, gm.DRUMS["kick"], round(base_vel * 0.9)))
            if intensity > 0.4:
                notes.append(Note(b0, 2.0, gm.DRUMS["crash"], round(base_vel * 0.6)))
            break

        for inst, beat, vel, weight in drawn[local % len(drawn)] if drawn else template:
            if weight > eff:
                continue
            if is_fill_bar and beat >= 3.0 and inst.startswith(("hat", "shaker")):
                continue  # clear space for the fill
            t = ctx.swing_time(b0 + beat)
            jitter = r.uniform(0.97, 1.03)
            notes.append(Note(t, 0.25, gm.DRUMS[inst],
                              min(127, max(1, round(base_vel * vel * jitter)))))

        if not drawn and phrase_start and eff > 0.5 and r.random() < 0.6:
            notes.append(Note(b0, 2.0, gm.DRUMS["crash"], round(base_vel * 0.55)))

        if is_fill_bar:
            lane = r.choice([
                ["snare_soft", "snare_soft", "snare", "snare"],
                ["snare_soft", "tom_high", "tom_mid", "tom_low"],
                ["rim", "rim", "snare_soft", "snare"],
            ])
            k = 0
            for off in (3.0, 3.25, 3.5, 3.75):
                if r.random() < 0.85:
                    notes.append(Note(b0 + off, 0.2, gm.DRUMS[lane[k % 4]],
                                      round(base_vel * (0.5 + 0.12 * k))))
                k += 1
    return notes


def _drawn_bars(rows: dict | None) -> list[list[tuple[str, float, float, float]]]:
    """A drawn grid as one template per bar, where everything always plays."""
    if not rows:
        return []
    grid = grid_mod.parse(rows)
    length = max(map(len, grid.values()), default=0)
    return [[(inst, step / 4, row[at + step], 0.0)
             for inst, row in grid.items() for step in range(grid_mod.STEPS)
             if row[at + step]]
            for at in range(0, length, grid_mod.STEPS)]
