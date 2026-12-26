"""Localhost audition server: tweak dials, re-render, listen, save.

Zero dependencies: stdlib http.server with a JSON API.

  POST /api/render     {video, cue, overrides, playhead..., chunk, solo} -> a
                       take (takes.py) and its tracks (desk.py), at once; its
                       blocks render from the playhead outward
  POST /api/playhead   {take, playhead, back, forward}: render from here instead
  GET  /api/events     ?take=: progress and loudness, as server-sent events
  GET  /api/notes      ?take=: what each part plays, in seconds
  GET  /api/block      ?take=&i=: a finished block, raw f32 stereo
  GET  /api/track      ?take=&part=&i=: a piece of one part's track, likewise
  GET  /api/wav        ?take=: the finished song
  POST /api/stems      {take, parts, dry} -> {file}: each part to its own WAV
                       (exports.py); answers when they are ready
  GET  /api/stems      ?file=: that one, once: a WAV, or a zip if there are more
  GET  /<video>/<cue>  the page, on that song

Shared with agents and other pages (drafts.py, pages.py):

  GET  /api/draft      ?video=&cue=: the song's unsaved changes
  POST /api/draft      {video, cue, set, unset, page}: change some
  GET  /api/session    ?page=: what others changed, and what an agent asks of the
                       page, as server-sent events
  POST /api/page       {page, focus or leave} or {page, n, result or error}
  POST /mcp            for agents (mcp.py)

Only the take last rendered or played is worked on.
"""

from __future__ import annotations

import json
import queue
import re
import shutil
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import backends, cache, desk, exports, fl, instruments, kernel, mcp, paths, schema
from .drafts import Drafts
from .exports import safe_name
from .pages import Pages
from .scheduler import Scheduler
from .takes import CHUNK_LIMITS, CHUNK_S, Take
from .tools import Tools

scheduler = Scheduler()
takes: dict[str, Take] = {}  # by id, for as long as the studio runs
latest: dict[tuple[str, str], Take] = {}  # whole ones, by video and cue
ready: dict[str, exports.Download] = {}  # stems waiting to be fetched

pages = Pages()
drafts = Drafts(pages.tell)
tools = Tools(scheduler, drafts, pages)

GROUP_S = 0.08  # with small blocks, many finish at once

# A page of some other site must not reach this one through the browser: not by
# sending it things, and not by giving its own name to this address.
OURS = re.compile(r"(localhost|127\.0\.0\.1|\[::1\])(:\d+)?")


def _json_response(handler, obj, status=200):
    body = json.dumps(obj).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _strip_private(spec: dict) -> dict:
    return {k: v for k, v in spec.items() if not k.startswith("_")}


class Handler(BaseHTTPRequestHandler):
    server_version = "orpheus"

    def log_message(self, fmt, *args):  # quieter logs
        msg = fmt % args
        if "/api/" in msg or " 4" in msg or " 5" in msg:
            print(f"  {self.address_string()} {msg}")

    # ------------------------------------------------------------------ GET
    def do_GET(self):
        if not self._from_here():
            return
        path = self.path.split("?")[0]
        if path == "/":
            return self._static("index.html", "text/html")
        if re.fullmatch(r"/\w+\.(js|css)", path):
            ctype = "text/javascript" if path.endswith(".js") else "text/css"
            return self._static(path.lstrip("/"), ctype)
        if path == "/api/catalog":
            return self._catalog()
        if path.startswith("/api/resolve"):
            return self._resolve()
        if path in ("/api/events", "/api/notes", "/api/block", "/api/track",
                    "/api/wav"):
            take = takes.get(self._query().get("take", ""))
            if take is None:
                return self.send_error(404)
            return {"/api/events": self._events, "/api/block": self._block,
                    "/api/notes": lambda t: _json_response(self, t.notes()),
                    "/api/track": self._track, "/api/wav": self._wav}[path](take)
        if path == "/api/draft":
            q = self._query()
            return _json_response(self, drafts.get(q.get("video", ""), q.get("cue", "")))
        if path == "/api/session":
            return self._session()
        if path == "/mcp":  # it has nothing to say unasked
            return self.send_error(405)
        if path == "/api/stems":
            return self._download_stems()
        if re.fullmatch(r"/[^/.]+/?|/(?!api/)[^/]+/[^/]+/?", path):
            return self._static("index.html", "text/html")  # /video/cue: the page knows
        self.send_error(404)

    def _static(self, name: str, ctype: str):
        f = Path(__file__).parent / "web" / name
        if not f.exists():
            return self.send_error(404)
        self._send(f.read_bytes(), f"{ctype}; charset=utf-8")

    def _catalog(self):
        videos = {}
        for f in sorted(paths.videos_dir().glob("*.json")):
            try:
                videos[f.stem] = schema.load_video(str(f))
            except Exception as e:
                videos[f.stem] = {"error": str(e)}
        genres = {}
        for f in sorted(paths.genres_dir().glob("*.json")):
            try:
                genres[f.stem] = schema.load_json(f)
            except Exception as e:
                genres[f.stem] = {"error": str(e)}
        _json_response(self, {
            "videos": videos,
            "genres": genres,
            "controls": desk.SONG,
            "toggles": desk.TOGGLES,
            "section_types": schema.SECTION_TYPES,
            "roles": {role: schema.blank_part(role) for role in schema.PLAYED},
            "patches": desk.patches(),
            "effects": desk.effect_table(),
            "chunk": {"default": CHUNK_S, "min": CHUNK_LIMITS[0], "max": CHUNK_LIMITS[1]},
            "instruments": instruments.FAMILIES,
            "kits": instruments.KITS,
            "fl": {"families": {**fl.families(""), **fl.families("drums")}},
            "soundfonts": sorted(paths.soundfonts().keys()),
        })

    def _query(self) -> dict:
        q = parse_qs(urlparse(self.path).query)
        return {k: v[0] for k, v in q.items()}

    def _resolve(self):
        q = self._query()
        try:
            video = schema.load_video(q["video"])
            spec, cue, warnings = schema.resolve_cue(video, q["cue"])
            tracks = desk.tracks(spec)
        except Exception as e:
            return _json_response(self, {"error": str(e)}, 400)
        _json_response(self, {
            "spec": _strip_private(spec), "made_of": schema.sections(spec), "cue": cue, "warnings": warnings,
            "tracks": tracks, "draft": drafts.get(q["video"], q["cue"]),
        })

    def _events(self, take: Take):
        """Progress until the take is done, fails, or the listener leaves. What the
        listener waits for is told at once, the rest at most every GROUP_S."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            while True:
                # before looking, so that nothing after it goes unnoticed
                seen = scheduler.wait()
                awaited = take.awaited()
                error = take.error()
                state = {"progress": take.progress(), "gain": take.gain(),
                         "done": take.done, "error": str(error) if error else None}
                self.wfile.write(f"data: {json.dumps(state)}\n\n".encode())
                if take.done or error:
                    return
                self._wait_for_news(take, seen, awaited)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _wait_for_news(self, take: Take, seen: int, awaited: list[bool]):
        """Until there is something to tell since version `seen`, or 10 s, to find
        out whether anyone still listens."""
        told, first = time.monotonic(), seen
        while (waited := time.monotonic() - told) < 10:
            if seen != first and waited >= GROUP_S:
                return
            now = scheduler.wait(seen, timeout=(GROUP_S if waited < GROUP_S else 10) - waited)
            if now != seen and (take.awaited() != awaited or take.done or take.error()):
                return
            seen = now

    def _block(self, take: Take):
        i = int(self._query().get("i", -1))
        if not 0 <= i < len(take.blocks) or not take.blocks[i].done:
            return self.send_error(404)
        try:
            data = take.blocks[i].target.read_bytes()[:-8]  # less its energy
        except FileNotFoundError:
            return self.send_error(410, "cache was cleared: render again")
        self._send(data, "application/octet-stream")

    def _track(self, take: Take):
        q = self._query()
        track, i = take.tracks.get(q.get("part", "")), int(q.get("i", -1))
        if track is None or not 0 <= i < len(track.pieces):
            return self.send_error(404)
        try:  # there or not, whichever take it was made for
            self._send(track.pieces[i].target.read_bytes(), "application/octet-stream")
        except FileNotFoundError:
            self.send_error(404)

    def _wav(self, take: Take):
        if not take.done:
            return self.send_error(409, "still rendering")
        name = safe_name(f"{take.info['video']}-{take.info['cue']}") + ".wav"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "take.wav"
            take.export(out)
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(out.stat().st_size))
            self.send_header("Content-Disposition",
                             f'attachment; filename="{name}"')
            self.end_headers()
            try:
                with open(out, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, 1 << 20)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _make_stems(self, payload: dict):
        take = takes.get(payload.get("take", ""))
        if take is None:
            return _json_response(self, {"error": "unknown take: render again"}, 404)
        for name in [n for n, d in list(ready.items()) if d.forgotten]:
            if old := ready.pop(name, None):
                old.close()
        try:
            made = exports.Download(scheduler, take, payload.get("parts"), bool(payload.get("dry")))
        except Exception as e:
            return _json_response(self, {"error": str(e)}, 500)
        ready[made.id] = made
        _json_response(self, {"file": made.id})

    def _download_stems(self):
        made = ready.pop(self._query().get("file", ""), None)
        if made is None:
            return self.send_error(404)
        with made:
            self.send_response(200)
            self.send_header("Content-Type", made.type)
            if made.size is not None:  # else it ends when the connection does
                self.send_header("Content-Length", str(made.size))
            self.send_header("Content-Disposition", f'attachment; filename="{made.name}"')
            self.end_headers()
            try:
                made.write_to(self.wfile)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send(self, body: bytes, ctype: str):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the player moved on

    # ----------------------------------------------------------------- POST
    def _from_here(self) -> bool:
        origin = self.headers.get("Origin")
        if OURS.fullmatch(self.headers.get("Host", "")) and (
                origin is None or OURS.fullmatch(origin.removeprefix("http://"))):
            return True
        self.send_error(403)
        return False

    def do_POST(self):
        if not self._from_here():
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return _json_response(self, {"error": "invalid JSON body"}, 400)
        if self.path == "/mcp":
            return self._mcp(payload)
        if self.path == "/api/draft":
            return self._change_draft(payload)
        if self.path == "/api/page":
            return self._hear_page(payload)
        if self.path == "/api/render":
            return self._render(payload)
        if self.path == "/api/playhead":
            return self._playhead(payload)
        if self.path == "/api/stems":
            return self._make_stems(payload)
        if self.path == "/api/save":
            return self._save(payload)
        self.send_error(404)

    def _render(self, payload: dict):
        try:
            video = schema.load_video(payload["video"])
            overrides = payload.get("overrides") or {}
            song = (payload["video"], payload["cue"])
            solo = frozenset(payload.get("solo") or ())
            take = Take(scheduler, video, payload["cue"], overrides,
                        like=latest.get(song), solo=solo,
                        chunk_s=float(payload.get("chunk") or CHUNK_S))
            known = takes.get(take.id)
            if known and not known.error():
                known.info = take.info  # sounds the same, but may have other warnings
                take = known
            takes[take.id] = take
            if not solo:
                latest[song] = take
            self._work_on(take, payload)
            _json_response(self, {**take.info, "tracks": desk.tracks(take.spec)})
        except Exception as e:
            _json_response(self, {"error": str(e)}, 500)

    def _playhead(self, payload: dict):
        take = takes.get(payload.get("take", ""))
        if take is None:
            return _json_response(self, {"error": "unknown take: render again"}, 404)
        self._work_on(take, payload)
        _json_response(self, {"ok": True})

    def _work_on(self, take: Take, payload: dict):
        if not scheduler.is_live(take) or not all(
                b.target.exists() for b in take.blocks if b.done):
            take.plan_again()
        take.set_playhead(float(payload.get("playhead", 0)),
                          back=float(payload.get("back", 1)),
                          forward=float(payload.get("forward", 2)),
                          loop=payload.get("loop"))
        scheduler.focus([take])
        threading.Thread(target=cache.prune, args=([*take.folders(), *scheduler.folders_aside()],), daemon=True).start()

    def _change_draft(self, payload: dict):
        try:
            _json_response(self, drafts.patch(
                payload["video"], payload["cue"], payload.get("set") or {},
                payload.get("unset") or [], by=payload.get("page", "")))
        except Exception as e:
            _json_response(self, {"error": str(e)}, 500)

    def _session(self):
        page = self._query().get("page", "")
        events = pages.join(page)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            while True:
                try:
                    line = f"data: {json.dumps(events.get(timeout=10))}"
                except queue.Empty:
                    line = ":"  # is anyone there?
                self.wfile.write(f"{line}\n\n".encode())
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            pages.leave(page, events)

    def _hear_page(self, payload: dict):
        if payload.get("leave"):
            pages.leave(payload.get("page", ""))
        elif payload.get("focus"):
            pages.focus(payload.get("page", ""))
        else:
            pages.answer(payload.get("n"), payload)
        _json_response(self, {"ok": True})

    def _mcp(self, message: object):
        reply = mcp.answer(message, tools)
        if reply is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            return self.end_headers()
        _json_response(self, reply)

    def _save(self, payload: dict):
        try:
            vpath = drafts.save(payload["video"], payload["cue"], payload.get("overrides") or {},
                                by=payload.get("page", ""))
            _json_response(self, {"ok": True, "path": str(vpath)})
        except Exception as e:
            _json_response(self, {"error": str(e)}, 500)


class Studio(ThreadingHTTPServer):
    # Every block and event stream is a connection of its own. Python's default of
    # 5 waiting ones overflows with a few tabs open, and a browser that is turned
    # away only tries again a second later.
    request_queue_size = 128


def _warm_up() -> None:
    """Have the renderers ready by the first render."""
    try:
        kernel.build()
        if backends.aux_available():
            backends.renderer()
    except Exception as e:
        print(f"  warning: {e}")


def serve(port: int = 7700) -> None:
    paths.build_dir().mkdir(parents=True, exist_ok=True)
    threading.Thread(target=_warm_up, daemon=True).start()
    httpd = Studio(("127.0.0.1", port), Handler)
    print(f"orpheus studio -> http://localhost:{port}")
    print("ctrl-c to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
