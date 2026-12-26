# Authoring orpheus documents

> **If you are an LLM writing a genre doc:** this file defines *what the
> schema accepts*; its companion `docs/THEORY.md` defines *how to choose
> well* (mode colors, progression dialects, groove, production mapping).
> Read both. Humans: never assemble these by hand — `orpheus prompt
> genre` / `orpheus prompt video` prints a complete paste-ready prompt
> with both guides embedded.

This guide is written for an LLM (or a human) producing orpheus input
documents. There are two document types, both plain JSON:

1. **Genre doc** (`genres/<name>.json`) — a reusable sound palette
   describing *how a style sounds*: instruments, tempo range, chord
   progressions, drum style, effects. Written once per genre/artist by
   analysing reference tracks.
2. **Video doc** (`videos/<name>.json`) — a cue sheet for one video:
   which genre each music cue uses, how long it runs, and its vibe.
   Written from the video's script/edit.

Everything is deterministic: the same documents and seeds always produce
byte-identical audio. To get a different take of a cue, change its `seed`.

Workflow:

```
orpheus new genre <name>     # scaffold a genre doc
orpheus new video <name>     # scaffold a video doc
orpheus check genres/x.json videos/y.json   # validate before rendering
orpheus render <video-name>  # render all cues to build/<video>/
orpheus serve                # human tweaks dials at http://localhost:7700
```

Unknown or out-of-range values are clamped with warnings, not errors, but
run `orpheus check` and fix warnings.

---

## Video doc schema

```json
{
  "orpheus": 1,
  "title": "my-video",
  "seed": "any-string",
  "cues": [
    {
      "id": "cold-open",
      "genre": "night-tension",
      "duration": 75,
      "energy": 0.35,
      "tension": 0.7,
      "brightness": 0.3,
      "seed": "",
      "notes": "free text for humans; ignored by the engine",
      "overrides": {}
    }
  ]
}
```

- `seed` (video level): changing it re-rolls every cue.
- `id`: unique per video. Output file becomes `build/<title>/<id>.wav`.
- `genre`: a file name from `genres/` (without `.json`).
- `duration`: seconds. The engine bends tempo slightly so the piece ends
  *exactly* on this length with a musical resolution when possible.
- Vibe macros, all 0..1 — this is the main interface, prefer these over
  overrides:
  - `energy`: calm bed → full arrangement. Controls tempo placement in
    the genre's range, which parts play, note density, drum busyness.
  - `tension`: relaxed → dark/unsettled. Picks darker modes from the
    genre's list and adds chromatic movement.
  - `brightness`: muffled/warm → open/airy. Scales the master lowpass.
- `seed` (cue level): re-roll just this cue.
- `toggles`: not for authors. Don't write it, and leave it as it is if a cue has one.
- `overrides`: a partial genre doc, deep-merged over the genre. Use
  sparingly — e.g. `{"parts": {"drums": {"style": "half_time"}}}`.

Guidance when converting a script into cues: one cue per emotional
section of the essay; set `energy` by how much the *music* should be
doing there (sparse reflection ≈ 0.3, steady momentum ≈ 0.5, montages and
payoffs ≥ 0.7); use `tension` to track the argument's stakes, not loudness.

**Mixing against narration is not orpheus's job.** The editor sets the
music's level and ducks it under the voice in their NLE. Don't lower
`energy`, thin the arrangement or drop `target_rms_db` because a section
is narrated — deliver the music the section calls for, at full level.

---

## Genre doc schema

All keys optional — omitted ones take the defaults shown here. Only
describe what defines the style.

```json
{
  "orpheus": 1,
  "name": "my-genre",
  "description": "one line",
  "soundfont": "generaluser",
  "tempo": {"min": 72, "max": 96},
  "swing": 0.5,
  "swing_grid": "8th",
  "key": {"roots": ["C"], "modes": ["minor"]},
  "energy_curve": "arc",
  "harmony": {
    "progressions": [["i7", "VI", "III", "VII"]],
    "bars_per_chord": 2,
    "extensions": 0.5,
    "voicing": "close"
  },
  "parts": { ... },
  "fx": {"master": { ... }},
  "mix": {"master_gain": 0.9, "target_rms_db": -17.0}
}
```

### Top level

| key | meaning |
|---|---|
| `soundfont` | `"generaluser"` (default, balanced GM set), `"fluid"` (FluidR3, brighter), or a name of any `.sf2` dropped into `soundfonts/` |
| `tempo` | bpm range; the cue's `energy` picks a point inside it |
| `swing` | 0.5 = straight, 0.58 = lazy hip-hop, 0.66 = full triplet shuffle (max 0.75) |
| `swing_grid` | `"8th"` (default): off-beat eighths come late, as in jazz and lofi. `"16th"`: every second sixteenth does, as on an MPC: boom bap, trap, anything with busy hats. 0.54-0.58 is a nod, 0.6+ a stumble |
| `key.roots` | note names the engine may choose from: `C C# Db D ... B` |
| `key.modes` | from: `major ionian minor aeolian dorian phrygian lydian mixolydian harmonic_minor melodic_minor`. Cue `tension` picks darker ones from this list |
| `energy_curve` | `arc` (intro→build→peak→outro), `arc_break` (arc with a mid-piece breakdown and a returning peak: the electronic-score shape), `flat`, `rise`, `fall` |

### Sections: when a form isn't enough

`energy_curve` gives a song its sections. A cue that has to follow the script more
closely can have its own instead, in its `overrides`:

```json
"sections": [
  {"type": "intro", "share": 1},
  {"type": "build", "share": 3},
  {"type": "break", "share": 1, "energy": 0.2, "tension": 0.9, "brightness": 0.1},
  {"type": "peak", "share": 3}
]
```

- `type`: `intro`, `build`, `rise`, `peak`, `break`, `body`, `ease`, `calm`, `outro` or
  `custom`. It
  says how much of the cue's energy the section plays with (`peak` all, `break` half), and
  sections of the same type share their chords and motif, like a chorus. A `custom` one plays
  with all of it, and may have a `name`, which then counts instead of the type.
- `share`: how much of the cue it lasts, against the others. They always fill `duration`.
  Edges go to the nearest whole 4 bars (8 to 15 s, depending on tempo), so don't plan
  sections shorter than that.
- `energy`, `tension`, `brightness` (0..1): a mood of its own. Left out, it follows the cue's.
- `parts`: what is different about a part here, such as
  `{"melody": {"instrument": "flute", "octave": 6}, "drums": {"enabled": false}}`. It takes
  `enabled` (true: plays whatever the energy; false: silent), `instrument`, `fl_sound` or `aux_patch`,
  `gain`, `octave`, `pattern` (chords, bass, arp) and `style` (drums). What isn't there is as
  in the song. A part that is off in the song can play in one section this way.
- Instruments beyond the six parts: add a part to the cue's `parts`, under any name (a-z, 0-9,
  `_`), with a `role` that says what it plays, one of `pad`, `chords`, `bass`, `arp`, `melody`,
  `drums`, and settings like that part has. It is off unless a section turns it on (or it has
  `"enabled": true`), and writes its own notes to the song's chords:

  ```json
  "parts": {"flute": {"role": "melody", "instrument": "flute"}},
  "sections": [{"type": "intro", "share": 1},
               {"type": "peak", "share": 3, "parts": {"flute": {"enabled": true}}}]
  ```
- `id`, `bars`, `written`, and the cue's `tempo.bpm`: the studio writes these, when someone
  edits by ear. The music goes by them, so leave them as they are.

Sections win over `energy_curve`. Leave them out unless the script asks for them.

### Harmony

- `progressions`: a pool of roman-numeral progressions; one is picked per
  cue (seeded). Lower case = minor chord, upper = major, prefix `b`/`#`
  borrows roots, suffixes: `7 maj7 9 maj9 6 add9 dim dim7 m7b5 aug sus2
  sus4 5`. Examples: `["i7","iv7","VII7","III7"]`, `["I","V","vi","IV"]`,
  `["i","i","bII","i"]`.
- `bars_per_chord`: 1-4. Slower harmonic rhythm = calmer.
- `extensions` 0..1: chance of adding 7ths to plain triads.
- `voicing`: `close`, `open` (spread), `shell` (sparse jazz).
- `contrast` 0..1 (default 0.6): song form. One progression from the
  pool is the home material (A: first section, intro, outro); each other
  section *name* gets a different progression from the pool (B, C, …)
  with this probability, and repeated names share theirs (two `peak`s =
  a returning chorus). Long sections also play AABA phrases (a rotated
  variant on the third phrase), and one with no room for all of its chords at the end plays
  the last of them. The melody writes a fresh motif for each
  contrasting letter and the arp re-chooses its look per section. 0 = one
  loop for the whole cue (hypnotic); 0.7+ = clearly sectional. Because
  contrast draws from the pool, give 6-8 progressions, all in one dialect.
- The final chord of every cue is forced to the tonic so cues resolve.

### Option lists: variety between cues

Any part setting (`instrument`, `aux_patch`, `pattern`, `style`, `rate`,
`octave`, `density`, `motif_bars`, …) and the top-level `energy_curve`,
`soundfont`, `harmony.voicing` and `harmony.bars_per_chord` may be a
**list of options** instead of a single value. Each cue picks one
(seeded by the video seed, cue id and cue seed), so several cues using
the same genre come out with different pads, leads, arp voices, grooves
and forms, reproducibly. Repeat an option to weight it:
`"instrument": ["acoustic_grand_piano", "acoustic_grand_piano", "celesta"]`.
Only list options that all belong to the style. A cue's `overrides`
(or a studio dial) replaces the list with a fixed value.

### Parts

Seven stems: `chords`, `pad`, `bass`, `melody`, `arp`, `drums`,
`texture`. Common keys on each (except texture):

| key | meaning |
|---|---|
| `enabled` | hard on/off |
| `instrument` | General MIDI name — run `orpheus instruments` for all 128 (e.g. `electric_piano_1`, `string_ensemble_1`, `synth_bass_1`, `saw_lead`, `cello`, `orchestral_harp`), or one of the *crate*, below. For `drums`: a kit of the crate, or `""` for the soundfont's |
| `aux_patch` | *optional*: name of an auxlang patch (`aux/patches/<name>.js`) used instead of the GM instrument when the optional aux backend is installed (docs/AUX.md). Always set a sensible GM `instrument` too — it is the universal fallback. Omit this key unless the user says aux patches exist |
| `fl_sound` | *optional*: a sound of the user's own FL Studio (docs/FL.md), used instead of the instrument if it was imported. Omit this key unless the user says so, or a list of them is at the end of this prompt |
| `octave` | centre octave (bass 1-2, chords 3-4, melody 5) |
| `velocity` | 1-127 base loudness into the synth |
| `gain` | 0-1.5 mix level of the stem |
| `reverb` | 0-1 per-stem reverb send |
| `activation` | 0-1: the stem only plays when the moment-to-moment energy (cue `energy` × section curve) reaches this. Low = always present, high = only at peaks. This is how arrangements build |
| `humanize` | 0-0.1 timing/velocity looseness |
| `synth` | the sound's own knobs, see below |
| `strip` | the part's channel strip, see below |
| `chain` | effects on the part, see below |

These are for sound design. Leave them out until a sound needs it: the
defaults are the sound as its maker meant it.

- `synth`, with an `aux_patch`: that patch's knobs, listed with the patches at
  the end of this prompt if any are installed, e.g.
  `"synth": {"harshness": 0.4, "brightness": 110}`. Without one, for the GM
  instrument: `brightness` -1..1, `resonance` 0..1, `attack` 0..6, `decay`
  -4..4, `release` -4..4 (each step doubles or halves the time), `vibrato`
  0..1, `detune` -1..1 (1 is a semitone up). All 0 by default.
  Knobs belong to one sound: don't combine them with a list of `aux_patch`
  options, unless every option has them with a similar range.
- `strip`: `drive` 0-1 (harshness for any sound), `low_cut_hz` 0-2000,
  `high_cut_hz` 200-20000, `pan` -1..1, `width` 0-2 (1 = as it is), and `eq`,
  up to 8 bands of `type` (`peak`, `low_shelf`, `high_shelf`), `hz`, `db` -24..24
  and `q` 0.1-12 (higher is narrower). E.g. a muffled, narrow arp that leaves
  room for the piano: `"strip": {"high_cut_hz": 1800, "width": 0.4,
  "eq": [{"type": "peak", "hz": 500, "db": -5, "q": 1}]}`.

- `chain`: up to 12 effects, in order, between the equalizer and the stereo
  controls. Name the settings that differ from the defaults; the effects are
  listed at the end of this prompt. E.g. pads that stand in front, breathing with
  the drums: `"chain": [{"type": "compressor", "makeup_db": 12},
  {"type": "auto_duck", "part": "drums", "amount_db": -8}]`. `"off": true` keeps one
  without using it. For `automation`, a setting is `parts.pad.chain.0.makeup_db`.
  Reach for it when a cue needs it: to bring a part forward, use `compressor`
  before a higher `gain`.

The **crate** has orpheus's own sounds, for music that is made of samples. They are
synthesized and free for any use, and sound the same whatever `soundfont` is:

| | |
|---|---|
| keys | `dusty_rhodes`, `tape_piano`, `tape_vibes`, `glass_bell`, `dusty_guitar` (jazz guitar, neck pickup) |
| bass | `upright_thump`, `finger_bass`, `sub_808` (a kick that rings: `octave` 2, or 1 for what only a subwoofer has) |
| chops | `vox_chop` (sung syllables from one sample, so faster when higher; another on each key), `soul_stab` (strings, horns and voices off a record), `horn_stab` |
| pads, leads | `vinyl_strings`, `vox_oohs`, `vox_aahs`, `haze_pad`, `breath_flute`, `hollow_lead` |
| kits | `dusty_kit` (a break through an old sampler), `boom_kit` (analog, long kick), `knock_kit` (tight, clean, modern) |

Part-specific keys:

- `chords.pattern`: `sustained`, `stabs` (offbeat comps), `pulse`
  (8th-note chugs), `arpeggio`, `strum`, `chops` (a loop cut up on pads: held until the next
  cut, two bars long, with passing chords; for anything sample-based).
- `bass.pattern`: `root`, `root_fifth`, `pulse` (8ths), `walk` (jazz
  quarter walk), `arp`, `bounce` (hip-hop: with the kick, two bars long, leading on to
  the next chord).
- `melody`: `density` 0-1 (notes per beat), `rest` 0-1 (chance a phrase
  slot is silence; a breathing, phrase-and-answer lead is ≈ 0.3-0.5), `motif_bars` 1-4,
  `variation` 0-1 (how much the motif mutates), `range` in semitones.
- `arp`: `rate` `8th`/`16th`, `span` semitones, `pattern`
  `up`/`down`/`updown`/`pedal` (root alternating with upper notes)/
  `skip` (leapfrogging)/`random`, `variation` 0-1 (default 0.5): per
  section the arp may switch pattern, jump an octave at peaks or drop
  one in breakdowns, take on a rhythmic gate (e.g. x.xx) and breathe at
  phrase ends. 0 = one fixed pattern throughout.
- `drums.style`: `lofi_hiphop`, `boom_bap`, `four_floor`, `half_time`,
  `downtempo`, `ambient_pulse`, `brush_jazz`, `rock_backbeat`, `none`; and two loops of two
  bars, best with `swing_grid` `16th`: `dusty_bounce` (jazz-sampled boom bap, 80-96 bpm) and
  `slow_knock` (a trap kit with hat rolls, 64-80 bpm).
  `intensity` 0-1 adds ghost notes/extra hats as it rises; `fills` 0-1
  controls phrase-end fills.
- `drums.grid`: a pattern of your own instead of a `style`. One line of 16
  steps per bar for each drum; `.` rest, `o` soft, `x` normal, `X` loud, or a
  digit 1-9; spaces are ignored. Up to 4 bars; shorter lines repeat. Write one
  when the cue needs a particular groove, else pick a style.

  ```json
  "drums": {"grid": {
    "kick":       "X... ..x. x... ....",
    "snare":      ".... X... .... X..o",
    "hat_closed": "7.5. 7.5. 7.5. 7.57"}}
  ```

  Drums: `kick kick_soft snare snare_soft clap rim hat_closed hat_pedal
  hat_open shaker tambourine ride crash tom_low tom_mid tom_high cowbell
  conga_low conga_high claves triangle_mute triangle_open`. A synthesized kit
  may lack some of them. `fills` and `activation` still apply; `intensity`
  does not.
- `texture`: `type` `none`/`vinyl`/`tape`/`rain` + `gain`. Gain is
  *relative to the music's level*: 0.2 puts the noise ~14 dB under the
  music, whatever the genre's loudness. 0.15-0.25 is tasteful; 0.4+ is a
  statement.

### fx.master

| key | range | meaning |
|---|---|---|
| `highpass_hz` | 20-400 | rumble cut |
| `lowpass_hz` | 500-20000 | overall darkness (also scaled by cue `brightness`) |
| `reverb` | 0-1 | master glue reverb |
| `compress` | 0-1 | bus compression amount |
| `saturation` | 0-1 | tape/analog harmonic warmth |
| `wow_flutter` | 0-1 | tape pitch instability (lofi!) |
| `eq` | bands | an equalizer on the whole mix, as in a part's `strip` |
| `pump` | 0-1 | sidechain-style ducking of pads/chords on each beat |

### mix

`target_rms_db` (-30..-8): delivery loudness of the rendered file. This
is *not* a mix level against narration (the editor does that in their
NLE): keep it around -15 for every genre so cues arrive at a consistent,
healthy level and cut together cleanly. Only deviate for a genre whose
character is genuinely quieter/denser (e.g. -17 for a sparse ambient
piece, -13 for a wall-of-sound one).

### Automation: settings that move

For a cue where something has to happen *over time*: a filter that opens
towards the payoff, energy that follows the script, a pad that wanders from side
to side. It goes in a cue's `overrides`, since it is about that cue's seconds.
Leave it out unless the cue calls for it; sections and `activation` already make
a song build.

```json
"overrides": {
  "automation": [
    {"knob": "parts.arp.synth.brightness", "name": "the arp opens up",
     "points": [{"at": 0, "value": 70, "ease": "smooth"},
                {"at": "1:15", "value": 118, "ease": "hold"},
                {"at": "1:30", "value": 80}]},
    {"knob": "parts.pad.strip.pan", "name": "wandering pad",
     "code": "const f = (t) => 0.6 * noise(t / 8)"}
  ]
}
```

- `knob`: the path of any numeric setting in this guide, such as `energy`,
  `tension`, `brightness`, `tempo.min`, `parts.bass.gain`,
  `parts.melody.density`, `parts.pad.strip.high_cut_hz`,
  `parts.pad.strip.eq.0.db` (the first band), `parts.arp.synth.<knob>`,
  `fx.master.reverb`, `mix.target_rms_db`. Not `duration`. One automation per knob.
- `points`: `at` is in seconds, or `"1:30"`, or `"50%"` of the cue. `value` is what
  the setting could be itself. Before the first point and after the last, the
  value holds.
- `ease` is how it gets from that point to the *next*: `linear`, `smooth` (slow at
  both ends), `ease_in` (slow start), `ease_out` (slow end), `sharp_in`, `sharp_out`
  (the same, more so), `hold` (stays, then jumps).
- `code` instead of `points`: JavaScript that defines `f(t, now)`, from seconds, and what is
  going on there, to the setting's value: see below. In scope: `min`, `max` (the knob's range), `rest` (the value set in
  the doc), `duration`, `bpm`, `beat(t)` (beats so far),
  `sections` (all of them, in order), `mix(a, b, x)`,
  `clamp(x, lo, hi)`, `noise(x, seed)` (smooth, -1..1) and `Math`. No `Math.random`,
  no `Date`: a song comes out the same every time. Good for what repeats: ducking on
  the beat, slow waves.
- `now` says where in the music that moment is. Take what is needed of it, and prefer it to
  seconds: then the curve still fits when the length or the sections change.

  ```js
  // opens over each build, stays open in the peaks
  const f = (t, { section }) =>
    section.name === "build" ? mix(rest, max, section.progress) :
    section.name === "peak" ? max : rest
  ```

  | | |
  |---|---|
  | `beat`, `bar` | so far, with fractions: `beat % 1` is 0 on every beat, `Math.floor(bar)` counts bars from 0 |
  | `progress` | 0..1 through the cue |
  | `section.name`, `.type` | `"intro"`, `"build"`, `"peak"` ...; only a custom section's name differs from its type |
  | `section.nth`, `.count` | which of that name, from 1, and how many there are |
  | `section.progress`, `.t`, `.beat`, `.bar` | 0..1 through it; seconds, beats and bars since it began |
  | `section.length`, `.bars`, `.start`, `.end`, `.index` | in seconds, but `bars`; `index` from 0 |
  | `section.energy`, `.tension`, `.brightness` | its mood, as set (automation not counted) |
  | `next`, `previous` | the sections beside it, or `null`: `next?.name === "peak"` |

  `next`, `previous` and `sections` have all of these but `progress`, `t`, `beat` and `bar`. Code for
  `tempo.*` gets them as they would be if the tempo stayed.
- `name`, `color` (`"#rrggbb"`) and `"muted": true` are for the person in the studio. A
  muted one leaves the setting where the doc has it.
- What the composer decides, it decides for a note, bar or chord at a time: `density`,
  `octave`, `swing` and the like take effect from the next one. `energy` is still
  multiplied by the section's share, so use `"energy_curve": "flat"` when the curve
  should be all there is. A section with its own energy, tension or brightness ignores the
  curve of that one. The key never moves; `tension` may change the mode from
  chord to chord.
- `tempo.min` and `tempo.max`: move both to say exactly how fast. The song still ends
  on its length.

`parts.<name>.look` (`name`, `color`, `height`) likewise only labels a track in the studio.

---

## Translating a reference artist/genre into a doc

The detailed vocabulary for this — mode emotional colors, progression
dialects per genre family, groove/production mappings — is in
`docs/THEORY.md`; use it. The short version, mapping what you hear onto
the schema:

- Tempo and whether the hats swing → `tempo`, `swing`, `drums.style`.
- The 2-4 chords that loop, as roman numerals in the song's key →
  `harmony.progressions` (give 6-8 alternatives in the same dialect; the
  form draws contrasting sections from this pool).
- Mode/colour (major? dorian? phrygian darkness?) → `key.modes`.
- Lead/chord/bass timbres → nearest GM `instrument` names.
- Production: vinyl noise → `texture`; pumping compression → `pump`;
  dull/dark master → `lowpass_hz`; roominess → reverb values.
- How arrangements build → `activation` ladder (pad lowest, arp highest)
  and `energy_curve`; how sectional the songs are → `harmony.contrast`.
- The range of timbres/grooves the artist uses across their catalog →
  option lists (see above), so a video's cues don't all sound alike.

Do not try to reproduce a specific melody or recording — the goal is the
*vibe* of a style, generated fresh and copyright-clean.
