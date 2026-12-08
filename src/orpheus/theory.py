"""Scales, modes, roman-numeral chords and voicing."""

from __future__ import annotations

from dataclasses import dataclass, field

NOTE_NAMES = {
    "C": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3, "E": 4, "F": 5,
    "F#": 6, "GB": 6, "G": 7, "G#": 8, "AB": 8, "A": 9, "A#": 10,
    "BB": 10, "B": 11,
}

MODES: dict[str, list[int]] = {
    "major": [0, 2, 4, 5, 7, 9, 11],
    "ionian": [0, 2, 4, 5, 7, 9, 11],
    "minor": [0, 2, 3, 5, 7, 8, 10],
    "aeolian": [0, 2, 3, 5, 7, 8, 10],
    "dorian": [0, 2, 3, 5, 7, 9, 10],
    "phrygian": [0, 1, 3, 5, 7, 8, 10],
    "lydian": [0, 2, 4, 6, 7, 9, 11],
    "mixolydian": [0, 2, 4, 5, 7, 9, 10],
    "harmonic_minor": [0, 2, 3, 5, 7, 8, 11],
    "melodic_minor": [0, 2, 3, 5, 7, 9, 11],
}

_ROMAN_DEGREES = {"I": 0, "II": 1, "III": 2, "IV": 3, "V": 4, "VI": 5, "VII": 6}

# chord quality -> intervals above the root
_QUALITIES = {
    "maj": [0, 4, 7],
    "min": [0, 3, 7],
    "dim": [0, 3, 6],
    "aug": [0, 4, 8],
    "sus2": [0, 2, 7],
    "sus4": [0, 5, 7],
    "maj7": [0, 4, 7, 11],
    "min7": [0, 3, 7, 10],
    "dom7": [0, 4, 7, 10],
    "min7b5": [0, 3, 6, 10],
    "dim7": [0, 3, 6, 9],
    "maj6": [0, 4, 7, 9],
    "min6": [0, 3, 7, 9],
    "maj9": [0, 4, 7, 11, 14],
    "min9": [0, 3, 7, 10, 14],
    "dom9": [0, 4, 7, 10, 14],
    "add9": [0, 4, 7, 14],
    "minadd9": [0, 3, 7, 14],
    "5": [0, 7],
}


@dataclass
class Chord:
    """A realized chord: absolute root pitch class + intervals."""
    symbol: str          # original roman numeral, e.g. "iv7"
    root_pc: int         # 0..11 absolute pitch class
    intervals: list[int] # semitones above root
    degree: int          # scale degree 0..6

    def pitches(self, octave: int) -> list[int]:
        base = 12 * (octave + 1) + self.root_pc
        return [base + i for i in self.intervals]

    @property
    def is_minorish(self) -> bool:
        return 3 in self.intervals

    def tones_pc(self) -> list[int]:
        return [(self.root_pc + i) % 12 for i in self.intervals]


def parse_key_root(name: str) -> int:
    key = str(name).strip().upper().replace("♭", "B").replace("♯", "#")
    if key in NOTE_NAMES:
        return NOTE_NAMES[key]
    raise ValueError(f"unknown key root '{name}' (use C, C#, Db, D, ... B)")


def mode_scale(mode: str) -> list[int]:
    m = str(mode).strip().lower().replace(" ", "_").replace("-", "_")
    if m not in MODES:
        raise ValueError(f"unknown mode '{mode}'. Known: {', '.join(sorted(set(MODES)))}")
    return MODES[m]


def scale_pitches(root_pc: int, mode: str, low: int, high: int) -> list[int]:
    """All pitches of the scale within [low, high]."""
    pcs = {(root_pc + s) % 12 for s in mode_scale(mode)}
    return [p for p in range(low, high + 1) if p % 12 in pcs]


def parse_roman(symbol: str, root_pc: int, mode: str) -> Chord:
    """Parse a roman-numeral chord symbol in a key/mode.

    Supported: upper/lower case numerals (I..VII / i..vii), optional
    leading b or # (borrowed roots), and suffixes: 7, maj7, 9, maj9, 6,
    dim, dim7, m7b5 (or 'ø'), aug, sus2, sus4, add9, 5.
    Case sets the default triad quality; the 3rd degree of the scale in
    the chosen mode decides when no case hint is meaningful (e.g. 'VII').
    Diatonic default: triad built from the mode's scale.
    """
    s = str(symbol).strip()
    if not s:
        raise ValueError("empty chord symbol")
    i = 0
    accidental = 0
    while i < len(s) and s[i] in "b#":
        accidental += -1 if s[i] == "b" else 1
        i += 1
    j = i
    while j < len(s) and s[j].upper() in "IV":
        j += 1
    numeral = s[i:j]
    suffix = s[j:].strip().lower().replace("ø", "m7b5")
    if numeral.upper() not in _ROMAN_DEGREES:
        raise ValueError(f"cannot parse chord symbol '{symbol}'")
    degree = _ROMAN_DEGREES[numeral.upper()]
    scale = mode_scale(mode)
    if accidental:
        # accidentals follow the common convention of being relative to
        # the MAJOR scale: bVII is pc 10 and bII is pc 1 in any mode
        chord_root_pc = (root_pc + MODES["major"][degree] + accidental) % 12
    else:
        chord_root_pc = (root_pc + scale[degree]) % 12

    # default triad: stacked thirds from the scale (diatonic), unless the
    # case of the numeral contradicts it (then force maj/min).
    third = (scale[(degree + 2) % 7] - scale[degree]) % 12
    fifth = (scale[(degree + 4) % 7] - scale[degree]) % 12
    diatonic = [0, third, fifth]
    is_lower = numeral == numeral.lower()
    base = "min" if is_lower else "maj"
    if accidental == 0 and diatonic in ([0, 3, 6], [0, 4, 8]):
        intervals = list(diatonic)  # keep diatonic dim/aug triads
    else:
        intervals = list(_QUALITIES[base])

    if suffix:
        key = {
            "7": "min7" if is_lower else "dom7",
            "maj7": "maj7",
            "9": "min9" if is_lower else "dom9",
            "maj9": "maj9",
            "6": "min6" if is_lower else "maj6",
            "add9": "minadd9" if is_lower else "add9",
            "dim": "dim", "dim7": "dim7", "m7b5": "min7b5",
            "aug": "aug", "sus2": "sus2", "sus4": "sus4", "5": "5",
        }.get(suffix)
        if key is None:
            raise ValueError(f"unknown chord suffix '{suffix}' in '{symbol}'")
        intervals = list(_QUALITIES[key])

    return Chord(symbol=s, root_pc=chord_root_pc, intervals=intervals, degree=degree)


def voice_chord(chord: Chord, octave: int, style: str, prev: list[int] | None) -> list[int]:
    """Voice a chord near the previous voicing for smooth motion.

    styles: close (stacked), open (drop-2), shell (root+3rd+7th or root+5th).
    """
    pitches = chord.pitches(octave)
    if style == "shell":
        keep = [0]
        for want in (10, 11, 3, 4, 7):
            for k, iv in enumerate(chord.intervals):
                if iv == want:
                    keep.append(k)
                    break
            if len(keep) >= 3:
                break
        pitches = [pitches[k] for k in sorted(set(keep))]
    elif style == "open" and len(pitches) >= 3:
        pitches = sorted([pitches[0] - 12] + pitches[1:])

    if prev:
        # nudge each voice to the inversion closest to the previous centroid
        target = sum(prev) / len(prev)
        best = pitches
        best_d = abs(sum(pitches) / len(pitches) - target)
        cand = list(pitches)
        for _ in range(4):
            cand = sorted(cand[1:] + [cand[0] + 12])
            d = abs(sum(cand) / len(cand) - target)
            if d < best_d:
                best, best_d = list(cand), d
        cand = list(pitches)
        for _ in range(4):
            cand = sorted([cand[-1] - 12] + cand[:-1])
            d = abs(sum(cand) / len(cand) - target)
            if d < best_d:
                best, best_d = list(cand), d
        pitches = best
    return sorted(pitches)
