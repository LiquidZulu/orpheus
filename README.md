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
orpheus render example-video --stems   # also each part in a file of its own
orpheus serve                    # dial-tweaking UI at http://localhost:7700
orpheus new genre my-genre       # scaffold docs
orpheus new video my-video
orpheus check videos/my-video.json
orpheus instruments              # all 128 instrument names + drum styles
```

### The studio UI (`orpheus serve`)

Pick a video + cue and listen. Playback starts as soon as the part under the
playhead is rendered, usually within a second, and rendering spreads outward
from there. Click anywhere in the tracks to jump, or drag to loop those bars
(with Shift, exactly what you drag over); click outside the loop, or press Esc,
to end it. Space plays and pauses. Change something
while it plays and the music carries on, switching over at the same spot.

Most settings are drawn as what they do: an equalizer over the live spectrum,
envelopes, drum hits, the level at which each part joins the arrangement. Drag
their points, or turn the knobs beside them. **Press a knob and drag any way**:
the cursor hides, never runs out of screen, and comes back where it was. **Shift**
is ten times finer, Esc takes it back, a double-click returns to the doc's value,
and numbers can be typed. You hear it as you turn.

- **Tracks:** a lane of notes per part, with its volume and pan. **M** turns a part off, **S** plays it
  alone (and then *download* gives you just that part). Click its box to open it.
- **Sound:** pick a synth or an instrument and turn its knobs, such as the
  harshness of a wave or the length of a kick. Every synth brings its own. *Crate*
  instruments and kits are orpheus's own, for sample-based music: synthesized, so yours to use.
- **Channel:** equalizer (double-click adds a band, scrolling on one makes it
  narrower), volume, stereo, reverb and drive.
- **Effects:** a chain of them, in any order: compressor, limiter, ducking, delay, distortion,
  vocoder and the rest of what Audacity has, made for this. To bring a part forward, a
  *compressor* does more than the volume.
- **Pattern** (drums): what the style plays, to draw on. Drag to draw or erase.
- **Song dials** below: vibe, tempo, harmony, master.

**Automation: right-click any knob** (or a picture) to have it follow a curve over the
song. The curve gets a lane under its track: click to add points, drag them (they go to
the beat; with Shift, anywhere), right-click a line for how it gets from one point to
the next, double-click a point to remove it. Turning an automated knob puts a point at
the playhead. **M** mutes the lane, and the knob goes back to where you had set it.

Switch a lane to *code* to write the curve as a JavaScript function instead:
`f(t, { bar, section })` gets the seconds, and the beat, bar, section and more at that moment, and
returns the knob's value. What it can use is listed beside it. Going by section rather than
seconds, a curve follows along when you drag the edges of sections.

**Sections:** the song is as long as you set it, next to *song* above the tracks. Drag the
edge between two sections on the timeline to give one more of it and the other less; the
rest of the song stays as it is. An edge goes to the nearest whole phrase, or exactly where
you let go with the *Sections end exactly where put* toggle, which also brings a menu for
snapping to beats or bars (Ctrl: not). With **Shift** it is a ripple: only the section before the
edge gets longer or shorter, by whole bars, and all after it move along just as they are, with the
song's length following. The end of the song has an edge too. Right-click an edge to
insert a section there; the others keep their music. Click a section's name for its own mood,
and for what each part does in it: play or not, with another instrument, volume or pattern.
*+ add a part* there gives the song another instrument, which stays silent in all other sections
until you turn it on in them. Right-click the timeline to split or remove a section.

**Names and colours:** right-click the box of a track or lane, or open it: name, colour
and height are at the top.

**Ctrl+Z** undoes and **Ctrl+Shift+Z** (or Ctrl+Y) redoes, up to 100 steps per song. The
browser remembers them, and the server your unsaved changes, so a refresh loses nothing, and
the address (`/video/cue#track`) brings you back to where you were.

The history goes back to
an earlier take, dials included. **Save to doc** writes your changes into the
video JSON as cue `overrides`, so the CLI renders exactly what you heard, and an
LLM can go on from there: everything on the page is a line in the docs.

**Stems:** when the song is rendered, *stems…* beside the download gives you its parts as
separate files, all at once or one at a time, to go on with in other software.

- *As in the song*: put them on tracks at the same volume and they add up to exactly the
  song. Turn one down, and the rest stays as it was.
- *Without the master effects*: before the master's equalizer, filters, saturation, wow,
  reverb, compressor and limiter, to do those yourself. Volumes, each part's own effects and
  the pump are still in there.

A part that is turned off (**M**) has no stem. They are 32-bit float WAVs: a part alone can
peak above 0 dB, and in these it doesn't clip. From the command line:
`orpheus render my-video --stems`, or `--dry` for the second kind, into `<cue>-stems/`.

**Rendering**, on the left: *chunk* is the length of the pieces the song renders
in (2 s). Smaller ones play sooner after a change, but the whole song takes a
little longer; the sound is the same. *Behind : ahead* is how much is rendered
before the playhead for what comes after it.

### An LLM agent beside you

An agent such as Claude Code can do whatever you can do in the studio, on the song you have
open: "put a slow drift on the detune of the pad". You see it happen, and Ctrl+Z undoes it.
Start `orpheus serve`, then `claude` in this folder. Others: [docs/AGENTS.md](docs/AGENTS.md).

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

### Optional: the sounds of your FL Studio

If you own FL Studio, `orpheus fl-import <its folder>` makes the drums and instruments that
came with it playable here, as a part's `fl_sound`; everyone else gets the part's
`instrument`. Image-Line's terms are not clear on whether that is allowed, so read
`docs/FL.md` first. The *crate* needs none of this.

## Layout

```
genres/        genre design docs (the palette library)
videos/        per-video cue sheets
soundfonts/    drop extra .sf2 files here, refer to them by filename
src/orpheus/   the engine (pure python + numpy, zero pip deps); crate/ has its own sounds
native/        the audio kernel (Rust, zero crates); builds itself on first use
build/         rendered audio + cache (gitignored)
fl/            sounds of your own FL Studio, if you import them (gitignored)
docs/          MAINTENANCE.md (updating things), AUTHORING.md (for LLMs),
               ARCHITECTURE.md (how it works),
               styles/ (per-artist styleguides behind genre docs)
```
