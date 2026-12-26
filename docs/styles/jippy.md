# your best friend jippy: orpheus styleguide

Genre docs, all played on the crate (docs/AUTHORING.md), so they sound the same for everyone:

| | |
|---|---|
| `genres/jippy-tape.json` | the beat tapes: minor jazz and soul loops, chopped, over dusty boom bap |
| `genres/jippy-sunday.json` | the same on the bright side: major sevenths, guitar, vibes |
| `genres/jippy-knock.json` | his slowest, trap-adjacent end: 808 sub, sixteenth hats with rolls, dark chords |

## Evidence

Measured from 144 uploads, 40 hours: beat tapes 01-42, the album and singles, but not the Jazz
Hour mixes, which may have other people's music. Cut into 1980 beats where harmony and sound
change. Beyond tempo, what is below comes from those steady enough to line up on a grid: 947 for
sound, 565-616 for drums, 445 for chords.

| trait | measurement | encoded as |
|---|---|---|
| tempo | half of all beats 82-93 bpm, median 88; 16% below 80 | tape 78-94, sunday 80-96, knock 64-78 |
| backbeat | snare on 2 and 4 in 99% | `dusty_bounce`, `slow_knock` |
| kick | on 1 (97%) and 3 (68%), the sixteenth before 3 (42%), the *and* of 3 (41%), the last sixteenth (32%); about 4 a bar | the kick of `dusty_bounce`, and the `bounce` bass on it |
| hats | even eighths; sixteenths in one beat of ten, but in a third of those under 75 bpm, some with rolls | `dusty_bounce` against `slow_knock` |
| swing | eighths straight (0.51); sixteenths 0.52 in the middle, 0.57-0.65 in the looser quarter | `swing_grid` `16th`, `swing` 0.54-0.57 |
| key | all twelve about equally: samples are pitched to taste | all twelve `key.roots` |
| mode | loops divide evenly into minor and major kinds | `jippy-tape` and `jippy-sunday` |
| chords | sevenths, ninths and sus; 3 or 4 chords in a loop, many parallel (`Imaj7` to `bIIImaj7` or `bIImaj7`), roots moving by fourths and by step | two-chord progressions, and `chops`, which moves a chord to another pitch as a sampler does |
| form | a loop of two bars in most beats, of four in a quarter, then hardly any change; drums are missing in 2% of bars, mostly the first and last four | `bars_per_chord` 1, `contrast` 0.3, `energy_curve` mostly `flat`, low activations |
| width | almost mono: 1% side below 120 Hz, 3-9% above | `strip.width` 0.5-0.7 |
| sidechain | none: chords keep their level through the kick | `pump` 0 (0.1 for knock) |
| spectrum | widest at 60-125 Hz, then down 2-3 dB an octave to 4 kHz, little above 10 | the master's `eq`, `lowpass_hz` 11-13 kHz |
| drums | kick 60-125 Hz, down 12 dB in 70 ms; snare full from 200 Hz to 3 kHz, dull above 5 | `dusty_kit` was tuned to this |

Six cues of each, at `energy` 0.5-0.9 and measured the same way, are within 5 dB of the tapes in
every third of an octave from 50 Hz to 13 kHz, and mostly within 2 (knock against the beats below
76 bpm). So the balance is right. Whether it feels right, only ears can say.

**What this cannot do.** His beats are other people's records, chopped. Orpheus has no records,
so what is encoded is how they are cut (`chords.pattern` `chops`), what they tend to be
(`soul_stab`, `dusty_rhodes`, `vinyl_strings`, `breath_flute`) and that someone sings in them:
the part `chop` plays `vox_chop`, syllables that get faster with their pitch. There are no words.

## FL Studio

His drums could well come from FL Studio, so 3439 of the 3677 drum samples of an FL Studio 21
install were looked for in 150 of the beats, by their waveform, and 315 hats, snares and
percussions also up to five semitones up and down. **None was found.** The same search does find them when they are
mixed into one of his beats and encoded as he uploads them (128 kbit/s mp3). So he does not play that
version's stock drums as they are; they may be older ones, layered, or heavily processed, none of
which this would notice. Nor would it notice presets, such as FL Keys. The kits here go by the
measurements above, not by any of FL's samples.

To hear the genres with sounds of your own FL Studio (docs/FL.md, which has something on the
license too), put this in a cue's `overrides`:

```json
{"parts": {"chords": {"fl_sound": "rhodes"}, "bass": {"fl_sound": "acoustic_bass"},
           "drums": {"fl_sound": "hq_jazz_kit"}}}
```

or for `jippy-knock` `"drums": {"fl_sound": "808_kit"}` and `"chords": {"fl_sound": "electric"}`.
The genres do not name them themselves: a video should not depend on, or be bound by, what
happens to be installed.

## Using them

- Explaining, reflecting, getting on with it: `jippy-tape`. Payoffs, humour, thanks: `jippy-sunday`.
  Something is off, or it is 3 am: `jippy-knock`, where `tension` above 0.5 is phrygian.
- `energy`, moment to moment (the cue's times the section's): chords are always there, the bass
  comes in at about 0.2, drums at 0.3, the sung chops at 0.4, a lead at 0.6. For a beat without a
  tune on top, stay below 0.6; for the loop alone, 0.15.
- Another beat of the same kind: another `seed`. Loops, kits, cuts and leads are lists of options.
- More of a sample, less of a band: `chords.instrument` `soul_stab`, `chop.gain` up, `melody` off.
- More tape: `fx.master.wow_flutter` 0.25, `lowpass_hz` 8000.
