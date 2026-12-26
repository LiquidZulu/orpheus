"""Drum pattern engine.

Styles are templates of a bar or two on a 16th grid: (instrument, beat, velocity,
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

# (instrument, beat, velocity 0-1, weight 0-1[plays if weight<=intensity]); from beat 4 on
# it is the second bar, and between sixteenths a roll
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
    # sampled-jazz boom bap: even eighths, and a kick that leans on the beat before the third
    "dusty_bounce": [
        ("kick", 0.0, 1.0, 0.0), ("kick", 1.75, 0.78, 0.2), ("kick", 2.0, 0.92, 0.0),
        ("kick", 3.75, 0.7, 0.6),
        ("kick", 4.0, 1.0, 0.0), ("kick", 4.5, 0.68, 0.7), ("kick", 5.75, 0.8, 0.3),
        ("kick", 6.0, 0.88, 0.4), ("kick", 6.5, 0.9, 0.0), ("kick", 7.75, 0.72, 0.5),
        ("snare", 1.0, 0.95, 0.0), ("snare", 3.0, 1.0, 0.0),
        ("snare", 5.0, 0.95, 0.0), ("snare", 7.0, 1.0, 0.0),
        ("snare_soft", 3.75, 0.34, 0.75), ("snare_soft", 6.25, 0.3, 0.8), ("rim", 5.75, 0.35, 0.85),
        *[("hat_closed", beat / 2, 0.62 if beat % 2 else 0.5, 0.0 if beat % 2 else 0.1)
          for beat in range(15)],
        ("hat_open", 7.5, 0.5, 0.45), ("hat_closed", 7.5, 0.6, 0.0),
        ("hat_closed", 1.75, 0.32, 0.65), ("hat_closed", 3.75, 0.36, 0.55),
        ("hat_closed", 5.75, 0.32, 0.7), ("hat_closed", 6.75, 0.34, 0.8),
    ],
    # the slow, low-slung end of it: a trap kit under a jazz loop
    "slow_knock": [
        ("kick", 0.0, 1.0, 0.0), ("kick", 0.75, 0.78, 0.35), ("kick", 2.25, 0.85, 0.1),
        ("kick", 3.5, 0.72, 0.65),
        ("kick", 4.0, 1.0, 0.0), ("kick", 5.75, 0.8, 0.3), ("kick", 6.25, 0.85, 0.1),
        ("kick", 6.5, 0.7, 0.6), ("kick", 7.75, 0.66, 0.75),
        ("snare", 1.0, 0.95, 0.0), ("snare", 3.0, 1.0, 0.0),
        ("snare", 5.0, 0.95, 0.0), ("snare", 7.0, 1.0, 0.0),
        ("clap", 3.0, 0.55, 0.3), ("clap", 7.0, 0.55, 0.3),
        ("rim", 2.75, 0.4, 0.6), ("rim", 4.75, 0.36, 0.7),
        *[("hat_closed", step / 4, (0.66, 0.36, 0.54, 0.4)[step % 4], (0.0, 0.3, 0.0, 0.2)[step % 4])
          for step in range(32) if step not in (30, 31)],
        # rolls: thirty-seconds out of the first bar, triplets into the next
        ("hat_closed", 3.375, 0.34, 0.5), ("hat_closed", 3.625, 0.38, 0.5), ("hat_closed", 3.875, 0.42, 0.7),
        *[("hat_closed", 7.5 + k / 12, 0.36 + 0.05 * k, 0.4) for k in range(6)],
        ("hat_closed", 7.5, 0.54, 0.0), ("hat_open", 5.5, 0.46, 0.45),
    ],
}
# Loops, not drummers: nothing marks where a phrase of theirs begins or the song ends.
_LOOPS = {"dusty_bounce", "slow_knock"}

STYLE_NAMES = sorted(_STYLES) + ["none"]


def _bars(style: str) -> list[list[tuple[str, float, float, float]]]:
    """A style's template, bar by bar."""
    hits = _STYLES[style]
    count = 1 + int(max(beat for _, beat, *_ in hits) // BEATS_PER_BAR)
    return [[(inst, beat - bar * BEATS_PER_BAR, vel, weight) for inst, beat, vel, weight in hits
             if beat // BEATS_PER_BAR == bar] for bar in range(count)]


def style_grid(style: str, intensity: float) -> dict[str, str]:
    """A style's pattern as a grid, to start drawing from."""
    rows: grid_mod.Grid = {}
    bars = _bars(style) if style in _STYLES else []
    for bar, hits in enumerate(bars):
        for inst, beat, vel, weight in hits:
            if weight <= intensity:
                row = rows.setdefault(inst, [0.0] * grid_mod.STEPS * len(bars))
                step = bar * grid_mod.STEPS + int(beat * 4 + 1e-6)  # of a roll, what is on the grid
                row[step] = max(row[step], vel)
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
        style = style if style in _STYLES else "lofi_hiphop"
        template = _bars(style)
        energy = ctx.mood_at("energy", bar)
        intensity = min(1.0, ctx.part(name, "intensity", bar, 0.7) * schema.drum_scale(energy))
        eff = min(1.0, intensity * (0.7 + 0.3 * (ctx.energy_at(bar) / max(energy, 1e-6))))
        b0 = bar * BEATS_PER_BAR

        is_fill_bar = (local % 8 == 7 or local == section.written - 1 or bar == last_bar - 1) and r.random() < ctx.part(name, "fills", bar, 0.4)
        phrase_start = local % 8 == 0 and bar != 0

        if bar == last_bar:
            # ending: single hit on the downbeat
            notes.append(Note(b0, 1.0, gm.DRUMS["kick"], round(base_vel * 0.9)))
            if intensity > 0.4 and style not in _LOOPS:
                notes.append(Note(b0, 2.0, gm.DRUMS["crash"], round(base_vel * 0.6)))
            break

        for inst, beat, vel, weight in drawn[local % len(drawn)] if drawn else template[local % len(template)]:
            if weight > eff:
                continue
            if is_fill_bar and beat >= 3.0 and inst.startswith(("hat", "shaker")):
                continue  # clear space for the fill
            t = ctx.swing_time(b0 + beat)
            jitter = r.uniform(0.97, 1.03)
            notes.append(Note(t, 0.25, gm.DRUMS[inst],
                              min(127, max(1, round(base_vel * vel * jitter)))))

        if not drawn and style not in _LOOPS and phrase_start and eff > 0.5 and r.random() < 0.6:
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
