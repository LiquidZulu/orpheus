"""The composition engine: resolved spec -> note events per stem.

Everything here is pure and deterministic: all randomness comes from
labeled rng streams derived from (video seed, cue id, cue seed).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .. import automation, gm, rng, schema, theory
from ..automation import Automation
from ..midi import Note
from . import drums as drums_mod
from . import melody as melody_mod
from . import parts as parts_mod
from .clock import BEATS_PER_BAR, Clock, plan_clock


@dataclass
class Stem:
    name: str
    program: int
    channel: int
    notes: list[Note]  # in beats at the average tempo
    gain: float
    reverb: float
    is_drums: bool = False


@dataclass
class Section:
    start_bar: int
    bars: int
    mult: float  # energy multiplier
    name: str
    letter: str = "A"  # harmonic/melodic material: A = home, B/C = contrast


@dataclass
class Composition:
    bpm: float  # on average, if the tempo moves
    clock: Clock
    bars: int
    stems: list[Stem]
    key_root: str
    mode: str
    progression: list[str]
    sections: list[Section]
    chord_timeline: list[tuple[int, theory.Chord]]  # (start_bar, chord)
    form: dict[str, list[str]] | None = None  # letter -> progression


_CURVES = {
    "flat": [("intro", 0.7, 1), ("body", 1.0, 6), ("outro", 0.8, 1)],
    "arc":  [("intro", 0.55, 1), ("build", 0.8, 2), ("peak", 1.0, 3), ("outro", 0.65, 1)],
    "rise": [("intro", 0.5, 1), ("build", 0.7, 2), ("rise", 0.85, 2), ("peak", 1.0, 3)],
    "fall": [("peak", 1.0, 3), ("ease", 0.8, 2), ("calm", 0.6, 2), ("outro", 0.5, 1)],
    # build, drop-in, mid-piece breakdown, return: the classic electronic
    # score shape (and LEMMiNO's measured one)
    "arc_break": [("intro", 0.55, 1), ("build", 0.8, 2), ("peak", 1.0, 2),
                  ("break", 0.5, 1), ("peak", 1.0, 2), ("outro", 0.6, 1)],
}


def swing_time(t: float, swing: float) -> float:
    """Delay off-beat eighths. swing 0.5 = straight, 0.66 = triplet feel."""
    if swing <= 0.5:
        return t
    frac = t - math.floor(t)
    if abs(frac - 0.5) < 1e-6:
        return math.floor(t) + swing
    return t


def humanize(notes: list[Note], amount_at, r) -> list[Note]:
    out = []
    for n in notes:
        amount = amount_at(n.start)
        if amount <= 0:
            out.append(n)
            continue
        dt = r.uniform(-amount, amount)
        dv = r.uniform(0.88, 1.08)
        out.append(Note(max(0.0, n.start + dt), n.dur,
                        n.pitch, min(127, max(1, round(n.vel * dv)))))
    return out


def plan_sections(total_bars: int, curve: str) -> list[Section]:
    shape = _CURVES.get(curve, _CURVES["arc"])
    weight_sum = sum(w for _, _, w in shape)
    phrases = max(1, total_bars // 4)
    # distribute whole 4-bar phrases across sections by weight
    alloc = [max(0, round(phrases * w / weight_sum)) for _, _, w in shape]
    while sum(alloc) > phrases:
        alloc[alloc.index(max(alloc))] -= 1
    while sum(alloc) < phrases:
        alloc[alloc.index(max(alloc))] += 1
    sections: list[Section] = []
    bar = 0
    for (name, mult, _), n in zip(shape, alloc):
        if n <= 0:
            continue
        sections.append(Section(bar, n * 4, mult, name))
        bar += n * 4
    if bar < total_bars:  # leftover bars (total not multiple of 4)
        sections.append(Section(bar, total_bars - bar, shape[-1][1], "tail"))
    if not sections:
        sections = [Section(0, total_bars, 1.0, "body")]
    return sections


def energy_at_bar(sections: list[Section], bar: int, base: float) -> float:
    for s in sections:
        if s.start_bar <= bar < s.start_bar + s.bars:
            return min(1.0, base * s.mult)
    return base


def _rotate(prog: list[str], k: int) -> list[str]:
    k %= max(1, len(prog))
    return prog[k:] + prog[:k]


def plan_form(spec: dict, sections: list[Section], base_labels: tuple, contrast_at
              ) -> tuple[list[str], dict[str, list[str]]]:
    """Assign each section a letter and each letter a progression.

    The first section, intro and outro are home material (A). Other
    section *names* get contrasting material with probability
    `harmony.contrast`; repeated names (e.g. two peaks) share a letter,
    like a recurring chorus. Returns (main progression, letter -> prog).
    """
    r = rng.stream(*base_labels, "progression")
    pool = [list(p) for p in spec["harmony"]["progressions"]]
    main = pool[r.randrange(len(pool))]
    rf = rng.stream(*base_labels, "form")
    others = [p for p in pool if p != main]
    rf.shuffle(others)
    progs: dict[str, list[str]] = {"A": main}
    by_name: dict[str, str] = {}
    letters = iter("BCDEFG")
    for i, s in enumerate(sections):
        roll = rf.random()
        if i == 0 or s.name in ("intro", "outro", "tail"):
            s.letter = "A"
        elif s.name in by_name:
            s.letter = by_name[s.name]
        elif roll < contrast_at(s.start_bar):
            s.letter = next(letters, "B")
            if s.letter not in progs:
                progs[s.letter] = (others.pop(0) if others
                                   else _rotate(main, 1 + len(progs)))
        else:
            s.letter = "A"
        by_name.setdefault(s.name, s.letter)
    return main, progs


def build_chord_timeline(spec: dict, bars: int, base_labels: tuple,
                         key_root_pc: int, mode_at, sections: list[Section], at
                         ) -> tuple[list[tuple[int, theory.Chord]], list[str],
                                    dict[str, list[str]]]:
    """`at(path, bar, rest)` is where a setting is by then, `mode_at(bar)` the mode."""
    harmony = spec["harmony"]

    def contrast_at(bar: int) -> float:
        return at("harmony.contrast", bar, float(harmony.get("contrast", 0.5)))

    def bars_at(bar: int) -> int:
        return max(1, round(at("harmony.bars_per_chord", bar, int(harmony["bars_per_chord"]))))

    main, progs = plan_form(spec, sections, base_labels, contrast_at)
    r = rng.stream(*base_labels, "progression", "slots")
    rv = rng.stream(*base_labels, "form", "phrases")
    ext = float(harmony["extensions"])

    timeline: list[tuple[int, theory.Chord]] = []
    for s in sections:
        prog = progs.get(s.letter, main)
        bar, k = s.start_bar, 0
        end = s.start_bar + s.bars
        while bar < end:
            # long sections breathe as AABA phrases: the third block of
            # every four plays a rotated variant of the progression
            this = prog
            block = max(1, len(prog) * bars_at(bar))
            if (k % 4 == 2 and s.bars >= 3 * block and rv.random() < contrast_at(bar)):
                this = _rotate(prog, len(prog) // 2 or 1)
            for symbol in this:
                cb = bar
                if cb >= end:
                    break
                mode = mode_at(cb)
                try:
                    chord = theory.parse_roman(symbol, key_root_pc, mode)
                except ValueError:
                    chord = theory.parse_roman("i", key_root_pc, mode)
                # extension policy: seeded, stable per slot
                if len(chord.intervals) == 3 and r.random() < at("harmony.extensions", cb, ext):
                    seventh = 10 if chord.is_minorish or chord.degree in (4, 6) else 11
                    chord = theory.Chord(chord.symbol, chord.root_pc,
                                         chord.intervals + [seventh], chord.degree)
                timeline.append((cb, chord))
                bar += bars_at(cb)
            k += 1
    # resolve the ending to the tonic
    if timeline:
        last_bar = timeline[-1][0]
        mode = mode_at(last_bar)
        tonic_sym = "i" if theory.mode_scale(mode)[2] == 3 else "I"
        tonic = theory.parse_roman(tonic_sym, key_root_pc, mode)
        timeline[-1] = (last_bar, tonic)
    return timeline, main, progs


def section_at(sections: list[Section], bar: int) -> Section:
    for s in sections:
        if s.start_bar <= bar < s.start_bar + s.bars:
            return s
    return sections[-1]


def chord_at(timeline: list[tuple[int, theory.Chord]], bar: int) -> theory.Chord:
    cur = timeline[0][1]
    for start, ch in timeline:
        if start > bar:
            break
        cur = ch
    return cur


def plan(spec: dict, cue: dict, video_seed: str, warnings: list[str]
         ) -> tuple[Automation, Clock]:
    """The cue's curves and its tempo. The curves that move the tempo come first:
    code in the others may ask which beat it is."""
    def is_tempo(knob: str) -> bool:
        return knob.startswith("tempo.")

    seconds = float(cue["duration"]) + 3
    clock = plan_clock(spec, cue, video_seed, Automation())
    curves = automation.build(spec, seconds, clock.bpm, None, warnings, is_tempo)
    if curves.curves:
        clock = plan_clock(spec, cue, video_seed, curves)
    automation.build(spec, seconds, clock.bpm, clock.beat if clock.moves else None, warnings,
                     lambda knob: not is_tempo(knob), curves)
    return curves, clock


def compose(spec: dict, cue: dict, video_seed: str, curves: Automation, clock: Clock
            ) -> Composition:
    base = (video_seed, cue["id"], cue.get("seed", ""))
    derived = spec["_derived"]

    def at(path: str, bar: float, rest: float) -> float:
        """Where a setting is by a bar: at `rest`, unless it is automated."""
        curve = curves.curves.get(path)
        return curve.at(clock.seconds(bar * BEATS_PER_BAR)) if curve else rest

    # --- key and mode ------------------------------------------------------
    r_key = rng.stream(*base, "key")
    roots = spec["key"].get("roots") or ["C"]
    root_name = roots[r_key.randrange(len(roots))]
    root_pc = theory.parse_key_root(root_name)
    modes = spec["key"].get("modes") or ["minor"]

    def mode_at(bar: float) -> str:
        mode = schema.mode_for(modes, at("tension", bar, derived["tension"]))
        return mode if mode in theory.MODES else "minor"

    mode = mode_at(0)

    # --- form --------------------------------------------------------------
    bars = clock.bars
    sections = plan_sections(bars, spec.get("energy_curve", "arc"))
    timeline, progression, form = build_chord_timeline(
        spec, bars, base, root_pc, mode_at, sections, at)

    swing = float(spec.get("swing", 0.5))
    energy = derived["energy"]
    ctx = parts_mod.Ctx(
        spec=spec, bars=bars, sections=sections, timeline=timeline,
        root_pc=root_pc, mode_at=mode_at, at=at,
        base_labels=base, chord_at=lambda b: chord_at(timeline, b),
        energy_at=lambda b: energy_at_bar(sections, b, at("energy", b, energy)),
        swing_time=lambda tt: swing_time(tt, at("swing", tt / BEATS_PER_BAR, swing)),
        section_at=lambda b: section_at(sections, b),
    )

    stems: list[Stem] = []

    def add_stem(pname: str, notes: list[Note], channel: int,
                 is_drums: bool = False) -> None:
        part = spec["parts"][pname]
        if not notes:
            return
        h, v = float(part.get("humanize", 0.0)), float(part.get("velocity", 64))
        if f"parts.{pname}.velocity" in curves.curves:
            notes = [replace(n, vel=min(127, max(1, round(
                n.vel * ctx.part(pname, "velocity", n.start / BEATS_PER_BAR, v) / v))))
                for n in notes]
        if h > 0 or f"parts.{pname}.humanize" in curves.curves:
            notes = humanize(notes, lambda beat: ctx.part(pname, "humanize", beat / BEATS_PER_BAR, h),
                             rng.stream(*base, "humanize", pname))
        notes.sort(key=lambda n: (n.start, n.pitch))
        prog = 0 if is_drums else gm.program(part["instrument"])
        stems.append(Stem(
            name=pname, program=prog, channel=channel, notes=notes,
            gain=float(part.get("gain", 0.8)),
            reverb=float(part.get("reverb", 0.0)),
            is_drums=is_drums,
        ))

    p = spec["parts"]
    if p["pad"].get("enabled"):
        add_stem("pad", parts_mod.gen_pad(ctx), 1)
    if p["chords"].get("enabled"):
        add_stem("chords", parts_mod.gen_chords(ctx), 2)
    if p["bass"].get("enabled"):
        add_stem("bass", parts_mod.gen_bass(ctx), 3)
    if p["arp"].get("enabled"):
        add_stem("arp", parts_mod.gen_arp(ctx), 4)
    if p["melody"].get("enabled"):
        add_stem("melody", melody_mod.gen_melody(ctx), 5)
    if p["drums"].get("enabled") and (
            p["drums"].get("grid") or p["drums"].get("style", "none") != "none"):
        add_stem("drums", drums_mod.gen_drums(ctx), 9, is_drums=True)

    if clock.moves:
        for stem in stems:
            stem.notes = [clock.evened(n) for n in stem.notes]

    return Composition(
        bpm=clock.bpm, clock=clock, bars=bars, stems=stems, key_root=root_name, mode=mode,
        progression=progression, sections=sections, chord_timeline=timeline,
        form=form,
    )
