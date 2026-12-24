"""The build pipeline: resolved cue -> finished audio, with caching.

Every intermediate product is content-addressed: stems are keyed by their
MIDI bytes + soundfont + fx, the mix by its stem keys + mix params. Turning
one dial re-does only the stages that dial touches, so auditioning is fast.

Python only decides what to render. The work happens in subprocesses
(fluidsynth, the aux renderer, the native kernel), so stems and whole cues
run concurrently on plain threads.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import backends, kernel, paths, schema, synth
from .composer import compose
from .constants import SR
from .midi import midi_bytes

SYNTH_GAIN = 0.35  # conservative: dense stems must never clip inside fluidsynth
PUMP_TARGETS = {"pad", "chords", "arp"}
TEXTURE_KINDS = {"vinyl", "tape", "rain"}  # textures.TEXTURES, without importing numpy
MIX_TAIL_S = 2.5  # what the kernel renders past a cue's end (native/src/mix.rs)


def _h(*parts: object) -> str:
    m = hashlib.sha256()
    for p in parts:
        if isinstance(p, bytes):
            m.update(p)
        else:
            m.update(str(p).encode("utf-8"))
        m.update(b"\x1f")
    return m.hexdigest()[:24]


_making: dict[Path, threading.Lock] = {}
_making_guard = threading.Lock()


def _cached(target: Path, make: Callable[[Path], None]) -> bool:
    """Make `target` unless it exists; True if it did. `make(tmp)` renders
    under a scratch name and the finished file is moved into place, so the
    cache never holds half a file, and concurrent renders that need the same
    one wait for it instead of doing it twice."""
    if target.exists():
        return True
    with _making_guard:
        lock = _making.setdefault(target, threading.Lock())
    with lock:
        if target.exists():
            return True
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_dir = paths.cache_dir() / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / f"{target.stem}-{os.getpid()}{target.suffix}"
        make(tmp)
        tmp.replace(target)
    return False


def _render_gm(stem, bpm: float, sf2: Path) -> tuple[Path, bool]:
    """A stem through fluidsynth. Returns (wav, was cached)."""
    midi = midi_bytes(stem.notes, bpm, program=stem.program,
                      channel=stem.channel, tail_beats=8.0)
    key = _h(paths.ENGINE_VERSION, "stem", midi, sf2,
             SYNTH_GAIN, round(stem.reverb, 4))
    wav = paths.cache_dir() / "stems" / f"{key}.wav"

    def make(tmp: Path) -> None:
        midi_file = tmp.with_suffix(".mid")
        midi_file.write_bytes(midi)
        if stem.reverb > 0.01:
            raw = tmp.with_suffix(".raw.wav")
            synth.render_midi(midi_file, sf2, raw, gain=SYNTH_GAIN)
            kernel.finish_stem(raw, tmp, stem.reverb)
            raw.unlink()
        else:
            synth.render_midi(midi_file, sf2, tmp, gain=SYNTH_GAIN)
        midi_file.unlink()

    return wav, _cached(wav, make)


def _render_aux(stem, patch: Path, bpm: float, duration: float,
                sf2: Path) -> tuple[Path, bool]:
    """A stem through its aux patch. Returns (wav, was cached).

    The GM fallback render is the loudness reference: the aux stem is scaled
    to match it, so a part's `gain` means the same on both backends and a
    hot patch can't bury the rest of the mix.
    """
    job = backends.build_job(patch.stem, stem.notes, bpm, duration_s=duration,
                             tail_s=4.0, is_drums=stem.is_drums)
    key = _h(paths.ENGINE_VERSION, "aux-stem", job, patch.read_bytes(),
             round(stem.reverb, 4), stem.program, stem.channel, sf2, SYNTH_GAIN)
    wav = paths.cache_dir() / "stems" / f"{key}.wav"

    def make(tmp: Path) -> None:
        raw = tmp.with_suffix(".raw.wav")
        with ThreadPoolExecutor(1) as pool:
            reference = pool.submit(_render_gm, stem, bpm, sf2)
            backends.render_stem_aux(job, raw)
        kernel.finish_stem(raw, tmp, stem.reverb, match=reference.result()[0])
        raw.unlink()

    return wav, _cached(wav, make)


def _render_texture(kind: str, length: int, labels: tuple) -> Path:
    key = _h(paths.ENGINE_VERSION, "texture", kind, length, *labels)
    raw = paths.cache_dir() / "textures" / f"{key}.f32"

    def make(tmp: Path) -> None:
        from . import textures  # numpy: slow to import, rarely needed
        textures.write_texture(kind, length, labels, tmp)

    _cached(raw, make)
    return raw


def render_cue(video: dict, cue_id: str,
               live_overrides: dict | None = None) -> dict:
    """Render one cue. Returns a manifest dict (paths relative to build/)."""
    t0 = time.time()
    spec, cue, warnings = schema.resolve_cue(video, cue_id, live_overrides)
    video_seed = str(video.get("seed", video.get("title", "")))
    comp = compose(spec, cue, video_seed)
    sf2 = paths.resolve_soundfont(str(spec.get("soundfont", "generaluser")))
    fxm = spec["fx"]["master"]
    tex = spec["parts"]["texture"]
    tex_kind = str(tex.get("type", "none")).lower()
    tex_gain = float(tex.get("gain", 0.18))
    labels = (video_seed, cue_id, cue.get("seed", ""))

    # --- stems and texture, all at once --------------------------------------
    aux_ok = backends.aux_available()
    patches: dict[str, Path | None] = {}
    for stem in comp.stems:
        part = spec["parts"].get(stem.name, {})
        patch_name = str(part.get("aux_patch", "") or "")
        patch = backends.resolve_patch(patch_name) if patch_name else None
        patches[stem.name] = patch if aux_ok else None
        if patch_name and not patches[stem.name]:
            why = ("aux backend not installed" if not aux_ok
                   else f"patch '{patch_name}' not found in aux/patches/")
            warnings.append(
                f"{stem.name}: aux_patch requested but {why}; "
                f"using GM '{part.get('instrument', '?')}'")

    def render_stem(stem) -> tuple[Path, bool]:
        patch = patches[stem.name]
        if patch:
            return _render_aux(stem, patch, comp.bpm, cue["duration"], sf2)
        return _render_gm(stem, comp.bpm, sf2)

    with ThreadPoolExecutor(len(comp.stems) + 1) as pool:
        texture = None
        if tex_kind in TEXTURE_KINDS and tex_gain > 0:
            length = int((cue["duration"] + MIX_TAIL_S) * SR)
            texture = pool.submit(_render_texture, tex_kind, length, labels)
        rendered = list(pool.map(render_stem, comp.stems))
        texture_file = texture.result() if texture else None

    stem_files = [(s.name, wav, s.gain) for s, (wav, _) in zip(comp.stems, rendered)]
    stem_meta = {
        s.name: {
            "file": str(wav.relative_to(paths.build_dir())),
            "notes": len(s.notes), "gain": s.gain,
            "program": s.program, "cached": was_cached,
            "backend": "aux" if patches[s.name] else "fluidsynth",
        }
        for s, (wav, was_cached) in zip(comp.stems, rendered)
    }

    # --- mix key covers everything downstream of the stems ------------------
    lowpass_scale = float(spec["_derived"].get("lowpass_scale", 1.0))
    mix_params = {
        "stems": [(n, p.name, round(g, 4)) for n, p, g in stem_files],
        "fx": {k: round(float(v), 4) for k, v in fxm.items()},
        "lowpass_scale": round(lowpass_scale, 4),
        "texture": [tex_kind, round(tex_gain, 4)],
        "mix": spec["mix"], "bpm": comp.bpm, "duration": cue["duration"],
        "seedbase": list(labels),
    }
    mix_key = _h(paths.ENGINE_VERSION, "mix", json.dumps(mix_params, sort_keys=True))
    final_wav = paths.cache_dir() / "mix" / f"{mix_key}.wav"
    _cached(final_wav, lambda tmp: kernel.mix(
        tmp,
        [(wav, gain, name in PUMP_TARGETS) for name, wav, gain in stem_files],
        (texture_file, tex_gain) if texture_file else None,
        duration=cue["duration"],
        bpm=comp.bpm,
        pump=fxm.get("pump", 0.0),
        saturation=fxm.get("saturation", 0.0),
        wow_flutter=fxm.get("wow_flutter", 0.0),
        highpass_hz=fxm.get("highpass_hz", 35),
        lowpass_hz=min(20000.0, max(500.0, float(fxm.get("lowpass_hz", 16000))
                                    * lowpass_scale)),
        reverb=fxm.get("reverb", 0.0),
        compress=fxm.get("compress", 0.0),
        target_rms_db=spec["mix"].get("target_rms_db", -17.0),
        master_gain=spec["mix"].get("master_gain", 0.9),
    ))

    return {
        "video": video.get("title", ""),
        "cue": cue_id,
        "wav": str(final_wav.relative_to(paths.build_dir())),
        "mix_key": mix_key,
        "duration": cue["duration"],
        "bpm": comp.bpm,
        "key": f"{comp.key_root} {comp.mode}",
        "progression": comp.progression,
        "form": comp.form,
        "bars": comp.bars,
        "sections": [{"name": s.name, "start_bar": s.start_bar,
                      "bars": s.bars, "mult": s.mult, "letter": s.letter}
                     for s in comp.sections],
        "stems": stem_meta,
        "soundfont": str(sf2),
        "warnings": warnings,
        "render_seconds": round(time.time() - t0, 2),
        "stem_cache_hits": sum(cached for _, cached in rendered),
    }


def render_video(video_name: str, cue_id: str | None = None,
                 out_dir: Path | None = None, progress=print) -> list[dict]:
    """CLI entry: render all (or one) cue(s) and copy results to
    build/<video>/<cue>.wav plus a manifest.json."""
    video = schema.load_video(video_name)
    title = str(video.get("title") or Path(video_name).stem)
    out = out_dir or (paths.build_dir() / _safe(title))
    out.mkdir(parents=True, exist_ok=True)

    cues = [c for c in video["cues"] if cue_id in (None, c.get("id"))]
    if not cues:
        raise KeyError(f"cue '{cue_id}' not found in video '{title}'")

    def render(cue: dict) -> dict:
        m = render_cue(video, cue["id"])
        dst = out / f"{_safe(cue['id'])}.wav"
        # a new file, not an overwrite: ext4 flushes a replaced file to disk
        # before returning, and an editor may still be reading the old one
        dst.unlink(missing_ok=True)
        shutil.copyfile(paths.build_dir() / m["wav"], dst)
        m["wav_out"] = str(dst)
        return m

    progress(f"  rendering {len(cues)} cue(s) ...")
    with ThreadPoolExecutor(len(cues)) as pool:
        # longest first: they decide when the whole video is done
        futures = {c["id"]: pool.submit(render, c) for c in
                   sorted(cues, key=lambda c: -float(c.get("duration", 60)))}
        for f in as_completed(futures.values()):
            m = f.result()
            progress(f"    -> {m['wav_out']}  "
                     f"[{m['bpm']} bpm, {m['key']}, {m['render_seconds']}s render]")
    manifests = [futures[c["id"]].result() for c in cues]
    with open(out / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifests, f, indent=2)
    return manifests


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "-" for c in str(name))
