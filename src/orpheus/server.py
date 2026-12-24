"""Localhost audition server: tweak dials, re-render, listen, save.

Zero dependencies: stdlib http.server with a JSON API.

  POST /api/render     {video, cue, overrides, playhead...} -> a take (takes.py),
                       at once; its blocks render from the playhead outward
  POST /api/playhead   {take, playhead, back, forward}: render from here instead
  GET  /api/events     ?take=: progress and loudness, as server-sent events
  GET  /api/block      ?take=&i=: a finished block, raw f32 stereo
  GET  /api/wav        ?take=: the finished song

Only the take last rendered or played is worked on.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import backends, cache, gm, kernel, paths, schema
from .composer.drums import STYLE_NAMES
from .render import safe_name
from .scheduler import Scheduler
from .takes import Take

scheduler = Scheduler()
takes: dict[str, Take] = {}  # by id, for as long as the studio runs
latest: dict[tuple[str, str], Take] = {}  # by video and cue

# Declarative dial layout; the UI renders this generically. `path` is a
# dot-path into live overrides ("" level = cue macro).
CONTROLS = [
    {"group": "Vibe", "items": [
        {"path": "energy", "label": "Energy", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "tension", "label": "Tension", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "brightness", "label": "Brightness", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "duration", "label": "Duration (s)", "type": "slider", "min": 10, "max": 600, "step": 5},
        {"path": "seed", "label": "Cue seed", "type": "seed"},
    ]},
    {"group": "Groove", "items": [
        {"path": "swing", "label": "Swing", "type": "slider", "min": 0.5, "max": 0.75, "step": 0.01},
        {"path": "parts.drums.style", "label": "Drum style", "type": "select", "options": STYLE_NAMES},
        {"path": "parts.drums.intensity", "label": "Drum intensity", "type": "slider", "min": 0.05, "max": 1, "step": 0.05},
        {"path": "parts.drums.fills", "label": "Fills", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "tempo.min", "label": "Tempo min", "type": "slider", "min": 40, "max": 200, "step": 1},
        {"path": "tempo.max", "label": "Tempo max", "type": "slider", "min": 40, "max": 200, "step": 1},
    ]},
    {"group": "Harmony", "items": [
        {"path": "harmony.bars_per_chord", "label": "Bars per chord", "type": "slider", "min": 1, "max": 4, "step": 1},
        {"path": "harmony.extensions", "label": "Extensions", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "harmony.voicing", "label": "Voicing", "type": "select", "options": ["close", "open", "shell"]},
        {"path": "harmony.contrast", "label": "Contrast", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "energy_curve", "label": "Form", "type": "select", "options": ["arc", "arc_break", "flat", "rise", "fall"]},
    ]},
    {"group": "Melody", "items": [
        {"path": "parts.melody.enabled", "label": "Melody on", "type": "toggle"},
        {"path": "parts.melody.instrument", "label": "Instrument", "type": "instrument"},
        {"path": "parts.melody.density", "label": "Density", "type": "slider", "min": 0.05, "max": 1, "step": 0.05},
        {"path": "parts.melody.rest", "label": "Rest", "type": "slider", "min": 0, "max": 0.9, "step": 0.05},
        {"path": "parts.melody.variation", "label": "Variation", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "parts.melody.octave", "label": "Octave", "type": "slider", "min": 3, "max": 7, "step": 1},
    ]},
    {"group": "Instruments", "items": [
        {"path": "soundfont", "label": "Soundfont", "type": "soundfont"},
        {"path": "parts.chords.instrument", "label": "Chords", "type": "instrument"},
        {"path": "parts.chords.pattern", "label": "Chord pattern", "type": "select",
         "options": ["sustained", "stabs", "pulse", "arpeggio", "strum"]},
        {"path": "parts.pad.instrument", "label": "Pad", "type": "instrument"},
        {"path": "parts.bass.instrument", "label": "Bass", "type": "instrument"},
        {"path": "parts.bass.pattern", "label": "Bass pattern", "type": "select",
         "options": ["root", "root_fifth", "pulse", "walk", "arp"]},
        {"path": "parts.arp.enabled", "label": "Arp on", "type": "toggle"},
        {"path": "parts.arp.instrument", "label": "Arp", "type": "instrument"},
        {"path": "parts.arp.pattern", "label": "Arp pattern", "type": "select",
         "options": ["up", "down", "updown", "pedal", "skip", "random"]},
        {"path": "parts.arp.variation", "label": "Arp variation", "type": "slider", "min": 0, "max": 1, "step": 0.05},
    ]},
    {"group": "Mix", "items": [
        {"path": "parts.pad.enabled", "label": "Pad on", "type": "toggle"},
        {"path": "parts.pad.gain", "label": "Pad", "type": "slider", "min": 0, "max": 1.5, "step": 0.05},
        {"path": "parts.chords.enabled", "label": "Chords on", "type": "toggle"},
        {"path": "parts.chords.gain", "label": "Chords", "type": "slider", "min": 0, "max": 1.5, "step": 0.05},
        {"path": "parts.bass.enabled", "label": "Bass on", "type": "toggle"},
        {"path": "parts.bass.gain", "label": "Bass", "type": "slider", "min": 0, "max": 1.5, "step": 0.05},
        {"path": "parts.melody.gain", "label": "Melody", "type": "slider", "min": 0, "max": 1.5, "step": 0.05},
        {"path": "parts.arp.gain", "label": "Arp", "type": "slider", "min": 0, "max": 1.5, "step": 0.05},
        {"path": "parts.drums.enabled", "label": "Drums on", "type": "toggle"},
        {"path": "parts.drums.gain", "label": "Drums", "type": "slider", "min": 0, "max": 1.5, "step": 0.05},
        {"path": "mix.target_rms_db", "label": "Loudness (dB RMS)", "type": "slider", "min": -28, "max": -10, "step": 1},
    ]},
    {"group": "Color", "items": [
        {"path": "fx.master.lowpass_hz", "label": "Lowpass (Hz)", "type": "slider", "min": 800, "max": 18000, "step": 100},
        {"path": "fx.master.highpass_hz", "label": "Highpass (Hz)", "type": "slider", "min": 20, "max": 300, "step": 5},
        {"path": "fx.master.reverb", "label": "Reverb", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "fx.master.compress", "label": "Compress", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "fx.master.saturation", "label": "Saturation", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "fx.master.wow_flutter", "label": "Wow / flutter", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "fx.master.pump", "label": "Pump", "type": "slider", "min": 0, "max": 1, "step": 0.05},
        {"path": "parts.texture.type", "label": "Texture", "type": "select",
         "options": ["none", "vinyl", "tape", "rain"]},
        {"path": "parts.texture.gain", "label": "Texture gain", "type": "slider", "min": 0, "max": 0.8, "step": 0.02},
    ]},
]

MACRO_KEYS = {"energy", "tension", "brightness", "duration", "seed", "genre"}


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
        path = self.path.split("?")[0]
        if path == "/":
            return self._static("index.html", "text/html")
        if path in ("/app.js", "/player.js", "/style.css"):
            ctype = "text/javascript" if path.endswith(".js") else "text/css"
            return self._static(path.lstrip("/"), ctype)
        if path == "/api/catalog":
            return self._catalog()
        if path.startswith("/api/resolve"):
            return self._resolve()
        if path in ("/api/events", "/api/block", "/api/wav"):
            take = takes.get(self._query().get("take", ""))
            if take is None:
                return self.send_error(404)
            return {"/api/events": self._events, "/api/block": self._block,
                    "/api/wav": self._wav}[path](take)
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
            "controls": CONTROLS,
            "instruments": gm.PROGRAM_NAMES,
            "drum_styles": STYLE_NAMES,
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
        except Exception as e:
            return _json_response(self, {"error": str(e)}, 400)
        _json_response(self, {
            "spec": _strip_private(spec), "cue": cue, "warnings": warnings,
        })

    def _events(self, take: Take):
        """Progress until the take is done, fails, or the listener leaves."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        seen = -1
        try:
            while True:
                error = take.error()
                state = {"progress": take.progress(), "gain": take.gain(),
                         "done": take.done, "error": str(error) if error else None}
                self.wfile.write(f"data: {json.dumps(state)}\n\n".encode())
                if take.done or error:
                    return
                seen = scheduler.wait(seen, timeout=10)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _block(self, take: Take):
        i = int(self._query().get("i", -1))
        if not 0 <= i < len(take.blocks) or not take.blocks[i].done:
            return self.send_error(404)
        try:
            data = take.blocks[i].target.read_bytes()[:-8]  # less its energy
        except FileNotFoundError:
            return self.send_error(410, "cache was cleared: render again")
        self._send(data, "application/octet-stream")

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
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return _json_response(self, {"error": "invalid JSON body"}, 400)
        if self.path == "/api/render":
            return self._render(payload)
        if self.path == "/api/playhead":
            return self._playhead(payload)
        if self.path == "/api/save":
            return self._save(payload)
        self.send_error(404)

    def _render(self, payload: dict):
        try:
            video = schema.load_video(payload["video"])
            overrides = payload.get("overrides") or {}
            song = (payload["video"], payload["cue"])
            take = Take(scheduler, video, payload["cue"], overrides,
                        like=latest.get(song))
            if take.id in takes and not takes[take.id].error():
                take = takes[take.id]
            takes[take.id] = latest[song] = take
            self._work_on(take, payload)
            _json_response(self, take.info)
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
                          forward=float(payload.get("forward", 2)))
        scheduler.focus([take])
        threading.Thread(target=cache.prune, args=(take.folders(),), daemon=True).start()

    def _save(self, payload: dict):
        try:
            name = payload["video"]
            cue_id = payload["cue"]
            overrides = payload.get("overrides") or {}
            vpath = schema.video_path(name)
            video = schema.load_video(name)
            for cue in video["cues"]:
                if cue["id"] == cue_id:
                    for k in list(overrides):
                        if k in MACRO_KEYS:
                            cue[k] = overrides.pop(k)
                    cue["overrides"] = schema.deep_merge(
                        cue.get("overrides") or {}, overrides)
                    break
            else:
                raise KeyError(f"cue '{cue_id}' not found")
            with open(vpath, "w", encoding="utf-8") as f:
                json.dump(video, f, indent=2)
                f.write("\n")
            _json_response(self, {"ok": True, "path": str(vpath)})
        except Exception as e:
            _json_response(self, {"error": str(e)}, 500)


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
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"orpheus studio -> http://localhost:{port}")
    print("ctrl-c to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
