"""Minimal, dependency-free Standard MIDI File writer.

Orpheus writes one single-track (type 0) MIDI file per stem; fluidsynth
renders each to audio offline. Times are in beats (floats), converted to
480-tick resolution.
"""

from __future__ import annotations

from dataclasses import dataclass

TICKS_PER_BEAT = 480


@dataclass(frozen=True)
class Note:
    start: float   # beats
    dur: float     # beats
    pitch: int     # MIDI note number
    vel: int       # 1..127


def _vlq(n: int) -> bytes:
    """Variable-length quantity encoding."""
    if n < 0:
        raise ValueError("negative delta time")
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(reversed(out))


def write_midi(path, notes: list[Note], bpm: float, program: int = 0,
               channel: int = 0, tail_beats: float = 0.0) -> bytes:
    """Write a type-0 SMF. Returns the bytes written (for cache hashing)."""
    events: list[tuple[int, int, bytes]] = []  # (tick, order, payload)

    def add(tick: int, order: int, payload: bytes) -> None:
        events.append((max(0, tick), order, payload))

    tempo = round(60_000_000 / bpm)
    add(0, 0, b"\xff\x51\x03" + tempo.to_bytes(3, "big"))
    if channel != 9:
        add(0, 1, bytes([0xC0 | channel, program & 0x7F]))

    for n in notes:
        if not (0 <= n.pitch <= 127):
            continue
        on = int(round(n.start * TICKS_PER_BEAT))
        off = int(round((n.start + max(n.dur, 0.01)) * TICKS_PER_BEAT))
        if off <= on:
            off = on + 1
        vel = min(127, max(1, int(n.vel)))
        # note-offs sort before note-ons at the same tick (order field)
        add(on, 3, bytes([0x90 | channel, n.pitch, vel]))
        add(off, 2, bytes([0x80 | channel, n.pitch, 0]))

    if tail_beats > 0 and events:
        # a marker meta event keeps the renderer running so reverb/release
        # tails are not cut off at the final note-off
        end_tick = max(t for t, _, _ in events) + int(tail_beats * TICKS_PER_BEAT)
        add(end_tick, 9, b"\xff\x06\x04tail")

    events.sort(key=lambda e: (e[0], e[1]))

    track = bytearray()
    last_tick = 0
    for tick, _, payload in events:
        track += _vlq(tick - last_tick)
        track += payload
        last_tick = tick
    track += _vlq(0) + b"\xff\x2f\x00"  # end of track

    data = (
        b"MThd" + (6).to_bytes(4, "big") + (0).to_bytes(2, "big")
        + (1).to_bytes(2, "big") + TICKS_PER_BEAT.to_bytes(2, "big")
        + b"MTrk" + len(track).to_bytes(4, "big") + bytes(track)
    )
    with open(path, "wb") as f:
        f.write(data)
    return data
