# Agents in the studio

An LLM agent can work on a song beside you, over MCP (the Model Context Protocol):

> Put a slow drift on the detune of the pad in example-video/montage, a wave every four bars.

What it changes shows in your open page within a moment and plays, as if you had done it:
unsaved, and one Ctrl+Z away from gone. You can go on turning knobs meanwhile.

## Setting it up

Run `orpheus serve`, then:

- **Claude Code**, started in this folder: nothing to do. `.mcp.json` is there; approve
  *orpheus* when it asks.
- **Claude Code elsewhere**:
  `claude mcp add --transport http orpheus http://localhost:7700/mcp`
- **Anything else that speaks MCP**: that address, or for programs that start their
  servers themselves the command `/path/to/orpheus/bin/orpheus mcp`. That one only passes
  things on to the running studio (`-p` for another port), so the two can be started in
  any order.

## What it can do

| Tool | |
|---|---|
| `studio` | videos, cues, genres, what is unsaved, and what you have open: with that, "this song" and "here" mean something |
| `look` | a song with its sections in seconds, or every setting of a part: path, value, range |
| `change` | set or reset any of them, whole lists and drum patterns too |
| `automate` | a curve on any knob, by points or by JavaScript; answers with the values it gets |
| `edit_list` | add, remove, move effects, equalizer bands and sections; automation of effects and bands goes along |
| `guide` | the authoring guide, effects, sounds and theory, a part at a time |
| `page` | open a song or panel, play, loop, solo, undo, redo |
| `save` | what *Save to doc* does |
| `export` | the song and its stems as files in `build/` |

Everything the page has a control for is a setting here, by the same path as in the docs
(docs/AUTHORING.md): both come from `desk.settings()`. What has no control, such as the key
and the chords, is in the genre and video docs, which an agent can edit as files.

It is stricter than a doc: a name that isn't there, a value out of range or code that
doesn't run changes nothing, and the answer says what would be right.

An agent cannot hear. It can measure an export, but how it sounds is for you to say. And a
browser plays nothing before you have clicked in the page once.
