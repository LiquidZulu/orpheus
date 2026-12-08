# LEMMiNO: orpheus styleguide

Genre docs: `genres/lemmino-noir.json` (dark investigative score) and
`genres/lemmino-lift.json` (lydian wonder / payoff). Optional aux
patches: `lemmino-pluck`, `lemmino-sub`, `lemmino-kit`
(`docs/examples/aux-patches/`); every part keeps a GM fallback.

## Evidence

Measured from 68 reference tracks (studio releases, remixes and the
documentary scores like Cipher, Blackout, Encounters, Nocturnal, Aloft,
Siberian, Melancholy): onset-autocorrelation tempo, Krumhansl key fit +
modal template fit, band energies, 10 s loudness curves.

| trait | measurement | encoded as |
|---|---|---|
| tempo | clusters at ~60-70 and ~90-100 bpm (130-160 readings are double-time of the same grooves) | noir 66-92, lift 70-100; `half_time` drums |
| mode, dark tracks | minor / harmonic minor / phrygian (Fear, Demon, Voyage, Cipher, Parallax, Violation) | noir modes `minor, harmonic_minor, phrygian` |
| mode, bright tracks | lydian scores highest (Salvation, Accusation, Admiration, Transation, Infinity, Venusian) | lift modes `lydian, major` |
| favourite tonics | A#/Bb (by far), then D, E, A, C#, B | `key.roots` |
| low end | 40-85% of spectral energy below 120 Hz | sine `lemmino-sub` at octave 1, sustained `root` |
| top end | very little above 5 kHz (documentary scores ≈ 0-0.2%) | master lowpass 10-11 kHz, no texture noise |
| form | quiet intro (~-20 dB) → sudden ~8-10 dB drop-in → mid breakdown → return | `energy_curve: arc`, wide activation ladder |
| signature | ticking 16th-note filtered synth sequence over pads; sparse, heavily reverbed piano motifs; big roomy snare at peaks | noir `arp` 16th `up` early in the ladder (0.25); piano melody reverb 0.6; drum reverb 0.4 |

## Harmony spelling

Un-prefixed numerals are *mode-relative* in orpheus (`VII` in harmonic
minor is the leading-tone major chord; `IV` in lydian is `#IV`). So:

- noir spells borrowed chords with explicit `bIII bVI bVII`, which stay
  put across minor / harmonic minor / phrygian;
- lift uses only numerals that mean the same thing in lydian and major
  (`I II iii V vi`, never `IV`). `I-II` is the lydian signature.
- The two colours can't share a progression pool, which is why this is
  two genres and not one.

## Using them

- Investigation, exposition, menace → `lemmino-noir`; `tension` walks
  minor → harmonic minor (≥0.25) → phrygian (≥0.75).
- Reflection, the argument's resolution, outros → `lemmino-lift`;
  `tension` < 0.5 = lydian, above = plain major.
- `energy` controls arrangement: noir gains its arp at ~0.25, sub ~0.3,
  strings ~0.4, piano ~0.5, drums ~0.55 (moment-to-moment energy, i.e.
  cue energy × section curve).
- Levels/ducking under narration happen in the NLE; deliver at -15.

## Variety

Both genres list options for pads, leads, arp voice (`lemmino-pluck`
filtered saw or `lemmino-glass` FM bell), arp pattern/rate/register,
chord treatment, bass line, drum style, harmonic rhythm and form, so
cues sharing a genre differ. `contrast` 0.7-0.75 and `arc_break` give
each cue LEMMiNO's measured shape: home theme, contrasting build/peak,
a breakdown, the peak returning, home theme to close.
