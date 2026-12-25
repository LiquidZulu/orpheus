"""Keeps build/cache from growing without end.

Every new take writes a few hundred MB. Past some GB the disk can't keep up
and renders become several times slower; files deleted soon after they were
written mostly never reach it at all.
"""

from __future__ import annotations

import os
import shutil
import threading
from collections.abc import Iterable
from pathlib import Path

from . import paths

LIMIT_GB = float(os.environ.get("ORPHEUS_CACHE_GB", 4))

_pruning = threading.Lock()


def touch(folders: Iterable[Path]) -> None:
    """Mark as just used."""
    for folder in folders:
        try:
            os.utime(folder)
        except FileNotFoundError:
            pass


def folders() -> list[Path]:
    """Every stem, track and mix there is."""
    parents = [paths.cache_dir() / kind for kind in ("stems", "tracks", "blocks")]
    return [f for parent in parents if parent.is_dir() for f in parent.iterdir() if f.is_dir()]


def prune(keep: Iterable[Path] = (), limit_gb: float = LIMIT_GB,
          others: Iterable[Path] = ()) -> None:
    """Delete the stems and mixes not used for longest, down to the limit.
    What is lost renders again when it is wanted. `keep` counts towards the
    limit but stays; `others` are left out of it altogether."""
    if not _pruning.acquire(blocking=False):
        return
    try:
        keep, others = set(keep), set(others)
        entries = []
        for folder in folders():
            if folder not in others:
                size = sum(f.stat().st_size for f in os.scandir(folder))
                entries.append((folder.stat().st_mtime, size, folder))
        excess = sum(size for _, size, _ in entries) - limit_gb * 1e9
        for _, size, folder in sorted(entries):
            if excess <= 0:
                break
            if folder not in keep:
                shutil.rmtree(folder, ignore_errors=True)
                excess -= size
    except FileNotFoundError:
        pass  # being cleared by hand
    finally:
        _pruning.release()
