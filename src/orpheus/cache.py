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


def prune(keep: Iterable[Path] = ()) -> None:
    """Delete the stems and mixes not used for longest, down to the limit.
    What is lost renders again when it is wanted."""
    if not _pruning.acquire(blocking=False):
        return
    try:
        keep = set(keep)
        entries = []
        for kind in ("stems", "tracks", "blocks"):
            parent = paths.cache_dir() / kind
            for folder in parent.iterdir() if parent.is_dir() else ():
                if folder.is_dir():
                    size = sum(f.stat().st_size for f in os.scandir(folder))
                    entries.append((folder.stat().st_mtime, size, folder))
        excess = sum(size for _, size, _ in entries) - LIMIT_GB * 1e9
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
