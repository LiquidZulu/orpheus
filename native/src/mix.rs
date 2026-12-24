//! `mix`: stems to a finished cue. Gains, sidechain pump, texture,
//! saturation, wow, the master chain, loudness, and the trim to length.

use std::f64::consts::PI;
use std::fs::File;
use std::os::unix::fs::FileExt;
use std::path::PathBuf;

use crate::fx::{self, Biquad, Reverb};
use crate::{mem, par, wav, Result, SR};

const CHUNK: usize = 1 << 14;
/// Reverb rings out this long past the cue's end...
const TAIL_S: f64 = 2.0;
/// ...and the mix is rendered a little longer than that.
const MARGIN_S: f64 = 0.5;
const PUMP_RELEASE_S: f32 = 0.09;
const FADE_IN_S: f64 = 0.01;
const FADE_OUT_S: f64 = 0.35;
/// Texture never goes above this gain, however loud the music.
const TEXTURE_LIMIT: f64 = 0.5;

pub struct Stem {
    pub path: PathBuf,
    pub gain: f64,
    pub pumped: bool,
}

pub struct Mix {
    pub out: PathBuf,
    pub stems: Vec<Stem>,
    pub duration: f64,
    pub bpm: f64,
    pub pump: f64,
    /// Raw interleaved f32 stereo, and its level relative to the music's.
    pub texture: Option<(PathBuf, f64)>,
    pub saturation: f64,
    pub wow_flutter: f64,
    pub highpass_hz: f64,
    pub lowpass_hz: f64,
    pub reverb: f64,
    pub compress: f64,
    pub target_rms_db: f64,
    pub master_gain: f64,
}

type Audio = Vec<[f32; 2]>;

pub fn run(m: &Mix) -> Result<()> {
    let length = ((m.duration + TAIL_S + MARGIN_S) * SR as f64) as usize;
    let mut x = mixdown(m, length)?;
    color(&mut x, m);
    master(&mut x, m);
    finish(x, m)
}

/// Apply `f` to every sample, in parallel.
fn map(x: &mut [[f32; 2]], f: impl Fn(f32) -> f32 + Sync) {
    par::chunks_mut(x, CHUNK, |_, chunk| {
        chunk.iter_mut().flatten().for_each(|s| *s = f(*s));
    });
}

fn sum_squares(x: &[[f32; 2]]) -> f64 {
    x.iter().flatten().map(|s| (*s as f64).powi(2)).sum()
}

fn peak(x: &mut [[f32; 2]]) -> f32 {
    par::chunks_mut(x, CHUNK, |_, c| c.iter().flatten().fold(0f32, |p, s| p.max(s.abs())))
        .into_iter()
        .fold(0.0, f32::max)
}

fn rms(x: &mut [[f32; 2]]) -> f64 {
    let samples = 2 * x.len();
    let sums = par::chunks_mut(x, CHUNK, |_, c| sum_squares(c));
    (sums.iter().sum::<f64>() / samples.max(1) as f64).sqrt()
}

fn mixdown(m: &Mix, length: usize) -> Result<Audio> {
    let stems = m
        .stems
        .iter()
        .map(|s| Ok((wav::Reader::open(&s.path)?, s.gain as f32, s.pumped)))
        .collect::<Result<Vec<_>>>()?;
    let mut x = mem::huge(vec![[0f32; 2]; length]);
    par::chunks_mut(&mut x, CHUNK, |i, chunk| -> Result<()> {
        let at = i * CHUNK;
        let env = (m.pump > 0.01).then(|| pump_envelope(at, chunk.len(), m.bpm, m.pump));
        let mut raw = vec![[0i32; 2]; chunk.len()];
        for (reader, gain, pumped) in &stems {
            reader.read(at, &mut raw)?;
            let sample = |s: i32| s as f32 / 2f32.powi(31) * gain;
            match &env {
                Some(env) if *pumped => {
                    for ((o, s), e) in chunk.iter_mut().zip(&raw).zip(env) {
                        o[0] += sample(s[0]) * e;
                        o[1] += sample(s[1]) * e;
                    }
                }
                _ => {
                    for (o, s) in chunk.iter_mut().zip(&raw) {
                        o[0] += sample(s[0]);
                        o[1] += sample(s[1]);
                    }
                }
            }
        }
        Ok(())
    })
    .into_iter()
    .collect::<Result<()>>()?;

    if let Some((path, level)) = &m.texture {
        add_texture(&mut x, path, *level)?;
    }
    Ok(x)
}

/// Sidechain-style duck on every beat; `depth` 0..1.
fn pump_envelope(at: usize, len: usize, bpm: f64, depth: f64) -> Vec<f32> {
    let beat = (60.0 / bpm) as f32;
    let depth = (0.75 * depth) as f32;
    (at..at + len)
        .map(|i| {
            let phase = (i as f32 / SR as f32 / beat).fract();
            1.0 - depth * (-phase * beat / PUMP_RELEASE_S).exp()
        })
        .collect()
}

/// `level` is relative to the music: 0.2 puts the texture 14 dB under it.
fn add_texture(x: &mut Audio, path: &PathBuf, level: f64) -> Result<()> {
    let file = File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut texture = mem::huge(vec![[0f32; 2]; x.len()]);
    par::chunks_mut(&mut texture, CHUNK, |i, chunk| -> Result<()> {
        let mut bytes = vec![0u8; chunk.len() * 8];
        file.read_exact_at(&mut bytes, (i * CHUNK * 8) as u64)?;
        for (o, b) in chunk.iter_mut().flatten().zip(bytes.chunks_exact(4)) {
            *o = f32::from_le_bytes(b.try_into().unwrap());
        }
        Ok(())
    })
    .into_iter()
    .collect::<Result<()>>()?;
    let (music, own) = (rms(x), rms(&mut texture));
    if own > 1e-9 && music > 1e-6 {
        let gain = (level * music / own).min(TEXTURE_LIMIT) as f32;
        par::chunks_mut(x, CHUNK, |i, chunk| {
            let texture = texture[i * CHUNK..].iter().flatten();
            for (o, t) in chunk.iter_mut().flatten().zip(texture) {
                *o += t * gain;
            }
        });
    }
    Ok(())
}

/// Tape color: saturation, then slow pitch drift.
fn color(x: &mut Audio, m: &Mix) {
    if m.saturation > 0.0 {
        let drive = 1.0 + 4.0 * m.saturation;
        let (drive, norm) = (drive as f32, drive.tanh() as f32);
        map(x, |s| (s * drive).tanh() / norm);
    }
    if m.wow_flutter > 0.0 && !x.is_empty() {
        *x = wow_flutter(x, m.wow_flutter);
    }
}

/// Read back at a slowly wandering position, interpolating.
fn wow_flutter(x: &[[f32; 2]], amount: f64) -> Audio {
    let last = x.len() - 1;
    let sr = SR as f64;
    let mut out = mem::huge(vec![[0f32; 2]; x.len()]);
    par::chunks_mut(&mut out, CHUNK, |i, chunk| {
        for (k, o) in chunk.iter_mut().enumerate() {
            let t = (i * CHUNK + k) as f64;
            let drift = 0.0018 * (2.0 * PI * 0.45 * t / sr).sin()
                + 0.0005 * (2.0 * PI * 5.3 * t / sr).sin();
            let pos = (t + amount * sr * drift).clamp(0.0, last as f64);
            let j = pos as usize;
            let (a, b) = (x[j], x[(j + 1).min(last)]);
            let f = pos - j as f64;
            *o = [0, 1].map(|c| ((b[c] as f64 - a[c] as f64) * f + a[c] as f64) as f32);
        }
    });
    out
}

/// Highpass, lowpass, glue reverb and compression, on integer samples.
fn master(x: &mut Audio, m: &Mix) {
    let peak = peak(x);
    let scale = if peak > 0.99 { 0.99 / peak } else { 1.0 };
    let mut data = mem::huge(vec![[0i32; 2]; x.len()]);
    par::chunks_mut(&mut data, CHUNK, |i, chunk| {
        for (o, s) in chunk.iter_mut().zip(&x[i * CHUNK..]) {
            *o = s.map(|s| wav::float_to_24(s * scale) << 8);
        }
    });

    let lowpass = (m.lowpass_hz < 19000.0).then(|| Biquad::lowpass(m.lowpass_hz.round_ties_even()));
    fx::filter(&mut data, Biquad::highpass(m.highpass_hz.round_ties_even()), lowpass);
    if m.reverb > 0.001 {
        fx::reverb(
            &mut data,
            &Reverb {
                reverberance: (m.reverb * 45.0).round_ties_even(),
                damping: 50.0,
                room: 60.0,
                pre_delay_ms: 8.0,
            },
        );
    }
    if m.compress > 0.001 {
        // to a tenth of a dB
        fx::compand(&mut data, (8.0 * m.compress * 10.0).round_ties_even() / 10.0);
    }

    par::chunks_mut(x, CHUNK, |i, chunk| {
        for (o, s) in chunk.iter_mut().zip(&data[i * CHUNK..]) {
            *o = s.map(|s| fx::to_width(s, 3) as f32 / 8_388_608.0);
        }
    });
}

/// Trim to the cue, bring to the target loudness, fade, and write.
fn finish(mut x: Audio, m: &Mix) -> Result<()> {
    let end = (m.duration * SR as f64) as usize;
    let total = x.len().min(end + (TAIL_S * SR as f64) as usize);
    x.truncate(total);
    if total > end {
        ramp(&mut x[end..], 1.0, 0.0);
    }

    let level = rms(&mut x);
    if level >= 1e-9 {
        let gain = (10f64.powf(m.target_rms_db / 20.0) / level) as f32;
        // soft knee over 0.92, then a hard ceiling at -1 dBFS
        map(&mut x, |s| {
            let s = s * gain;
            let over = s.abs() - 0.92;
            if over > 0.0 {
                s.signum() * (0.92 + (over * 2.0).tanh() * 0.07)
            } else {
                s
            }
        });
        let ceiling = 10f64.powf(-1.0 / 20.0) as f32;
        let peak = peak(&mut x);
        if peak > ceiling {
            let scale = ceiling / peak;
            map(&mut x, |s| s * scale);
        }
    }
    let gain = m.master_gain as f32;
    map(&mut x, |s| s * gain);
    let fade = |seconds: f64| ((seconds * SR as f64) as usize).clamp(1, total.max(1)).min(total);
    ramp(&mut x[..fade(FADE_IN_S)], 0.0, 1.0);
    ramp(&mut x[total - fade(FADE_OUT_S)..], 1.0, 0.0);

    let writer = wav::Writer::create(&m.out, 3, total)?;
    par::indices(total.div_ceil(CHUNK), |i| {
        let chunk = &x[i * CHUNK..total.min((i + 1) * CHUNK)];
        writer.write(i * CHUNK, chunk.iter().map(|s| s.map(wav::float_to_24)))
    })
    .into_iter()
    .collect::<Result<()>>()?;
    writer.finish()
}

/// Multiply by a straight line from `from` to `to`, both included.
fn ramp(x: &mut [[f32; 2]], from: f64, to: f64) {
    let step = (to - from) / (x.len().max(2) - 1) as f64;
    for (i, frame) in x.iter_mut().enumerate() {
        let g = (from + i as f64 * step) as f32;
        *frame = frame.map(|s| s * g);
    }
}
