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
stems.py                 each stem in sections of about 6 s, cut where the
                         fewest notes sound: libfluidsynth (synth.py), or
                         the aux renderer (backends.py) plus a loudness trim
stems.Track              each stem after its own effects (equalizer, drive,
                         cuts, stereo, reverb), in pieces of 6 s
takes.py                 the song in blocks (2 s), each mixed from the tracks
                         around it by the native kernel: gains, sidechain pump, texture, saturation,
                         wow/flutter, highpass, lowpass, glue reverb, compand
scheduler.py             what to render next
kernel.export            loudness gain, limiter -> 24-bit WAV
exports.py               the same song again, a WAV per part
```

## Sections

A song is as long as its `duration`, and its sections share that out: `sections` in the spec,
or those of its form (`schema.FORMS`). `clock.plan_clock` gives each its bars. Every border
is rounded to a phrase by itself (`lay_out`), so moving one moves no other. With the
`exact_sections` toggle a border is at exactly its share of the seconds, and the tempo
of each section bends until whole bars fit (`_exact`); to the rest of the engine that is
an automated tempo.

**Making a section longer must not change the music around it.** So what is random in a bar
comes from a stream of its own, named after the section and the bar's number in it
(`Ctx.stream`), never from one that runs through the song; and nothing, such as
voice leading, is carried over a border. What does change is the end of a section: its last
bar has the drum fill, and its last chords are the end of the progression.

**Ripples** change one section by whole bars and move all after it along. For that the tempo
is held (`tempo.bpm`), each section says its `bars`, and `duration` follows. These
count only while they add up (`plan_clock`): set the length by hand, and it is shares again. In
exact mode the held tempo and the shares are enough. What must stay as it is may not
know where in the song it is, nor how long another section is: patterns count from the start of
their section, a motif takes its chords from its own section (`chord_in`), and stems are cut
anew from the start of each (`marks` in stems.py), so that a synth starts at the same place in its
notes, and is measured on the same ones. A section that was trimmed also keeps what it was
`written` for; with the `plain_trims` toggle it is composed for that many bars and cut off.

The same goes for inserting and removing them: a stream is named by the section's `id`, or
its type and number (`schema.section_ids`), and whoever changes the list writes the ids down
first (`schema.identified`, and in `form.js`). Its chords and motif go by its type, not by
the letter it is shown with.

A section can have other settings for a part (`schema.SECTION_PART`). The composer asks for
those by the bar (`Ctx.part`, `Ctx.choice`), and volume becomes a curve. Another *sound*
makes another stem, `melody-flute`, which has only the notes of the sections that want it and
goes through the same strip and effects on a track of its own. `Stem.part` says whose it is.
An effect that listens to a part hears only its usual sound.

Parts beyond the usual six (`schema.added`) are complete parts of the spec with a `role`, which
is what decides how they are written, drawn and pumped; their name is for their settings and
random streams. So ask for `schema.played(spec)` and `schema.role(spec, name)`, not for a
list of names. They are off by default, and a section turns one on with its `parts`.

In the page, `web/form.js` has the edges, names and panel. A section's settings are at
`sections.<i>.<name>`, which `store` folds into the list. Dragging an edge also moves the
points of drawn automation with the music; code can follow it by what `now` tells
(`composer.outline`).

## Rendering in any order

Everything between the notes and the WAV is cut into pieces that need nothing
but a few seconds of lead-in, so they render in parallel and in any order.
Workers have no queue: a free one asks the current take for the block it
wants most, which is the nearest unfinished one to the playhead, `forward`
ahead for every `back` behind, and starts on whatever that block still needs.
While any block of a loop is missing, only the loop is worked on.

**A piece must never depend on when it was rendered, or on the rest of the
song.** That is what keeps the result byte-identical whatever the playhead
did. So anything that used to need the whole song is replaced:

| Needs the whole song | Instead |
|---|---|
| normalizing to the target loudness | one gain, applied on playback and export; estimated until all blocks are measured |
| scaling down by the peak | two bits of headroom between effects, then a limiter |
| matching an aux stem's loudness | measured on its busiest section only |
| texture level relative to the music | the music's level, judged from the notes and one section per stem |
| filter, reverb and compressor memory | lead-in per block, as long as its reverbs ring (`Take._lead`): blocks of any length agree to -180 dB |
| an oscillator's phase | cuts between notes, and 10 ms crossfades |

The studio's player (`web/player.js`) schedules blocks on the audio clock and
applies the same gain and limiter as `export` in `native/src/block.rs`; keep
the two in step.

Aux sections also skip the silence before their first note (`AuxStem._first_heard`), which
depends only on the notes. It does move where oscillators start, so there is a toggle for it.

## Toggles

Switches for how the engine works, which hardly any song should need: `schema.TOGGLES`
has their defaults, a cue's `toggles` those that were set (`{"skip_aux_silence": false}`), and
the studio a folded list of them in the side panel. They go through drafts, undo
and *Save to doc* like other settings, and agents can `change` them as `toggles.<name>`. A
song without them gets the defaults when it is loaded; its doc is only written to on
save. Authors are told to leave them alone (docs/AUTHORING.md), and genres cannot set them.

One that changes the sound must be in the cache key of what it changes.

## Automation

`automation.py` turns each automated knob into a `Curve`: its value every 10 ms, from
points and easings or from the JavaScript `f(t, now)` that `curve-runner.js` runs. From there
on nobody needs to know which it was, and a setting is a number or a `Curve`:

- the composer asks for settings at a bar (`Ctx.at`), so notes come out as if the knobs
  stood there at that moment; `composer/clock.py` works out a moving tempo first;
- soundfonts get new generator values every 128 frames, aux patches every 32;
- the kernel gets the points around the piece it is making (`native/src/curve.rs`).

A curve counts from the start of the song and a piece never sees where it was cut, so
rendering in any order still holds. The doc keeps the knob's own value: muting an
automation is leaving it out.

`desk.knobs()` is the list of what can be automated: whatever has a knob in the studio.

Code comes with docs, and docs travel, so it gets nothing but the language: a bare `vm`
context, in a node process without permissions or environment. Keep both, since `vm` by
itself is not a wall.

In the page, `store.get(path)` is where a setting is at the playhead and
`store.rest(path)` what it is set to; setting an automated one puts a point on its
curve. Every knob and picture goes through these two, so none has to know about
automation.

## Effects

A part's `chain` runs inside the track's own pass of the kernel, between the strip's
equalizer and its stereo controls: no files of its own, only arithmetic.
`src/orpheus/effects.py` is the table of effects (settings, how far each one hears back and
ahead); `native/src/effects/` is what they do; `web/effects.js` is what they look like.

- **A piece must fit its neighbours.** The kernel gets the sound from the frame that
  `Track._reach` works out by asking each effect, last to first, what it needs
  (`Ready.back`, `Ready.on`). Followers and filters need until they have settled, echoes
  as long as they ring, slices and the pitch shifter their grid's last line. Rhythms count
  from the start of the song.
- **Levels are relative**: inside a chain 1.0 is the track's usual RMS, measured on its
  busiest section. Effects that listen to another part (`auto_duck`, `vocoder`) hear it dry,
  or two of them could wait for each other.
- **Fast** means eight at a time (`math.rs` for decibels, sines and curves), nothing worked
  out per sample that moves slowly, and no lookups. `orpheus-dsp profile fx=...` times an
  effect on ten seconds of sound. Benchmark whole songs in memory (`build` on a tmpfs): on
  disk one measures the disk.

After changing one, check it from both ends: `cargo test`, and that a track in pieces of 6 s
is the same as in one piece, with its knobs at rest and moving.

## Stems

`exports.py` writes each part of a finished song to its own WAV, for the studio
(`POST /api/stems`) and for `orpheus render --stems`. **Their sum is the song**, to 24-bit
rounding, and a change to the master must keep it so (`block::stems`):

- what treats a sum like each of its parts (filters, reverb, wow, fades) runs on each part;
- what depends on the whole (saturation, compressor, limiter) comes down to a gain per
  sample. It is worked out from the mix, and every part gets it.

They are mixed straight into the WAVs, 10 s at a time, from the tracks in the cache; only
those pass through the scheduler, after whatever is being listened to.

## Instruments

A part's `instrument` is a name (`instruments.py`): of General MIDI, played from the song's
soundfont, or of the crate (`crate/`), orpheus's own sounds. Those are synthesized in numpy,
each into a soundfont of its own the first time it is played (`build/crate/<version>/`), and
from there on they are like any other: the same knobs, cuts and cache. `soundfont.py` writes
SF2. **No recordings go into the crate**: the code that makes a sound is the proof that it is
free to use. New ones are levelled like the rest of their kind (`db` in `tones.py`), so that
a part's `gain` means the same on all.

Sounds of FL Studio (`fl.py`, `fl_import.py`, docs/FL.md) are optional, like aux patches: a part's
`fl_sound` plays before its `instrument`, and not at all where it was not imported. Which it is
gets decided in `takes._played_by`. An aux stem is always levelled by the `instrument`, or a
song would change with what else is installed.

## Determinism

- `rng.stream(*labels)` hashes label paths (video seed, cue id, cue seed,
  stream name) into independent `random.Random` streams: melody, drums,
  harmony, etc. never share state, so re-rolling one leaves the rest
  untouched, and mix dials never affect notes.
- Textures use seeded `numpy` PCG64 streams.
- fluidsynth is deterministic only for a *fresh* synth: a reused one, even
  after a reset, rounds differently. Every section gets a new one, sharing
  the loaded soundfont.
- The kernel's reverb, filters and compressor are ports of sox's, and
  `cargo test` in `native/` checks them bit for bit against hashes of real
  sox output.

## Performance

Python decides what to render and never touches a sample. The aux renderer
stays running and fluidsynth's soundfont stays loaded, because starting either
costs more than rendering a section.

When benchmarking, look at a session, not a render: the disk only falls behind
after about 8 GB, and different seeds stress different parts. And write to
fresh paths: ext4 flushes a *replaced* file to disk before returning.

## Caching

Content-addressed under `build/cache/`:

- `stems/<key>/`: sections, keyed on (engine version, notes, instrument and
  soundfont, or job, patch and aux build);
- `tracks/<key>/`: a stem with its own effects, keyed on (stem, strip, reverb):
  changing one part leaves the others alone;
- `blocks/<key>/`: mixed blocks, keyed on (tracks, gains, mix fx,
  texture, length), raw f32 with their energy at the end. Loudness is not in
  the key: it is only a gain;
- `textures/`: loops, keyed on (kind, seeds).

Turning a mix dial re-uses every stem; changing the melody seed re-renders
one. `cache.py` deletes what was used longest ago past `ORPHEUS_CACHE_GB`
(default 4), and `orpheus render` leaves about 1 GB of its own there, and its last cue.
`rm -rf build/cache` is always safe.

## Server

`server.py` is a stdlib ThreadingHTTPServer bound to 127.0.0.1; its docstring
lists the API. Rendering a take returns at once, and progress arrives as
server-sent events: at once for the blocks that play next, grouped for the
rest. `desk.py` describes the dials and tracks, and the page
(`web/controls.js`, `web/desk.js`) renders them generically.
`web/edits.js` keeps undo steps per song in localStorage; every
finished change passes through `store.onchange`, which is where a step is made.

Unsaved changes are on the server (`drafts.py`, in `build/drafts/`), for several work on
them: pages, and agents through `mcp.py` and `tools.py`. A draft is the page's
`store.overrides`, values by path. Everyone sends only the settings they changed, never
the whole, and hears of the rest over `/api/session`; `web/remote.js` puts the two together, and
what comes from outside is an undo step. `desk.settings()` lists what there is to
set: a new control there is within an agent's reach without further work.

The server answers only to its own page: another site's `Origin`, or another name for this
address in `Host`, gets a 403. Keep that, since agents' tools write files.
`POST /api/save` deep-merges live overrides into the cue's `overrides`
(vibe macros to cue top-level) and rewrites the video JSON.

## Extending

- New drum style: one template dict in `composer/drums.py`.
- New sound in the crate: a function and an entry in `crate/tones.py` or `crate/drums.py`, and its
  name in `crate/__init__.py`.
- New texture: one function in `textures.py` + registry entry, and its
  name in `takes.TEXTURE_KINDS`.
- New button in the page: if it does more than set something, a tool in `tools.py` too.
- New dial: one entry in `desk.py` (path must exist in schema).
- New type of section: `schema.SECTION_TYPES`; new form: `schema.FORMS`, and the `Form` menu
  in `desk.py`.
- New toggle: a default in `schema.TOGGLES`, its text in `desk.TOGGLES`, and whatever
  reads `spec["toggles"]`.
- New knob on a synth: one `param(...)` in the patch (docs/AUX.md).
- New easing: `EASES` in `automation.py` and in `web/automation.js`.
- New effect: an entry in `effects.py`, a function in `native/src/effects/`, and a picture in
  `web/effects.js`.
- New picture: for one setting, a `look` in `web/looks.js`; for several, a shape
  in `web/shapes.js` and an item naming them in `desk.py`. A setting should look
  like what it does; a plain knob is for what has no picture.
- New part behaviour: `composer/parts.py`, consume a new spec key with a
  default in `schema.GENRE_DEFAULTS`.
- Bump `paths.ENGINE_VERSION` whenever generation logic changes, so caches
  invalidate and old projects knowingly re-render.
