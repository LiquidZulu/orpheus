"""The composition engine: resolved spec -> note events per stem.

Everything here is pure and deterministic: all randomness comes from
labeled rng streams derived from (video seed, cue id, cue seed). What happens
in a section draws from streams of that section and bar (`Ctx.stream`), so
making one longer leaves the music of the others, and its own up to there.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from functools import lru_cache
from dataclasses import dataclass, replace
from typing import NamedTuple

from .. import automation, rng, schema, theory
from ..automation import Automation
from ..midi import Note
from . import drums as drums_mod
from . import melody as melody_mod
from . import parts as parts_mod
from .clock import BEATS_PER_BAR, Clock, plan_clock


class Sound(NamedTuple):
    """What a part is played with: the first of these that is there."""
    patch: str  # aux's, or ""
    fl: str  # FL Studio's, or ""
    instrument: str

    @classmethod
    def of(cls, part: dict) -> Sound:
        return cls(*(str(part.get(key) or "") for key in ("aux_patch", "fl_sound", "instrument")))


@dataclass
class Stem:
    name: str  # the part's; or with another sound, in the sections that have one, that too
    part: str
    role: str  # which of schema.PLAYED it plays like
    sound: Sound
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
    key: str  # what its random choices go by (schema.section_ids)
    index: int  # in the song's list of sections
    entry: dict  # as it is there
    written: int  # the bars it was written for: more than it has, if it was trimmed plainly
    letter: str = "A"  # harmonic/melodic material: A = home, B/C = contrast

    @property
    def material(self) -> str:
        """What it has in common with others: "A", or its name. Unlike the letters, that
        stays when another section comes before it."""
        return "A" if self.letter == "A" else self.kind

    @property
    def kind(self) -> str:
        """Sections of one kind are the same music again: of one type, or one name."""
        return f"custom:{self.name}" if self.entry["type"] == "custom" else self.name

    def own(self, mood: str) -> float | None:
        return self.entry.get(mood)

    def part(self, name: str, key: str) -> object:
        """What is different about a part here; None if that is as in the song."""
        return self.entry.get("parts", {}).get(name, {}).get(key)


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


def swing_time(t: float, swing: float, grid: str = "8th") -> float:
    """Delay off-beat eighths. swing 0.5 = straight, 0.66 = triplet feel. On a 16th grid
    it is the second of each pair of sixteenths that comes late, as on an MPC, and what
    lies between them, such as a roll, bends along; the eighths stay where they are."""
    if swing <= 0.5:
        return t
    if grid == "16th":
        eighth = math.floor(t * 2 + 1e-6) / 2
        x = (t - eighth) * 2
        bent = x * 2 * swing if x < 0.5 else swing + (x - 0.5) * 2 * (1 - swing)
        return eighth + bent / 2
    frac = t - math.floor(t)
    if abs(frac - 0.5) < 1e-6:
        return math.floor(t) + swing
    return t


def humanize(notes: list[Note], amount_at, stream_at) -> list[Note]:
    """`stream_at(bar)`: the random stream for the notes of a bar."""
    out = []
    streams: dict[int, object] = {}
    for n in notes:
        bar = int(n.start // BEATS_PER_BAR)
        if bar not in streams:
            streams[bar] = stream_at(bar)
        r = streams[bar]
        amount = amount_at(n.start)
        if amount <= 0:
            out.append(n)
            continue
        dt = r.uniform(-amount, amount)
        dv = r.uniform(0.88, 1.08)
        out.append(Note(max(0.0, n.start + dt), n.dur,
                        n.pitch, min(127, max(1, round(n.vel * dv)))))
    return out


def plan_sections(spec: dict, clock: Clock) -> list[Section]:
    out: list[Section] = []
    entries = schema.sections(spec)
    bar, ids = 0, schema.section_ids(entries)
    plain = spec["toggles"]["plain_trims"]
    for index, bars in clock.sections:
        entry = entries[index]
        out.append(Section(bar, bars, entry.get("level", schema.SECTION_TYPES[entry["type"]]),
                           entry.get("name", entry["type"]),
                           ids[index], index, entry,
                           max(bars, entry.get("written", 0)) if plain else bars))
        bar += bars
    return out


def _sound(section: Section, pname: str, usual: Sound) -> Sound:
    """What a part is played with in a section. An instrument by itself is meant to be
    heard, so no synth in its place."""
    patch, fl, instrument = (section.part(pname, k) for k in ("aux_patch", "fl_sound", "instrument"))
    if patch is None and fl is None and instrument is None:
        return usual
    return Sound(patch or "", fl or "", str(instrument) if instrument is not None else usual.instrument)


def _rotate(prog: list[str], k: int) -> list[str]:
    k %= max(1, len(prog))
    return prog[k:] + prog[:k]


def plan_form(spec: dict, sections: list[Section], base_labels: tuple, contrast_at
              ) -> tuple[list[str], dict[str, list[str]]]:
    """Assign each section a letter and each letter a progression.

    The first section, intro and outro are home material (A). Other
    section *names* get contrasting material with probability
    `harmony.contrast`; repeated names (e.g. two peaks) share a letter,
    like a recurring chorus. Which material goes by the name, whatever
    other sections there are. Returns (main progression, letter -> prog).
    """
    r = rng.stream(*base_labels, "progression")
    pool = [list(p) for p in spec["harmony"]["progressions"]]
    main = pool[r.randrange(len(pool))]
    rf = rng.stream(*base_labels, "form")
    others = [p for p in pool if p != main]
    rf.shuffle(others)
    progs: dict[str, list[str]] = {"A": main}
    by_kind: dict[str, str] = {}
    letters = iter("BCDEFGHIJKLMNOPQRSTUVWXYZ")
    contrasting = [t for t in schema.SECTION_TYPES if t not in ("intro", "outro", "custom")]
    for i, s in enumerate(sections):
        roll = rng.stream(*base_labels, "form", s.kind).random()
        if i == 0 or s.kind in ("intro", "outro"):
            s.letter = "A"
        elif s.kind in by_kind:
            s.letter = by_kind[s.kind]
        elif roll < contrast_at(s.start_bar):
            s.letter = next(letters, "B")
            nth = (contrasting.index(s.kind) if s.kind in contrasting else rng.stream(
                *base_labels, "form", s.kind, "progression").randrange(max(1, len(others))))
            progs[s.letter] = others[nth] if nth < len(others) else _rotate(main, 1 + nth)
        else:
            s.letter = "A"
        by_kind.setdefault(s.kind, s.letter)
    return main, progs


def build_chord_timeline(spec: dict, bars: int, base_labels: tuple,
                         key_root_pc: int, mode_at, sections: list[Section], at
                         ) -> tuple[list[tuple[int, theory.Chord]], list[str],
                                    dict[str, list[str]], Callable[[int, int], theory.Chord]]:
    """The last one gives the chord so many bars into a section, going by one of its
    bars, also past its end: a motif must not depend on how long that is.
    `at(path, bar, rest)` is where a setting is by then, `mode_at(bar)` the mode."""
    harmony = spec["harmony"]

    def contrast_at(bar: int) -> float:
        return at("harmony.contrast", bar, float(harmony.get("contrast", 0.5)))

    def bars_at(bar: int) -> int:
        return max(1, round(at("harmony.bars_per_chord", bar, int(harmony["bars_per_chord"]))))

    main, progs = plan_form(spec, sections, base_labels, contrast_at)
    ext = float(harmony["extensions"])

    def chords_of(s: Section, bars: int, written: int) -> list[tuple[int, theory.Chord]]:
        """As it is written for so many bars, and for as many as it gets."""
        timeline: list[tuple[int, theory.Chord]] = []
        last = s.start_bar + s.bars - 1  # to ask for settings by
        r = rng.stream(*base_labels, "progression", "slots", s.key)
        rv = rng.stream(*base_labels, "form", "phrases", s.key)
        prog = progs.get(s.letter, main)
        bar, k = s.start_bar, 0
        end, stop = s.start_bar + written, s.start_bar + bars
        while bar < stop:
            # long sections breathe as AABA phrases: the third block of
            # every four plays a rotated variant of the progression
            this = prog
            block = max(1, len(prog) * bars_at(min(bar, last)))
            if k and end - bar < block:
                # no room for all of it: its last chords, which lead on to
                # whatever comes next
                this = prog[-max(1, math.ceil((end - bar) / bars_at(min(bar, last)))):]
            elif (k % 4 == 2 and written >= 3 * block and rv.random() < contrast_at(min(bar, last))):
                this = _rotate(prog, len(prog) // 2 or 1)
            for symbol in this:
                cb = bar
                if cb >= stop:
                    break
                mode = mode_at(min(cb, last))
                try:
                    chord = theory.parse_roman(symbol, key_root_pc, mode)
                except ValueError:
                    chord = theory.parse_roman("i", key_root_pc, mode)
                # extension policy: seeded, stable per slot
                if len(chord.intervals) == 3 and r.random() < at("harmony.extensions", min(cb, last), ext):
                    seventh = 10 if chord.is_minorish or chord.degree in (4, 6) else 11
                    chord = theory.Chord(chord.symbol, chord.root_pc,
                                         chord.intervals + [seventh], chord.degree)
                timeline.append((cb, chord))
                bar += bars_at(min(cb, last))
            k += 1
        return timeline

    timeline = [chord for s in sections for chord in chords_of(s, s.bars, s.written)]

    @lru_cache(maxsize=None)
    def longer(index: int) -> list[tuple[int, theory.Chord]]:
        s = sections[index]
        return chords_of(s, max(s.bars, MOTIF_BARS), max(s.written, MOTIF_BARS))

    def chord_in(bar: int, on: int) -> theory.Chord:
        index = next(i for i, s in enumerate(sections) if s.start_bar <= bar < s.start_bar + s.bars)
        s = sections[index]
        if bar + on < s.start_bar + s.bars or bar - s.start_bar + on >= MOTIF_BARS:
            return chord_at(timeline, bar + on)
        return chord_at(longer(index), bar + on)

    # resolve the ending to the tonic
    if timeline:
        last_bar = timeline[-1][0]
        mode = mode_at(last_bar)
        tonic_sym = "i" if theory.mode_scale(mode)[2] == 3 else "I"
        tonic = theory.parse_roman(tonic_sym, key_root_pc, mode)
        timeline[-1] = (last_bar, tonic)
    return timeline, main, progs, chord_in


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

    duration = float(cue["duration"])
    clock = plan_clock(spec, cue, video_seed, Automation())
    curves = automation.build(spec, duration, outline(spec, clock, duration), warnings, is_tempo)
    if curves.curves:
        clock = plan_clock(spec, cue, video_seed, curves)
    automation.build(spec, duration, outline(spec, clock, duration), warnings,
                     lambda knob: not is_tempo(knob), curves)
    return curves, clock


MOTIF_BARS = 4  # the longest there is
BEATS_EVERY_S = 0.1  # how closely code hears of a tempo that moves


def outline(spec: dict, clock: Clock, duration: float) -> dict:
    """The song as the code of an automation gets to know it (curve-runner.js)."""
    sections = plan_sections(spec, clock)
    count = Counter(s.name for s in sections)
    song = spec["_derived"]
    out = []
    for i, s in enumerate(sections):
        end = clock.seconds((s.start_bar + s.bars) * BEATS_PER_BAR) if s is not sections[-1] else duration
        moods = {m: song[m] if s.own(m) is None else s.own(m) for m in schema.MOODS}
        if s.own("energy") is None:
            moods["energy"] = min(1.0, song["energy"] * s.mult)
        out.append({"name": s.name, "type": s.entry["type"], "index": i,
                    "nth": sum(o.name == s.name for o in sections[:i + 1]), "count": count[s.name],
                    "start": clock.seconds(s.start_bar * BEATS_PER_BAR), "end": end,
                    "firstBar": s.start_bar, "bars": s.bars, **moods})
    beats = [clock.beat(i * BEATS_EVERY_S) for i in range(int((duration + automation.TAIL_S)
             / BEATS_EVERY_S) + 2)] if clock.moves else None
    return {"bpm": clock.bpm, "beats": beats, "beatsEvery": BEATS_EVERY_S, "sections": out}


# role -> what writes its notes, and its MIDI channel
_GENERATORS = {
    "pad": (parts_mod.gen_pad, 1), "chords": (parts_mod.gen_chords, 2),
    "bass": (parts_mod.gen_bass, 3), "arp": (parts_mod.gen_arp, 4),
    "melody": (melody_mod.gen_melody, 5), "drums": (drums_mod.gen_drums, 9)}


def compose(spec: dict, cue: dict, video_seed: str, curves: Automation, clock: Clock
            ) -> Composition:
    base = (video_seed, cue["id"], cue.get("seed", ""))
    derived = spec["_derived"]

    def at(path: str, bar: float, rest: float) -> float:
        """Where a setting is by a bar: at `rest`, unless it is automated."""
        curve = curves.curves.get(path)
        return curve.at(clock.seconds(bar * BEATS_PER_BAR)) if curve else rest

    bars = clock.bars
    sections = plan_sections(spec, clock)

    # --- key and mode ------------------------------------------------------
    r_key = rng.stream(*base, "key")
    roots = spec["key"].get("roots") or ["C"]
    root_name = roots[r_key.randrange(len(roots))]
    root_pc = theory.parse_key_root(root_name)
    modes = spec["key"].get("modes") or ["minor"]

    def mood_at(mood: str, bar: float) -> float:
        """The section's own, or the song's."""
        own = section_at(sections, bar).own(mood)
        return at(mood, bar, derived[mood]) if own is None else own

    def energy_at(bar: float) -> float:
        s = section_at(sections, bar)
        return mood_at("energy", bar) if s.own("energy") is not None else min(
            1.0, at("energy", bar, derived["energy"]) * s.mult)

    def mode_at(bar: float) -> str:
        mode = schema.mode_for(modes, mood_at("tension", bar))
        return mode if mode in theory.MODES else "minor"

    mode = mode_at(0)

    # --- form --------------------------------------------------------------
    timeline, progression, form, chord_in = build_chord_timeline(
        spec, bars, base, root_pc, mode_at, sections, at)

    swing, swing_grid = float(spec.get("swing", 0.5)), spec["swing_grid"]
    ctx = parts_mod.Ctx(
        spec=spec, bars=bars, sections=sections, timeline=timeline,
        root_pc=root_pc, mode_at=mode_at, at=at,
        base_labels=base, chord_at=lambda b: chord_at(timeline, b), chord_in=chord_in,
        energy_at=energy_at, mood_at=mood_at,
        swing_time=lambda tt: swing_time(tt, at("swing", tt / BEATS_PER_BAR, swing), swing_grid),
        section_at=lambda b: section_at(sections, b),
    )

    stems: list[Stem] = []

    def add_stem(pname: str, notes: list[Note], channel: int,
                 is_drums: bool = False) -> None:
        part = spec["parts"][pname]
        if not notes:
            return
        usual = Sound.of(part)
        # by the bar they are written in, before anything moves them about
        sounds = [_sound(section_at(sections, int(n.start // BEATS_PER_BAR)), pname, usual)
                  for n in notes]
        h, v = float(part.get("humanize", 0.0)), float(part.get("velocity", 64))
        if f"parts.{pname}.velocity" in curves.curves:
            notes = [replace(n, vel=min(127, max(1, round(
                n.vel * ctx.part(pname, "velocity", n.start / BEATS_PER_BAR, v) / v))))
                for n in notes]
        if h > 0 or f"parts.{pname}.humanize" in curves.curves:
            notes = humanize(notes, lambda beat: ctx.part(pname, "humanize", beat / BEATS_PER_BAR, h),
                             lambda bar: ctx.stream(bar, "humanize", pname))
        by_sound: dict[Sound, list[Note]] = {}
        for n, sound in zip(notes, sounds):
            by_sound.setdefault(sound, []).append(n)
        for sound, own in by_sound.items():
            own.sort(key=lambda n: (n.start, n.pitch))
            stems.append(Stem(
                name=pname if sound == usual else f"{pname}-{sound.patch or sound.fl or sound.instrument or 'kit'}",
                part=pname, role=schema.role(spec, pname), sound=sound,
                channel=channel, notes=own, gain=float(part.get("gain", 0.8)),
                reverb=float(part.get("reverb", 0.0)), is_drums=is_drums,
            ))

    def plays(pname: str) -> bool:
        """At all, if only in one section."""
        return bool(p[pname].get("enabled")) or any(s.part(pname, "enabled") for s in sections)

    p = spec["parts"]
    for name, like in schema.roles(spec).items():
        if plays(name):
            generate, channel = _GENERATORS[like]
            add_stem(name, generate(ctx, name), channel, is_drums=like == "drums")

    if clock.moves:
        for stem in stems:
            stem.notes = [clock.evened(n) for n in stem.notes]

    return Composition(
        bpm=clock.bpm, clock=clock, bars=bars, stems=stems, key_root=root_name, mode=mode,
        progression=progression, sections=sections, chord_timeline=timeline,
        form=form,
    )
