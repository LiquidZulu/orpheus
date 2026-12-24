# orpheus architecture

## Design goals

1. **Deterministic**: same inputs ⇒ byte-identical WAV output.
2. **LLM-authorable**: all creative input is declarative JSON with
   forgiving validation (clamping + warnings, not crashes).
3. **Dial-stable**: changing one dial changes only what it touches.
4. **Boring dependencies**: python stdlib + numpy, fluidsynth, and a Rust
   kernel with no crates — all pinned by `flake.nix`. No pip, no npm, and
   no build step to remember: the kernel compiles itself when it changes.
5. **Fast**: a dial change should be audible right away.

## Pipeline

```
schema.resolve_cue       defaults < genre < cue.overrides < live overrides,
                         then vibe macros (energy/tension/brightness)
                         computed as *scales* kept in spec["_derived"]
composer.compose         bars/bpm chosen so the piece ends exactly on the
                         cue duration; sections from energy_curve; chord
                         timeline from seeded progression choice; per-part
                         note generation
midi.midi_bytes          one type-0 SMF per stem, 480 tpb
synth.render_midi        fluidsynth -ni (offline, reverb/chorus off)
kernel.finish_stem       native: freeverb per stem; aux stems are also
                         matched to their GM fallback's loudness
textures.write_texture   numpy: seeded vinyl / tape / rain
kernel.mix               native: gains, sidechain pump, texture,
                         saturation, wow/flutter; highpass, lowpass, glue
                         reverb, compand; RMS target, soft limit,
                         exact-duration trim with reverb tail, fades
                         → 24-bit WAV
```

## Determinism

- `rng.stream(*labels)` hashes label paths (video seed, cue id, cue seed,
  stream name) into independent `random.Random` streams: melody, drums,
  harmony, etc. never share state, so re-rolling one leaves the rest
  untouched, and mix dials never affect notes.
- Textures use seeded `numpy` PCG64 streams.
- fluidsynth is deterministic for fixed inputs. So is the kernel, whatever
  the number of cores: work is cut into fixed chunks and results are
  combined in chunk order.
- The kernel's reverb, filters and compressor are ports of sox's, and
  `cargo test` in `native/` checks them bit for bit against hashes of real
  sox output.

## Performance

Python decides what to render (about 2 ms per cue) and never touches a
sample. All stems of a cue render concurrently, as do all cues of a video,
limited to one process per core (`synth.run_tool`). The kernel spreads each
mix over all cores.

To find what is slow, time the subprocesses first: for genres with aux
patches, nearly all the time is the aux renderer. When benchmarking file
output, write to a fresh path: ext4 flushes a *replaced* file to disk before
returning, which can cost more than the render.

## Caching

Content-addressed under `build/cache/`:

- stem wavs keyed on (engine version, MIDI bytes, soundfont, synth gain,
  stem reverb);
- textures, raw float32, keyed on (kind, length, seeds);
- final mixes keyed on (stem keys, mix/fx params, duration, bpm, texture).

Turning a mix dial re-uses every stem; changing the melody seed re-renders
one stem. `rm -rf build/cache` is always safe.

## Server

`server.py` is a stdlib ThreadingHTTPServer bound to 127.0.0.1. Renders
may overlap: a new one starts while an outdated one is still finishing, and
a file both need is made once (`pipeline._cached`). The dial layout is a declarative `CONTROLS`
table served to the frontend, so adding a dial = adding one dict entry.
`POST /api/save` deep-merges live overrides into the cue's `overrides`
(vibe macros to cue top-level) and rewrites the video JSON.

## Extending

- New drum style: one template dict in `composer/drums.py`.
- New texture: one function in `textures.py` + registry entry, and its
  name in `pipeline.TEXTURE_KINDS`.
- New dial: one entry in `server.CONTROLS` (path must exist in schema).
- New part behaviour: `composer/parts.py`, consume a new spec key with a
  default in `schema.GENRE_DEFAULTS`.
- Bump `paths.ENGINE_VERSION` whenever generation logic changes, so caches
  invalidate and old projects knowingly re-render.
