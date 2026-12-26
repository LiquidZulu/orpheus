"""Unsaved changes, shared by everyone who works on a song: the page, and agents
(tools.py).

A draft is what `store.overrides` is in the page: each changed setting by its
path in the doc, and its value. Whoever changes something sends only that, so
two hands on different knobs don't undo each other. Drafts are kept in
build/drafts until they are saved to the doc, whether a page is open or not.
"""

from __future__ import annotations

import copy
import difflib
import json
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

from . import automation, desk, effects, paths, schema
from .composer import grid

Overrides = dict[str, object]


class EditError(ValueError):
    """What was asked for cannot be done; nothing was changed."""


class Drafts:
    def __init__(self, tell: Callable[[dict], None] = lambda event: None):
        """`tell` hears of every change."""
        self._tell = tell
        self._lock = threading.RLock()

    def get(self, video: str, cue: str) -> dict:
        """{"song", "overrides", "rev"}; `rev` grows with every change, and is 0 if
        there never was one."""
        try:
            kept = json.loads(_file(video, cue).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            kept = {"overrides": {}, "rev": 0}
        return {"song": f"{video}/{cue}", **kept}

    def patch(self, video: str, cue: str, set_: Overrides, unset: list[str], by: str = "",
              note: str = "") -> dict:
        """Change some settings, and give the rest as they are. `by` made the
        change; `note` says what it was."""
        with self._lock:
            draft = self.get(video, cue)
            overrides = {k: v for k, v in draft["overrides"].items() if k not in unset}
            return self._put(draft, video, cue, {**overrides, **set_}, by=by, note=note)

    def edit(self, video: str, cue: str, by: str, change: Callable[[Edit], str]) -> Edit:
        """Let `change` work on the song; what it returns says what it did."""
        with self._lock:
            draft = self.get(video, cue)
            edit = Edit(video, cue, draft["overrides"])
            note = change(edit)
            edit.check()
            if edit.overrides != draft["overrides"]:
                self._put(draft, video, cue, edit.overrides, by=by, note=note)
            return edit

    def save(self, video: str, cue: str, nested: dict | None = None, by: str = "") -> Path:
        """Write the draft (or `nested`, if a page has it at hand) into the doc."""
        with self._lock:
            draft = self.get(video, cue)
            if nested is None:
                nested = nest(draft["overrides"], schema.resolve_cue(
                    schema.load_video(video), cue)[0])
            path = _write_doc(video, cue, nested)
            self._put(draft, video, cue, {}, by=by, saved=True)
            return path

    def _put(self, draft: dict, video: str, cue: str, overrides: Overrides, **event) -> dict:
        # later than any before, also when build/ was cleared in between
        rev = max(draft["rev"] + 1, time.time_ns() // 1_000_000)
        kept = {"overrides": overrides, "rev": rev}
        file = _file(video, cue)
        file.parent.mkdir(parents=True, exist_ok=True)
        fresh = file.with_suffix(".new")
        fresh.write_text(json.dumps(kept), encoding="utf-8")
        fresh.replace(file)
        draft = {"song": draft["song"], **kept}
        self._tell({"draft": draft, **event})
        return draft


def _file(video: str, cue: str) -> Path:
    return paths.build_dir() / "drafts" / f"{quote(video, safe='')}~{quote(str(cue), safe='')}.json"


def _write_doc(video_name: str, cue_id: str, nested: dict) -> Path:
    nested = copy.deepcopy(nested)
    path = schema.video_path(video_name)
    video = schema.load_video(video_name)
    cue = next((c for c in video["cues"] if c["id"] == cue_id), None)
    if cue is None:
        raise KeyError(f"cue '{cue_id}' not found")
    for macro in schema.MACROS:
        if macro in nested:
            cue[macro] = nested.pop(macro)
    if toggles := nested.pop("toggles", None):
        had = cue.get("toggles")
        cue["toggles"] = {**(had if isinstance(had, dict) else {}), **toggles}
    cue["overrides"] = schema.merge_overrides(cue.get("overrides") or {}, nested)
    _forget_removed(cue)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(video, f, indent=2)
        f.write("\n")
    return path


def _forget_removed(cue: dict) -> None:
    """Parts that were removed need only be said to be, if the genre has them."""
    parts = cue["overrides"].get("parts")
    genre = schema.load_genre(cue["genre"]).get("parts") or {}
    for name in [n for n, p in (parts or {}).items() if isinstance(p, dict) and p.get("role") == ""]:
        if name in genre:
            parts[name] = {"role": ""}
        else:
            del parts[name]


def nest(overrides: Overrides, doc: dict) -> dict:
    """As a doc has them. `doc` is the spec without them. The page does the same
    (app.js `nestedOverrides`)."""
    out: dict = {}
    for path, value in overrides.items():
        if path.endswith(".look"):
            # looks are merged into the doc's, so what is to go must be said
            had = doc["parts"].get(path.split(".")[1], {}).get("look") or {}
            value = {**dict.fromkeys(had, ""), **(value or {})}
        node = out
        *parents, last = path.split(".")
        for key in parents:
            node = node.setdefault(key, {})
        node[last] = value
    return out


class Edit:
    """A song with a draft on it, being changed. Stricter than a doc: what a page
    has no control for is refused, not guessed at, for whoever asked can still
    do it right."""

    def __init__(self, video: str, cue: str, overrides: Overrides):
        self.video, self.cue_id = schema.load_video(video), cue
        self.name = f"{video}/{cue}"
        self.overrides = dict(overrides)
        self.doc_spec, self.doc_cue, self.doc_warnings = schema.resolve_cue(self.video, cue)
        self._doc_settings = desk.settings(self.doc_spec)
        self.notes: list[str] = []
        self._look_again()
        self._had = list(self.lanes)

    def _look_again(self) -> None:
        self.spec, self.cue, self.warnings = schema.resolve_cue(
            self.video, self.cue_id, nest(self.overrides, self.doc_spec))
        self.settings = desk.settings(self.spec)

    # --- how it is ----------------------------------------------------------
    def setting(self, path: str) -> dict:
        if path in self.settings:
            return self.settings[path]
        new = re.fullmatch(r"parts\.(\w+)\.role", path)
        if new and schema.can_be_added(new[1]):
            return desk.role_setting(new[1])
        near = difflib.get_close_matches(path, self.settings, 5, 0.6)
        # or the right name in the wrong place
        near += [p for p in self.settings if p.split(".")[-1] == path.split(".")[-1]
                 and p not in near][:6]
        raise EditError(f"there is no '{path}' on this song"
                        + (f". Did you mean {', '.join(near)}?" if near else ""))

    def value(self, path: str) -> object:
        """What it is set to, whatever an automation makes of it."""
        return desk.value(self.spec, self.cue, self.setting(path))

    def in_doc(self, path: str) -> object:
        """What it is without the draft."""
        setting = self.setting(path)
        sound = re.sub(r"\.synth\.\w+$", ".aux_patch", path)
        if sound != path and (self.doc_spec["parts"].get(path.split(".")[1], {}).get("aux_patch") or "") != (
                self.value(sound) or ""):
            return setting.get("default")  # the doc's is for another synth
        return desk.value(self.doc_spec, self.doc_cue, self._doc_settings.get(path, setting))

    @property
    def lanes(self) -> list[dict]:
        return self.spec["automation"]

    def lane(self, knob: str) -> dict | None:
        return next((lane for lane in self.lanes if lane["knob"] == knob), None)

    # --- changing it --------------------------------------------------------
    def set(self, values: Overrides) -> dict[str, tuple[object, object]]:
        """Change settings, by path; what each was and is."""
        done = {}
        # a sound brings its own knobs, and a list its entries
        stages = [[], [], [], []]
        for path in values:
            stages[0 if path.endswith(".role") else 1 if path.endswith(SOUNDS) or path == "energy_curve" else
                   2 if path.endswith((".chain", ".eq")) or path == "sections" else 3].append(path)
        for stage in stages:
            for path in stage:
                was = self.value(path)
                value = _checked(self.setting(path), values[path], self.cue["duration"])
                if ripple := re.fullmatch(r"sections\.(\d+)\.bars", path):
                    done[path] = self._ripple(int(ripple[1]), value)
                    continue
                if path.endswith(".role"):
                    self._change_role(path.split(".")[1], value, values)
                    done[path] = (was, value)
                    continue
                if path.endswith(".aux_patch"):
                    self._drop_knobs(path, value)
                if path.endswith((".chain", ".eq")):
                    self._keeps_lanes(path, was, value)
                if path == "automation":
                    for lane in value:
                        self._automatable(lane["knob"])
                self._put(path, value)
                if path in ("tempo.min", "tempo.max", "energy_curve") and self.spec["tempo"]["bpm"]:
                    self._put("tempo.bpm", None)  # asked for another
                if path == "energy_curve" and self.spec["sections"]:
                    self._put("sections", [])
                    self.notes.append("the song has the sections of that form now, not its own")
                if path.endswith(".instrument") or (path.endswith(SOUNDS) and value):
                    self._makes_way(path, values)
                self._look_again()
                done[path] = (was, self.value(path))
                if self.lane(path) and not self.lane(path)["muted"]:
                    self.notes.append(f"{path} is automated: this is only where it rests when the "
                                      "automation is muted or removed")
        return done

    def reset(self, given: list[str]) -> list[str]:
        """Back to the doc: these settings, and all under them."""
        gone = {p for p in self.overrides if any(
            r == "all" or p == r or p.startswith(f"{r}.") for r in given)}
        for r in given:
            if r == "all" or any(p == r or p.startswith(f"{r}.") for p in gone):
                continue
            if inside := re.match(r"(.+\.(?:chain|eq)|sections)\.\d", r):
                raise EditError(f"a list goes back as a whole: reset '{inside[1]}'")
            if not any(p.startswith(f"{r}.") for p in self.settings):
                self.setting(r)
            self.notes.append(f"{r}: nothing was changed there")
        for path in [p for p in gone if p.endswith(".aux_patch")]:  # the other synth's knobs
            gone |= {p for p in self.overrides if p.startswith(path.removesuffix("aux_patch") + "synth.")}
        for path in gone:
            del self.overrides[path]
        self._look_again()
        return sorted(gone)

    def set_list(self, path: str, order: list[int | dict]) -> None:
        """An equalizer or a chain with other entries: old ones by their number,
        and new ones. Automation goes along with its entry, or goes with it."""
        old = self.value(path)
        entries = [old[e] if isinstance(e, int) else e for e in order]
        if path == "sections":  # each keeps its music
            ids = schema.identified(old)
            entries = schema.identified([ids[e] if isinstance(e, int) else {"type": "body", "id": None, **e}
                                         for e in order])
        entries = _checked(self.setting(path), entries)
        lanes = []
        for lane in self.lanes:
            where = re.fullmatch(re.escape(path) + r"\.(\d+)\.(\w+)", lane["knob"])
            if where and int(where[1]) in order:
                lane = {**lane, "knob": f"{path}.{order.index(int(where[1]))}.{where[2]}"}
            elif where:
                self.notes.append(f"its automation of {lane['knob']} went with it")
                continue
            lanes.append(lane)
        self._put(path, entries)
        self._put("automation", lanes)
        self._look_again()

    def set_lane(self, knob: str, lane: dict | None) -> None:
        """Automate a knob, or stop to."""
        others = [other for other in self.lanes if other["knob"] != knob]
        at = next((i for i, other in enumerate(self.lanes) if other["knob"] == knob), len(others))
        if lane:
            setting = self._automatable(knob)
            for p in lane.get("points") or []:
                if isinstance(p, dict) and "value" in p:
                    _checked(setting, p["value"])
            others[at:at] = _checked(self.settings["automation"], [lane], self.cue["duration"])
        self._put("automation", others)
        self._look_again()

    def _automatable(self, knob: str) -> dict:
        setting = self.setting(knob)
        if setting["type"] != "slider":
            raise EditError(f"{knob} is not a number, so it cannot be automated")
        if still := setting.get("still"):
            raise EditError(f"{knob} cannot be automated: {still}")
        return setting

    def _put(self, path: str, value: object) -> None:
        if inside := re.fullmatch(r"(.+\.(?:chain|eq)|sections)\.(\d+)\.(\w+)", path):
            entries = copy.deepcopy(self.value(inside[1]))
            entries[int(inside[2])][inside[3]] = value
            if value is None and inside[1] == "sections":
                del entries[int(inside[2])][inside[3]]
            path, value = inside[1], entries
        # its form's sections are not in the doc
        if same(value, self.doc_spec["sections"] if path == "sections" else self.in_doc(path)):
            self.overrides.pop(path, None)
        else:
            self.overrides[path] = value

    def _ripple(self, index: int, bars: int | None) -> tuple[int, int]:
        """Give a section so many bars, and move all after it along as they are. The page
        does the same (form.js `ripple`)."""
        from .composer import plan
        if not bars:
            raise EditError(f"sections.{index}.bars is a number of bars; for its share of the song, set the share")
        if any(lane["knob"].startswith("tempo.") and not lane["muted"] for lane in self.lanes):
            raise EditError("the tempo is automated, so the rest cannot stay as it is: mute that first")
        _, clock = plan(self.spec, self.cue, str(self.video.get("seed", self.video.get("title", ""))), [])
        duration = self.cue["duration"]
        starts, at = [], 0
        for _, n in clock.sections:
            starts.append(clock.seconds(at * 4))
            at += n
        k = next((k for k, (i, _) in enumerate(clock.sections) if i == index), None)
        if k is None:
            raise EditError(f"section {index} is left out: the song is too short for it")
        was, bars = clock.sections[k][1], round(bars)
        lengths = [b - a for a, b in zip(starts, [*starts[1:], duration])]
        by = (bars - was) * 240 / clock.steady
        lengths[k] += by
        total = round(sum(lengths), 3)
        limits = self.settings["duration"]
        if lengths[k] <= 0 or not limits["min"] <= total <= limits["max"]:
            raise EditError(f"the song would be {total:g} s: it goes from {limits['min']:g} to {limits['max']:g}")
        old = self.value("sections")
        entries = []
        for j, ((i, n), length) in enumerate(zip(clock.sections, lengths)):
            entry = {key: v for key, v in old[i].items() if key not in ("bars", "written")}
            entry["share"] = round(length / sum(lengths), 9)
            now = bars if j == k else n
            if not self.spec["toggles"]["exact_sections"]:
                entry["bars"] = now
            if (most := max(old[i].get("written", 0), n)) > now:
                entry["written"] = most
            entries.append(entry)
        end = starts[k] + lengths[k] - by

        def moved(t: float) -> float:
            return t + by if t >= end - 0.005 else min(t, max(starts[k], end + by)) if t > starts[k] else t

        lanes = [{**lane, "points": [{**p, "at": round(moved(p["at"]), 3)} for p in lane["points"]]}
                 for lane in self.lanes]
        self._put("sections", entries)
        self._put("duration", total)
        self._put("tempo.bpm", clock.steady)
        if lanes:
            self._put("automation", lanes)
        self._look_again()
        self.notes.append(f"the song is now {total:g} s, at the same tempo; the other sections are as they were")
        return was, bars

    def _change_role(self, name: str, role: str, values: Overrides) -> None:
        """Add a part, have it play like another, or remove it."""
        path = f"parts.{name}."
        if role:
            self._put(f"{path}role", role)
            self._look_again()
            if not any(p == f"{path}enabled" or p.startswith("sections") for p in values) and not self.value(f"{path}enabled"):
                self.notes.append(f"{name} is silent, but where a section's `parts` have it enabled, "
                                  f"or everywhere with {path}enabled")
            return
        for p in [p for p in self.overrides if p.startswith(path)]:
            del self.overrides[p]
        if any(name in s.get("parts", {}) for s in self.spec["sections"]):
            self._put("sections", [{k: {n: p for n, p in v.items() if n != name} if k == "parts" else v
                                    for k, v in s.items()} for s in self.spec["sections"]])
        if any(lane["knob"].startswith(path) for lane in self.lanes):
            self._put("automation", [lane for lane in self.lanes if not lane["knob"].startswith(path)])
        if name in self.doc_spec["parts"]:
            self.overrides[f"{path}role"] = ""
        self._look_again()

    def _drop_knobs(self, path: str, patch: object) -> None:
        """Another synth has other knobs."""
        if patch == (self.value(path) or ""):
            return
        knobs = path.removesuffix("aux_patch") + "synth."
        for p in [p for p in self.overrides if p.startswith(knobs)]:
            del self.overrides[p]

    def _makes_way(self, path: str, values: Overrides) -> None:
        """What was picked is meant to be heard, so nothing that would play in its place."""
        part, _, picked = path.rpartition(".")
        for key in SOUNDS[:SOUNDS.index(f".{picked}")]:
            before = part + key
            if before not in values and self.value(before):
                if key == ".aux_patch":
                    self._drop_knobs(before, "")
                self._put(before, "")
                self.notes.append(f"{before} is now \"\", or that would play instead")

    def _keeps_lanes(self, path: str, old: list[dict], new: list[dict]) -> None:
        for lane in self.lanes:
            where = re.fullmatch(re.escape(path) + r"\.(\d+)\.\w+", lane["knob"])
            i = int(where[1]) if where else -1
            if i >= 0 and (i >= len(new) or (path.endswith(".chain") and i < len(old)
                                             and new[i]["type"] != old[i]["type"])):
                raise EditError(f"{lane['knob']} is automated, and would then be another one's: "
                                "use edit_list, which keeps them together")

    # --- whether it works ---------------------------------------------------
    def check(self) -> None:
        """Refuses code that doesn't run. Notes whatever else is new."""
        from .composer import plan
        found: list[str] = []
        seed = str(self.video.get("seed", self.video.get("title", "")))
        self.curves, self.clock = plan(self.spec, self.cue, seed, found)
        bad = [f"the code for {k}: {e}" for k, e in self.curves.errors.items()
               if self.lane(k) not in self._had]
        if bad:
            raise EditError("; ".join(bad))
        self.notes += [w for w in [*self.warnings, *found] if w not in self.doc_warnings]


def _checked(setting: dict, value: object, duration: float = 0) -> object:
    """The value as a doc has it."""
    path, kind = setting["path"], setting["type"]
    warnings: list[str] = []
    if kind == "slider":
        if value is None and setting.get("optional"):
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise EditError(f"{path} is a number, not {value!r}")
        if not setting["min"] <= value <= setting["max"]:
            raise EditError(f"{path} goes from {setting['min']:g} to {setting['max']:g}, not to {value:g}")
        return value
    if kind == "select":
        if value not in setting["options"]:
            near = difflib.get_close_matches(str(value), setting["options"], 5, 0.5)
            raise EditError(f"{path} cannot be {value!r}: it is one of "
                            + ", ".join(repr(o) for o in near or setting["options"]))
        return value
    if kind == "switch":
        if not isinstance(value, bool):
            raise EditError(f"{path} is true or false, not {value!r}")
        return value
    if kind == "seed":
        return str(value)
    if kind == "sections":
        value = schema._sections(value, warnings, setting["roles"])
    elif kind == "section_parts":
        value = schema.section_parts(value, path, warnings, setting["roles"]) or None
    elif kind == "eq":
        value = schema._eq(value, path, warnings)
    elif kind == "chain":
        value = effects.clean(value, path, path.split(".")[1], setting["parts"], warnings)
    elif kind == "look":
        value = automation.look(value, path, warnings)
    elif kind == "automation":
        value = automation.clean(value, duration, warnings)
    elif kind == "grid" and value is not None:
        if not isinstance(value, dict):
            raise EditError(f"{path} is an object of drum: steps, or null for the style's own")
        grid.parse(value, warnings)
    if warnings:
        raise EditError("; ".join(warnings))
    return value


_NOTHING = (None, "", [], {})
# what a part is played with: the first that is set and there
SOUNDS = (".aux_patch", ".fl_sound", ".instrument")


def same(a: object, b: object) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return isinstance(a, bool) == isinstance(b, bool) and abs(a - b) < 1e-9
    return a == b or (a in _NOTHING and b in _NOTHING)
