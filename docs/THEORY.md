# Music theory cookbook for orpheus authors

This guide is for the LLM writing orpheus genre docs. It tells you how to
hear a reference artist/genre *analytically* and encode it in the schema
(see AUTHORING.md). Stay inside the vocabulary given here — the engine
only understands these modes, these roman-numeral spellings, and these
patterns. A theory observation the schema can't express should be
translated into the nearest expressible choice, not written in prose.

## 1. Mode = emotional base color

Pick 1-3 `key.modes`, ordered from the style's default color to its
darkest moment (cue `tension` slides along your list):

| mode | color | typical use |
|---|---|---|
| `lydian` | wide-eyed, floating, wonder | discovery, space, childlike awe |
| `major` | plain warmth, resolution | hopeful closers, sincerity |
| `mixolydian` | warm but unresolved, folky/rock | journeys, easygoing momentum |
| `dorian` | melancholy with a bright center | lofi, soul, "sad but okay" |
| `minor` | standard sadness/seriousness | most essay beds, drama |
| `melodic_minor` | sophisticated unease | noir, jazz-adjacent tension |
| `harmonic_minor` | gothic, exotic pull | dread with drama, the uncanny |
| `phrygian` | threat, claustrophobia | villains, true crime, horror |

Rule of thumb: if the reference mostly loops minor chords but feels
"chill" rather than sad, that's `dorian`. If it feels cinematic-dark,
add `harmonic_minor`. Only include `phrygian` when menace is the point.

## 2. Progressions = the style's dialect

Give 6-8 progressions that all speak the same dialect (contrasting
sections are drawn from the pool), so any seeded
choice sounds like the genre. Spelling rules (parser-enforced): UPPER =
major chord, lower = minor, prefix `b`/`#` is relative to the major
scale (`bVII` = the G chord in A-anything), suffixes `7 maj7 9 maj9 6
add9 dim dim7 m7b5 aug sus2 sus4 5`.

Dialect starters (adapt, don't copy blindly):

- **Lofi / jazz-hop**: minor 7th chords everywhere, motion by step or
  fourth. `["i7","iv7","VII7","III7"]`, `["i9","VI7","iv9","v7"]`,
  `["iv7","VII7","IIImaj7","VI7"]`. Set `extensions` 0.7-0.9.
- **Pop / hopeful**: `["I","V","vi","IV"]`, `["vi","IV","I","V"]`,
  `["I","iii7","IV","V"]`. `extensions` 0.2-0.5.
- **Epic / cinematic minor**: `["i","VI","III","VII"]`,
  `["i","iv","VI","V"]`, `["i","VII","VI","VII"]`. The V (major, from
  harmonic minor) adds drama; VII keeps it modal and modern.
- **Ambient / drone**: barely moves. `["i","i","iv","i"]`,
  `["i","VI","i","i"]`, `["Isus2","IV","Isus2","Isus2"]`. Pair with
  `bars_per_chord` 2-4.
- **Phrygian menace**: `["i","bII","i","v"]`, `["i","bII","bVII","i"]`.
- **Mixolydian road-trip**: `["I","bVII","IV","I"]`, `["I","IV","bVII","IV"]`.
- **Jazz-ish turnaround**: `["ii7","V7","Imaj7","VImaj7"]` (in a major
  mode), or minor: `["iim7b5","V7","i7","i7"]`.

Avoid: more than ~5 distinct roots per progression (sounds aimless),
mixing dialects in one pool, and progressions ending far from a chord
that can fall back to the tonic (the engine forces a tonic ending; give
it a VII, V or iv to fall from).

## 3. Harmonic rhythm = perceived pace

`bars_per_chord`: 1 = restless/jazzy, 2 = standard pop/lofi, 4 =
ambient/cinematic. This changes the feel more than tempo does. Slow
harmonic rhythm + busy drums = tension; fast harmonic rhythm + sparse
drums = sophistication.

## 4. Groove

- `swing`: 0.5 straight (electronic, orchestral, rock), 0.54-0.60 lofi
  head-nod, 0.62-0.68 full shuffle/jazz. If the hi-hats of the reference
  sound "lazy", it's at least 0.56. If instead the eighths are even and it is the
  sixteenths between them that drag, set `swing_grid` to `16th`.
- `tempo`: half-time feels halve the perceived bpm — lofi at 80 bpm
  *feels* like 40. Encode the *actual* bpm band of references.
- `drums.style` is the groove skeleton; `intensity` is how ornamented it
  is. A style whose references feel "produced" (ghost notes, extra hats)
  wants intensity 0.7+; minimalist references 0.3-0.5.

## 5. Voicing and register

- `voicing`: `close` = tight, warm, keyboard-like (lofi, pop). `open` =
  wide, orchestral, pads/strings. `shell` = sparse, jazzy, leaves room.
- Octaves: bass 1-2, pads 2-3, chords 3-4, melody 5, sparkle/arp 5-6.
  Low chords (octave 3) read as dark/heavy even in a major key.

## 6. Melody character

- `density` ≈ notes per beat of the reference's lead. Ballad 0.2-0.35,
  normal 0.4-0.6, active 0.7+.
- `rest` is how often the lead shuts up: 0.2-0.3 for a chatty,
  continuous lead, 0.4-0.6 for call-and-silence phrasing. Choose it from
  the references, not from whether a voice will be on top (the editor
  mixes music against narration in their NLE).
- `variation` low (0.2-0.3) = hypnotic, loop-like (electronic, ambient);
  high (0.5-0.7) = through-composed feel (cinematic, jazz).
- `range` small (9-12) = intimate hum; large (17-24) = expressive,
  soaring.

## 7. Instrumentation = GM translation

Map the reference timbres to the closest General MIDI names (full list:
`orpheus instruments`). Useful equivalences:

| you hear | use |
|---|---|
| Rhodes / neo-soul keys | `electric_piano_1` or `electric_piano_2` |
| felt piano / intimate piano | `acoustic_grand_piano`, low velocity, lowpass ~8000 |
| analog synth pad | `warm_pad`, `polysynth_pad`, `sweep_pad`, `halo_pad` |
| string section | `string_ensemble_1` (brighter) / `string_ensemble_2` (darker) |
| solo cello/violin line | `cello`, `violin`, `viola` |
| 808 / sub bass | `sub_808` (crate), octave 2; `synth_bass_1` or `synth_bass_2`, octave 1-2 |
| upright/fingered bass | `acoustic_bass`, `fingered_bass` |
| plucky arps | `vibraphone`, `marimba`, `kalimba`, `orchestral_harp`, `koto` |
| retro lead | `saw_lead`, `square_lead` |
| choir/voices | `choir_aahs`, `voice_oohs`, `synth_voice` |
| organ (church/rock) | `church_organ` / `rock_organ`, `drawbar_organ` |
| anything off a record: loops, chops, dusty drums | the crate (AUTHORING.md): `dusty_rhodes`, `soul_stab`, `vox_chop`, `dusty_kit` ... with `chords.pattern` `chops` |
| guitar (clean/nylon) | `clean_guitar`, `jazz_guitar`, `nylon_guitar` |

GM patches are honest about what they are — lean into arrangements and
production (fx, texture) rather than expecting a convincing distorted
guitar or breathy vocal.

## 8. Production character = fx

| you hear | encode |
|---|---|
| dusty / cassette / nostalgic | `wow_flutter` 0.2-0.4, `saturation` 0.25-0.4, `lowpass_hz` 8000-10000, `texture: vinyl` or `tape` |
| pumping / sidechained | `pump` 0.4-0.6 (electronic), 0.2-0.3 (subtle glue) |
| huge / wet / distant | master `reverb` 0.4-0.6, stem reverbs 0.4+, slow `bars_per_chord` |
| dry / close / intimate | master `reverb` ≤ 0.15, stem reverbs ≤ 0.25 |
| loud / dense / radio | `compress` 0.5-0.7, `target_rms_db` -13 to -14 |
| dynamic / breathing | `compress` 0.25-0.35, `target_rms_db` -15 to -16 |

`target_rms_db` is delivery loudness, not a mix level: the video editor
sets the music's level under narration, so don't make genres quiet to be
"background". About -15 is the house default.

## 9. Arrangement = the activation ladder

Decide the order parts enter as energy rises and encode it as
`activation` values: the always-there bed lowest (pad 0.0), the peak-only
sparkle highest (arp 0.55-0.65). A genre whose references are static
(ambient) wants a flat ladder (everything ≤ 0.3) + `energy_curve: flat`;
a build-and-release genre spreads the ladder wide + `arc` or `rise`.

## 10. What NOT to transcribe

Never copy a specific melody, hook, or riff from references — describe
the *distribution* (mode, density, range, rhythm feel) and let the
seeded engine compose. That is what keeps output copyright-clean. If a
progression is so iconic it identifies one song (not a whole genre),
replace it with a generic neighbor from the same dialect.
