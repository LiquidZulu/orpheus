"""The composition engine: resolved spec -> note events per stem.

Everything here is pure and deterministic: all randomness comes from
labeled rng streams derived from (video seed, cue id, cue seed).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .. import gm, rng, theory
from ..midi import Note
from . import drums as drums_mod
from . import melody as melody_mod
from . import parts as parts_mod

BEATS_PER_BAR = 4


@dataclass
class Stem:
    name: str
    program: int
    channel: int
    notes: list[Note]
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
    bpm: float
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


def humanize(notes: list[Note], amount: float, r) -> list[Note]:
    if amount <= 0:
        return notes
    out = []
    for n in notes:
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


def plan_form(spec: dict, sections: list[Section], base_labels: tuple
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
    contrast = float(spec["harmony"].get("contrast", 0.5))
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
        elif roll < contrast:
            s.letter = next(letters, "B")
            if s.letter not in progs:
                progs[s.letter] = (others.pop(0) if others
                                   else _rotate(main, 1 + len(progs)))
        else:
            s.letter = "A"
        by_name.setdefault(s.name, s.letter)
    return main, progs


def build_chord_timeline(spec: dict, bars: int, base_labels: tuple,
                         key_root_pc: int, mode: str,
                         sections: list[Section] | None = None
                         ) -> tuple[list[tuple[int, theory.Chord]], list[str],
                                    dict[str, list[str]]]:
    sections = sections or [Section(0, bars, 1.0, "body")]
    main, progs = plan_form(spec, sections, base_labels)
    r = rng.stream(*base_labels, "progression", "slots")
    rv = rng.stream(*base_labels, "form", "phrases")
    bpc = int(spec["harmony"]["bars_per_chord"])
    ext = float(spec["harmony"]["extensions"])
    contrast = float(spec["harmony"].get("contrast", 0.5))

    timeline: list[tuple[int, theory.Chord]] = []
    for s in sections:
        prog = progs.get(s.letter, main)
        block = max(1, len(prog) * bpc)
        bar, k = s.start_bar, 0
        end = s.start_bar + s.bars
        while bar < end:
            # long sections breathe as AABA phrases: the third block of
            # every four plays a rotated variant of the progression
            this = prog
            if (k % 4 == 2 and s.bars >= 3 * block and rv.random() < contrast):
                this = _rotate(prog, len(prog) // 2 or 1)
            for i, symbol in enumerate(this):
                cb = bar + i * bpc
                if cb >= end:
                    break
                try:
                    chord = theory.parse_roman(symbol, key_root_pc, mode)
                except ValueError:
                    chord = theory.parse_roman("i", key_root_pc, mode)
                # extension policy: seeded, stable per slot
                if len(chord.intervals) == 3 and r.random() < ext:
                    seventh = 10 if chord.is_minorish or chord.degree in (4, 6) else 11
                    chord = theory.Chord(chord.symbol, chord.root_pc,
                                         chord.intervals + [seventh], chord.degree)
                timeline.append((cb, chord))
            bar += block
            k += 1
    # resolve the ending to the tonic
    if timeline:
        last_bar = timeline[-1][0]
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


def compose(spec: dict, cue: dict, video_seed: str) -> Composition:
    base = (video_seed, cue["id"], cue.get("seed", ""))
    derived = spec["_derived"]

    # --- tempo, key, mode -------------------------------------------------
    # Pick a bar count near the requested duration, then bend the bpm so the
    # piece ends exactly on the cue length whenever the genre's tempo range
    # allows it. Musical endings that land on the edit point beat fade-outs.
    r_tempo = rng.stream(*base, "tempo")
    t = spec["tempo"]
    bpm_hint = min(t["max"], max(t["min"],
                   derived["bpm_hint"] + r_tempo.uniform(-3, 3)))
    duration = float(cue["duration"])
    ideal_beats = duration / 60.0 * bpm_hint
    nbars = max(4, round(ideal_beats / BEATS_PER_BAR / 4.0) * 4)
    bpm_exact = nbars * BEATS_PER_BAR * 60.0 / duration
    if t["min"] * 0.92 <= bpm_exact <= t["max"] * 1.08:
        bpm = round(bpm_exact, 3)
    else:
        bpm = round(bpm_hint, 1)

    r_key = rng.stream(*base, "key")
    roots = spec["key"].get("roots") or ["C"]
    root_name = roots[r_key.randrange(len(roots))]
    root_pc = theory.parse_key_root(root_name)
    modes = spec["key"].get("modes") or ["minor"]
    mode = derived.get("mode_pref") or modes[r_key.randrange(len(modes))]
    if mode not in theory.MODES:
        mode = "minor"

    # --- form --------------------------------------------------------------
    bars = nbars
    sections = plan_sections(bars, spec.get("energy_curve", "arc"))
    timeline, progression, form = build_chord_timeline(
        spec, bars, base, root_pc, mode, sections)

    swing = float(spec.get("swing", 0.5))
    energy = derived["energy"]
    ctx = parts_mod.Ctx(
        spec=spec, bars=bars, sections=sections, timeline=timeline,
        root_pc=root_pc, mode=mode, swing=swing, energy=energy,
        base_labels=base, chord_at=lambda b: chord_at(timeline, b),
        energy_at=lambda b: energy_at_bar(sections, b, energy),
        swing_time=lambda tt: swing_time(tt, swing),
        section_at=lambda b: section_at(sections, b),
    )

    stems: list[Stem] = []

    def add_stem(pname: str, notes: list[Note], channel: int,
                 is_drums: bool = False) -> None:
        part = spec["parts"][pname]
        if not notes:
            return
        h = float(part.get("humanize", 0.0))
        if h > 0:
            notes = humanize(notes, h, rng.stream(*base, "humanize", pname))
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

    return Composition(
        bpm=bpm, bars=bars, stems=stems, key_root=root_name, mode=mode,
        progression=progression, sections=sections, chord_timeline=timeline,
        form=form,
    )
