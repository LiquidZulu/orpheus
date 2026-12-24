"""`orpheus render`: every cue of a video, to build/<video>/<cue>.wav."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from . import cache, paths, schema
from .scheduler import Scheduler
from .takes import Take

# nobody is listening yet, and large pieces waste less on their lead-in
CHUNK_S = 10
PIECE_S = 20


def render_video(video_name: str, cue_id: str | None = None,
                 out_dir: Path | None = None) -> list[dict]:
    t0 = time.time()
    video = schema.load_video(video_name)
    title = str(video.get("title") or Path(video_name).stem)
    out = out_dir or (paths.build_dir() / safe_name(title))
    out.mkdir(parents=True, exist_ok=True)
    cues = [c["id"] for c in video["cues"] if cue_id in (None, c["id"])]
    if not cues:
        raise KeyError(f"cue '{cue_id}' not found in video '{title}'")

    scheduler = Scheduler()
    takes = {cid: Take(scheduler, video, cid, chunk_s=CHUNK_S, piece_s=PIECE_S)
             for cid in cues}
    scheduler.focus(list(takes.values()))
    waiting = dict(takes)
    seen = -1
    while waiting:
        _show_progress(list(takes.values()))
        for cid, take in list(waiting.items()):
            if (error := take.error()):
                raise RuntimeError(f"cue '{cid}': {error}") from error
            if take.done:
                del waiting[cid]
                dst = out / f"{safe_name(cid)}.wav"
                # a new file, not an overwrite: ext4 flushes a replaced file
                # to disk first, and an editor may still be reading the old one
                dst.unlink(missing_ok=True)
                take.export(dst)
                take.info["wav_out"] = str(dst)
                _say(f"  {dst}  [{take.info['bpm']} bpm, {take.info['key']}]")
                # as they go: all of a video at once is more than a disk keeps up with
                cache.prune({f for t in waiting.values() for f in t.folders()})
        if waiting:
            seen = scheduler.wait(seen)

    manifests = [t.info for t in takes.values()]
    with open(out / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifests, f, indent=2)
    _say(f"  {len(cues)} cue(s) in {time.time() - t0:.1f}s")
    return manifests


def _show_progress(takes: list[Take]) -> None:
    if not sys.stdout.isatty():
        return
    done = sum(b.done for t in takes for b in t.blocks)
    total = sum(len(t.blocks) for t in takes)
    width = 40
    filled = width * done // total
    print(f"\r  [{'#' * filled}{'.' * (width - filled)}] {100 * done // total}%",
          end="", flush=True)


def _say(line: str) -> None:
    clear = "\r\x1b[K" if sys.stdout.isatty() else ""
    print(clear + line, flush=True)


def safe_name(name: str) -> str:
    return "".join(c if c.isascii() and c.isalnum() or c in "-_." else "-" for c in str(name))
