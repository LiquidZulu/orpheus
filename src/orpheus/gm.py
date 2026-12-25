"""General MIDI instrument and percussion catalogs.

Genre docs refer to instruments by these snake_case names, so an LLM (or a
human) never needs to know raw program numbers.
"""

from __future__ import annotations

_GM_NAMES = [
    # 0-7 Piano
    "acoustic_grand_piano", "bright_acoustic_piano", "electric_grand_piano",
    "honky_tonk_piano", "electric_piano_1", "electric_piano_2",
    "harpsichord", "clavinet",
    # 8-15 Chromatic Percussion
    "celesta", "glockenspiel", "music_box", "vibraphone", "marimba",
    "xylophone", "tubular_bells", "dulcimer",
    # 16-23 Organ
    "drawbar_organ", "percussive_organ", "rock_organ", "church_organ",
    "reed_organ", "accordion", "harmonica", "tango_accordion",
    # 24-31 Guitar
    "nylon_guitar", "steel_guitar", "jazz_guitar", "clean_guitar",
    "muted_guitar", "overdriven_guitar", "distortion_guitar",
    "guitar_harmonics",
    # 32-39 Bass
    "acoustic_bass", "fingered_bass", "picked_bass", "fretless_bass",
    "slap_bass_1", "slap_bass_2", "synth_bass_1", "synth_bass_2",
    # 40-47 Strings
    "violin", "viola", "cello", "contrabass", "tremolo_strings",
    "pizzicato_strings", "orchestral_harp", "timpani",
    # 48-55 Ensemble
    "string_ensemble_1", "string_ensemble_2", "synth_strings_1",
    "synth_strings_2", "choir_aahs", "voice_oohs", "synth_voice",
    "orchestra_hit",
    # 56-63 Brass
    "trumpet", "trombone", "tuba", "muted_trumpet", "french_horn",
    "brass_section", "synth_brass_1", "synth_brass_2",
    # 64-71 Reed
    "soprano_sax", "alto_sax", "tenor_sax", "baritone_sax", "oboe",
    "english_horn", "bassoon", "clarinet",
    # 72-79 Pipe
    "piccolo", "flute", "recorder", "pan_flute", "blown_bottle",
    "shakuhachi", "whistle", "ocarina",
    # 80-87 Synth Lead
    "square_lead", "saw_lead", "calliope_lead", "chiff_lead",
    "charang_lead", "voice_lead", "fifths_lead", "bass_and_lead",
    # 88-95 Synth Pad
    "new_age_pad", "warm_pad", "polysynth_pad", "choir_pad", "bowed_pad",
    "metallic_pad", "halo_pad", "sweep_pad",
    # 96-103 Synth FX
    "rain_fx", "soundtrack_fx", "crystal_fx", "atmosphere_fx",
    "brightness_fx", "goblins_fx", "echoes_fx", "sci_fi_fx",
    # 104-111 Ethnic
    "sitar", "banjo", "shamisen", "koto", "kalimba", "bagpipe",
    "fiddle", "shanai",
    # 112-119 Percussive
    "tinkle_bell", "agogo", "steel_drums", "woodblock", "taiko_drum",
    "melodic_tom", "synth_drum", "reverse_cymbal",
    # 120-127 SFX
    "guitar_fret_noise", "breath_noise", "seashore", "bird_tweet",
    "telephone_ring", "helicopter", "applause", "gunshot",
]

PROGRAMS: dict[str, int] = {name: i for i, name in enumerate(_GM_NAMES)}
PROGRAM_NAMES: list[str] = list(_GM_NAMES)


def _families() -> dict[str, list[str]]:
    # by program number: GM's own groups of eight, but for the odd ones out
    groups = {
        "Bass": range(32, 40),
        "Bells & mallets": range(8, 16),
        "Brass": range(56, 64),
        "Choir & voice": range(52, 55),
        "Guitar": range(24, 32),
        "Organ & accordion": range(16, 24),
        "Percussion": [47, 55, *range(112, 120)],
        "Piano & keys": range(0, 8),
        "Sound effects": range(120, 128),
        "Strings": [*range(40, 47), *range(48, 52)],
        "Synth effects": range(96, 104),
        "Synth lead": range(80, 88),
        "Synth pad": range(88, 96),
        "Woodwind": range(64, 80),
        "World": range(104, 112),
    }
    return {family: sorted(_GM_NAMES[i] for i in programs)
            for family, programs in groups.items()}


# For choosing: families and the instruments in them, both alphabetical.
FAMILIES: dict[str, list[str]] = _families()

# GM percussion key map (channel 10). Only the keys the drum engine uses.
DRUMS: dict[str, int] = {
    "kick": 36,
    "kick_soft": 35,
    "rim": 37,
    "snare": 38,
    "clap": 39,
    "snare_soft": 40,
    "tom_low": 43,
    "tom_mid": 47,
    "tom_high": 50,
    "hat_closed": 42,
    "hat_pedal": 44,
    "hat_open": 46,
    "crash": 49,
    "ride": 51,
    "ride_bell": 53,
    "tambourine": 54,
    "cowbell": 56,
    "shaker": 70,
    "cabasa": 69,
    "triangle_open": 81,
    "triangle_mute": 80,
    "conga_high": 63,
    "conga_low": 64,
    "bongo_high": 60,
    "bongo_low": 61,
    "claves": 75,
    "woodblock_high": 76,
    "woodblock_low": 77,
}


def program(name: str) -> int:
    """Resolve an instrument name (or raw number) to a GM program number."""
    if isinstance(name, int):
        if 0 <= name <= 127:
            return name
        raise ValueError(f"GM program number out of range: {name}")
    key = str(name).strip().lower().replace(" ", "_").replace("-", "_")
    if key in PROGRAMS:
        return PROGRAMS[key]
    if key.isdigit() and 0 <= int(key) <= 127:
        return int(key)
    # forgiving fallback: substring match, stable order
    matches = [n for n in PROGRAM_NAMES if key in n]
    if matches:
        return PROGRAMS[matches[0]]
    raise ValueError(
        f"unknown instrument '{name}'. Use a General MIDI name like "
        f"'electric_piano_1' (see docs/AUTHORING.md)."
    )
