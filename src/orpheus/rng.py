"""Deterministic random number streams.

Every random decision in orpheus draws from a stream derived by hashing
stable string labels. Identical inputs always produce identical music, and
each musical concern (melody, drums, harmony, ...) gets its own independent
stream so that re-rolling one does not reshuffle the others.
"""

from __future__ import annotations

import hashlib
import random


def seed_int(*labels: object) -> int:
    """Collapse a sequence of labels into a stable 64-bit integer seed."""
    h = hashlib.sha256("\x1f".join(str(x) for x in labels).encode("utf-8"))
    return int.from_bytes(h.digest()[:8], "big")


def stream(*labels: object) -> random.Random:
    """A dedicated random.Random stream for the given label path.

    Example: stream(video_seed, cue_id, "melody", melody_seed)
    """
    return random.Random(seed_int(*labels))
