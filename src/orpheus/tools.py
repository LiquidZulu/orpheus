"""What an agent can do in the studio (mcp.py offers it to them).

Whatever the page can set, these can, on the same draft (drafts.py): an open
page follows along, and undoes an agent's change like one of its own.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from . import automation, desk, drafts, effects, exports, fl, instruments, paths, schema
from .composer import compose
from .composer.drums import STYLE_NAMES
from .drafts import Drafts, Edit, EditError
from .pages import NoPage, Pages
from .scheduler import Scheduler
from .takes import Take

INSTRUCTIONS = """\
orpheus makes music for videos from JSON docs. These tools work on its studio, the page a \
person has open beside you: what you change appears there at once, unsaved, and Ctrl+Z undoes it.

A song is "video/cue". Everything about it is a setting with a path, such as \
parts.pad.synth.detune. Start with `studio` (what is open, and so what "this song" is), then \
`look` for the paths, ranges and values. `change` sets them, `automate` has one follow a curve \
over the song, drawn or written as JavaScript, `edit_list` is for effects, equalizer bands and sections. \
The song's length stays when a section's `share` of it changes: the others make room. \
Setting its `bars` ripples instead: the others stay as they are and the song's length follows. \
`guide` explains how to choose well. Leave `save` to when the person asks for it. You cannot hear \
the result: say what you did, and let them listen."""

# of automation lanes, as web/automation.js
COLORS = ("#e8a33d", "#5fb3a1", "#d4766c", "#7aa2f7", "#c792ea", "#9ece6a", "#56c2d6", "#e0729d")

SONG = {"type": "string", "description": 'Which song, as "video/cue". Left out: the one open in the studio.'}


@dataclass
class Tool:
    name: str
    about: str
    inputs: dict  # name -> JSON schema
    run: Callable[..., str]
    required: tuple[str, ...] = ()
    reads: bool = False  # changes nothing
    destroys: bool = False


class Tools:
    def __init__(self, scheduler: Scheduler, drafts_: Drafts, pages: Pages):
        self._scheduler, self._drafts, self._pages = scheduler, drafts_, pages
        self.all = {t.name: t for t in self._table()}

    def call(self, name: str, given: dict) -> str:
        """The answer, as text. Raises for what cannot be done."""
        tool = self.all.get(name)
        if not tool:
            raise EditError(f"no tool called {name!r}")
        if unknown := set(given) - set(tool.inputs):
            raise EditError(f"{name} takes {', '.join(tool.inputs) or 'nothing'}, not {', '.join(unknown)}")
        if missing := set(tool.required) - set(given):
            raise EditError(f"{name} also needs {', '.join(sorted(missing))}")
        return tool.run(**given)

    def _table(self) -> list[Tool]:
        path = {"type": "string"}
        return [
            Tool("studio", "The videos and their cues, the genres, which songs have unsaved changes, and "
                 "what the person has open: song, panel, playhead, loop, solo.", {}, self.studio, reads=True),
            Tool("look", "What a song is set to. Without `under`: an overview, with its sections in seconds, "
                 "its parts, its automation, and what is not saved. With it: every setting there, with its "
                 "range or choices.",
                 {"song": SONG, "under": {"type": "string", "description":
                  'Where to look, such as "parts.pad", "parts.pad.synth", "fx.master", "harmony", "sections", "automation", '
                  'or "all". "toggles" are switches of the engine: leave them, unless asked about one.'}}, self.look, reads=True),
            Tool("change", "Change settings, as one step to undo. Values are what `look` shows: a number in "
                 "range, one of the choices, true or false. Also whole lists (parts.pad.chain, "
                 "fx.master.eq), a drawn drum pattern (parts.drums.grid, null for the style's own) and "
                 'parts.pad.look ({"name", "color", "height"}). To add a part: '
                 '{"parts.flute.role": "melody", "parts.flute.instrument": "flute"}, any name, a role that '
                 'says what it plays; it is silent until a section (or parts.flute.enabled) turns it on, and '
                 'role "" removes it. Nothing changes if any of it is wrong.',
                 {"song": SONG,
                  "set": {"type": "object", "description": 'By path: {"parts.pad.gain": 0.6, "swing": 0.58}'},
                  "reset": {"type": "array", "items": path, "description":
                            'Back to what the doc has: paths, or what they start with ("parts.pad"), or "all"; '
                            "done before `set`"}}, self.change),
            Tool("automate", "Have a number follow a curve over the song, through `points` or as `code`. For a "
                 "knob that already is automated, what you leave out stays. Answers with the values it "
                 'gets. See guide("automation").',
                 {"song": SONG, "knob": {"type": "string", "description": "Its path: parts.pad.synth.detune"},
                  "points": {"type": "array", "description": "The value holds before the first and after the last.",
                             "items": {"type": "object", "required": ["at", "value"], "properties": {
                                 "at": {"type": ["number", "string"], "description": 'Seconds, "1:15" or "50%"'},
                                 "value": {"type": "number"},
                                 "ease": {"type": "string", "enum": list(automation.EASES),
                                          "description": "How it gets from here to the next"}}}},
                  "code": {"type": "string", "description":
                           "JavaScript that defines f(t, now), from seconds, and what is going on then, to the "
                           "knob's value: `const f = (t, { section }) => section.name === 'build' ? "
                           "mix(rest, max, section.progress) : rest`. now: beat, bar, progress (0..1), section "
                           "(name, nth, progress, beat, bars, energy...), previous, next. Going by section, "
                           "not by seconds, it still fits when sections change. In scope: min, max (the "
                           "knob's range), rest (where it is set), duration, bpm, beat(t), sections, mix(a, b, x), "
                           "clamp(x, lo, hi), noise(x, seed) (smooth, -1..1), Math."},
                  "name": {"type": "string"}, "color": {"type": "string", "description": "#rrggbb"},
                  "height": {"type": "string", "enum": list(automation.HEIGHTS)},
                  "muted": {"type": "boolean", "description": "Kept, but the knob rests where it is set"},
                  "remove": {"type": "boolean"}}, self.automate, ("knob",)),
            Tool("edit_list", "Add, remove or move an effect of a part's chain, a band of an equalizer, or a section. "
                 "Automation of the others goes along. For the settings of one that is there, use "
                 "`change` with parts.pad.chain.0.mix.",
                 {"song": SONG, "list": {"type": "string", "description": "parts.<part>.chain, "
                                         "parts.<part>.strip.eq, fx.master.eq or sections"},
                  "add": {"type": "object", "description": '{"type": "compressor", "makeup_db": 9}; what you leave '
                          'out is at its default. See guide("effects").'},
                  "remove": {"type": "integer", "description": "Its number, from 0"},
                  "move": {"type": "integer", "description": "Its number, from 0"},
                  "to": {"type": "integer", "description": "Where `add` or `move` puts it; left out: at the end"}},
                 self.edit_list, ("list",)),
            Tool("guide", "How to write and choose things: " + ", ".join(
                f"{k} ({about})" for k, (about, _) in GUIDES.items()) + ".",
                 {"topic": {"type": "string", "enum": list(GUIDES)}}, self.guide, ("topic",), reads=True),
            Tool("page", "Use the studio page itself: open a song or panel, play, loop, solo, undo.",
                 {"do": {"type": "string", "enum": ["open", "play", "pause", "loop", "unloop", "solo", "undo", "redo"]},
                  "song": {**SONG, "description": "For open"},
                  "panel": {"type": "string", "description": 'For open: a part ("pad"), or "automation:<knob>"'},
                  "at": {"type": "number", "description": "For play: from this second"},
                  "start": {"type": "number", "description": "For loop, in seconds; it goes to whole bars"},
                  "end": {"type": "number"},
                  "parts": {"type": "array", "items": path, "description": "For solo: hear only these; [] for all"}},
                 self.page, ("do",)),
            Tool("save", "Write a song's unsaved changes into its video doc, as the Save button does. This cannot "
                 "be undone from here.", {"song": SONG}, self.save, destroys=True),
            Tool("export", "Render the song as it is now, unsaved changes included, to WAV files in "
                 "build/, replacing earlier ones.",
                 {"song": SONG, "stems": {"type": "boolean", "description": "Also each part by itself"},
                  "dry": {"type": "boolean", "description": "Stems without the master effects"}}, self.export),
        ]

    # ------------------------------------------------------------- helpers
    def _song(self, song: str | None) -> tuple[str, str]:
        if song is None:
            try:
                song = self._pages.ask("state")["song"]
            except NoPage as e:
                raise EditError(f'{e}: say which song, as "video/cue"') from None
        video, _, cue = str(song).partition("/")
        known = {f.stem for f in paths.videos_dir().glob("*.json")}
        if video not in known:
            raise EditError(f"no video '{video}'; there is {', '.join(sorted(known)) or 'none'}")
        cues = [str(c["id"]) for c in schema.load_video(video)["cues"]]
        if cue not in cues:
            raise EditError(f"no cue '{cue}' in {video}; it has {', '.join(cues)}")
        return video, cue

    def _edit(self, song: str | None, change: Callable[[Edit], str]) -> Edit:
        return self._drafts.edit(*self._song(song), by="agent", change=change)

    def _read(self, song: str | None) -> Edit:
        video, cue = self._song(song)
        return Edit(video, cue, self._drafts.get(video, cue)["overrides"])

    # --------------------------------------------------------------- tools
    def studio(self) -> str:
        out = ["Videos:"]
        for f in sorted(paths.videos_dir().glob("*.json")):
            try:
                video = schema.load_video(f.stem)
            except (ValueError, OSError) as e:
                out.append(f"  {f.stem}: {e}")
                continue
            for cue in video["cues"]:
                n = len(self._drafts.get(f.stem, cue["id"])["overrides"])
                out.append(f"  {f.stem}/{cue['id']}: {cue.get('genre')}, {cue.get('duration', 60)} s"
                           + (f", {n} unsaved" if n else "") + (f". {cue['notes']}" if cue.get("notes") else ""))
        out.append("Genres: " + ", ".join(sorted(f.stem for f in paths.genres_dir().glob("*.json"))))
        try:
            out.append("Open in the studio: " + json.dumps(self._pages.ask("state")))
        except NoPage as e:
            out.append(f"{str(e).capitalize()}. Changes are kept, and show when the song is opened.")
        return "\n".join(out)

    def look(self, song: str | None = None, under: str | None = None) -> str:
        edit = self._read(song)
        if not under:
            return _overview(edit)
        shown = [p for p in edit.settings if under == "all" or p == under or p.startswith(f"{under}.")]
        if not shown:
            edit.setting(under)
        return "\n".join(_line(edit, p) for p in shown)

    def change(self, song: str | None = None, set: dict | None = None,  # noqa: A002
               reset: list[str] | None = None) -> str:
        if not set and not reset:
            raise EditError("say what to `set` or `reset`")
        lines: list[str] = []

        def do(edit: Edit) -> str:
            gone = edit.reset(reset) if reset else []
            lines.extend(f"{p}: back to {_show(edit.value(p))}" for p in gone if p in edit.settings)
            done = edit.set(set or {})
            lines.extend(f"{p}: {_show(was)} -> {_show(now)}" for p, (was, now) in done.items())
            return _some([*done, *gone])

        return _answer(lines, self._edit(song, do))

    def automate(self, knob: str, song: str | None = None, points: list | None = None,
                 code: str | None = None, remove: bool = False, **looks: object) -> str:
        if points is not None and code is not None:
            raise EditError("a curve comes from `points` or from `code`, not both")

        def do(edit: Edit) -> str:
            had = edit.lane(knob)
            if remove:
                if not had:
                    raise EditError(f"{knob} is not automated")
                edit.set_lane(knob, None)
                return f"removed the automation of {knob}"
            if not had and not points and not code:
                edit.setting(knob)
                raise EditError("it needs `points` or `code`")
            used = {lane.get("color") for lane in edit.lanes}
            new = {"knob": knob, "color": next((c for c in COLORS if c not in used), COLORS[0])}
            lane = {**(had or new), **looks}
            if points is not None:
                if not points:
                    raise EditError("a curve needs at least one point")
                lane.update(kind="points", points=points)
            if code is not None:
                lane.update(kind="code", code=code)
                if not lane.get("points"):  # for whoever switches the lane to drawing
                    lane["points"] = [{"at": at, "value": edit.value(knob)} for at in (0, "100%")]
            edit.set_lane(knob, lane)
            return f"automated {knob}" + (" with code" if edit.lane(knob)["kind"] == "code" else "")

        edit = self._edit(song, do)
        if remove:
            return _answer([f"{knob} rests at {_show(edit.value(knob))}"], edit)
        return _answer([_curve(edit, knob)], edit)

    def edit_list(self, list: str, song: str | None = None, add: dict | None = None,  # noqa: A002
                  remove: int | None = None, move: int | None = None, to: int | None = None) -> str:
        path = list
        if sum(x is not None for x in (add, remove, move)) != 1:
            raise EditError("one of `add`, `remove` and `move` at a time")

        def do(edit: Edit) -> str:
            if edit.setting(path)["type"] not in ("chain", "eq", "sections"):
                raise EditError(f"{path} is not a list of effects, bands or sections")
            entries = edit.value(path)
            order = [*range(len(entries))]
            which = remove if remove is not None else move
            if which is not None:
                if which not in order:
                    raise EditError(f"{path} has no number {which}: it has {len(entries)}, from 0")
                order.remove(which)
            if remove is None:
                order.insert(len(order) if to is None else max(0, to), add if add is not None else move)
            edit.set_list(path, order)
            what = f"added {add.get('type', 'a band')}" if add is not None else (
                "removed " if remove is not None else "moved ") + str(entries[which]["type"])
            return f"{what} ({path})"

        edit = self._edit(song, do)
        out = [f"{path}.{i}: {json.dumps(e)}" for i, e in enumerate(edit.value(path))] or [f"{path} is empty"]
        if path.endswith(".chain"):
            tempo = edit.spec["tempo"]
            slow = effects.slow(edit.value(path), (tempo["min"] + tempo["max"]) / 2)
            out += [f"note: {path}.{i} {why}" for i, why in slow.items()]
        return _answer(out, edit)

    def guide(self, topic: str) -> str:
        if topic not in GUIDES:
            raise EditError(f"topic is one of {', '.join(GUIDES)}")
        return GUIDES[topic][1]()

    def page(self, do: str, song: str | None = None, **more: object) -> str:
        if do == "open" and song:
            more["video"], more["cue"] = self._song(song)
        return "The page is now at: " + json.dumps(self._pages.ask(do, **more))

    def save(self, song: str | None = None) -> str:
        video, cue = self._song(song)
        n = len(self._drafts.get(video, cue)["overrides"])
        if not n:
            return "There is nothing unsaved."
        return f"Saved {n} change(s) to {self._drafts.save(video, cue, by="agent")}"

    def export(self, song: str | None = None, stems: bool = False, dry: bool = False) -> str:
        edit = self._read(song)
        video, cue = self._song(edit.name)
        take = Take(self._scheduler, edit.video, cue, drafts.nest(edit.overrides, edit.doc_spec))
        job = exports.StemExport(take, dry=dry) if stems or dry else take
        name = exports.safe_name(cue)
        folder = paths.build_dir() / exports.safe_name(video)
        folder.mkdir(parents=True, exist_ok=True)
        files = [folder / f"{name}.wav"]
        with exports.finished(self._scheduler, job):
            files[0].unlink(missing_ok=True)
            take.export(files[0])
            if job is not take:
                files += job.write(folder / f"{name}-stems").values()
        return "\n".join(map(str, files))


# ------------------------------------------------------------------ as text
def _show(value: object) -> str:
    if isinstance(value, float):
        return f"{value:.6g}"
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) < 700 else text[:700] + " …"


def _some(names: list[str]) -> str:
    return "changed " + ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _answer(lines: list[str], edit: Edit) -> str:
    return "\n".join([*lines, *(f"note: {n}" for n in dict.fromkeys(edit.notes))]) or "Nothing changed."


def _line(edit: Edit, path: str) -> str:
    setting, value = edit.settings[path], edit.value(path)
    out = f"{path} = {_show(value)}"
    if setting["type"] == "slider":
        unit = setting.get("unit")
        out += f"  ({setting['min']:g}..{setting['max']:g}{f'; {unit}' if unit else ''})"
    elif setting["type"] == "select":
        options = setting["options"]
        out += "  (one of " + ", ".join(map(repr, options)) + ")" if len(options) < 30 else \
            f'  (one of {len(options)}: guide("sounds"))'
    if path.endswith(".activation"):
        out += "  plays where the energy reaches this"
    elif path.split(".")[-1] != str(setting.get("label", "")).lower():
        out += f"  {setting.get('label', '')}"
    if not drafts.same(value, doc := edit.in_doc(path)):
        out += f"  [unsaved; the doc has {_show(doc)}]"
    if setting.get("still"):
        out += "  [cannot be automated]"
    if lane := edit.lane(path):
        out += f"  [automated by {lane['kind']}{', muted' if lane['muted'] else ''}]"
    return out


def _curve(edit: Edit, knob: str) -> str:
    lane = edit.lane(knob)
    curve = edit.curves.curves.get(knob) or edit.curves.written.get(knob)
    if curve is None:
        return f"{knob}: muted, so it rests at {_show(edit.value(knob))}"
    end = edit.cue["duration"]
    seen = ", ".join(f"{t:.3g}s {curve.at(t):.3g}" for t in (end * i / 12 for i in range(13)))
    return (f"{knob} goes from {curve.min:.4g} to {curve.max:.4g} by {lane['kind']}"
            + (", but is muted" if lane["muted"] else "") + f": {seen}")


def _overview(edit: Edit) -> str:
    seed = str(edit.video.get("seed", edit.video.get("title", "")))
    edit.check()
    song = compose(edit.spec, edit.cue, seed, edit.curves, edit.clock)
    at = lambda bar: f"{edit.clock.seconds(bar * 4):.4g}"  # noqa: E731
    playing: dict[str, int] = {}
    for s in song.stems:
        playing[s.part] = playing.get(s.part, 0) + len(s.notes)
    out = [f"{edit.name}: {edit.cue['genre']}, {edit.cue['duration']:g} s, {song.bpm:g} bpm, "
           f"{song.key_root} {song.mode}, {song.bars} bars of 4 beats",
           "Sections: " + ", ".join(f"{s.index} {s.name} {s.letter} from {at(s.start_bar)} s (bar {s.start_bar + 1}"
                                    + "".join(f", own {m} {s.own(m):g}" for m in schema.MOODS
                                              if s.own(m) is not None)
                                    + (", own " + "/".join(s.entry["parts"]) if s.entry.get("parts") else "") + ")"
                                    for s in song.sections), "", "Parts:"]
    for track in desk.tracks(edit.spec):
        name = track["name"]
        chain = [e["type"] + (" (off)" if e["off"] else "") for e in edit.value(f"parts.{name}.chain")]
        out.append(f"  parts.{name}: {track['sound']}, " + (
            f"{playing[name]} notes" if name in playing else "off" if not track["enabled"] else "no notes")
            + f", volume {_show(edit.value(f'parts.{name}.gain'))}"
            + (f", effects: {' > '.join(chain)}" if chain else ""))
    out.append("\nThe song's own settings:")
    out += ["  " + _line(edit, p) for p in edit.settings
            if not re.match(r"parts\.(?!texture)|automation|toggles|sections", p)]
    out.append("\nAutomation:" if edit.lanes else "\nNo automation.")
    out += [f"  {lane['knob']}: " + (f"code: {lane['code'].strip()}" if lane["kind"] == "code"
                                    else f"points: {json.dumps(lane['points'])}")
            + (" [muted]" if lane["muted"] else "") for lane in edit.lanes]
    out.append(f"\nNot saved: {', '.join(edit.overrides) or 'nothing'}")
    out += [f"warning: {w}" for w in edit.warnings]
    out.append('\nFor all settings of a part: look(under="parts.pad")')
    return "\n".join(out)


# ------------------------------------------------------------------- guides
def _doc(name: str) -> str:
    return (paths.root() / "docs" / name).read_text(encoding="utf-8")


def _automation_guide() -> str:
    return re.search(r"### Automation: .*?(?=\n---|\n### |\n## )", _doc("AUTHORING.md"), re.S)[0]


def _sounds() -> str:
    return "\n".join([
        "Synths, for parts.<part>.aux_patch, and their knobs (parts.<part>.synth.<knob>), as default "
        "(lowest..highest):", desk.catalog_text() or "none are installed",
        *(["\nFrom the user's FL Studio, for parts.<part>.fl_sound, ahead of the instrument:",
           *(f"{family}: {', '.join(names)}" for role in ("", "drums") for family, names in fl.families(role).items())]
          if fl.available() else []),
        "\nInstruments, for parts.<part>.instrument:",
        *(f"{family}: {', '.join(names)}" for family, names in instruments.FAMILIES.items()),
        "\nKits, for parts.drums.instrument, or \"\" for the soundfont's: " + ", ".join(filter(None, instruments.KITS)),
        "\nDrum styles, for parts.drums.style: " + ", ".join(STYLE_NAMES)])


GUIDES: dict[str, tuple[str, Callable[[], str]]] = {
    "automation": ("points, easings and code", _automation_guide),
    "effects": ("every effect and its settings", effects.guide),
    "sounds": ("synths, instruments, drum styles", _sounds),
    "docs": ("everything a doc can say, drum patterns too; long", lambda: _doc("AUTHORING.md")),
    "theory": ("modes, chords, groove; long", lambda: _doc("THEORY.md")),
}
