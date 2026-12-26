"""Stems as files: each part of a finished song in a WAV of its own, to go on
with in other software.

Laid over each other at the same volume they are the song (native/src/block.rs
`stems`), which is what makes them useful: turn one down, and nothing else
changes. `dry` leaves out the master effects, for whoever does those themselves.
"""

from __future__ import annotations

import shutil
import tempfile
import time
import uuid
import zipfile
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from . import backends, fl, instruments, paths
from .constants import SR
from .errors import RenderError
from .scheduler import WORKERS, Scheduler, Task
from .takes import Take

CHUNK_S = 10  # mixed at a time; nobody listens along, so long ones
FORGOTTEN_S = 60  # a page fetches its download at once, or never


class StemExport:
    """The stems of a whole take (not a solo). For a scheduler it is a take that
    also wants what the blocks were made from, which the cache may have dropped."""

    def __init__(self, take: Take, parts: Iterable[str] | None = None, dry: bool = False):
        self._take, self._dry = take, dry
        self.parts = list(take.parts if parts is None else dict.fromkeys(parts))
        if missing := [p for p in self.parts if p not in take.parts]:
            raise RenderError(f"no part called {', '.join(map(str, missing))} is playing")
        if not self.parts:
            raise RenderError("no part is playing")
        self._ingredients = take.ingredients()

    def wanted(self) -> Iterator[Task]:
        yield from self._take.wanted()
        yield from (t for t in self._ingredients if not t.done)

    @property
    def done(self) -> bool:
        return self._take.done and all(t.done for t in self._ingredients)

    def error(self) -> Exception | None:
        return self._take.error() or next(
            filter(None, (t.failure() for t in self._ingredients)), None)

    def folders(self) -> list[Path]:
        return self._take.folders()

    def write(self, folder: Path) -> dict[str, Path]:
        """<cue>-<part>.wav for each part. Only when done."""
        folder.mkdir(parents=True, exist_ok=True)
        cue = safe_name(self._take.info["cue"])
        files = {part: folder / f"{cue}-{part}.wav" for part in self.parts}
        # also those of parts that have been turned off since the last time
        # (which may have had another sound in some section)
        sounds = [*instruments.names(""), *instruments.KITS, *fl.catalog(), *(p.stem for p in backends.patch_dir().glob("*.js")), "kit"]
        parts = self._take.spec["parts"]
        for part in {*parts, *(f"{p}-{s}" for p in parts for s in sounds), *files}:
            (folder / f"{cue}-{part}.wav").unlink(missing_ok=True)
        total, step = self._take.frames, CHUNK_S * SR
        with ThreadPoolExecutor(WORKERS) as pool:
            list(pool.map(lambda at: self._take.write_stems(
                files, at, min(step, total - at), self._dry), range(0, total, step)))
        return files


@contextmanager
def finished(scheduler: Scheduler, job: Take | StemExport) -> Iterator[None]:
    """Render it, beside whatever is being listened to, and then keep it in the
    cache for as long as the block takes."""
    with scheduler.aside(job):
        seen = -1
        while not job.done:
            if error := job.error():
                raise error
            seen = scheduler.wait(seen, timeout=10)
        yield


class Download:
    """Stems made for the studio: one WAV, or a zip of several. Its files go when
    it is closed, or with the studio."""

    def __init__(self, scheduler: Scheduler, take: Take, parts: list[str] | None, dry: bool):
        take = take.whole()
        job = StemExport(take, parts, dry)
        scratch = paths.cache_dir() / "tmp"  # they are large, and /tmp may be memory
        scratch.mkdir(parents=True, exist_ok=True)
        with finished(scheduler, job):
            self._folder = tempfile.TemporaryDirectory(prefix="stems-", dir=scratch)
            self._files = list(job.write(Path(self._folder.name)).values())
        self.id = uuid.uuid4().hex
        self._made = time.monotonic()
        song = safe_name(f"{take.info['video']}-{take.info['cue']}")
        kind = "-dry" if dry else ""
        if parts is not None and len(self._files) == 1:
            self.type, self.name = "audio/wav", f"{song}-{job.parts[0]}{kind}.wav"
            self.size: int | None = self._files[0].stat().st_size
        else:
            self._inside = f"{song}-stems{kind}"
            self.type, self.name = "application/zip", f"{self._inside}.zip"
            self.size = None  # known once it is written

    @property
    def forgotten(self) -> bool:
        return time.monotonic() - self._made > FORGOTTEN_S

    def write_to(self, out: BinaryIO) -> None:
        if self.size is not None:
            with open(self._files[0], "rb") as f:
                shutil.copyfileobj(f, out, 1 << 20)
            return
        # as it goes out, so it takes no room; audio hardly compresses
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
            for file in self._files:
                z.write(file, f"{self._inside}/{file.name}")

    def close(self) -> None:
        self._folder.cleanup()

    def __enter__(self) -> Download:
        return self

    def __exit__(self, *_) -> None:
        self.close()


def safe_name(name: str) -> str:
    return "".join(c if c.isascii() and c.isalnum() or c in "-_." else "-" for c in str(name))
