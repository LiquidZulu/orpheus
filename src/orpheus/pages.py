"""The studio's open pages: tell them what changed, and ask them to do things.

A page listens to `GET /api/session` and answers with `POST /api/page`
(web/remote.js).
"""

from __future__ import annotations

import itertools
import queue
import threading


class NoPage(RuntimeError):
    pass


class Pages:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict[str, queue.SimpleQueue] = {}  # by id, the one last looked at at the end
        self._answers: dict[int, queue.SimpleQueue] = {}
        self._count = itertools.count(1)

    def join(self, page: str) -> queue.SimpleQueue:
        """Its events from now on."""
        with self._lock:
            self._open.pop(page, None)
            events = self._open[page] = queue.SimpleQueue()
            return events

    def leave(self, page: str, events: queue.SimpleQueue | None = None) -> None:
        with self._lock:
            if page in self._open and events in (None, self._open[page]):  # it may have come back already
                del self._open[page]

    def focus(self, page: str) -> None:
        with self._lock:
            if page in self._open:
                self._open[page] = self._open.pop(page)

    def tell(self, event: dict) -> None:
        with self._lock:
            for events in self._open.values():
                events.put(event)

    def ask(self, do: str, timeout: float = 15, **more) -> dict:
        """Have the page last looked at do something; what it says to that."""
        answer: queue.SimpleQueue = queue.SimpleQueue()
        with self._lock:
            if not self._open:
                raise NoPage("no studio page is open")
            n = next(self._count)
            self._answers[n] = answer
            next(reversed(self._open.values())).put({"do": do, "n": n, **more})
        try:
            reply = answer.get(timeout=timeout)
        except queue.Empty:
            raise NoPage("the studio page does not answer") from None
        finally:
            with self._lock:
                self._answers.pop(n, None)
        if reply.get("error"):
            raise RuntimeError(reply["error"])
        return reply.get("result") or {}

    def answer(self, n: int, reply: dict) -> None:
        with self._lock:
            waiting = self._answers.get(n)
        if waiting:
            waiting.put(reply)
