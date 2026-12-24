//! `track`: a stretch of one stem with its own effects. `block`: a stretch of
//! the cue, mixed from tracks and mastered. `export`: a cue's blocks to a
//! finished WAV.
//!
//! Each needs nothing but what is around it one step before, so they can be
//! made in any order and at the same time. Everything with a memory (the
//! reverbs, filters and compressor) starts `lead` early and has settled by
//! its first sample; what is left of the difference to an unbroken
//! render is about 90 dB down. Nothing here may depend on the rest of the
//! cue: whole-cue loudness is a gain applied to finished blocks.

use std::f64::consts::PI;
use std::path::PathBuf;

use crate::fx::{self, Band, Biquad, Frame, Reverb};
use crate::raw::Section;
use crate::{par, raw, wav, Result, SR};

/// Farthest that wow and flutter reach from a sample (at full amount: 102).
/// Python's takes.MARGIN_FRAMES.
const MARGIN: usize = 128;
/// Integer value of 1.0 between effects: two bits of headroom over full
/// scale, so stacked stems don't clip on their way to the final gain.
const UNITY: f64 = (1u32 << 29) as f64;
/// Neighbouring sections of a stem overlap by this. Python's stems.FADE_FRAMES.
const SECTION_FADE: usize = 440;

const PUMP_RELEASE_S: f32 = 0.09;
const FADE_IN: usize = SR / 100;
const FADE_OUT: usize = SR * 35 / 100;

/// A stem's own channel: its sections joined, then tone controls and reverb.
/// The result is a track, and mixing tracks is all a block has to do with
/// stems, so a change to one stem leaves the others' work alone.
pub struct Track {
    pub out: PathBuf,
    pub start: usize,
    pub frames: usize,
    /// As in `Block`.
    pub lead: usize,
    /// Brings the stem to its reference loudness.
    pub trim: f64,
    pub reverb: f64,
    pub strip: Strip,
    /// Overlapping, in order.
    pub sections: Vec<Section>,
}

/// A track in the mix.
pub struct Channel {
    pub gain: f64,
    pub pumped: bool,
    /// End to end, in order.
    pub pieces: Vec<Section>,
}

/// A stem's own tone controls. The defaults change nothing.
pub struct Strip {
    pub low_cut_hz: f64,
    pub high_cut_hz: f64,
    /// 0..1, and the level it works around: the stem's usual RMS.
    pub drive: f64,
    pub level: f64,
    /// -1 (left) .. 1 (right).
    pub pan: f64,
    /// 0 is mono, 1 as recorded, 2 twice as wide.
    pub width: f64,
    pub eq: Vec<Band>,
}

impl Default for Strip {
    fn default() -> Strip {
        Strip {
            low_cut_hz: 0.0,
            high_cut_hz: 20000.0,
            drive: 0.0,
            level: 0.0,
            pan: 0.0,
            width: 1.0,
            eq: Vec::new(),
        }
    }
}

pub struct Block {
    pub out: PathBuf,
    pub start: usize,
    pub frames: usize,
    /// Where the music ends, and where its reverb tail has faded out.
    pub end: usize,
    pub total: usize,
    /// How much of the cue before the block is rendered and thrown away, for
    /// everything with a memory to settle.
    pub lead: usize,
    pub channels: Vec<Channel>,
    /// A loop, and its gain.
    pub texture: Option<(PathBuf, f64)>,
    pub bpm: f64,
    pub pump: f64,
    pub saturation: f64,
    pub wow_flutter: f64,
    pub eq: Vec<Band>,
    pub highpass_hz: f64,
    pub lowpass_hz: f64,
    pub reverb: f64,
    pub compress: f64,
}

/// Writes the block, followed by the sum of its squared samples.
pub fn run(b: &Block) -> Result<()> {
    let settle = b.start.saturating_sub(b.lead);
    let from = settle.saturating_sub(MARGIN);
    let len = b.start + b.frames + MARGIN - from;

    let env = (b.pump > 0.01).then(|| pump_envelope(from, len, b.bpm, b.pump));
    let mut x = vec![[0f32; 2]; len];
    for channel in &b.channels {
        let gain = channel.gain as f32;
        let env = env.as_ref().filter(|_| channel.pumped);
        for (i, (o, s)) in x.iter_mut().zip(join(&channel.pieces, from, len, 0)?).enumerate() {
            let g = env.map_or(gain, |e| gain * e[i]);
            o[0] += s[0] * g;
            o[1] += s[1] * g;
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
    raw::write(&b.out, &out, Some(energy))
}

/// Writes the track's frames.
pub fn track(t: &Track) -> Result<()> {
    let from = t.start.saturating_sub(t.lead);
    let gain = (t.trim * UNITY) as f32;
    let joined = join(&t.sections, from, t.start + t.frames - from, SECTION_FADE)?;
    let mut data: Vec<Frame> = joined.iter().map(|f| f.map(|s| (s * gain) as i32)).collect();
    t.strip.apply(&mut data);
    if t.reverb > 0.01 {
        let amount = t.reverb.clamp(0.0, 1.0);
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
    raw::write(&t.out, &to_float(&data[t.start - from..]), None)
}

fn to_float(data: &[Frame]) -> Vec<[f32; 2]> {
    data.iter().map(|f| f.map(|s| (s as f64 / UNITY) as f32)).collect()
}

impl Strip {
    fn apply(&self, data: &mut [Frame]) {
        if self.drive > 0.0 && self.level > 0.0 {
            let shape = Drive::new(self.drive, self.level * UNITY);
            for s in data.iter_mut().flatten() {
                *s = shape.at(*s);
            }
        }
        let low_cut = (self.low_cut_hz >= 10.0).then(|| Biquad::highpass(self.low_cut_hz));
        let high_cut = (self.high_cut_hz < 19999.0).then(|| Biquad::lowpass(self.high_cut_hz));
        let bands = self.eq.iter().map(Biquad::band);
        for filter in low_cut.into_iter().chain(bands).chain(high_cut) {
            fx::filter(data, filter, None);
        }
        if self.pan != 0.0 || self.width != 1.0 {
            let pan = self.pan.clamp(-1.0, 1.0);
            // constant power, and unity in the middle
            let angle = (pan + 1.0) * PI / 4.0;
            let (left, right) = (angle.cos() * 2f64.sqrt(), angle.sin() * 2f64.sqrt());
            for f in data {
                let mid = (f[0] as f64 + f[1] as f64) / 2.0;
                let side = (f[0] as f64 - f[1] as f64) / 2.0 * self.width;
                *f = [((mid + side) * left) as i32, ((mid - side) * right) as i32];
            }
        }
    }
}

/// Saturation that keeps the stem about as loud as it was, so that `drive`
/// changes its harshness and not its place in the mix.
struct Drive {
    push: f64,
    scale: f64,
}

impl Drive {
    fn new(amount: f64, level: f64) -> Drive {
        // from barely touching the peaks to nearly square
        let push = 0.3 * 40f64.powf(amount);
        // the RMS of tanh(push * x) for noise-like x of RMS 1
        let (mut power, mut weight) = (0.0, 0.0);
        for i in -40..=40 {
            let x = i as f64 / 10.0;
            let p = (-x * x / 2.0).exp();
            power += p * (push * x).tanh().powi(2);
            weight += p;
        }
        Drive { push: push / level, scale: level / (power / weight).sqrt() }
    }

    #[inline(always)]
    fn at(&self, s: i32) -> i32 {
        ((s as f64 * self.push).tanh() * self.scale) as i32
    }
}

/// Sections laid end to end, each fading into the next over the `overlap`
/// they have, if any.
fn join(sections: &[Section], from: usize, len: usize, overlap: usize) -> Result<Vec<[f32; 2]>> {
    let mut out = vec![[0f32; 2]; len];
    for section in sections {
        let file = raw::Raw::open(&section.path)?;
        let (start, end) = (section.start, section.start + file.frames);
        let (lo, hi) = (start.max(from), end.min(from + len));
        if lo >= hi {
            continue;
        }
        let fade = |distance: usize| match overlap {
            0 => 1.0,
            _ => ((distance as f32 + 0.5) / overlap as f32).min(1.0),
        };
        for (at, s) in (lo..hi).zip(file.read(lo - start, hi - lo)?) {
            // the song's first section has nothing to fade in from; its last
            // one fades past the end of the song
            let rising = if start == 0 { 1.0 } else { fade(at - start) };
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

/// Highpass, equalizer, lowpass, glue reverb and compression.
fn master(x: &[[f32; 2]], b: &Block) -> Vec<[f32; 2]> {
    let mut data: Vec<Frame> = x.iter().map(|f| f.map(|s| (s as f64 * UNITY) as i32)).collect();
    let lowpass = (b.lowpass_hz < 19000.0).then(|| Biquad::lowpass(b.lowpass_hz));
    for band in &b.eq {
        fx::filter(&mut data, Biquad::band(band), None);
    }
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
    to_float(&data)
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
