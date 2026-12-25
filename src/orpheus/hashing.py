"""Cache keys."""

from __future__ import annotations

import hashlib


def digest(*parts: object) -> str:
    m = hashlib.sha256()
    for p in parts:
        m.update(p if isinstance(p, bytes) else str(p).encode("utf-8"))
        m.update(b"\x1f")
    return m.hexdigest()[:24]
