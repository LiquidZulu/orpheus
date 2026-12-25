"""The effects a track can have, and what they need to know.

    "chain": [{"type": "compressor", "makeup_db": 12}, {"type": "echo", "sync": "1/4"}]

This table is all there is to say about an effect outside of its sound
(native/src/effects): the studio draws its controls from it, docs are checked
against it, and `orpheus prompt` teaches it.

Levels are relative to the track: 0 dB is how loud it usually is.

A piece of a track is made without the rest of the song, so an effect must say
how much it has to hear: `past` and `ahead`, in seconds. That is also most of what
it costs.
"""

from __future__ import annotations

import cmath
import math
from collections.abc import Callable
from dataclasses import dataclass

from . import automation
from .automation import Curve, Setting
from .composer.clock import Clock
from .constants import SR

MAX_EFFECTS = 12


@dataclass(frozen=True)
class Knob:
    name: str
    label: str
    default: float
    min: float
    max: float
    step: float = 0
    curve: float = 1  # as desk._slider
    still: str = ""  # why it cannot be automated, if it cannot


@dataclass(frozen=True)
class Choice:
    name: str
    label: str
    options: tuple[str, ...]  # the first is the default


@dataclass(frozen=True)
class Part:
    """Another part of the song, that the effect listens to."""
    name: str
    label: str
    default: str


Values = dict[str, float | str]


@dataclass(frozen=True)
class Effect:
    name: str
    label: str
    group: str
    about: str
    settings: tuple[Knob | Choice | Part, ...]
    past: Callable[[Values], float] = lambda v: 0.0
    ahead: Callable[[Values], float] = lambda v: 0.0
    slices: Callable[[Values], float] | None = None  # beats to a slice, if it works in slices


_SET = "it is worked out once for the whole song"
PITCH_RUN = 3 * SR  # as in native/src/effects/pitch.rs
SEAM = 220  # and time.rs
SETTLED = 7  # time constants until a follower's past is 60 dB down

# a turn of an LFO, or a delay, in beats
SYNC = {"8 bars": 32, "4 bars": 16, "2 bars": 8, "1 bar": 4, "1/2": 2, "1/4 dotted": 1.5, "1/4": 1,
        "1/8 dotted": 0.75, "1/8": 0.5, "1/16": 0.25}
SLICES = {"1 bar": 4, "2 bars": 8, "4 bars": 16, "1/2": 2, "1/4": 1, "1/8": 0.5}

_mix = Knob("mix", "Mix", 1, 0, 1, 0.01)


def _swing(rate: float) -> tuple:
    return (Choice("sync", "In time", ("free", *SYNC)),
            Knob("rate", "Rate (Hz)", rate, 0.02, 20, 0, 3),
            Knob("start", "Start (degrees)", 0, 0, 360, 1, still=_SET))


def _hz(name: str, label: str, default: float) -> Knob:
    return Knob(name, label, default, 20, 20000, 1, 3)


def _db(name: str, label: str, default: float, lo: float, hi: float) -> Knob:
    return Knob(name, label, default, lo, hi, 0.1)


def _ms(name: str, label: str, default: float, lo: float, hi: float, **more) -> Knob:
    return Knob(name, label, default, lo, hi, 0, 3, **more)


# ------------------------------------------------- how long a sound goes on
def _ringing(poles: list[complex]) -> float:
    """Seconds until filters with these analogue poles are 60 dB down."""
    return min(4.0, 6.9 / max(1e-3, min(-p.real for p in poles)))


def _pass_ring(order: int, hz: float) -> float:
    w = 2 * math.pi * hz
    return _ringing([w * cmath.exp(1j * math.pi * (0.5 + (2 * k + 1) / (2 * order)))
                     for k in range((order + 1) // 2)])


def _classic_ring(v: Values) -> float:
    n, w = round(v["order"]), 2 * math.pi * v["hz"]
    if v["family"] == "butterworth":
        return _pass_ring(n, v["hz"])
    if v["family"] == "chebyshev 1":
        a = math.asinh(1 / math.sqrt(10 ** (v["ripple_db"] / 10) - 1)) / n
    else:
        a = math.asinh(math.sqrt(10 ** (v["stop_db"] / 10) - 1)) / n
    poles = [complex(-math.sinh(a) * math.sin(t), math.cosh(a) * math.cos(t))
             for t in (math.pi * (2 * k + 1) / (2 * n) for k in range((n + 1) // 2))]
    if (v["family"] == "chebyshev 2") != (v["side"] == "high"):
        poles = [1 / p for p in poles]
    return _ringing([p * w for p in poles])


def _echo_ring(v: Values) -> float:
    if v["decay"] <= 0.001:
        return 0.0
    return v["time"] * math.ceil(-60 / (20 * math.log10(v["decay"])))


def _delay_ring(v: Values) -> float:
    n = round(v["echoes"])
    total = n if v["kind"] == "regular" else (n + 1) / 2
    audible = n if v["level_db"] >= 0 else min(n, math.ceil(-60 / v["level_db"]))
    return v["time"] * total * (audible / n if v["kind"] == "regular" else 1) + 0.1


def _reverb_ring(v: Values) -> float:
    from .stems import reverb_s
    return v["pre_delay_ms"] / 1000 + reverb_s(v["reverberance"], v["room"]) * 2 / 3 + 0.1


def _convolved(v: Values) -> float:
    return 0.1


_time = (Choice("sync", "In time", ("free", *SYNC)), Knob("time", "Time (s)", 0.4, 0.01, 2, 0, 2))

EFFECTS: dict[str, Effect] = {e.name: e for e in (
    # ---- volume and compression
    Effect("amplify", "Amplify", "Volume and compression", "louder or quieter", (
        _db("gain_db", "Gain (dB)", 6, -36, 36),)),
    Effect("compressor", "Compressor", "Volume and compression",
           "turns down what is over the threshold, then all of it up: denser, and further in front", (
               _db("threshold", "Threshold (dB)", -6, -40, 24),
               Knob("ratio", "Ratio", 4, 1, 20, 0.1, 2),
               _db("makeup_db", "Make-up (dB)", 6, 0, 36),
               _db("knee", "Knee (dB)", 6, 0, 24),
               _ms("attack_ms", "Attack (ms)", 10, 0.1, 200),
               _ms("release_ms", "Release (ms)", 150, 5, 1000),
               _ms("lookahead_ms", "Lookahead (ms)", 2, 0, 50, still=_SET)),
           past=lambda v: SETTLED * (v["release_ms"] + v["attack_ms"]) / 1000,
           ahead=lambda v: v["lookahead_ms"] / 1000),
    Effect("limiter", "Limiter", "Volume and compression", "pushes up against a ceiling that nothing gets past", (
        _db("gain_db", "Gain (dB)", 6, 0, 36), _db("ceiling", "Ceiling (dB)", 12, -24, 24),
        Knob("knee", "Knee (dB)", 2, 0, 12, 0.1, still=_SET),
        _ms("release_ms", "Release (ms)", 80, 5, 1000, still=_SET),
        _ms("lookahead_ms", "Lookahead (ms)", 5, 0.5, 50, still=_SET)),
           past=lambda v: SETTLED * v["release_ms"] / 1000 + 2 * v["lookahead_ms"] / 1000,
           ahead=lambda v: 2 * v["lookahead_ms"] / 1000),
    Effect("auto_duck", "Auto duck", "Volume and compression", "makes way while another part plays", (
        Part("part", "Under", "drums"), _db("amount_db", "Amount (dB)", -12, -48, 0),
        _db("threshold", "Threshold (dB)", -10, -40, 20),
        _ms("fade_down_ms", "Down (ms)", 50, 5, 2000, still=_SET),
        _ms("fade_up_ms", "Up (ms)", 300, 5, 2000, still=_SET),
        _ms("pause_ms", "Hold (ms)", 50, 0, 2000, still=_SET)),
           past=lambda v: (SETTLED / 3 * (v["fade_down_ms"] + v["fade_up_ms"]) + v["pause_ms"]) / 1000 + 0.1),
    Effect("normalize", "Normalize", "Volume and compression",
           "brings the track to a level, whatever came before", (
               _db("level", "Level (dB)", 0, -24, 24), Choice("by", "Measured by", ("loudness", "peak")))),
    # ---- fading
    Effect("fade", "Fade in and out", "Fading", "at the start and the end of the song", (
        Knob("in_s", "In (s)", 4, 0, 60, 0, 2, still=_SET), Knob("out_s", "Out (s)", 8, 0, 60, 0, 2, still=_SET),
        Choice("shape", "Shape", ("smooth", "linear", "slow start", "fast start")),
        Choice("style", "Style", ("plain", "studio"))), past=lambda v: 0.05 if v["style"] == "studio" else 0),
    # ---- pitch and tempo
    Effect("pitch", "Change pitch", "Pitch and tempo",
           "higher or lower in the same time; mixed in, a second voice", (
               Knob("semitones", "Semitones", 12, -24, 24, 1), _mix),
           past=lambda v: 0.1 + 0.05 * 2 ** (max(0, -v["semitones"]) / 12),
           ahead=lambda v: 0.05 + 0.05 * 2 ** (max(0, -v["semitones"]) / 12)),
    Effect("tape_speed", "Change speed", "Pitch and tempo",
           "runs slower and lower through each slice; half speed is an octave down", (
               Knob("speed", "Speed", 0.5, 0.25, 1, 0.01, still=_SET),
               Choice("slice", "Every", tuple(SLICES)), _mix), slices=lambda v: SLICES[v["slice"]]),
    Effect("smear", "Paulstretch", "Pitch and tempo", "melts the sound into a wash", (
        Knob("window_s", "Window (s)", 0.35, 0.1, 1.4, 0, 2, still=_SET), Knob("stretch", "Stretch", 1, 1, 8, 0.1, 2),
        Choice("slice", "In time every", ("4 bars", *(s for s in SLICES if s != "4 bars"))), _mix),
           past=lambda v: 2 * v["window_s"], ahead=lambda v: 2 * v["window_s"],
           slices=lambda v: SLICES[v["slice"]] if v["stretch"] > 1 else 0),
    # ---- equalizers and filters
    Effect("bass_treble", "Bass and treble", "EQ and filters", "the two knobs of an amplifier", (
        _db("bass_db", "Bass (dB)", 3, -24, 24), _db("treble_db", "Treble (dB)", 0, -24, 24)),
           past=lambda v: 0.05),
    Effect("graphic_eq", "Graphic EQ", "EQ and filters", "ten bands, an octave each", tuple(
        _db(f"hz_{hz}", f"{hz // 1000}k" if hz >= 1000 else str(hz), 0, -20, 20)
        for hz in (31, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)), past=_convolved, ahead=_convolved),
    Effect("filter_curve", "Filter curve", "EQ and filters", "any curve through eight points", tuple(
        k for i, hz in enumerate((30, 80, 200, 500, 1200, 3000, 7000, 15000), 1)
        for k in (_hz(f"hz_{i}", f"{i} Hz", hz), _db(f"db_{i}", f"{i} dB", 0, -48, 24))),
           past=_convolved, ahead=_convolved),
    Effect("high_pass", "High-pass filter", "EQ and filters", "takes away what is below", (
        _hz("hz", "Hz", 120), Knob("rolloff", "Roll-off (dB/oct)", 12, 6, 48, 6, still=_SET)),
           past=lambda v: _pass_ring(max(1, _even(v["rolloff"] / 6)), v["hz"])),
    Effect("low_pass", "Low-pass filter", "EQ and filters", "takes away what is above", (
        _hz("hz", "Hz", 3000), Knob("rolloff", "Roll-off (dB/oct)", 12, 6, 48, 6, still=_SET)),
           past=lambda v: _pass_ring(max(1, _even(v["rolloff"] / 6)), v["hz"])),
    Effect("notch", "Notch filter", "EQ and filters", "takes out one frequency", (
        _hz("hz", "Hz", 1000), Knob("q", "Narrow", 2, 0.3, 30, 0, 3)),
           past=lambda v: min(3.0, 2.2 * v["q"] / v["hz"]) + 0.01),
    Effect("shelf", "Shelf filter", "EQ and filters", "raises or lowers all on one side", (
        Choice("side", "Side", ("low", "high")), _hz("hz", "Hz", 250), _db("gain_db", "Gain (dB)", 6, -24, 24)),
           past=lambda v: min(0.5, 6 / v["hz"])),
    Effect("classic_filter", "Classic filter", "EQ and filters",
           "Butterworth and Chebyshev, as steep as you like", (
               Choice("family", "Family", ("butterworth", "chebyshev 1", "chebyshev 2")),
               Choice("side", "Pass", ("low", "high")), _hz("hz", "Hz", 1000),
               Knob("order", "Order", 4, 1, 10, 1, still=_SET),
               Knob("ripple_db", "Ripple (dB)", 1, 0.1, 6, 0.1, still=_SET),
               Knob("stop_db", "Floor (dB)", 40, 10, 100, 1, still=_SET)), past=_classic_ring),
    # ---- noise removal and repair
    Effect("noise_gate", "Noise gate", "Noise and repair", "shuts while the track is quiet: shorter, tighter", (
        _db("threshold", "Threshold (dB)", -12, -60, 12), _db("reduction_db", "Reduction (dB)", 24, 0, 100),
        _ms("attack_ms", "Attack (ms)", 5, 1, 1000, still=_SET),
        _ms("hold_ms", "Hold (ms)", 50, 0, 2000, still=_SET),
        _ms("release_ms", "Release (ms)", 150, 5, 4000, still=_SET),
        Knob("above_hz", "Only above (Hz)", 0, 0, 10000, 1, 3, still=_SET)),
           past=lambda v: (SETTLED / 3 * (v["release_ms"] + v["attack_ms"]) + v["hold_ms"]) / 1000 + 0.1),
    Effect("noise_reduction", "Noise reduction", "Noise and repair",
           "turns down every frequency while it is quiet: drier, clearer", (
               _db("threshold", "Threshold (dB)", -36, -80, 0), _db("reduction_db", "Reduction (dB)", 12, 0, 48),
               Knob("smoothing", "Smoothing (bands)", 3, 0, 12, 1, still=_SET),
               Choice("hear", "Hear", ("what is left", "what is removed"))),
           past=lambda v: 0.5, ahead=lambda v: 0.05),
    Effect("click_removal", "Click removal", "Noise and repair", "mends clicks", (
        Knob("threshold", "Threshold", 20, 3, 200, 0, 2), Knob("width_ms", "Width (ms)", 0.5, 0.05, 2, 0, still=_SET)),
           past=lambda v: 0.05, ahead=lambda v: 0.05),
    Effect("clip_fix", "Clip fix", "Noise and repair", "rounds off what was cut flat", (
        _db("threshold", "Cut off at (dB)", 6, -12, 24), _db("reduce_db", "Gain (dB)", 0, -24, 12)),
           past=lambda v: 0.02, ahead=lambda v: 0.02),
    # ---- delay and reverb
    Effect("delay", "Delay", "Delay and reverb", "a number of echoes, that may climb or bounce", (
        *_time, Knob("echoes", "Echoes", 4, 1, 30, 1, 2, still=_SET), _db("level_db", "Each (dB)", -6, -24, 0),
        Choice("kind", "Kind", ("regular", "bouncing", "reverse bouncing")),
        Knob("semitones", "Each (semitones)", 0, -12, 12, 0.1, still=_SET)), past=_delay_ring,
           ahead=lambda v: 0.05 * 2 ** min(3, abs(v["semitones"]) * v["echoes"] / 12) if v["semitones"] else 0),
    Effect("echo", "Echo", "Delay and reverb", "repeats that die away", (
        *_time, Knob("decay", "Decay", 0.5, 0, 0.95, 0.01)), past=_echo_ring),
    Effect("reverb", "Reverb", "Delay and reverb", "a room, with everything to set on it", (
        Knob("room", "Room size (%)", 75, 0, 100, 1, still=_SET), Knob("pre_delay_ms", "Pre-delay (ms)", 10, 0, 200, 1, still=_SET),
        Knob("reverberance", "Reverberance (%)", 50, 0, 100, 1, still=_SET), Knob("damping", "Damping (%)", 50, 0, 100, 1, still=_SET),
        Knob("tone_low", "Tone low (%)", 100, 0, 100, 1, still=_SET), Knob("tone_high", "Tone high (%)", 100, 0, 100, 1, still=_SET),
        _db("wet_db", "Wet (dB)", -3, -40, 20), _db("dry_db", "Dry (dB)", 0, -40, 12),
        Knob("width", "Width (%)", 100, 0, 200, 1), Choice("dry", "Dry sound", ("on", "off"))), past=_reverb_ring),
    # ---- distortion and modulation
    Effect("distortion", "Distortion", "Distortion and modulation", "eleven ways to bend a wave, all as loud as before", (
        Choice("kind", "Kind", ("soft clip", "hard clip", "soft overdrive", "medium overdrive", "hard overdrive",
                                "cubic", "even harmonics", "expand and compress", "leveller", "rectifier",
                                "hard limiter")),
        Knob("amount", "Amount", 0.5, 0, 1, 0.01, still=_SET), Knob("tone_hz", "Tone (Hz)", 20000, 200, 20000, 1, 3, still=_SET),
        _db("output_db", "Output (dB)", 0, -24, 24), _mix),
           past=lambda v: 0.15, ahead=lambda v: 0.002),
    Effect("phaser", "Phaser", "Distortion and modulation", "notches that sweep through the sound", (
        *_swing(0.4), Knob("depth", "Depth", 0.7, 0, 1, 0.01), Knob("feedback", "Feedback", 0.3, -0.95, 0.95, 0.01),
        Knob("stages", "Stages", 6, 2, 24, 2, still=_SET), Knob("mix", "Mix", 0.5, 0, 1, 0.01)),
           past=lambda v: 0.05 + 0.002 * v["stages"] / (1 - min(0.95, abs(v["feedback"])))),
    Effect("tremolo", "Tremolo", "Distortion and modulation", "louder and quieter, in time", (
        *_swing(5), Knob("depth", "Depth", 0.6, 0, 1, 0.01),
        Choice("wave", "Wave", ("sine", "triangle", "sawtooth", "inverse sawtooth", "square"))),
           past=lambda v: 0.03),
    Effect("wahwah", "Wahwah", "Distortion and modulation", "a filter that opens and closes", (
        *_swing(1.5), Knob("depth", "Depth", 0.7, 0, 1, 0.01), Knob("resonance", "Resonance", 3, 0.5, 15, 0, 2),
        _hz("hz", "Around (Hz)", 700), _db("output_db", "Output (dB)", 0, -24, 24), _mix),
           past=lambda v: 0.05 + 0.1 * v["resonance"] / 3),
    Effect("vocoder", "Vocoder", "Distortion and modulation", "another part speaks through this one", (
        Part("part", "Spoken by", "drums"), Knob("bands", "Bands", 40, 4, 100, 1, still=_SET),
        _ms("release_ms", "Release (ms)", 40, 5, 500, still=_SET), Knob("noise", "Hiss", 0, 0, 1, 0.01), _mix),
           past=lambda v: SETTLED * v["release_ms"] / 1000 + 0.05, ahead=lambda v: 0.03),
    # ---- special
    Effect("center", "Centre removal", "Special", "takes out, or leaves, what is the same on both sides", (
        Choice("action", "What to do", ("remove", "isolate")), Knob("strength", "Strength", 1, 0.1, 4, 0, 2),
        _hz("low_hz", "From (Hz)", 120), _hz("high_hz", "To (Hz)", 9000)),
           past=lambda v: 0.05, ahead=lambda v: 0.05),
    Effect("repeat", "Repeat", "Special", "stutters: the start of each slice, again and again", (
        Choice("slice", "Every", tuple(SLICES)), Knob("times", "Times", 4, 2, 16, 1, still=_SET), _mix),
           past=lambda v: 0.01, slices=lambda v: SLICES[v["slice"]]),
    Effect("reverse", "Reverse", "Special", "plays each slice backwards", (
        Choice("slice", "Every", tuple(SLICES)), _mix), past=lambda v: 0.01, slices=lambda v: SLICES[v["slice"]]),
    Effect("invert", "Invert", "Special", "turns the wave upside down, on one side for a hollow width", (
        Choice("channel", "Channel", ("both", "left", "right")),)),
)}


def _even(order: float) -> int:
    n = round(order)
    return 1 if n < 2 else n - n % 2


# -------------------------------------------------------------- from the doc
def clean(chain: object, where: str, own: str, parts: list[str], warnings: list[str]) -> list[dict]:
    """A doc's `chain`, complete and in range. `own` is the part it is on."""
    if chain is None:
        return []
    if not isinstance(chain, list) or not all(isinstance(e, dict) for e in chain):
        warnings.append(f"{where}: expected a list of effects")
        return []
    if len(chain) > MAX_EFFECTS:
        warnings.append(f"{where}: only the first {MAX_EFFECTS} effects are used")
    out = []
    for i, given in enumerate(chain[:MAX_EFFECTS]):
        kind = EFFECTS.get(str(given.get("type")))
        at = f"{where}[{i}]"
        if not kind:
            warnings.append(f"{at}: type is one of {', '.join(EFFECTS)}, not {given.get('type')!r}")
            continue
        effect: dict = {"type": kind.name, "off": bool(given.get("off"))}
        for s in kind.settings:
            v = given.get(s.name)
            if isinstance(s, Knob):
                if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))):
                    warnings.append(f"{at}: {s.name}: expected a number, got {v!r}")
                    v = None
                v = s.default if v is None else v
                if not s.min <= v <= s.max:
                    warnings.append(f"{at}: {s.name}: {v} clamped to [{s.min}, {s.max}]")
                effect[s.name] = min(s.max, max(s.min, v))
                continue
            options = parts if isinstance(s, Part) else s.options
            default = s.default if isinstance(s, Part) else s.options[0]
            if isinstance(s, Part):
                options = [p for p in parts if p != own]
                default = default if default in options else options[0]
            if v is not None and v not in options:
                warnings.append(f"{at}: {s.name} is one of {', '.join(options)}, not {v!r}")
                v = None
            effect[s.name] = default if v is None else v
        for name in set(given) - set(effect):
            warnings.append(f"{at}: {kind.name} has no '{name}' "
                            f"(it has {', '.join(s.name for s in kind.settings)})")
        out.append(effect)
    return out


# ------------------------------------------------------------ for the kernel
@dataclass
class Ready:
    """An effect with its settings as they are in this song."""
    kind: Effect
    settings: dict[str, Setting | str]  # the kernel's
    past: int  # frames
    ahead: int
    part: str | None = None  # the one it listens to
    slice: float = 0  # beats; 0: it has no slices

    clock: Clock | None = None

    def back(self, lo: int) -> int:
        """The first frame it has to hear, to make those from `lo` on."""
        start = lo
        if self.slice:
            start = self._slice(lo)
            if lo - start < SEAM:  # the one before still fades
                start = self._slice(start - 1) - SEAM
        if self.kind.name == "pitch":
            start = lo // PITCH_RUN * PITCH_RUN
        return max(0, start - self.past)

    def on(self, hi: int) -> int:
        """And the one after the last, to make those up to `hi`."""
        if self.kind.name == "reverse":
            hi = self._slice(hi - 1, 1)
        return hi + self.ahead

    def _slice(self, frame: int, on: int = 0) -> int:
        """Where the slice around a frame begins, or one further `on`."""
        # a frame early or late, for the cuts are rounded
        k = math.floor(self.clock.beat((max(0, frame) + 1) / SR) / self.slice) + on
        return round(self.clock.seconds(k * self.slice) * SR) + (1 if on else -1)

    def key(self) -> list:
        return [self.kind.name, self.settings, self.slice]


def ready(chain: list[dict], path: str, curves: automation.Automation, clock: Clock,
          frames: int, end: int) -> list[Ready]:
    """The effects of a chain that are on. `end` is the song's last frame."""
    out = []
    for i, effect in enumerate(chain):
        if effect["off"]:
            continue
        kind = EFFECTS[effect["type"]]
        settings: dict = {}
        for s in kind.settings:
            value = effect[s.name]
            settings[s.name] = (curves.get(f"{path}.{i}.{s.name}", float(value))
                                if isinstance(s, Knob) else value)
        part = next((settings.pop(s.name) for s in kind.settings if isinstance(s, Part)), None)
        if "sync" in settings:
            _in_time(settings, clock, frames)
        if kind.name == "fade":
            settings["end"] = float(end)
        beats = kind.slices(_longest(settings)) if kind.slices else 0
        longest = _longest(settings)
        out.append(Ready(kind, settings, math.ceil(kind.past(longest) * SR) + 64,
                         math.ceil(kind.ahead(longest) * SR) + 64, part, beats, clock))
    return out


# where less takes longer to settle
_LOWEST = {"hz", "semitones"}


def _longest(settings: dict) -> Values:
    """Settings as they are where the effect takes longest to settle."""
    return {k: (v if not isinstance(v, Curve) else v.min if k in _LOWEST else v.max)
            for k, v in settings.items()}


def _in_time(settings: dict, clock: Clock, frames: int) -> None:
    """Turn `sync`, with `rate` or `time`, into what the kernel wants: how many
    turns have gone by, or seconds."""
    beats = SYNC.get(settings.pop("sync"))
    if "time" in settings:
        if beats:
            settings["time"] = beats * 60 / clock.bpm
        return
    rate = settings.pop("rate")
    if beats and clock.moves:
        settings["phase"] = clock.beats().map(lambda b: b / beats)
        return
    if beats:
        rate = clock.bpm / 60 / beats
    if isinstance(rate, Curve):
        turns = [0.0]
        for a, b in zip(rate.samples, rate.samples[1:]):
            turns.append(turns[-1] + (a + b) / 2 * automation.STEP / SR)
        settings["phase"] = Curve(turns)
    else:
        # one straight line over the whole song
        long = frames + 60 * SR
        settings["phase"] = f"@0/0/{long}/{rate * long / SR!r}"


def argument(e: Ready, clock: Clock, lo: int, hi: int, more: dict[str, float]) -> str:
    """For the native kernel (native/src/effects), to work on the frames lo..hi."""
    parts = [e.kind.name]
    for name, value in {**e.settings, **more}.items():
        if isinstance(value, Curve):
            value = value.window(lo - 64, hi + 64, digits=17 if name == "phase" else 9)
        parts.append(f"{name}={value if isinstance(value, str) else repr(float(value))}")
    if e.kind.slices:
        parts += _cuts(e, clock, lo, hi)
    return ";".join(parts)


def _cuts(e: Ready, clock: Clock, lo: int, hi: int) -> list[str]:
    """Where the slices that touch lo..hi begin and end."""
    if not e.slice:
        return ["cuts=c"]
    times = round(e.settings["times"]) if "times" in e.settings else 1
    beats = e.slice / times
    first = max(0, math.floor(clock.beat(max(0, lo) / SR) / e.slice) - 2) * times
    cuts = []
    k = first
    while True:
        frame = clock.seconds(k * beats) * SR
        cuts.append(round(frame, 3))
        if frame > hi and (k - first) % times == 0:
            break
        k += 1
    return ["cuts=c/" + "/".join(map(repr, cuts))]


def slow(chain: list[dict], bpm: float) -> dict[int, str]:
    """Warnings for the effects of a chain that will be waited for."""
    out = {}
    for i, effect in enumerate(chain):
        kind = EFFECTS[effect["type"]]
        values = dict(effect)
        if (beats := SYNC.get(values.get("sync"))) and "time" in values:
            values["time"] = beats * 60 / bpm
        past = kind.past(values)
        if past > 10 and not effect["off"]:
            out[i] = (f"rings for {past:.0f} s, all of which every piece of the song has to hear: "
                      "changes take longer to render")
    return out


def guide() -> str:
    """The table, for an LLM's prompt."""
    lines = []
    for e in EFFECTS.values():
        lines.append(f"- `{e.name}`: {e.about}.")
        for s in e.settings:
            if isinstance(s, Knob):
                lines.append(f"  `{s.name}` {s.default:g} ({s.min:g}..{s.max:g})")
            elif isinstance(s, Choice):
                lines.append(f"  `{s.name}`: " + ", ".join(f'"{o}"' for o in s.options))
            else:
                lines.append(f"  `{s.name}`: another part, such as \"{s.default}\"")
    return "\n".join(lines)
