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

Either:

1. Put the renderer at `aux/render` (executable) in the repo — the
   whole `aux/` directory is gitignored except its README, so private
   code never leaks into the repo; or
2. Set `ORPHEUS_AUX_RENDER="node /path/to/aux-render.mjs"` (any
   command; first token resolved on PATH).

Patches go in `aux/patches/<name>.js`. Check status with `orpheus list`.

## Renderer contract (for the aux side)

orpheus invokes:

```
<render-cmd> <job.json> <out.wav>
```

with `ORPHEUS_AUX_PATCH_DIR` in the environment pointing at
`aux/patches/`. The renderer must exit 0 and write `out.wav` as
**44100 Hz stereo PCM** (16/24/32-bit integer WAV all accepted), length
≥ `duration_seconds` (orpheus trims/fades; extra tail is fine).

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
- A natural patch shape: a module that exports
  `(notes, {bpm, isDrums}) => chain` where the adapter schedules the
  note list onto the patch's voices (auxlang's `seq`/`voices`
  machinery, or direct gate/pitch signals) and `.out()`s the result.

### Hard requirements

1. **Determinism**: identical `job.json` + patch source ⇒ bit-identical
   WAV. No `Math.random()` without a seed derived from the job, no
   time/date, no realtime capture. orpheus content-addresses stems by
   (job bytes, patch bytes), so nondeterminism breaks caching and the
   whole project's reproducibility guarantee.
2. **Headless**: no UI modules (`knob`, `slider`, `scope`, `xy`,
   `button`, `toggle`) on the render path — constants instead.
3. **Offline**: render the full duration + tail and exit; never stream.

### Versioning

If the renderer's DSP changes in a way that alters output, bump
something in the patch files (even a comment) or clear
`build/cache/stems/` — orpheus hashes only job + patch bytes, not the
renderer binary. For a renderer that changes often, include its version
in `ORPHEUS_AUX_RENDER` (e.g. a versioned path) so caches turn over.

## What orpheus still does for aux stems

Per-stem sox reverb (`reverb` on the part), stem gain, the sidechain
pump, textures, master fx chain, loudness and exact-duration trimming
all apply identically to both backends — a patch should produce a
reasonably dry, healthy-level signal and let orpheus do the mix.
