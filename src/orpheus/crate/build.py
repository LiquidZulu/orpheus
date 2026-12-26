"""A sound of the crate as a soundfont."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .. import gm
from .. import soundfont as sf
from . import KITS, drums, tones

ABOUT = "Synthesized by orpheus (src/orpheus/crate); no recordings. Free to use for anything."
HATS = ("hat_closed", "hat_pedal", "hat_open")  # one stops another


def build(name: str, path: Path) -> None:
    zones = kit_zones(name, drums.kit(name)) if name in KITS else tones.zones(name)
    sf.write(path, name, ABOUT, [sf.Preset(name, 0, zones, kit=name in KITS)])


def kit_zones(name: str, sounds: dict[str, np.ndarray]) -> list[sf.Zone]:
    """Each drum on its key, played to its end however short the note."""
    out = []
    for drum, sound in sounds.items():
        key = gm.DRUMS[drum]
        generators = {sf.KEY_TRACKING: 0, sf.RELEASE: sf.seconds(12), sf.ATTACK: sf.seconds(0.001)}
        if drum in HATS:
            generators[sf.EXCLUSIVE] = 1
        out.append(sf.Zone(sf.Sample(f"{name[:5]}_{drum}", sound, key), (key, key), generators=generators))
    return out
