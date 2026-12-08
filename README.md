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
         fx + mixdown           sox / numpy: reverb, pump, vinyl, master
                │
       build/<video>/<cue>.wav + .mp3
```

## Setup (one-time)

Requires nix + direnv (same pattern as pompom):

```sh
cd orpheus
direnv allow     # or: nix-shell
```

That provides python+numpy, fluidsynth, sox, ffmpeg and two General MIDI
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
color), hit Render (or let auto-render do it) and listen. Stems are
content-addressed and cached, so most dial changes re-render in a second
or two. The history list lets you A/B takes. **Save to doc** writes your
dial changes back into the video JSON as cue `overrides`, so renders from
the CLI reproduce exactly what you heard.

### Writing docs with an LLM

Point any LLM at `docs/AUTHORING.md`. It explains both schemas, the roman
numeral chord language, all instrument/drum-style names, and how to
translate a reference artist or a video script into docs.

### Determinism dials

- video `seed`: re-roll the whole video.
- cue `seed`: re-roll one cue (🎲 in the UI).
- Everything else re-rolls nothing: tweaking the mix never changes the
  notes, because each musical decision draws from its own named RNG
  stream.

## Layout

```
genres/        genre design docs (the palette library)
videos/        per-video cue sheets
soundfonts/    drop extra .sf2 files here, refer to them by filename
src/orpheus/   the engine (pure python + numpy, zero pip deps)
build/         rendered audio + cache (gitignored)
docs/          AUTHORING.md (for LLMs), ARCHITECTURE.md (for humans)
```
