# FL Studio's sounds (optional)

If you own FL Studio, orpheus can play the drums and instruments that came with it.

**It is strictly optional, like the aux backend.** Nothing assumes it is there: every part
keeps its `instrument`, which plays wherever the sounds are missing, with a warning in the
manifest and never an error. The *crate* (docs/AUTHORING.md) has sounds of the same kind that
come with orpheus and are free of any of what follows.

## Read this first: the license

Nothing here is legal advice, and the two things Image-Line says do not quite agree.

- The manual's page on [copyright clearance](https://www.image-line.com/fl-studio-learning/fl-studio-online-manual/html/app_copyright.htm)
  says you are free to use the content that comes with FL Studio, except the demo projects and
  *Browser > Misc*, which is their content.
- The [Terms of Use](https://www.image-line.com/image-line-software-eula) (as of December 2026) say of
  the same content that it is "provided for your use only with the Software, for use as musical
  instruments and sound design elements", that it must be "significantly transformed", and that
  using it "as a sound library for any kind of (software) synthesizer, virtual instrument, sample
  library, sample-based product or other musical instrument, is prohibited". Orpheus is a software
  synthesizer. The agreement that older versions install (`System/Legal/EULA.html`; seen in 21.0) does
  not have that sentence, though it allows only a backup copy.

So whether you may play them *here* is not clear, and more likely not than the manual makes it
sound. The importer shows this and asks. To be sure, ask Image-Line, above all before you
publish something made with them. Whatever the answer:

- never pass on what is in `fl/`; git ignores it, so it does not end up in the repo;
- a trial version is for private use only.

## Using it

```sh
orpheus fl-import "~/Wine/FL Studio"     # or C:\Program Files\Image-Line\FL Studio 21, ...
orpheus list                             # says how many there are
orpheus instruments                      # and their names
```

It takes about a minute and 400 MB in `fl/`. After FL Studio was updated, run it again. To be
rid of it, delete everything in `fl/` but the README.

In the studio they are at the end of a part's *Sound* menu. In docs, beside the `instrument`:

```json
"chords": {"instrument": "dusty_rhodes", "fl_sound": "rhodes"},
"drums":  {"instrument": "knock_kit", "fl_sound": "808_kit", "style": "slow_knock"}
```

An `aux_patch` goes before an `fl_sound`, and that before the `instrument`. A section can have
its own, like the others. The knobs of a part's `synth` are those of any soundfont instrument.
A genre that others will use should sound right without it.

## What it takes, and how

Only `Data/Patches/Packs`: never the demo projects or `Misc`. The samples there are ordinary
WAV files (often Ogg Vorbis inside), WavPack and FLAC, decoded with ffmpeg.

| | |
|---|---|
| instruments | each folder of samples up the keyboard (`rhodes`, `strings_section`, `slap_bass`), and each single pad, string, choir or hit of the legacy pack, over all keys |
| kits | drums with the same first name (`808 Kick`, `808 Snare`, `808 CH` ...: `808_kit`), and each folder that is a kit, with up to three samples from soft to hard |

Which key a sample is, is measured, and which drum, read from its name. What a kit lacks comes
from the crate's `knock_kit`. All are levelled like the crate, so a part's `gain` means the same
on them, and a genre mixes alike with or without them.

**Left alone:** presets and plugins (3x Osc, Sytrus, Harmor ...), which only FL Studio itself can
play, and FLEX packs, whose format is closed. Loops and vocals, which are phrases and not
instruments.
