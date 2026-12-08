"""The build pipeline: resolved cue -> finished audio, with caching.

Every intermediate product is content-addressed: stems are keyed by their
MIDI bytes + soundfont + fx, the mix by its stem keys + mix params. Turning
one dial re-does only the stages that dial touches, so auditioning is fast.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import numpy as np

from . import audio, backends, paths, schema, synth, textures
from .composer import compose
from .midi import write_midi

SYNTH_GAIN = 0.35  # conservative: dense stems must never clip inside fluidsynth
PUMP_TARGETS = {"pad", "chords", "arp"}


def _h(*parts: object) -> str:
    m = hashlib.sha256()
    for p in parts:
        if isinstance(p, bytes):
            m.update(p)
        else:
            m.update(str(p).encode("utf-8"))
        m.update(b"\x1f")
    return m.hexdigest()[:24]


def render_cue(video: dict, cue_id: str, live_overrides: dict | None = None,
               *, keep_stems: bool = True) -> dict:
    """Render one cue. Returns a manifest dict (paths relative to build/)."""
    t0 = time.time()
    spec, cue, warnings = schema.resolve_cue(video, cue_id, live_overrides)
    video_seed = str(video.get("seed", video.get("title", "")))
    comp = compose(spec, cue, video_seed)
    sf2 = paths.resolve_soundfont(str(spec.get("soundfont", "generaluser")))

    cache = paths.cache_dir()
    stem_dir = cache / "stems"
    mix_dir = cache / "mix"
    tmp_dir = cache / "tmp"
    for d in (stem_dir, mix_dir, tmp_dir):
        d.mkdir(parents=True, exist_ok=True)

    # --- stems -------------------------------------------------------------
    aux_ok = backends.aux_available()
    stem_files: list[tuple[str, Path, float]] = []  # (name, wav, gain)
    stem_meta: dict[str, dict] = {}
    cache_hits = 0

    def render_gm(stem) -> tuple[str, Path, bool]:
        """Render a stem through fluidsynth (cached). Returns (key, wav, hit)."""
        midi_tmp = tmp_dir / f"{cue_id}-{stem.name}.mid"
        midi_bytes = write_midi(
            midi_tmp, stem.notes, comp.bpm,
            program=stem.program, channel=stem.channel, tail_beats=8.0)
        key = _h(paths.ENGINE_VERSION, "stem", midi_bytes, sf2,
                 SYNTH_GAIN, round(stem.reverb, 4))
        wav = stem_dir / f"{key}.wav"
        if wav.exists():
            return key, wav, True
        raw = tmp_dir / f"{key}-raw.wav"
        synth.render_midi(midi_tmp, sf2, raw, gain=SYNTH_GAIN)
        if stem.reverb > 0.01:
            synth.stem_reverb(raw, wav, stem.reverb)
            raw.unlink(missing_ok=True)
        else:
            raw.replace(wav)
        return key, wav, False

    for stem in comp.stems:
        part = spec["parts"].get(stem.name, {})
        patch_name = str(part.get("aux_patch", "") or "")
        patch_file = backends.resolve_patch(patch_name) if patch_name else None
        use_aux = bool(patch_file) and aux_ok
        if patch_name and not use_aux:
            why = ("aux backend not installed" if not aux_ok
                   else f"patch '{patch_name}' not found in aux/patches/")
            warnings.append(
                f"{stem.name}: aux_patch requested but {why}; "
                f"using GM '{part.get('instrument', '?')}'")

        if use_aux:
            # The GM fallback render is the loudness reference: the aux stem
            # is scaled to match it, so a part's `gain` means the same on
            # both backends and a hot patch can't bury the rest of the mix.
            gm_key, gm_wav, _ = render_gm(stem)
            job = backends.build_job(
                patch_name, stem.notes, comp.bpm,
                duration_s=cue["duration"], tail_s=4.0,
                is_drums=stem.is_drums)
            key = _h(paths.ENGINE_VERSION, "aux-stem", job,
                     patch_file.read_bytes(), round(stem.reverb, 4), gm_key)
            wav = stem_dir / f"{key}.wav"
            was_cached = wav.exists()
            if was_cached:
                cache_hits += 1
            else:
                raw = tmp_dir / f"{key}-raw.wav"
                wet = tmp_dir / f"{key}-wet.wav"
                backends.render_stem_aux(job, raw, tmp_dir)
                if stem.reverb > 0.01:
                    synth.stem_reverb(raw, wet, stem.reverb)
                    raw.unlink(missing_ok=True)
                else:
                    raw.replace(wet)
                x = audio.read_wav(wet)
                g = audio.match_level_gain(x, audio.read_wav(gm_wav))
                audio.write_wav(wav, x * g)
                wet.unlink(missing_ok=True)
        else:
            key, wav, was_cached = render_gm(stem)
            if was_cached:
                cache_hits += 1
        stem_files.append((stem.name, wav, stem.gain))
        stem_meta[stem.name] = {
            "file": str(wav.relative_to(paths.build_dir())),
            "notes": len(stem.notes), "gain": stem.gain,
            "program": stem.program, "cached": was_cached,
            "backend": "aux" if use_aux else "fluidsynth",
        }

    # --- mix key covers everything downstream of the stems ------------------
    fxm = spec["fx"]["master"]
    tex = spec["parts"]["texture"]
    mix_params = {
        "stems": [(n, p.name, round(g, 4)) for n, p, g in stem_files],
        "fx": {k: round(float(v), 4) for k, v in fxm.items()},
        "lowpass_scale": round(float(spec["_derived"].get("lowpass_scale", 1.0)), 4),
        "texture": [tex.get("type", "none"), round(float(tex.get("gain", 0)), 4)],
        "mix": spec["mix"], "bpm": comp.bpm, "duration": cue["duration"],
        "seedbase": [video_seed, cue_id, cue.get("seed", "")],
    }
    mix_key = _h(paths.ENGINE_VERSION, "mix", json.dumps(mix_params, sort_keys=True))
    final_wav = mix_dir / f"{mix_key}.wav"
    final_mp3 = mix_dir / f"{mix_key}.mp3"

    if not final_wav.exists():
        # mixdown
        tail_s = 2.5
        length = int((cue["duration"] + tail_s) * audio.SR)
        pump = float(fxm.get("pump", 0.0))
        env = audio.pump_envelope(length, comp.bpm, pump) if pump > 0.01 else None
        mixed = np.zeros((length, 2), dtype=np.float32)
        for name, wav, gain in stem_files:
            x = audio.read_wav(wav)
            n = min(length, x.shape[0])
            seg = x[:n] * gain
            if env is not None and name in PUMP_TARGETS:
                seg = seg * env[:n]
            mixed[:n] += seg

        tex_kind = str(tex.get("type", "none"))
        if tex_kind not in ("", "none"):
            t = textures.render_texture(
                tex_kind, length, (video_seed, cue_id, cue.get("seed", "")))
            if t is not None:
                # texture gain is RELATIVE to the music's level: gain g puts
                # the texture's RMS at g times the music RMS (0.2 = -14 dB
                # under the music), so quiet sparse genres aren't drowned
                # and the dial means the same thing everywhere
                g = float(tex.get("gain", 0.18))
                music_rms = float(np.sqrt(np.mean(np.square(mixed))))
                tex_rms = float(np.sqrt(np.mean(np.square(t))))
                if tex_rms > 1e-9 and music_rms > 1e-6:
                    mixed += t * min(g * music_rms / tex_rms, 0.5)

        mixed = audio.saturate(mixed, float(fxm.get("saturation", 0.0)))
        mixed = audio.wow_flutter(mixed, float(fxm.get("wow_flutter", 0.0)))
        peak = float(np.max(np.abs(mixed))) if mixed.size else 0.0
        if peak > 0.99:
            mixed *= 0.99 / peak

        premaster = tmp_dir / f"{mix_key}-pre.wav"
        mastered = tmp_dir / f"{mix_key}-mast.wav"
        audio.write_wav(premaster, mixed)
        lp_eff = min(20000.0, max(500.0, float(fxm.get("lowpass_hz", 16000))
                     * float(spec["_derived"].get("lowpass_scale", 1.0))))
        synth.master_chain(
            premaster, mastered,
            highpass_hz=float(fxm.get("highpass_hz", 35)),
            lowpass_hz=lp_eff,
            reverb=float(fxm.get("reverb", 0.0)),
            compress=float(fxm.get("compress", 0.0)),
        )
        x = audio.read_wav(mastered)
        x = audio.trim_or_pad(x, cue["duration"], tail=tail_s - 0.5)
        x = audio.normalize(x, float(spec["mix"].get("target_rms_db", -17.0)))
        x = x * float(spec["mix"].get("master_gain", 0.9))
        x = audio.fade(x, 0.01, 0.35)
        audio.write_wav(final_wav, x)
        premaster.unlink(missing_ok=True)
        mastered.unlink(missing_ok=True)
    if not final_mp3.exists():
        synth.encode_mp3(final_wav, final_mp3)

    return {
        "video": video.get("title", ""),
        "cue": cue_id,
        "wav": str(final_wav.relative_to(paths.build_dir())),
        "mp3": str(final_mp3.relative_to(paths.build_dir())),
        "mix_key": mix_key,
        "duration": cue["duration"],
        "bpm": comp.bpm,
        "key": f"{comp.key_root} {comp.mode}",
        "progression": comp.progression,
        "bars": comp.bars,
        "sections": [{"name": s.name, "start_bar": s.start_bar,
                      "bars": s.bars, "mult": s.mult} for s in comp.sections],
        "stems": stem_meta,
        "soundfont": str(sf2),
        "warnings": warnings,
        "render_seconds": round(time.time() - t0, 2),
        "stem_cache_hits": cache_hits,
    }


def render_video(video_name: str, cue_id: str | None = None,
                 out_dir: Path | None = None, progress=print) -> list[dict]:
    """CLI entry: render all (or one) cue(s) and copy results to
    build/<video>/<cue>.{wav,mp3} plus a manifest.json."""
    video = schema.load_video(video_name)
    title = str(video.get("title") or Path(video_name).stem)
    out = out_dir or (paths.build_dir() / _safe(title))
    out.mkdir(parents=True, exist_ok=True)

    manifests = []
    cues = [c for c in video["cues"] if cue_id in (None, c.get("id"))]
    if not cues:
        raise KeyError(f"cue '{cue_id}' not found in video '{title}'")
    for cue in cues:
        cid = cue["id"]
        progress(f"  rendering cue '{cid}' ...")
        m = render_cue(video, cid)
        for ext in ("wav", "mp3"):
            src = paths.build_dir() / m[ext]
            dst = out / f"{_safe(cid)}.{ext}"
            dst.write_bytes(src.read_bytes())
            m[ext + "_out"] = str(dst)
        manifests.append(m)
        progress(f"    -> {out / (_safe(cid) + '.wav')}  "
                 f"[{m['bpm']} bpm, {m['key']}, {m['render_seconds']}s render]")
    with open(out / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifests, f, indent=2)
    return manifests


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "-" for c in str(name))
