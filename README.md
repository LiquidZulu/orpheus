# orpheus

Deterministic programmatic music for video essays. Feed it a **genre
design doc** (what a style sounds like) and a **video cue sheet** (what
each section of your video needs) — both plain JSON, written by you or an
LLM — and it composes, renders and masters royalty-free music cues.
Same docs + same seeds ⇒ byte-identical audio, every time.

```
┌─────────────┐   ┌──────────────┐
│ genre docs  │   │  video doc   │   (JSON, LLM- or human-written)
│ genres/*.json│  │ videos/*.json│
└──────┬──────┘   └──────┬───────┘
       └────────┬────────┘
         seeded composer        theory → motifs → stems (MIDI)
                │
         fluidsynth (offline)   GM soundfonts → per-stem audio
                │
         fx + mixdown           native/ (Rust): reverb, pump, vinyl, master
                │
       build/<video>/<cue>.wav
```

## Setup (one-time)

Requires nix + direnv (same pattern as pompom):

```sh
cd orpheus
direnv allow     # or: nix develop
```

On entry the shell prints a menu of the available commands; type `menu`
to see it again.

That provides python+numpy, fluidsynth, cargo, ffmpeg and two General MIDI
soundfont libraries (GeneralUser GS, FluidR3 — both licensed for
commercial use). Nothing is installed globally.

## Use

```sh
orpheus list                     # what's here
orpheus render example-video     # render every cue -> build/example-video/
orpheus render example-video --cue montage
orpheus serve                    # dial-tweaking UI at http://localhost:7700
orpheus new genre my-genre       # scaffold docs
orpheus new video my-video
orpheus check videos/my-video.json
orpheus instruments              # all 128 instrument names + drum styles
```

### The studio UI (`orpheus serve`)

Pick a video + cue, turn dials (vibe, groove, harmony, instruments, mix,
color) and listen. Playback starts as soon as the part under the playhead is
rendered, usually within a second; the bar fills in as the rest follows,
outward from the playhead. Click anywhere in it to jump there, and rendering
follows. Turn a dial while it plays and the music carries on, switching over
at the same spot when the new version is ready.

**Render behind : ahead** sets how much is rendered before the playhead for
what comes after it (1 : 2 unless you change it).

The history list lets you A/B takes, and *download WAV* saves one. **Save to
doc** writes your dial changes back into the video JSON as cue `overrides`, so
renders from the CLI reproduce exactly what you heard.

### Writing docs with an LLM — start here

**Don't hand-write prompts.** orpheus generates them:

```sh
orpheus prompt genre | wl-copy    # or xclip -sel clip
orpheus prompt video | wl-copy
```

`prompt genre` emits a complete, self-contained prompt for any LLM:
instructions, the full schema reference (`docs/AUTHORING.md`) **and the
music-theory cookbook** (`docs/THEORY.md`) that teaches it to translate
"how an artist sounds" into modes, chord dialects, groove and production
values the engine understands. Paste it, add "make a genre doc for
<artist/style>", save the JSON it returns into `genres/`.

`prompt video` does the same for cue sheets and automatically embeds your
current genre catalog, so the LLM only picks from genres that exist.

Then: `orpheus check genres/<new>.json` before rendering.

### Determinism dials

- video `seed`: re-roll the whole video.
- cue `seed`: re-roll one cue (🎲 in the UI).
- Everything else re-rolls nothing: tweaking the mix never changes the
  notes, because each musical decision draws from its own named RNG
  stream.

### Optional: auxlang backend

If you have access to [auxlang](https://aux.ldlework.com) (text-based
modular synthesis), orpheus can render any stem through an aux patch
instead of GM soundfonts — real synth basses, synthesized drums, tape
fx. Drop the renderer into `aux/` (gitignored) or set
`ORPHEUS_AUX_RENDER`; genre docs opt in per-part with `aux_patch` and
fall back to their GM `instrument` for everyone else. Contract and
details: `docs/AUX.md`. **After updating auxlang: `orpheus aux-build`**
(`docs/MAINTENANCE.md`).

## Layout

```
genres/        genre design docs (the palette library)
videos/        per-video cue sheets
soundfonts/    drop extra .sf2 files here, refer to them by filename
src/orpheus/   the engine (pure python + numpy, zero pip deps)
native/        the audio kernel (Rust, zero crates); builds itself on first use
build/         rendered audio + cache (gitignored)
docs/          MAINTENANCE.md (updating things), AUTHORING.md (for LLMs),
               ARCHITECTURE.md (how it works),
               styles/ (per-artist styleguides behind genre docs)
```
