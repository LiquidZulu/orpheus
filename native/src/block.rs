//! `block`: one stretch of a cue, mixed and mastered. `export`: a cue's
//! blocks to a finished WAV.
//!
//! A block needs nothing but the stems around it, so a cue's blocks can be
//! made in any order and at the same time. Everything with a memory (the
//! reverbs, filters and compressor) starts `LEAD` early and has settled by
//! the block's first sample; what is left of the difference to an unbroken
//! render is about 90 dB down. Nothing here may depend on the rest of the
//! cue: whole-cue loudness is a gain applied to finished blocks.

use std::f64::consts::PI;
use std::path::PathBuf;

use crate::fx::{self, Biquad, Frame, Reverb};
use crate::{par, raw, wav, Result, SR};

/// How much of the cue before a block is rendered and thrown away.
/// Python's takes.LEAD_S.
const LEAD: usize = 6 * SR;
/// Farthest that wow and flutter reach from a sample (at full amount: 102).
/// Python's takes.MARGIN_FRAMES.
const MARGIN: usize = 128;
/// Integer value of 1.0 between effects: two bits of headroom over full
/// scale, so stacked stems don't clip on their way to the final gain.
const UNITY: f64 = (1u32 << 29) as f64;
/// Neighbouring sections of a stem overlap by this. Python's takes.FADE_FRAMES.
const SECTION_FADE: usize = 440;

const PUMP_RELEASE_S: f32 = 0.09;
const FADE_IN: usize = SR / 100;
const FADE_OUT: usize = SR * 35 / 100;

pub enum Source {
    /// A whole stem.
    Whole(PathBuf),
    /// Overlapping sections, each with its first frame in the cue.
    Sections(Vec<(usize, PathBuf)>),
}

pub struct Stem {
    /// Brings the source to its reference loudness, before the reverb.
    pub trim: f64,
    pub gain: f64,
    pub reverb: f64,
    pub pumped: bool,
    pub source: Source,
}

pub struct Block {
    pub out: PathBuf,
    pub start: usize,
    pub frames: usize,
    /// Where the music ends, and where its reverb tail has faded out.
    pub end: usize,
    pub total: usize,
    pub stems: Vec<Stem>,
    /// A loop, and its gain.
    pub texture: Option<(PathBuf, f64)>,
    pub bpm: f64,
    pub pump: f64,
    pub saturation: f64,
    pub wow_flutter: f64,
    pub highpass_hz: f64,
    pub lowpass_hz: f64,
    pub reverb: f64,
    pub compress: f64,
    pub threads: usize,
}

/// Writes the block, followed by the sum of its squared samples.
pub fn run(b: &Block) -> Result<()> {
    let settle = b.start.saturating_sub(LEAD);
    let from = settle.saturating_sub(MARGIN);
    let len = b.start + b.frames + MARGIN - from;

    let stems = par::map(b.stems.len(), b.threads, |i| load(&b.stems[i], from, len));
    let env = (b.pump > 0.01).then(|| pump_envelope(from, len, b.bpm, b.pump));
    let mut x = vec![[0f32; 2]; len];
    for (stem, data) in b.stems.iter().zip(stems) {
        let gain = (stem.gain / UNITY) as f32;
        let env = env.as_ref().filter(|_| stem.pumped);
        for (i, (o, s)) in x.iter_mut().zip(data?).enumerate() {
            let g = env.map_or(gain, |e| gain * e[i]);
            o[0] += s[0] as f32 * g;
            o[1] += s[1] as f32 * g;
        }
    }
    if let Some((path, gain)) = &b.texture {
        add_loop(&mut x, path, *gain as f32, from)?;
    }

    saturate(&mut x, b.saturation);
    let x = wow_flutter(&x, from, settle..b.start + b.frames, b.wow_flutter);
    let mut out = master(&x, b).split_off(b.start - settle);
    fades(&mut out, b);
    let energy = out.iter().flatten().map(|s| (*s as f64).powi(2)).sum();
    raw::write(&b.out, &out, energy)
}

/// A stem's frames from `from`, with its reverb, in `UNITY` integers.
fn load(stem: &Stem, from: usize, len: usize) -> Result<Vec<Frame>> {
    let mut data = match &stem.source {
        Source::Whole(path) => {
            let mut data = vec![[0; 2]; len];
            wav::Reader::open(path)?.read(from, &mut data)?;
            let gain = stem.trim * UNITY / 2f64.powi(31);
            for s in data.iter_mut().flatten() {
                *s = (*s as f64 * gain) as i32;
            }
            data
        }
        Source::Sections(sections) => {
            let gain = (stem.trim * UNITY) as f32;
            let joined = join(sections, from, len)?;
            joined.iter().map(|f| f.map(|s| (s * gain) as i32)).collect()
        }
    };
    if stem.reverb > 0.01 {
        let amount = stem.reverb.clamp(0.0, 1.0);
        fx::reverb(
            &mut data,
            &Reverb {
                reverberance: (amount * 70.0).round_ties_even(),
                damping: 50.0,
                room: (40.0 + amount * 50.0).round_ties_even(),
                pre_delay_ms: 12.0,
            },
        );
    }
    Ok(data)
}

/// Sections laid end to end, each fading into the next. The outer edges of
/// the first and last ones are not faded.
fn join(sections: &[(usize, PathBuf)], from: usize, len: usize) -> Result<Vec<[f32; 2]>> {
    let mut out = vec![[0f32; 2]; len];
    for (start, path) in sections {
        let file = raw::Raw::open(path)?;
        let end = start + file.frames;
        let (lo, hi) = ((*start).max(from), end.min(from + len));
        if lo >= hi {
            continue;
        }
        let first = *start == 0;
        for (i, s) in file.read(lo - start, hi - lo)?.into_iter().enumerate() {
            let at = lo + i;
            let fade = |distance: usize| ((distance as f32 + 0.5) / SECTION_FADE as f32).min(1.0);
            let rising = if first { 1.0 } else { fade(at - start) };
            // past the last section comes silence, so its fade is harmless
            let w = rising * fade(end - 1 - at);
            let o = &mut out[at - from];
            o[0] += s[0] * w;
            o[1] += s[1] * w;
        }
    }
    Ok(out)
}

/// Sidechain-style duck on every beat; `depth` 0..1.
fn pump_envelope(from: usize, len: usize, bpm: f64, depth: f64) -> Vec<f32> {
    let beat = 60.0 / bpm;
    let depth = (0.75 * depth) as f32;
    (from..from + len)
        .map(|i| {
            let since_beat = (i as f64 / SR as f64 / beat).fract() * beat;
            1.0 - depth * (-since_beat as f32 / PUMP_RELEASE_S).exp()
        })
        .collect()
}

fn add_loop(x: &mut [[f32; 2]], path: &PathBuf, gain: f32, from: usize) -> Result<()> {
    let file = raw::Raw::open(path)?;
    let mut done = 0;
    while done < x.len() {
        let at = (from + done) % file.frames;
        let n = (x.len() - done).min(file.frames - at);
        for (o, t) in x[done..].iter_mut().zip(file.read(at, n)?) {
            o[0] += t[0] * gain;
            o[1] += t[1] * gain;
        }
        done += n;
    }
    Ok(())
}

fn saturate(x: &mut [[f32; 2]], amount: f64) {
    if amount > 0.0 {
        let drive = 1.0 + 4.0 * amount;
        let (drive, norm) = (drive as f32, drive.tanh() as f32);
        x.iter_mut().flatten().for_each(|s| *s = (*s * drive).tanh() / norm);
    }
}

/// Tape-style pitch drift: read `x` (which starts at frame `from`) back at a
/// slowly wandering position, for the frames in `range`.
fn wow_flutter(
    x: &[[f32; 2]],
    from: usize,
    range: std::ops::Range<usize>,
    amount: f64,
) -> Vec<[f32; 2]> {
    if amount <= 0.0 {
        return x[range.start - from..range.end - from].to_vec();
    }
    let sr = SR as f64;
    range
        .map(|i| {
            let t = i as f64;
            let drift = 0.0018 * (2.0 * PI * 0.45 * t / sr).sin()
                + 0.0005 * (2.0 * PI * 5.3 * t / sr).sin();
            let pos = (t + amount * sr * drift).max(0.0) - from as f64;
            let j = pos as usize;
            let (a, b) = (x[j], x[j + 1]);
            let f = (pos - j as f64) as f32;
            [0, 1].map(|c| a[c] + (b[c] - a[c]) * f)
        })
        .collect()
}

/// Highpass, lowpass, glue reverb and compression.
fn master(x: &[[f32; 2]], b: &Block) -> Vec<[f32; 2]> {
    let mut data: Vec<Frame> = x.iter().map(|f| f.map(|s| (s as f64 * UNITY) as i32)).collect();
    let lowpass = (b.lowpass_hz < 19000.0).then(|| Biquad::lowpass(b.lowpass_hz));
    fx::filter(&mut data, Biquad::highpass(b.highpass_hz), lowpass);
    if b.reverb > 0.001 {
        fx::reverb(
            &mut data,
            &Reverb {
                reverberance: (b.reverb * 45.0).round_ties_even(),
                damping: 50.0,
                room: 60.0,
                pre_delay_ms: 8.0,
            },
        );
    }
    if b.compress > 0.001 {
        fx::compand(&mut data, 8.0 * b.compress, UNITY);
    }
    data.iter().map(|f| f.map(|s| (s as f64 / UNITY) as f32)).collect()
}

/// The cue's own fades, where the block touches them: in at the start, the
/// reverb tail after the music ends, and out at the very end.
fn fades(out: &mut [[f32; 2]], b: &Block) {
    let tail = (b.total - b.end) as f32;
    for (i, frame) in out.iter_mut().enumerate() {
        let at = b.start + i;
        let mut g = 1f32;
        if at < FADE_IN {
            g *= at as f32 / FADE_IN as f32;
        }
        let left = b.total.saturating_sub(at + 1);
        if at >= b.end {
            g *= left as f32 / tail;
        }
        if left < FADE_OUT {
            g *= left as f32 / FADE_OUT as f32;
        }
        *frame = frame.map(|s| s * g);
    }
}

/// Clean below the knee, then easing into the -1 dBFS ceiling. The studio's
/// player does the same (web/player.js).
fn limit(x: f32) -> f32 {
    const KNEE: f32 = 0.8;
    const ROOM: f32 = 0.891 - KNEE;
    let over = x.abs() - KNEE;
    if over <= 0.0 {
        return x;
    }
    x.signum() * (KNEE + ROOM * (over / ROOM).tanh())
}

/// Finished blocks, in order, to a 24-bit WAV: loudness, limiter, output level.
pub fn export(out: &PathBuf, blocks: &[PathBuf], gain: f64, level: f64) -> Result<()> {
    let blocks = blocks.iter().map(|p| raw::Raw::open(p)).collect::<Result<Vec<_>>>()?;
    let mut total = 0;
    // a block's last 8 bytes are its energy, one frame's worth
    let starts: Vec<(usize, usize)> = blocks
        .iter()
        .map(|b| {
            let start = total;
            total += b.frames - 1;
            (start, b.frames - 1)
        })
        .collect();
    let writer = wav::Writer::create(out, total)?;
    let (gain, level) = (gain as f32, level as f32);
    par::map(blocks.len(), par::all_cores(), |i| {
        let (start, frames) = starts[i];
        let data = blocks[i].read(0, frames)?;
        writer.write(start, data.iter().map(|f| f.map(|s| limit(s * gain) * level)))
    })
    .into_iter()
    .collect()
}
