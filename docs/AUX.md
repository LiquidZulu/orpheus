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

The renderer is `@auxlang/cli` in the auxlang repo (branch
`headless-render-cli` until merged). Wire it up:

```sh
# in the auxlang repo
npx pnpm install && npx pnpm --filter @auxlang/cli build

# in this repo
mkdir -p aux/patches
cat > aux/render <<'EOF'
#!/usr/bin/env bash
exec node /path/to/auxlang/apps/cli/bin/aux-render.js "$@"
EOF
chmod +x aux/render
cp docs/examples/aux-patches/*.js aux/patches/   # starter patches
```

(Equivalently, set `ORPHEUS_AUX_RENDER="node /path/to/aux-render.js"`
instead of creating `aux/render`.) The whole `aux/` directory is
gitignored except its README, so nothing private leaks into the repo.
Patches go in `aux/patches/<name>.js`; tracked starter patches live in
`docs/examples/aux-patches/` (a filtered-saw bass, a tape-echo lead,
and a synthesized GM-key drum kit). Check status with `orpheus list`.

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
- The patch is plain auxlang source with three extra bindings in scope:
  `job` (the parsed job), `notes` (the note list as a pattern — poly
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

1. **Determinism**: identical `job.json` + patch source ⇒ bit-identical
   WAV. No `Math.random()` without a seed derived from the job, no
   time/date, no realtime capture. orpheus content-addresses stems by
   (job bytes, patch bytes), so nondeterminism breaks caching and the
   whole project's reproducibility guarantee.
2. **Headless**: no UI modules (`knob`, `slider`, `scope`, `xy`,
   `button`, `toggle`) on the render path — constants instead.
3. **Offline**: render the full duration + tail and exit; never stream.

Several stems render at once, so the renderer must also tolerate concurrent
invocations; each gets its own job and output path.

### Versioning

If the renderer's DSP changes in a way that alters output, bump
something in the patch files (even a comment) or clear
`build/cache/stems/` — orpheus hashes only job + patch bytes, not the
renderer binary. For a renderer that changes often, include its version
in `ORPHEUS_AUX_RENDER` (e.g. a versioned path) so caches turn over.

## What orpheus still does for aux stems

Per-stem reverb (`reverb` on the part), stem gain, the sidechain
pump, textures, master fx chain, loudness and exact-duration trimming
all apply identically to both backends — a patch should produce a
reasonably dry, healthy-level signal and let orpheus do the mix.

**Level matching.** An aux stem's absolute level is not trusted: orpheus
also renders the part's GM fallback (cached) and scales the aux stem to
the same *active* loudness (RMS over the half-second windows where the
part is playing, peak-limited to -1 dBFS). So a part's `gain` means the
same thing on both backends, a genre mixes identically with or without
aux, and a hot or quiet patch can't bury the rest of the arrangement.
Patch-internal balance (e.g. kick vs hats inside a kit) is still the
patch's job. Without this, patches rendered ~15-25 dB hotter than GM
stems and dominated every mix.
