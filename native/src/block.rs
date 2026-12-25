//! `track`: a stretch of one stem with its own effects. `block`: a stretch of
//! the cue, mixed from tracks and mastered. `export`: a cue's blocks to a
//! finished WAV. `stems`: a stretch of the cue again, but each track on its own.
//!
//! Each needs nothing but what is around it one step before, so they can be
//! made in any order and at the same time. Everything with a memory (the
//! reverbs, filters and compressor) starts `lead` early and has settled by
//! its first sample; what is left of the difference to an unbroken
//! render is about 90 dB down. Nothing here may depend on the rest of the
//! cue: whole-cue loudness is a gain applied to finished blocks.

use std::f64::consts::PI;
use std::path::PathBuf;

use crate::curve::{steps, Curve, STEP};
use crate::effects::{self, Effect, Sound};
use crate::fx::{self, Biquad, Frame, Reverb, Shape};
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
    /// Frames after the end that are also rendered, for effects that look ahead.
    pub ahead: usize,
    /// Brings the stem to its reference loudness.
    pub trim: f64,
    pub reverb: Curve,
    /// The amounts a moving reverb blends between.
    pub rooms: Vec<f64>,
    pub strip: Strip,
    /// Overlapping, in order.
    pub sections: Vec<Section>,
    /// Between the equalizer and the stereo controls.
    pub effects: Vec<Effect>,
}

/// A track in the mix.
pub struct Channel {
    pub gain: Curve,
    pub pumped: bool,
    /// End to end, in order.
    pub pieces: Vec<Section>,
    /// For `stems`: the WAV it goes to, if it is wanted.
    pub to: Option<PathBuf>,
}

/// A stem's own tone controls. The defaults change nothing.
pub struct Strip {
    pub low_cut_hz: Curve,
    pub high_cut_hz: Curve,
    /// 0..1, and the level it works around: the stem's usual RMS.
    pub drive: Curve,
    pub level: f64,
    /// -1 (left) .. 1 (right).
    pub pan: Curve,
    /// 0 is mono, 1 as recorded, 2 twice as wide.
    pub width: Curve,
    pub eq: Vec<Band>,
}

/// One band of an equalizer.
pub struct Band {
    pub shape: Shape,
    pub hz: Curve,
    pub db: Curve,
    pub q: Curve,
}

impl Default for Strip {
    fn default() -> Strip {
        Strip {
            low_cut_hz: Curve::Still(0.0),
            high_cut_hz: Curve::Still(20000.0),
            drive: Curve::Still(0.0),
            level: 0.0,
            pan: Curve::Still(0.0),
            width: Curve::Still(1.0),
            eq: Vec::new(),
        }
    }
}

/// A loop under the whole cue.
pub struct Texture {
    pub path: PathBuf,
    pub gain: Curve,
    /// As in `Channel`.
    pub to: Option<PathBuf>,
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
    pub texture: Option<Texture>,
    pub bpm: f64,
    /// How many beats have gone by at each frame, when the tempo moves.
    pub beats: Option<Curve>,
    pub pump: Curve,
    pub saturation: Curve,
    pub wow_flutter: Curve,
    pub eq: Vec<Band>,
    pub highpass_hz: Curve,
    pub lowpass_hz: Curve,
    pub reverb: Curve,
    /// As in `Track`.
    pub rooms: Vec<f64>,
    pub compress: Curve,
    /// On the finished block, and not part of its energy: the loudness gain
    /// that is worked out from that must not undo it.
    pub volume: Curve,
}

/// Writes the block, followed by the sum of its squared samples.
pub fn run(b: &Block) -> Result<()> {
    let settle = b.start.saturating_sub(b.lead);
    let from = settle.saturating_sub(MARGIN);
    let len = b.start + b.frames + MARGIN - from;

    let env = pump(from, len, b);
    let mut x = vec![[0f32; 2]; len];
    for channel in &b.channels {
        add_channel(&mut x, channel, env.as_deref(), from)?;
    }
    if let Some(texture) = &b.texture {
        add_loop(&mut x, texture, from)?;
    }

    saturate(&mut x, &b.saturation, from);
    let x = wow_flutter(&x, from, settle..b.start + b.frames, &b.wow_flutter);
    let mut out = master(&x, b, settle).split_off(b.start - settle);
    fades(&mut out, b);
    let energy = out.iter().flatten().map(|s| (*s as f64).powi(2)).sum();
    follow_volume(&mut out, b);
    raw::write(&b.out, &out, Some(energy))
}

/// How `stems` finishes them.
pub struct Finish {
    /// As in `export`.
    pub gain: f64,
    pub level: f64,
    /// Leave out the master effects and the limiter.
    pub dry: bool,
}

/// Writes each channel that has somewhere to go into its WAV, at its place in
/// the cue.
///
/// Together they are the song. What the master does is either the same for each
/// part as for their sum (filters, reverb, wow), or it is a gain that depends on
/// the sum (saturation, compressor, limiter): that gain is worked out from the
/// whole mix, and every part gets it.
pub fn stems(b: &Block, finish: &Finish) -> Result<()> {
    let settle = b.start.saturating_sub(b.lead);
    let from = settle.saturating_sub(MARGIN);
    let len = b.start + b.frames + MARGIN - from;

    let env = pump(from, len, b);
    // the whole mix first, then the parts that are wanted
    let mut parts = vec![vec![[0f32; 2]; len]];
    let mut files = Vec::new();
    let mut add = |part: Vec<[f32; 2]>, to: &Option<PathBuf>| {
        for (o, s) in parts[0].iter_mut().zip(&part) {
            *o = [o[0] + s[0], o[1] + s[1]];
        }
        if let Some(to) = to {
            parts.push(part);
            files.push(to.clone());
        }
    };
    for channel in &b.channels {
        let mut x = vec![[0f32; 2]; len];
        add_channel(&mut x, channel, env.as_deref(), from)?;
        add(x, &channel.to);
    }
    if let Some(texture) = &b.texture {
        let mut x = vec![[0f32; 2]; len];
        add_loop(&mut x, texture, from)?;
        add(x, &texture.to);
    }

    if !finish.dry {
        share(&mut parts, |mix| saturate(mix, &b.saturation, from));
        let mut frames: Vec<Vec<Frame>> = parts
            .iter()
            .map(|x| tone(&wow_flutter(x, from, settle..b.start + b.frames, &b.wow_flutter), b, settle))
            .collect();
        let (mix, rest) = frames.split_first_mut().unwrap();
        compress(mix, rest, b, settle);
        parts = frames.iter().map(|x| to_float(x)).collect();
    }
    let first = if finish.dry { from } else { settle };
    for x in &mut parts {
        x.drain(..b.start - first);
        x.truncate(b.frames);
        fades(x, b);
        follow_volume(x, b);
        x.iter_mut().flatten().for_each(|s| *s *= finish.gain as f32);
    }
    if !finish.dry {
        share(&mut parts, |mix| mix.iter_mut().flatten().for_each(|s| *s = limit(*s)));
    }
    for (x, file) in parts[1..].iter().zip(files) {
        let level = finish.level as f32;
        wav::Floats::open(&file, b.total)?.write(b.start, x.iter().map(|f| f.map(|s| s * level)))?;
    }
    Ok(())
}

/// Have `shape`, which bends each sample of the mix by itself, act on the parts
/// as the gain that it comes down to.
fn share(parts: &mut [Vec<[f32; 2]>], shape: impl Fn(&mut [[f32; 2]])) {
    let (mix, rest) = parts.split_first_mut().unwrap();
    let before = mix.clone();
    shape(mix);
    for x in rest {
        for ((f, was), is) in x.iter_mut().zip(&before).zip(mix.iter()) {
            for c in 0..2 {
                // in silence there is nothing to bend, only parts that cancel out
                if was[c].abs() > 1e-9 {
                    f[c] *= is[c] / was[c];
                }
            }
        }
    }
}

fn pump(from: usize, len: usize, b: &Block) -> Option<Vec<f32>> {
    match b.pump.still() {
        Some(depth) if depth <= 0.01 => None,
        _ => Some(pump_envelope(from, len, b)),
    }
}

fn add_channel(x: &mut [[f32; 2]], channel: &Channel, env: Option<&[f32]>, from: usize) -> Result<()> {
    let mut gains = channel.gain.follow(from).map(|g| g as f32);
    let env = env.filter(|_| channel.pumped);
    let pieces = join(&channel.pieces, from, x.len(), 0)?;
    for (i, (o, s)) in x.iter_mut().zip(pieces).enumerate() {
        let gain = gains.next().unwrap();
        let g = env.map_or(gain, |e| gain * e[i]);
        o[0] += s[0] * g;
        o[1] += s[1] * g;
    }
    Ok(())
}

fn follow_volume(out: &mut [[f32; 2]], b: &Block) {
    if b.volume.moves() {
        for (f, g) in out.iter_mut().zip(b.volume.follow(b.start)) {
            *f = f.map(|s| s * g as f32);
        }
    }
}

/// Writes the track's frames.
pub fn track(t: &Track) -> Result<()> {
    let from = t.start.saturating_sub(t.lead);
    let gain = (t.trim * UNITY) as f32;
    let long = t.start + t.frames - from;
    let joined = join(&t.sections, from, long + t.ahead, SECTION_FADE)?;
    let mut data: Vec<Frame> = joined.iter().map(|f| f.map(|s| (s * gain) as i32)).collect();
    t.strip.tone(&mut data, from);
    if !t.effects.is_empty() {
        insert(&mut data, t, from)?;
        data.truncate(long);
    }
    t.strip.place(&mut data, from);
    reverb(&mut data, &t.reverb, &t.rooms, from, 0.01, |amount| Reverb {
        reverberance: (amount * 70.0).round_ties_even(),
        damping: 50.0,
        room: (40.0 + amount * 50.0).round_ties_even(),
        pre_delay_ms: 12.0,
    });
    raw::write(&t.out, &to_float(&data[t.start - from..]), None)
}

/// Run a track's effects over it.
fn insert(data: &mut [Frame], t: &Track, from: usize) -> Result<()> {
    let split = |frames: &[[f32; 2]]| Sound {
        ch: [0, 1].map(|c| frames.iter().map(|f| f[c]).collect()),
        from,
    };
    let keys: Vec<Option<Sound>> = t
        .effects
        .iter()
        .map(|e| {
            Ok(match e.key.is_empty() {
                true => None,
                false => {
                    let mut key = split(&join(&e.key, from, data.len(), SECTION_FADE)?);
                    let gain = e.key_gain() as f32;
                    key.ch.iter_mut().flatten().for_each(|s| *s *= gain);
                    Some(key)
                }
            })
        })
        .collect::<Result<_>>()?;
    let mut x = split(&to_float(data));
    effects::run(&mut x, &t.effects, t.strip.level, &keys)?;
    for (i, f) in data.iter_mut().enumerate() {
        *f = [0, 1].map(|c| (x.ch[c][i] as f64 * UNITY) as i32);
    }
    Ok(())
}

fn to_float(data: &[Frame]) -> Vec<[f32; 2]> {
    data.iter().map(|f| f.map(|s| (s as f64 / UNITY) as f32)).collect()
}

/// The reverb an `amount` of 0..1 stands for, made by `room`; none up to `least`.
fn reverb(
    data: &mut [Frame],
    amount: &Curve,
    rooms: &[f64],
    from: usize,
    least: f64,
    room: impl Fn(f64) -> Reverb,
) {
    if let Some(amount) = amount.still() {
        if amount > least {
            fx::reverb(data, &room(amount.clamp(0.0, 1.0)));
        }
        return;
    }
    // each room is heard most at its own amount, and not at all at the next one's
    let blend: Vec<(Reverb, Vec<f32>)> = rooms
        .iter()
        .enumerate()
        .filter(|(_, own)| **own > least)
        .map(|(i, &own)| {
            let below = i.checked_sub(1).map(|k| rooms[k]);
            let above = rooms.get(i + 1).copied();
            let heard = amount.follow(from).take(data.len()).map(|a| {
                let other = if a < own { below } else { above };
                other.map_or(1.0, |o| (1.0 - (a - own) / (o - own)).max(0.0)) as f32
            });
            (room(own), heard.collect())
        })
        .collect();
    fx::moving_reverb(data, &blend);
}

impl Band {
    fn apply(&self, data: &mut [Frame], from: usize) {
        let design = |at| Biquad::band(self.shape, self.hz.at(at), self.db.at(at), self.q.at(at));
        if self.hz.moves() || self.db.moves() || self.q.moves() {
            fx::moving_filter(data, from, design);
        } else {
            fx::filter(data, design(from), None);
        }
    }
}

/// Unmoving cuts at the end of their range are off; moving ones always on,
/// where the ends are out of hearing anyway.
fn cut(data: &mut [Frame], from: usize, hz: &Curve, off: impl Fn(f64) -> bool, design: fn(f64) -> Biquad) {
    match hz.still() {
        Some(hz) if off(hz) => {}
        Some(hz) => fx::filter(data, design(hz), None),
        None => fx::moving_filter(data, from, |at| design(hz.at(at).clamp(0.1, 21000.0))),
    }
}

impl Strip {
    /// Drive, cuts and equalizer.
    fn tone(&self, data: &mut [Frame], from: usize) {
        match self.drive.still() {
            _ if self.level <= 0.0 => {}
            Some(amount) if amount <= 0.0 => {}
            Some(amount) => {
                let shape = Drive::new(amount, self.level * UNITY);
                for s in data.iter_mut().flatten() {
                    *s = shape.at(*s);
                }
            }
            None => self.moving_drive(data, from),
        }
        cut(data, from, &self.low_cut_hz, |hz| hz < 10.0, Biquad::highpass);
        for band in &self.eq {
            band.apply(data, from);
        }
        cut(data, from, &self.high_cut_hz, |hz| hz >= 19999.0, Biquad::lowpass);
    }

    /// Pan and width.
    fn place(&self, data: &mut [Frame], from: usize) {
        if self.pan.still() != Some(0.0) || self.width.still() != Some(1.0) {
            // constant power, and unity in the middle
            let sides = |pan: f64| {
                let angle = (pan.clamp(-1.0, 1.0) + 1.0) * PI / 4.0;
                (angle.cos() * 2f64.sqrt(), angle.sin() * 2f64.sqrt())
            };
            let still = self.pan.still().map(sides);
            let places = self.pan.follow(from).zip(self.width.follow(from));
            for (f, (pan, width)) in data.iter_mut().zip(places) {
                let (left, right) = still.unwrap_or_else(|| sides(pan));
                let mid = (f[0] as f64 + f[1] as f64) / 2.0;
                let side = (f[0] as f64 - f[1] as f64) / 2.0 * width;
                *f = [((mid + side) * left) as i32, ((mid - side) * right) as i32];
            }
        }
    }

    /// Gliding from step to step, and in from nothing: the least drive is
    /// already a little.
    fn moving_drive(&self, data: &mut [Frame], from: usize) {
        let shape = |at| Drive::new(self.drive.at(at).max(0.0), self.level * UNITY);
        let mut amounts = self.drive.follow(from);
        let mut next = shape(from - from % STEP);
        for (at, n, frame) in steps(from, data.len()) {
            let a = std::mem::replace(&mut next, shape(frame + STEP));
            let b = &next;
            for (k, f) in data[at..at + n].iter_mut().enumerate() {
                let along = (from + at + k - frame) as f64 / STEP as f64;
                let now = Drive {
                    push: a.push + (b.push - a.push) * along,
                    scale: a.scale + (b.scale - a.scale) * along,
                };
                let wet = faded_in(amounts.next().unwrap());
                *f = f.map(|s| (s as f64 + (now.at(s) as f64 - s as f64) * wet) as i32);
            }
        }
    }
}

/// How much is heard of an effect that is already something at its least: all
/// of it from 2% up.
fn faded_in(amount: f64) -> f64 {
    (amount / 0.02).clamp(0.0, 1.0)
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
fn pump_envelope(from: usize, len: usize, b: &Block) -> Vec<f32> {
    let beat = 60.0 / b.bpm;
    let mut depths = b.pump.follow(from).map(|depth| (0.75 * depth) as f32);
    let mut duck = |since_beat: f64| {
        1.0 - depths.next().unwrap() * (-since_beat as f32 / PUMP_RELEASE_S).exp()
    };
    let Some(beats) = &b.beats else {
        return (from..from + len)
            .map(|i| duck((i as f64 / SR as f64 / beat).fract() * beat))
            .collect();
    };
    let next = beats.follow(from + 1);
    beats
        .follow(from)
        .zip(next)
        .take(len)
        .map(|(now, next)| duck(now.fract() / (next - now).max(1e-9) / SR as f64))
        .collect()
}

fn add_loop(x: &mut [[f32; 2]], texture: &Texture, from: usize) -> Result<()> {
    let file = raw::Raw::open(&texture.path)?;
    let mut gains = texture.gain.follow(from).map(|g| g as f32);
    let mut done = 0;
    while done < x.len() {
        let at = (from + done) % file.frames;
        let n = (x.len() - done).min(file.frames - at);
        for (o, t) in x[done..].iter_mut().zip(file.read(at, n)?) {
            let gain = gains.next().unwrap();
            o[0] += t[0] * gain;
            o[1] += t[1] * gain;
        }
        done += n;
    }
    Ok(())
}

fn saturate(x: &mut [[f32; 2]], amount: &Curve, from: usize) {
    let shape = |amount: f64| {
        let drive = 1.0 + 4.0 * amount;
        (drive as f32, drive.tanh() as f32)
    };
    match amount.still() {
        Some(amount) if amount <= 0.0 => {}
        Some(amount) => {
            let (drive, norm) = shape(amount);
            x.iter_mut().flatten().for_each(|s| *s = (*s * drive).tanh() / norm);
        }
        None => {
            for (f, amount) in x.iter_mut().zip(amount.follow(from)) {
                let ((drive, norm), wet) = (shape(amount), faded_in(amount) as f32);
                *f = f.map(|s| s + ((s * drive).tanh() / norm - s) * wet);
            }
        }
    }
}

/// Tape-style pitch drift: read `x` (which starts at frame `from`) back at a
/// slowly wandering position, for the frames in `range`.
fn wow_flutter(
    x: &[[f32; 2]],
    from: usize,
    range: std::ops::Range<usize>,
    amount: &Curve,
) -> Vec<[f32; 2]> {
    if amount.still().is_some_and(|amount| amount <= 0.0) {
        return x[range.start - from..range.end - from].to_vec();
    }
    let sr = SR as f64;
    let amounts = amount.follow(range.start);
    range
        .zip(amounts)
        .map(|(i, amount)| {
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
fn master(x: &[[f32; 2]], b: &Block, from: usize) -> Vec<[f32; 2]> {
    let mut data = tone(x, b, from);
    compress(&mut data, &mut [], b, from);
    to_float(&data)
}

/// The part of it that treats a sum like each of its parts.
fn tone(x: &[[f32; 2]], b: &Block, from: usize) -> Vec<Frame> {
    let mut data: Vec<Frame> = x.iter().map(|f| f.map(|s| (s as f64 * UNITY) as i32)).collect();
    for band in &b.eq {
        band.apply(&mut data, from);
    }
    if let (Some(low), Some(high)) = (b.highpass_hz.still(), b.lowpass_hz.still()) {
        // both in one pass
        let lowpass = (high < 19000.0).then(|| Biquad::lowpass(high));
        fx::filter(&mut data, Biquad::highpass(low), lowpass);
    } else {
        cut(&mut data, from, &b.highpass_hz, |_| false, Biquad::highpass);
        cut(&mut data, from, &b.lowpass_hz, |hz| hz >= 19000.0, Biquad::lowpass);
    }
    reverb(&mut data, &b.reverb, &b.rooms, from, 0.001, |amount| Reverb {
        reverberance: (amount * 45.0).round_ties_even(),
        damping: 50.0,
        room: 60.0,
        pre_delay_ms: 8.0,
    });
    data
}

/// `along` gets the same gain as `data`.
fn compress(data: &mut [Frame], along: &mut [Vec<Frame>], b: &Block, from: usize) {
    match b.compress.still() {
        Some(amount) if amount <= 0.001 => {}
        Some(amount) => fx::compand(data, along, 8.0 * amount, UNITY),
        None => fx::moving_compand(data, along, UNITY, from, |at| 8.0 * b.compress.at(at)),
    }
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
