//! Changing the pitch and not the time: a phase vocoder stretches the sound,
//! with every partial's neighbourhood turned as one (Laroche and Dolson's
//! phase locking), and reading it faster or slower puts it back in time.
//!
//! A phase vocoder remembers everything it has done, which no piece can know.
//! So it starts afresh every few seconds of the song, one run fading into the
//! next.

use std::f64::consts::PI;

use super::fft::Fft;
use super::math::{angle, sin_cos};
use super::spectral::{lay, load};
use super::{Effect, Sound};
use crate::curve::Curve;
use crate::SR;

const SIZE: usize = 4096;
/// A run's length, and how long it shares with the next.
pub const RUN: usize = 3 * SR;
const FADE: usize = 2048;

pub fn pitch(x: &mut Sound, e: &Effect) {
    let mut out = x.same_size();
    let (lo, hi) = (x.from, x.from + x.len());
    for k in lo / RUN..=hi / RUN {
        // each run is all there when its turn begins
        let start = (k * RUN).saturating_sub(FADE);
        // one that began before the sound does is only partly heard: effects.py
        // sees to it that nobody needs that
        if start < hi && (start >= lo || lo == 0) {
            run(x, &mut out, start, (k + 1) * RUN, e.get("semitones"));
        }
    }
    x.blend(&out, e.get("mix"));
}

/// Frames a..b of the song, fading in and out.
fn run(x: &Sound, out: &mut Sound, a: usize, b: usize, semitones: &Curve) {
    // where in the stretched sound each frame is read
    let mut place = 0f64;
    let mut fastest = 0f64;
    let mut slowest = f64::MAX;
    let places: Vec<f64> = semitones
        .follow(a)
        .take(b - a)
        .map(|s| {
            let ratio = 2f64.powf(s / 12.0);
            (fastest, slowest) = (fastest.max(ratio), slowest.min(ratio));
            let now = place;
            place += ratio;
            now
        })
        .collect();
    // neither the reading nor the writing may skip more than a quarter window
    let hop = ((SIZE / 4) as f64 * slowest.min(1.0)) as usize;
    let half = SIZE / 2;
    let margin = 8;
    let mut long = Sound { ch: [(); 2].map(|_| vec![0f32; place as usize + 2 * margin]), from: 0 };
    let window: Vec<f32> = (0..SIZE).map(|i| (PI * i as f64 / SIZE as f64).sin() as f32).collect();
    let mut fft = Fft::new(SIZE);
    let (mut re, mut im) = (vec![0f32; SIZE], vec![0f32; SIZE]);
    let bins = half + 1;
    // nothing may be higher than half the sample rate after the shift
    let top = ((bins as f64 / fastest.max(1.0)) as usize).min(bins);
    let (mut heard, mut was) = (vec![[0f32; 2]; bins], vec![[0f32; 2]; bins]);
    // in turns, as are all angles here
    let (mut turn, mut turned) = (vec![0f32; bins], vec![0f32; bins]);
    let mut size = vec![0f32; bins];
    let mut peaks: Vec<usize> = Vec::new();
    let mut before = None;
    let count = (place as usize + half) / hop + 2;
    for f in 0..count {
        // the middle of this window, stretched and in the song
        let to = f * hop;
        let i = places.partition_point(|p| *p < to as f64);
        let read = if i < places.len() { i as f64 } else {
            (places.len() - 1) as f64 + (to as f64 - place) / fastest
        }
        .round();
        let start = a as isize + read as isize - half as isize - x.from as isize;
        load(x, start, &window, &mut re, &mut im);
        fft.forward(&mut re, &mut im);
        // of the louder channel, bin by bin
        let there = re[1..half].iter().zip(&im[1..half]);
        let mirrored = re[half + 1..].iter().zip(&im[half + 1..]).rev();
        let out = heard[1..half].iter_mut().zip(&mut size[1..half]);
        for (((h, s), (rk, ik)), (rj, ij)) in out.zip(there).zip(mirrored) {
            let l = [rk + rj, ik - ij];
            let r = [ik + ij, rj - rk];
            let (pl, pr) = (l[0] * l[0] + l[1] * l[1], r[0] * r[0] + r[1] * r[1]);
            let left = pl >= pr;
            *h = [if left { l[0] } else { r[0] }, if left { l[1] } else { r[1] }];
            *s = pl + pr;
        }
        turn.fill(0.0);
        if let Some(before) = before {
            let step: f64 = read - before;
            // whatever is 80 dB down goes with a neighbour
            let least = size.iter().fold(0f32, |m, s| m.max(*s)) * 1e-8;
            peaks.clear();
            peaks.extend((2..top.min(bins - 2)).filter(|&k| {
                let s = size[k];
                s > least && s > size[k - 1] && s >= size[k + 1] && s > size[k - 2] && s >= size[k + 2]
            }));
            for (n, &p) in peaks.iter().enumerate() {
                let (h, w) = (heard[p], was[p]);
                let moved = angle(h[1] * w[0] - h[0] * w[1], h[0] * w[0] + h[1] * w[1]) as f64;
                let usual = p as f64 / SIZE as f64;
                let off = moved - usual * step;
                let off = off - (off + 0.5).floor();
                let speed = usual + if step > 0.0 { off / step } else { 0.0 };
                let on = turned[p] as f64 - moved + speed * hop as f64;
                let angle = (on - on.floor()) as f32;
                let lo = if n == 0 { 1 } else { (peaks[n - 1] + p) / 2 + 1 };
                let hi = if n + 1 == peaks.len() { half } else { (p + peaks[n + 1]) / 2 + 1 };
                turn[lo..hi].fill(angle);
                // one turn for all of the neighbourhood
                let (sin, cos) = sin_cos(angle);
                for (r, i) in re[lo..hi].iter_mut().zip(&mut im[lo..hi]) {
                    (*r, *i) = (*r * cos - *i * sin, *r * sin + *i * cos);
                }
                let mirror = SIZE - hi + 1..SIZE - lo + 1;
                for (r, i) in re[mirror.clone()].iter_mut().zip(&mut im[mirror]) {
                    (*r, *i) = (*r * cos + *i * sin, *i * cos - *r * sin);
                }
            }
        }
        before = Some(read);
        std::mem::swap(&mut heard, &mut was);
        std::mem::swap(&mut turn, &mut turned);
        if top < bins {
            re[top..=SIZE - top].fill(0.0);
            im[top..=SIZE - top].fill(0.0);
        }
        fft.inverse(&mut re, &mut im);
        lay(&mut long, to as isize - half as isize + margin as isize, &window, hop as f32 / half as f32, &re, &im);
    }
    for (i, p) in places.iter().enumerate() {
        let frame = a + i;
        if frame < x.from || frame >= x.from + x.len() {
            continue;
        }
        let w = |d: usize| ((d as f32 + 0.5) / FADE as f32).min(1.0);
        // the song's first run has nothing to fade in from
        let w = if a == 0 { 1.0 } else { w(i) } * w(b - 1 - frame);
        for c in 0..2 {
            out.ch[c][frame - x.from] += read_at(&long.ch[c], p + margin as f64) * w;
        }
    }
}

/// The cubic through four samples, `u` of the way from the second to the third.
#[inline(always)]
fn cubic([a, b, c, d]: [f32; 4], u: f32) -> f32 {
    b + 0.5 * u * (c - a + u * (2.0 * a - 5.0 * b + 4.0 * c - d + u * (3.0 * (b - c) + d - a)))
}

/// A sound between its samples.
#[inline(always)]
pub fn read_at(x: &[f32], place: f64) -> f32 {
    // all but the ends goes this way, with a single check
    if place >= 1.0 && place < x.len().saturating_sub(2) as f64 {
        let i = place as usize;
        let near: &[f32; 4] = x[i - 1..i + 3].try_into().unwrap();
        return cubic(*near, (place - i as f64) as f32);
    }
    let i = place.floor();
    let at = |k: isize| x.get((i as isize + k) as usize).copied().unwrap_or(0.0);
    cubic([at(-1), at(0), at(1), at(2)], (place - i) as f32)
}

/// Read `out.len()` samples from `place` on, `rate` apart.
pub fn read_along(x: &[f32], place: f64, rate: f64, out: &mut [f32]) {
    if rate.abs() == 1.0 && place.fract() == 0.0 {
        let whole = |i: usize| place as isize + rate as isize * i as isize;
        for (i, o) in out.iter_mut().enumerate() {
            *o = x.get(whole(i) as usize).copied().unwrap_or(0.0);
        }
        return;
    }
    let last = place + rate * out.len() as f64;
    let (lo, hi) = (place.min(last), place.max(last));
    if lo < 2.0 || hi + 4.0 > x.len() as f64 {
        out.iter_mut().enumerate().for_each(|(i, o)| *o = read_at(x, place + rate * i as f64));
        return;
    }
    // near enough to start from is a place that f32 can count from
    let base = lo.floor() - 1.0;
    let near = &x[base as usize..];
    let (start, rate) = (place - base, rate);
    for (i, o) in out.iter_mut().enumerate() {
        let p = start + rate * i as f64;
        // between lo - 1 and hi + 1, which was checked above
        let (k, four) = unsafe {
            let k = p.to_int_unchecked::<i32>();
            let at = |o: i32| *near.get_unchecked((k + o) as usize);
            (k, [at(-1), at(0), at(1), at(2)])
        };
        *o = cubic(four, (p - k as f64) as f32);
    }
}
