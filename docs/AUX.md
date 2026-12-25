# aux backend integration (optional)

orpheus can render stems through [auxlang](https://aux.ldlework.com) —
text-based modular synthesis (JS patches compiled to WASM, faster than
realtime) — instead of GM soundfonts. This gives real sound design:
filtered saw basses, FM keys, synthesized drums (`kick`/`snare`/
`hihat`/`clap`), tape/dub delays, proper pads.

**The integration is strictly optional and fully modular.** auxlang is
not public; orpheus never assumes it exists. A genre doc that references
aux patches still renders for everyone: each part keeps its required GM
`instrument`, which is used automatically whenever the aux backend or a
patch is missing (with a warning in the manifest, never an error).

## Using it in genre docs

Add `aux_patch` next to any part's instrument:

```json
"parts": {
  "bass": {
    "instrument": "synth_bass_1",      // GM fallback — always required
    "aux_patch": "acid-bass",           // used when aux is installed
    "pattern": "pulse", "gain": 1.0
  },
  "drums": { "instrument": "", "style": "four_floor", "aux_patch": "analog-kit" }
}
```

## Installing the backend

The renderer is `@auxlang/cli` in the auxlang repo (branch `cli-wasm-render`
until merged).

```sh
orpheus aux-build ~/path/to/auxlang              # builds it, writes aux/render
mkdir -p aux/patches
cp docs/examples/aux-patches/*.js aux/patches/   # starter patches
```

After updating auxlang, run `orpheus aux-build` again: `docs/MAINTENANCE.md`.

(Any other renderer works too: put an executable at `aux/render`, or set
`ORPHEUS_AUX_RENDER` to a command.) The whole `aux/` directory is gitignored
except its README, so nothing private leaks into the repo. Patches go in
`aux/patches/<name>.js`; tracked starter patches live in
`docs/examples/aux-patches/`. Check status with `orpheus list`.

## Renderer contract (for the aux side)

orpheus starts one long-lived process,

```
<render-cmd> --serve --threads <n>
```

with `ORPHEUS_AUX_PATCH_DIR` in the environment pointing at `aux/patches/`,
and talks to it in lines of JSON. The renderer first prints

```json
{"protocol": 4, "build": "<changes whenever its output might>"}
```

then answers requests for *sections* of stems, in any order, up to `n` at a
time:

```json
{"id": 7, "job": "/abs/job.json", "start": 441000, "frames": 441440,
 "preroll": 220500, "out": "/abs/section.f32"}
```

`start` and `frames` are the stretch of the stem to write to `out`, as raw
interleaved little-endian f32 stereo. A section must not need the ones before
it: start `preroll` frames early with fresh voices and the clock set to that
moment. Reply with `{"id": 7}`, or `{"id": 7, "error": "..."}`. EOF on stdin
means exit.

For `{"id": 8, "describe": "<patch>"}`, reply with the patch's knobs, and for a
kit the GM percussion keys it plays (else `null`):

```json
{"id": 8, "keys": null, "params": [
  {"name": "harshness", "label": "harshness", "default": 0, "min": 0, "max": 1, "moves": true}]}
```

A job may have `"params": {"harshness": 0.4}`: the knobs that were turned. And
`"curves": {"brightness": [[0, 60], [441000, 110]]}`: those that move, as points of
[frame, value] with straight lines between them. `"moves": false` in the description
is for a knob that cannot do that.

`job.json`:

```json
{
  "format": "orpheus-aux-stem",
  "version": 1,
  "sample_rate": 44100,
  "bpm": 117.33,
  "duration_seconds": 90.0,
  "tail_seconds": 4.0,
  "patch": "acid-bass",
  "is_drums": false,
  "notes": [
    {"start": 0.0, "dur": 0.45, "pitch": 45, "vel": 0.72}
  ]
}
```

- `notes[].start` / `dur` are in **beats** (quarter notes) at `bpm`,
  sorted by start. Swing/humanization is already baked into the values.
- `pitch` is a MIDI note number. For `is_drums: true` stems, pitches are
  **GM percussion keys** (36 kick, 38 snare, 42 closed hat, 46 open hat,
  39 clap, 51 ride, 49 crash, 70 shaker, ...); a drum patch maps them to
  its own voices and may ignore unknown keys.
- `vel` is 0..1. Patches should treat it as both level and, where it
  fits the sound, timbre (filter opening etc.).
- The patch is plain auxlang source with extra bindings in scope: `param` and
  `rings` (below), `job` (the parsed job), `notes` (the note list as a pattern — poly
  lanes, exact micro-timing, a `vel` record field) and `notesWhere(fn)`
  (a sub-pattern of matching notes, e.g. one GM drum key). A melodic
  stem patch:

  ```js
  tempo(job.bpm)
  const s = seq(notes)
  s.saw().lpf(90, 0.25)
    .mul(s.gate.adsr(0.004, 0.08, 0.6, 0.15)).mul(s.vel)
    .gain(0.5).out()
  ```

  See `docs/examples/aux-patches/` for working bass/lead/drum-kit
  patches, and the CLI's own README (`apps/cli` in the auxlang repo).

### Hard requirements

1. **Determinism**: the same request, patch and build give the same bytes,
   whatever was rendered before. No `Math.random()` without a seed derived
   from the job, no time/date, no realtime capture.
2. **Headless**: no UI modules (`knob`, `slider`, `scope`, `xy`,
   `button`, `toggle`) on the render path, constants instead.
3. **Honest `build`**: it is part of the cache key. If it stays the same
   after a change in sound, orpheus keeps playing the old one.

### Knobs

A patch says what can be turned on it, where it uses it:

```js
s.saw().lpf(param("brightness", 92, 62, 125), 0.3)   // name, default, min, max
```

In the patch that is just a number, and any arithmetic with it will do. It can still
be automated: the renderer evaluates the patch at a few settings to see which
constants the knob controls, and moves those while it plays. That fails only for a
knob that changes how the patch is built (`for (let i = 0; i < param("voices", ...)`);
and a value that a voice reads when it is struck, such as a kick's length, changes with
the next hit. The studio builds the patch's panel from
these calls, and docs set them under the part's `synth`. Shared names help
(`harshness`, `brightness`, `attack`, `echo`), and are also how the studio finds
knobs that make a picture together:

| Names | Shown as |
|---|---|
| `brightness` (semitones) and `resonance` | a filter curve over the live spectrum |
| `attack`, `decay`, `sustain`, `release` | an envelope |
| `echo` and `echo_repeats` | the echoes |
| `harshness` and `metal` | an FM wave |
| `<drum>_length`, with any of `_pitch`, `_punch`, `_noise`, `_click`, `_harshness` | that drum's hit |
| two or more `<drum>_level` | the kit's faders |
| `harshness` 0..1 by itself | the bend of `shape()` |

Any other knob is a plain one. The default should be the
sound you want: it is also what the loudness match is measured with.

### Writing patches that cut well

Sections join between notes with a 10 ms crossfade. Envelopes, `seq`, `tempo`
and functions of time line up across the cut. What runs freely does not: a
slow LFO made from an oscillator starts over in each section (use a function
of time instead). A patch that keeps sounding for more than about 4 s after a
note, such as an echo with much feedback, must say so with `rings(seconds)`,
or its tail is cut short.

After a rest, rendering starts at the next note, not in the silence before it. So a
patch must only sound because of its notes: a drone or hiss that goes on by itself would
come and go. (A song's `skip_aux_silence` toggle turns this off.)

## What orpheus still does for aux stems

Per-stem reverb (`reverb` on the part), stem gain, the sidechain
pump, textures, master fx chain, loudness and exact-duration trimming
all apply identically to both backends — a patch should produce a
reasonably dry, healthy-level signal and let orpheus do the mix.

**Level matching.** An aux stem's absolute level is not trusted: orpheus
also renders the stem's busiest section with the part's GM fallback and
scales the aux stem to the same *active* loudness (RMS over the half-second
windows where the part is playing). So a part's `gain` means the
same thing on both backends, a genre mixes identically with or without
aux, and a hot or quiet patch can't bury the rest of the arrangement.
Patch-internal balance (e.g. kick vs hats inside a kit) is still the
patch's job. Without this, patches rendered ~15-25 dB hotter than GM
stems and dominated every mix.
