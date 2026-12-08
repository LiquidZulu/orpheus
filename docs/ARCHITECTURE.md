# orpheus architecture

## Design goals

1. **Deterministic**: same inputs ⇒ byte-identical WAV output.
2. **LLM-authorable**: all creative input is declarative JSON with
   forgiving validation (clamping + warnings, not crashes).
3. **Dial-stable**: changing one dial changes only what it touches.
4. **Boring dependencies**: python stdlib + numpy, fluidsynth, sox,
   ffmpeg — all pinned by `shell.nix`. No pip, no npm, no build step.

## Pipeline

```
schema.resolve_cue       defaults < genre < cue.overrides < live overrides,
                         then vibe macros (energy/tension/brightness)
                         computed as *scales* kept in spec["_derived"]
composer.compose         bars/bpm chosen so the piece ends exactly on the
                         cue duration; sections from energy_curve; chord
                         timeline from seeded progression choice; per-part
                         note generation
midi.write_midi          one type-0 SMF per stem, 480 tpb
synth.render_midi        fluidsynth -ni (offline, reverb/chorus off)
synth.stem_reverb        sox freeverb per stem
pipeline mix             numpy: gains, sidechain pump, textures,
                         saturation, wow/flutter
synth.master_chain       sox: highpass, lowpass, glue reverb, compand
audio.normalize/trim     RMS target, soft limit, exact-duration trim with
                         reverb tail, fades → 24-bit WAV + bitexact MP3
```

## Determinism

- `rng.stream(*labels)` hashes label paths (video seed, cue id, cue seed,
  stream name) into independent `random.Random` streams: melody, drums,
  harmony, etc. never share state, so re-rolling one leaves the rest
  untouched, and mix dials never affect notes.
- Textures use seeded `numpy` PCG64 streams.
- fluidsynth and sox are deterministic for fixed inputs; MP3 encoding is
  passed `-fflags +bitexact`.

## Caching

Content-addressed under `build/cache/`:

- stem wavs keyed on (engine version, MIDI bytes, soundfont, synth gain,
  stem reverb);
- final mixes keyed on (stem keys, mix/fx params, duration, bpm, texture).

Turning a mix dial re-uses every stem; changing the melody seed re-renders
one stem. `rm -rf build/cache` is always safe.

## Server

`server.py` is a stdlib ThreadingHTTPServer bound to 127.0.0.1. Renders
are serialized behind a lock. The dial layout is a declarative `CONTROLS`
table served to the frontend, so adding a dial = adding one dict entry.
`POST /api/save` deep-merges live overrides into the cue's `overrides`
(vibe macros to cue top-level) and rewrites the video JSON.

## Extending

- New drum style: one template dict in `composer/drums.py`.
- New texture: one function in `textures.py` + registry entry.
- New dial: one entry in `server.CONTROLS` (path must exist in schema).
- New part behaviour: `composer/parts.py`, consume a new spec key with a
  default in `schema.GENRE_DEFAULTS`.
- Bump `paths.ENGINE_VERSION` whenever generation logic changes, so caches
  invalidate and old projects knowingly re-render.
