"""Runs render tasks in the order they are wanted.

A task makes one cache file and may need other tasks' files first. Workers
never take from a queue: whenever one is free it asks the live takes, in
order, for the next thing worth doing, so moving the playhead or turning a
dial redirects the very next task.
"""

from __future__ import annotations

import itertools
import os
import threading
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from pathlib import Path

from . import paths

# The renderers are heavy on shared caches: measured on 12 cores / 24
# threads, past three quarters of the threads the playhead's own section
# gets slower and the whole song no faster.
WORKERS = max(2, (os.cpu_count() or 4) * 3 // 4)


class Task:
    """Makes `target` with `make(tmp)`, once every task in `needs` is done."""

    def __init__(self, target: Path, make: Callable[[Path], None] | None,
                 needs: tuple[Task, ...] = ()):
        self.target = target
        self.make = make
        self.needs = needs
        self.done = make is None
        self.running = False
        self.error: Exception | None = None

    def next_step(self) -> Task | None:
        """This task or one it needs: whichever could start now."""
        if self.done or self.running or self.error:
            return None
        waiting = False
        for need in self.needs:
            if not need.done:
                waiting = True
                step = need.next_step()
                if step:
                    return step
        return None if waiting else self

    def failure(self) -> Exception | None:
        if self.done:
            return None
        return self.error or next(filter(None, (n.failure() for n in self.needs)), None)

    def progress(self) -> float:
        """0..1: the share of this task and all it needs that is done."""
        if self.done:
            return 1.0
        parts = {id(t): t for n in self.needs for t in (n, *n.needs)}.values()
        return sum(t.done for t in parts) / (len(parts) + 1)


class Scheduler:
    def __init__(self, workers: int = WORKERS):
        self._changed = threading.Condition()
        self._version = 0
        self._tasks: dict[Path, Task] = {}
        self._live: list = []  # takes, most urgent first
        self._aside: list = []  # exports: when the live ones leave a worker free
        self._scratch = itertools.count()
        self._workers = workers
        self._started = False

    def task(self, target: Path, make: Callable[[Path], None],
             needs: Callable[[], Iterable[Task]] = tuple) -> Task:
        """The task for `target`: done if the file exists, shared if another
        take already wants it. `needs` is only called if it must be made."""
        with self._changed:
            known = self._tasks.get(target)
        if known and not known.error and (not known.done or target.exists()):
            return known
        task = Task(target, None) if target.exists() else Task(target, make, tuple(needs()))
        with self._changed:
            self._tasks[target] = task
        return task

    def focus(self, takes: list) -> None:
        """Work on these takes, most urgent first, and nothing else."""
        with self._changed:
            self._live = list(takes)
            self._start()
            self._notify()

    def _start(self) -> None:
        if not self._started:
            self._started = True
            for i in range(self._workers):
                threading.Thread(target=self._work, name=f"render-{i}", daemon=True).start()

    @contextmanager
    def aside(self, job):
        """Work on this too, for as long as the block runs, after what is live."""
        with self._changed:
            self._aside.append(job)
            self._start()
            self._notify()
        try:
            yield
        finally:
            with self._changed:
                self._aside.remove(job)

    def folders_aside(self) -> list[Path]:
        """What those need of the cache."""
        with self._changed:
            return [f for job in self._aside for f in job.folders()]

    def is_live(self, take) -> bool:
        with self._changed:
            return take in self._live

    def wait(self, seen: int = -1, timeout: float | None = None) -> int:
        """Block until something changes after version `seen`; the new version."""
        with self._changed:
            self._changed.wait_for(lambda: self._version != seen, timeout)
            return self._version

    def _notify(self) -> None:
        self._version += 1
        self._changed.notify_all()

    def _next(self) -> Task | None:
        for take in (*self._live, *self._aside):
            for block in take.wanted():
                step = block.next_step()
                if step:
                    return step
        return None

    def _work(self) -> None:
        while True:
            with self._changed:
                while (task := self._next()) is None:
                    self._changed.wait()
                task.running = True
                n = next(self._scratch)
            error = None
            try:
                _make(task, f"{os.getpid()}-{n}")
            except Exception as e:  # reported by every take that needs it
                error = e
            with self._changed:
                task.running = False
                task.error = error
                task.done = error is None
                self._notify()


def _make(task: Task, tag: str) -> None:
    """Render under a scratch name and move the finished file into place, so
    the cache never holds half a file."""
    tmp_dir = paths.cache_dir() / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f"{tag}{task.target.suffix}"
    try:
        task.make(tmp)
        task.target.parent.mkdir(parents=True, exist_ok=True)
        tmp.replace(task.target)
    finally:
        tmp.unlink(missing_ok=True)
