"""Automation: settings that follow a curve over the song.

    "automation": [
      {"knob": "parts.pad.synth.brightness", "name": "the pad opens up",
       "points": [{"at": 0, "value": 70}, {"at": 40, "value": 115, "ease": "smooth"}]},
      {"knob": "parts.arp.strip.pan", "code": "const f = (t) => 0.6 * Math.sin(t / 3)"}]

Whether drawn or written as code, a curve is the same thing to everyone else:
the setting's value every 10 ms, held to the knob's range (`Curve`). The setting
in the doc stays as it is, for when the automation is muted or taken away.

Between two points the knob turns the way the earlier point's `ease` says. That
is about how far it is turned, not its value: a frequency moves by ratios, just
as it does under the hand.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from array import array
from collections.abc import Callable, Sequence
from functools import lru_cache
from pathlib import Path

from .constants import SR
from .hashing import digest

STEP = SR // 100  # frames between a curve's samples
HEIGHTS = ("small", "normal", "tall")  # of a lane in the studio
TAIL_S = 3  # how far curves go on after the music, for its reverb
SEEN = 1500  # how many samples of a curve the studio gets to draw


def _back(f: Callable[[float], float]) -> Callable[[float], float]:
    return lambda u: 1 - f(1 - u)


# web/automation.js draws the same
EASES: dict[str, Callable[[float], float]] = {
    "linear": lambda u: u,
    "smooth": lambda u: u * u * (3 - 2 * u),
    "ease_in": lambda u: u ** 3,
    "ease_out": _back(lambda u: u ** 3),
    "sharp_in": lambda u: (1024 ** u - 1) / 1023,
    "sharp_out": _back(lambda u: (1024 ** u - 1) / 1023),
    "hold": lambda u: 0.0,
}


class Curve:
    """A setting's value every STEP frames from the start of the song, straight
    in between; the last one holds from there on."""

    def __init__(self, samples: Sequence[float]):
        self.samples = array("d", samples)
        self.key = digest("curve", self.samples.tobytes())
        self.min, self.max = min(self.samples), max(self.samples)

    def at(self, seconds: float) -> float:
        x = max(0.0, seconds) * SR / STEP
        i = int(x)
        if i >= len(self.samples) - 1:
            return self.samples[-1]
        a, b = self.samples[i], self.samples[i + 1]
        return a + (b - a) * (x - i)

    def map(self, f: Callable[..., float], *others: Curve | float) -> Curve:
        """f(this, other...) at every sample."""
        n = len(self.samples)
        rest = [o.samples if isinstance(o, Curve) else [o] * n for o in others]
        return Curve([f(*values) for values in zip(self.samples, *rest)])

    def points(self, lo: int = 0, hi: int | None = None) -> list[tuple[int, float]]:
        """(frame, value) for all that frames lo..hi need, less those on a
        level stretch."""
        last = len(self.samples) - 1
        first = min(last, max(0, lo // STEP))
        end = last if hi is None else min(last, -(-hi // STEP))
        s = self.samples
        return [(i * STEP, s[i]) for i in range(first, max(first, end) + 1)
                if i in (first, end) or not s[i - 1] == s[i] == s[i + 1]]

    def window(self, lo: int, hi: int, digits: int = 9) -> str:
        """The same for the native kernel (native/src/curve.rs)."""
        return "@" + "/".join(f"{f}/{v:.{digits}g}" for f, v in self.points(lo, hi))

    def rooms(self) -> list[float]:
        """The amounts to blend a moving reverb from: those the curve rests at,
        for they should sound exactly right, and enough in between."""
        s, rest = self.samples, max(1, SR // (2 * STEP))
        resting, since = {self.min, self.max}, 0
        for i in range(1, len(s) + 1):
            if i == len(s) or s[i] != s[since]:
                if i - since >= rest:
                    resting.add(s[since])
                since = i
        stops: list[float] = []
        for amount in sorted(resting):
            if stops and amount - stops[-1] < 0.02:
                continue
            if stops:
                gap = amount - stops[-1]
                n = math.ceil(gap / 0.125)
                stops += [stops[-1] + gap * k / n for k in range(1, n)]
            stops.append(amount)
        return stops

    def seen(self) -> list[float]:
        """For drawing: evenly spaced, from the first sample to the last."""
        n = min(SEEN, len(self.samples))
        last = len(self.samples) - 1
        return [float(f"{self.samples[round(i * last / max(1, n - 1))]:.6g}") for i in range(n)]


Setting = float | Curve


def highest(value: Setting) -> float:
    return value.max if isinstance(value, Curve) else value


def key(settings: object) -> str:
    """Settings, in any structure, for a cache key."""
    return json.dumps(settings, sort_keys=True, default=lambda curve: curve.key)


def argument(value: Setting, lo: int, hi: int) -> float | str:
    """For the native kernel, to work on the frames lo..hi (it looks a step past
    them)."""
    return value.window(lo - 64, hi + 64) if isinstance(value, Curve) else value


def arguments(settings: dict[str, Setting], lo: int, hi: int) -> dict[str, float | str]:
    return {k: argument(v, lo, hi) for k, v in settings.items()}


# ------------------------------------------------------------- from the doc
def clean(lanes: object, duration: float, warnings: list[str]) -> list[dict]:
    """A doc's `automation`, complete and in order. Knobs are not looked up."""
    if lanes is None:
        return []
    if not isinstance(lanes, list):
        warnings.append("automation: expected a list")
        return []
    out: list[dict] = []
    for i, lane in enumerate(lanes):
        where = f"automation[{i}]"
        if not isinstance(lane, dict) or not isinstance(lane.get("knob"), str):
            warnings.append(f"{where}: expected an object with a 'knob'")
            continue
        if any(o["knob"] == lane["knob"] for o in out):
            warnings.append(f"{where}: {lane['knob']} already has an automation; ignoring this one")
            continue
        points = []
        for p in lane.get("points") or []:
            at = _seconds(p.get("at"), duration) if isinstance(p, dict) else None
            value = p.get("value") if at is not None else None
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                warnings.append(f"{where}: expected points like "
                                '{"at": seconds, "value": number}, got ' + repr(p))
                continue
            ease = p.get("ease", "linear")
            if ease not in EASES:
                warnings.append(f"{where}: ease is one of {', '.join(EASES)}, not {ease!r}")
                ease = "linear"
            points.append({"at": at, "value": value, "ease": ease})
        code = lane.get("code")
        kind = lane.get("kind") or ("code" if code else "points")
        out.append({
            "knob": lane["knob"], "muted": bool(lane.get("muted")),
            "kind": kind if kind in ("points", "code") else "points",
            "points": sorted(points, key=lambda p: p["at"]), "code": str(code or ""),
            **look(lane, where, warnings)})
    return out


def look(given: object, where: str, warnings: list[str]) -> dict[str, str]:
    """How a lane looks in the studio: its name, colour and height, where given."""
    given = given if isinstance(given, dict) else {}
    out = {}
    if given.get("name"):
        out["name"] = str(given["name"])
    if color := given.get("color"):
        if re.fullmatch(r"#[0-9a-fA-F]{6}", str(color)):
            out["color"] = str(color).lower()
        else:
            warnings.append(f"{where}: color: expected one like '#e8a33d', got {color!r}")
    if height := given.get("height"):
        if height in HEIGHTS:
            out["height"] = height
        else:
            warnings.append(f"{where}: height is one of {', '.join(HEIGHTS)}, not {height!r}")
    return out


def _seconds(at: object, duration: float) -> float | None:
    """Seconds; or "1:30", or "25%" of the song."""
    if isinstance(at, (int, float)) and not isinstance(at, bool):
        return max(0.0, float(at))
    text = str(at).strip()
    if m := re.fullmatch(r"(\d+):(\d+(?:\.\d+)?)", text):
        return int(m[1]) * 60 + float(m[2])
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*(%?)", text):
        return float(m[1]) * (duration / 100 if m[2] else 1)
    return None


class Automation:
    """A cue's curves, by the path of the setting they move."""

    def __init__(self) -> None:
        self.curves: dict[str, Curve] = {}
        self.written: dict[str, Curve] = {}  # those made by code, muted ones too
        self.errors: dict[str, str] = {}  # knob -> what is wrong with its code

    def get(self, path: str, rest: float) -> Setting:
        return self.curves.get(path, rest)

    def over(self, path: str, settings: dict) -> dict:
        """`settings`, which the doc has at `path`, with those that move as curves."""
        return {k: self.get(f"{path}.{k}", v) for k, v in settings.items()}

    def under(self, path: str) -> dict[str, Curve]:
        """The curves right under `path`, by the last part of theirs."""
        return {p.rpartition(".")[2]: c for p, c in self.curves.items()
                if p.rpartition(".")[0] == path}

    def eq(self, path: str, bands: list[dict]) -> list[dict]:
        """An equalizer's bands, without those that do nothing."""
        moving = [self.over(f"{path}.{i}", band) for i, band in enumerate(bands)]
        return [b for b in moving if isinstance(b["db"], Curve) or b["db"]]


def build(spec: dict, duration: float, bpm: float, beat_at: Callable[[float], float] | None,
          warnings: list[str], only: Callable[[str], bool] = lambda knob: True,
          into: Automation | None = None) -> Automation:
    """The curves of a resolved spec. `beat_at` counts beats, for code; `only`
    picks the knobs, since the tempo has to be known before the others."""
    from . import desk  # it knows every knob
    out = into or Automation()
    lanes = [lane for lane in spec.get("automation") or [] if only(lane["knob"])]
    if not lanes:
        return out
    knobs = desk.knobs(spec)
    n = int((duration + TAIL_S) * SR) // STEP + 2
    written = []
    for lane in lanes:
        path = lane["knob"]
        knob = knobs.get(path)
        if knob is None or knob.get("still"):
            if not lane["muted"]:
                warnings.append(f"automation: {path}: " + (
                    knob["still"] if knob else "no such knob (on this sound, at least)"))
        elif lane["kind"] == "code":
            written.append((lane, knob))
        elif not lane["points"] or lane["muted"]:
            pass
        elif not any(knob["min"] <= p["value"] <= knob["max"] for p in lane["points"]):
            # another sound's knob of the same name, most likely
            warnings.append(f"automation: {path}: all its values are outside this knob's range "
                            f"({knob['min']:g} to {knob['max']:g}); leaving the knob where it is")
        else:
            out.curves[path] = _drawn(
                tuple((p["at"], float(p["value"]), p["ease"]) for p in lane["points"]),
                knob["min"], knob["max"], knob.get("curve", 1), n)
    if written:
        _run(written, spec, n, duration, bpm, beat_at, warnings, out)
    return out


@lru_cache(maxsize=256)
def _drawn(points: tuple, lo: float, hi: float, bend: float, n: int) -> Curve:
    """`bend` is the knob's: how much of its turn the low end gets."""
    turn = lambda v: ((min(hi, max(lo, v)) - lo) / (hi - lo)) ** (1 / bend)  # noqa: E731
    value = lambda t: lo + (hi - lo) * t ** bend  # noqa: E731
    out: list[float] = []

    def until(seconds: float) -> int:
        """Samples up to and including that moment that are still missing."""
        return min(n, math.ceil(seconds * SR / STEP)) - len(out)

    exact = min(hi, max(lo, points[0][1]))
    out += [exact] * until(points[0][0])
    for (start, a, ease), (end, b, _) in zip(points, points[1:]):
        a, b = min(hi, max(lo, a)), min(hi, max(lo, b))
        count, f = until(end), EASES[ease]
        if a == b or ease == "hold":
            out += [a] * count
        elif count > 0:
            ta, tb, long = turn(a), turn(b), end - start
            first = len(out)
            out += [value(ta + (tb - ta) * f(min(1.0, max(0.0, (i * STEP / SR - start) / long))))
                    for i in range(first, first + count)]
    out += [min(hi, max(lo, points[-1][1]))] * (n - len(out))
    return Curve(out)


# -------------------------------------------------------------------- code
def _run(written: list[tuple[dict, dict]], spec: dict, n: int, duration: float, bpm: float,
         beat_at: Callable[[float], float] | None, warnings: list[str],
         out: Automation) -> None:
    for lane, knob in written:
        path = lane["knob"]
        lo, hi = knob["min"], knob["max"]
        scope = {"min": lo, "max": hi, "rest": _rest(spec, knob), "bpm": bpm,
                 "duration": duration}
        beats = [beat_at(i) for i in range(n * STEP // SR + 2)] if beat_at else None
        try:
            curve = evaluate(lane["code"], json.dumps({**scope, "beats": beats, "n": n,
                                                       "step": STEP / SR}))
        except ValueError as e:
            out.errors[path] = str(e)
            if not lane["muted"]:
                warnings.append(f"automation: {path}: {e}; leaving the knob where it is")
            continue
        out.written[path] = curve
        if not lane["muted"]:
            out.curves[path] = curve


def _rest(spec: dict, knob: dict) -> float:
    """Where the doc has a knob, or its default."""
    node: object = spec
    if knob["path"] in ("energy", "tension", "brightness"):
        return spec["_derived"][knob["path"]]
    for part in knob["path"].split("."):
        node = (node[int(part)] if isinstance(node, list) else
                node.get(part) if isinstance(node, dict) else None)
    return node if isinstance(node, (int, float)) else knob.get("default", knob["min"])


@lru_cache(maxsize=256)
def evaluate(code: str, setup: str) -> Curve:
    """The curve of a function f(t) in JavaScript. ValueError says what is wrong
    with it. The code gets no way to reach anything: see curve-runner.js."""
    node = shutil.which("node")
    if not node:
        raise ValueError("code needs node, which is not installed")
    runner = Path(__file__).parent / "curve-runner.js"
    try:
        done = subprocess.run(
            # may read this one file, and do nothing else to the machine
            [node, "--permission", f"--allow-fs-read={runner}", "--no-warnings", runner],
            input=json.dumps({"code": code, "setup": json.loads(setup)}),
            capture_output=True, text=True, timeout=20, cwd=runner.parent, env={})
        reply = json.loads(done.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        raise ValueError("the code could not be run") from None
    if "error" in reply:
        raise ValueError(reply["error"])
    values = reply["values"]
    if len(values) != json.loads(setup)["n"] or not all(
            isinstance(v, (int, float)) and math.isfinite(v) for v in values):
        raise ValueError("the code tampers with what runs it")
    return Curve(values)
