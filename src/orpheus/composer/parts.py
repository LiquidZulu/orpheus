"""Pad, chords, bass and arp generators."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .. import rng, theory
from ..midi import Note

BEATS_PER_BAR = 4
PATTERNS = {
    "chords": ["sustained", "stabs", "pulse", "arpeggio", "strum", "chops"],
    "bass": ["root", "root_fifth", "pulse", "walk", "arp", "bounce"],
    "arp": ["up", "down", "updown", "pedal", "skip", "random"],
}


@dataclass
class Ctx:
    spec: dict
    bars: int
    sections: list
    timeline: list
    root_pc: int
    mode_at: Callable
    at: Callable  # (path, bar, rest): where a setting is by then
    base_labels: tuple
    chord_at: Callable
    chord_in: Callable  # (bar, on): so many bars on in the same section, however long that is
    energy_at: Callable
    swing_time: Callable
    mood_at: Callable  # (energy, tension or brightness; bar)
    section_at: Callable

    def choice(self, pname: str, key: str, bar: int, default: str) -> str:
        """The same for one that is no number."""
        own = self.section_at(bar).part(pname, key)
        return str(own if own is not None else self.spec["parts"][pname].get(key, default))

    def local(self, bar: int) -> int:
        """The same bar, counted from the start of its section."""
        return bar - self.section_at(bar).start_bar

    def stream(self, bar: int, *labels: object):
        """The random stream of one bar, wherever its section begins."""
        return rng.stream(*self.base_labels, *labels, self.section_at(bar).key, self.local(bar))

    def part(self, pname: str, key: str, bar: float, default: float) -> float:
        """Where a part's setting is by a bar: the section's own, or the song's."""
        if (own := self.section_at(int(bar)).part(pname, key)) is not None:
            return float(own)
        rest = float(self.spec["parts"][pname].get(key, default))
        return self.at(f"parts.{pname}.{key}", bar, rest)

    def whole(self, pname: str, key: str, bar: float, default: int) -> int:
        return round(self.part(pname, key, bar, default))


def _active(ctx: Ctx, pname: str, bar: int) -> bool:
    own = ctx.section_at(bar).part(pname, "enabled")
    if own is not None:
        return bool(own)
    return bool(ctx.spec["parts"][pname].get("enabled")) and (
        ctx.energy_at(bar) >= ctx.part(pname, "activation", bar, 0.0))


def _vel(ctx: Ctx, pname: str, bar: int) -> int:
    part = ctx.spec["parts"][pname]
    base = float(part.get("velocity", 64))
    scale = 0.78 + 0.22 * ctx.energy_at(bar)
    return min(127, max(1, round(base * scale)))


def gen_pad(ctx: Ctx, name: str = "pad") -> list[Note]:
    """Sustained chord bed, one voicing per chord slot."""
    notes: list[Note] = []
    prev: list[int] | None = None
    for idx, (start_bar, chord) in enumerate(ctx.timeline):
        end_bar = (ctx.timeline[idx + 1][0]
                   if idx + 1 < len(ctx.timeline) else ctx.bars)
        if not _active(ctx, name, start_bar):
            prev = None
            continue
        if ctx.local(start_bar) == 0:
            prev = None  # a section sounds the same whatever comes before
        voiced = theory.voice_chord(chord, ctx.whole(name, "octave", start_bar, 3), "open", prev)
        prev = voiced
        start = start_bar * BEATS_PER_BAR
        dur = (end_bar - start_bar) * BEATS_PER_BAR
        v = _vel(ctx, name, start_bar)
        for p in voiced:
            notes.append(Note(start, dur - 0.05, p, v))
    return notes


# Two bars of a loop cut up on pads, in sixteenths: `x` plays the chord, `o` softer, `-` cuts it
# off. Two are at another pitch, like a sample played on another pad: `u` is the same chord some
# steps up or down, `a` the one to come from right beside it. Each holds until the next.
_CHOPS = [
    "x.......u.....a.x.......u...x...",
    "x.....x...u.....x.....x...u...a.",
    "x...x...u.......x...x...u..x..a.",
    "x.......x...u...x..x....u.-.a...",
    "x..x..u.........x..x..u...x.a...",
    "x.............o.u.......x...-.a.",
    "x......x....u...x......x....u.a.",
    "x.....-.x...o...x.....-.u.....a.",
]


def _chop_hits(cut: str, bar: int) -> list[tuple[float, float, str]]:
    """What is played in one of the bars: (beat, length, how)."""
    steps = cut[bar % 2 * 16:][:16]
    at = [i for i, c in enumerate(steps) if c != "."]
    return [(i / 4, (end - i) / 4, steps[i]) for i, end in zip(at, [*at[1:], 16]) if steps[i] != "-"]


def gen_chords(ctx: Ctx, name: str = "chords") -> list[Note]:
    voicing = str(ctx.spec["harmony"].get("voicing", "close"))
    notes: list[Note] = []
    prev: list[int] | None = None

    for idx, (start_bar, chord) in enumerate(ctx.timeline):
        end_bar = (ctx.timeline[idx + 1][0]
                   if idx + 1 < len(ctx.timeline) else ctx.bars)
        if not _active(ctx, name, start_bar):
            prev = None
            continue
        if ctx.local(start_bar) == 0:
            prev = None
        pattern = ctx.choice(name, "pattern", start_bar, "sustained")
        octave = ctx.whole(name, "octave", start_bar, 4)
        voiced = theory.voice_chord(chord, octave, voicing, prev)
        prev = voiced
        v = _vel(ctx, name, start_bar)
        s0 = start_bar * BEATS_PER_BAR
        span = (end_bar - start_bar) * BEATS_PER_BAR

        if pattern == "sustained":
            for p in voiced:
                notes.append(Note(s0, span - 0.1, p, v))
        elif pattern == "stabs":
            # push on the and-of-2 and and-of-4, classic comp
            for bar in range(start_bar, end_bar):
                r = ctx.stream(bar, name)
                for off in (1.5, 3.5):
                    if r.random() < 0.85:
                        t = ctx.swing_time(bar * BEATS_PER_BAR + off)
                        for p in voiced:
                            notes.append(Note(t, 0.6, p, v))
        elif pattern == "pulse":
            for bar in range(start_bar, end_bar):
                for off in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5):
                    t = ctx.swing_time(bar * BEATS_PER_BAR + off)
                    vv = v if off in (0.0, 2.0) else round(v * 0.82)
                    for p in voiced:
                        notes.append(Note(t, 0.42, p, vv))
        elif pattern == "arpeggio":
            seq = voiced + voiced[-2:0:-1] if len(voiced) > 2 else voiced
            k = 0
            t = s0
            while t < s0 + span - 0.01:
                tt = ctx.swing_time(t)
                notes.append(Note(tt, 0.55, seq[k % len(seq)], round(v * 0.9)))
                k += 1
                t += 0.5
        elif pattern == "chops":
            section = ctx.section_at(start_bar)
            # cut the same way in all sections of one kind, like a loop that comes back
            r = rng.stream(*ctx.base_labels, name, "chops", section.material)
            cut, away = r.choice(_CHOPS), r.choice((-2, -1, 1, 1, 2))
            up = r.choice((5, 5, 3, -2, -5))  # which go with the root still in the bass
            for bar in range(start_bar, end_bar):
                ends = bar + 1 >= section.start_bar + section.bars
                to = chord if ends else ctx.chord_at(bar + 1)
                coming = theory.voice_chord(to, octave, voicing, voiced)
                for beat, length, how in _chop_hits(cut, ctx.local(bar)):
                    at, off = (ctx.swing_time(bar * BEATS_PER_BAR + b) for b in (beat, beat + length))
                    for p in ([p + away for p in coming] if how == "a" else
                              [p + up for p in voiced] if how == "u" else voiced):
                        notes.append(Note(at, off - at - 0.02, p, round(v * 0.7) if how == "o" else v))
        elif pattern == "strum":
            for bar in range(start_bar, end_bar):
                t = bar * BEATS_PER_BAR
                for i, p in enumerate(voiced):
                    notes.append(Note(t + i * 0.035, BEATS_PER_BAR - 0.2, p, v))
        else:  # unknown pattern -> sustained
            for p in voiced:
                notes.append(Note(s0, span - 0.1, p, v))
    return notes


# Two bars of a bass that sits with a hip-hop kick: (beat, length, what), where `r` is the
# root, `o` its octave or the fifth, and `n` a step on the way to the next chord.
_BOUNCE = [
    [(0.0, 1.5, "r"), (1.75, 0.22, "r"), (2.0, 1.2, "r"), (3.5, 0.45, "n")],
    [(0.0, 1.2, "r"), (1.75, 0.65, "o"), (2.5, 0.9, "r"), (3.75, 0.24, "n")],
]


def gen_bass(ctx: Ctx, name: str = "bass") -> list[Note]:
    notes: list[Note] = []

    def root_pitch(chord: theory.Chord, bar: int) -> int:
        return 12 * (ctx.whole(name, "octave", bar, 2) + 1) + chord.root_pc

    for idx, (start_bar, chord) in enumerate(ctx.timeline):
        end_bar = (ctx.timeline[idx + 1][0]
                   if idx + 1 < len(ctx.timeline) else ctx.bars)
        if not _active(ctx, name, start_bar):
            continue
        nxt = (ctx.timeline[idx + 1][1]
               if idx + 1 < len(ctx.timeline) else chord)
        pattern = ctx.choice(name, "pattern", start_bar, "root")
        root = root_pitch(chord, start_bar)
        scale = theory.scale_pitches(ctx.root_pc, ctx.mode_at(start_bar), 24, 60)
        fifth = root + (chord.intervals[2] if len(chord.intervals) > 2 else 7)
        v = _vel(ctx, name, start_bar)

        for bar in range(start_bar, end_bar):
            r = ctx.stream(bar, name)
            b0 = bar * BEATS_PER_BAR
            if pattern == "root":
                notes.append(Note(b0, BEATS_PER_BAR - 0.1, root, v))
            elif pattern == "root_fifth":
                notes.append(Note(b0, 1.9, root, v))
                notes.append(Note(b0 + 2, 1.9, fifth, round(v * 0.9)))
            elif pattern == "pulse":
                for off in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5):
                    p = root if off not in (3.0, 3.5) else (
                        root if r.random() < 0.6 else fifth)
                    t = ctx.swing_time(b0 + off)
                    vv = v if off in (0.0, 2.0) else round(v * 0.85)
                    notes.append(Note(t, 0.45, p, vv))
            elif pattern == "walk":
                target = root_pitch(nxt, end_bar) if bar == end_bar - 1 else root
                steps = [root]
                cur = root
                for _ in range(2):
                    choices = [s for s in scale if abs(s - cur) <= 4 and s != cur]
                    cur = r.choice(choices) if choices else cur
                    steps.append(cur)
                approach = target + (1 if target < cur else -1)
                steps.append(approach if r.random() < 0.5 and bar == end_bar - 1
                             else (r.choice([root, fifth])))
                for i, p in enumerate(steps):
                    notes.append(Note(b0 + i, 0.95, p, round(v * (1 if i == 0 else 0.88))))
            elif pattern == "arp":
                seq = [root, fifth, root + 12, fifth]
                for i, p in enumerate(seq):
                    t = ctx.swing_time(b0 + i)
                    notes.append(Note(t, 0.9, p, round(v * (1 if i == 0 else 0.85))))
            elif pattern == "bounce":
                target = root_pitch(nxt, end_bar) if bar == end_bar - 1 else root
                target += 12 * round((root - target) / 12)  # the nearest one
                for beat, length, what in _BOUNCE[ctx.local(bar) % 2]:
                    p = {"r": root, "o": r.choice([root + 12, fifth, fifth]),
                         "n": target + r.choice([-1, 1, -2] if target != root else [-5, -2, 0])}[what]
                    notes.append(Note(ctx.swing_time(b0 + beat), length, p,
                                      round(v * (1 if beat == 0 else 0.9 if what == "r" else 0.82))))
            else:
                notes.append(Note(b0, BEATS_PER_BAR - 0.1, root, v))
    return notes


# rhythmic gates for the arp, one step per arp note (cycled): 1 plays, 0 rests
_ARP_GATES = [
    [1, 0, 1, 1],                  # x.xx
    [1, 1, 0, 1],                  # xx.x
    [1, 0, 0, 1, 0, 0, 1, 0],      # 3-3-2
    [1, 1, 1, 0],                  # xxx.
    [1, 0, 1, 0, 1, 1, 1, 0],
]
_ARP_PATTERNS = ["up", "down", "updown", "pedal", "skip"]


def _arp_seq(pool: list[int], pattern: str) -> list[int]:
    if pattern == "down":
        return list(reversed(pool))
    if pattern == "updown":
        return pool + pool[-2:0:-1]
    if pattern == "pedal":  # root alternating with the climbing upper notes
        return [x for p in pool[1:] for x in (pool[0], p)] or pool
    if pattern == "skip":   # leapfrog: 1 3 2 4 3 5 ...
        out = []
        for i in range(len(pool)):
            out.append(pool[i])
            if i + 2 < len(pool):
                out.append(pool[i + 2])
        return out
    return pool  # up


def gen_arp(ctx: Ctx, name: str = "arp") -> list[Note]:
    """Arpeggiator. With `variation` > 0 each section gets its own
    character: pattern, register and a rhythmic gate are re-chosen per
    section (seeded), and phrase ends take a breath. variation 0 = the
    classic fixed arp."""
    part = ctx.spec["parts"][name]
    rate = 0.5 if str(part.get("rate", "8th")) == "8th" else 0.25
    pattern = str(part.get("pattern", "updown"))
    notes: list[Note] = []

    looks: dict[tuple, tuple[str, int, list[int] | None]] = {}

    def look(sec, variation: float) -> tuple[str, int, list[int] | None]:
        """(pattern, octave shift, gate) for a section; same name+letter
        sections (e.g. the two peaks) share a look, like a chorus."""
        if variation <= 0:
            return pattern, 0, None
        k = (sec.name, sec.material)
        if (*k, variation) not in looks:
            rs = rng.stream(*ctx.base_labels, name, "look", *k)
            pat = pattern if rs.random() >= variation else rs.choice(_ARP_PATTERNS)
            shift = 0
            if sec.mult >= 1.0 and rs.random() < variation * 0.6:
                shift = 12
            elif sec.mult <= 0.6 and rs.random() < variation * 0.4:
                shift = -12
            gate = rs.choice(_ARP_GATES) if rs.random() < variation else None
            looks[*k, variation] = (pat, shift, gate)
        return looks[*k, variation]

    for idx, (start_bar, chord) in enumerate(ctx.timeline):
        end_bar = (ctx.timeline[idx + 1][0]
                   if idx + 1 < len(ctx.timeline) else ctx.bars)
        if not _active(ctx, name, start_bar):
            continue
        sec = ctx.section_at(start_bar)
        streams = {b: ctx.stream(b, name) for b in range(start_bar, end_bar)}
        variation = ctx.part(name, "variation", start_bar, 0.0)
        pat, shift, gate = look(sec, variation)
        if own := sec.part(name, "pattern"):  # asked for, so no other
            pat, shift = own, 0
        octave, span = (ctx.whole(name, k, start_bar, d) for k, d in (("octave", 5), ("span", 12)))
        base = 12 * (octave + 1) + chord.root_pc + shift
        pool = sorted({base + i + o for i in chord.intervals[:4]
                       for o in (0, 12) if i + o <= span})
        seq = _arp_seq(pool, pat)
        v = _vel(ctx, name, start_bar)
        t = start_bar * BEATS_PER_BAR
        k = 0
        end_t = end_bar * BEATS_PER_BAR
        while t < end_t - 0.01:
            bar = int(t // BEATS_PER_BAR)
            step = int(round((t - bar * BEATS_PER_BAR) / rate))
            # breath: second half of the last bar of each 8-bar phrase
            r = streams[bar]
            breath = (variation > 0 and ctx.local(bar) % 8 == 7
                      and t - bar * BEATS_PER_BAR >= 2.0
                      and r.random() < variation)
            gated = gate is not None and gate[step % len(gate)] == 0
            if not breath and not gated:
                p = (r.choice(pool) if pat == "random" else seq[k % len(seq)])
                tt = ctx.swing_time(t)
                vv = round(v * (1.0 if (t % 1) == 0 else 0.84))
                notes.append(Note(tt, rate * 0.9, p, vv))
            t += rate
            k += 1
    return notes
