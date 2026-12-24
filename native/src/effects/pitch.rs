//! Changing the pitch and not the time: a phase vocoder stretches the sound,
//! with every partial's neighbourhood turned as one (Laroche and Dolson's
//! phase locking), and reading it faster or slower puts it back in time.
//!
//! A phase vocoder remembers everything it has done, which no piece can know.
//! So it starts afresh every few seconds of the song, one run fading into the
//! next.

use std::f64::consts::{PI, TAU};

use super::fft::Fft;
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
        let (start, end) = ((k * RUN).max(lo), ((k + 1) * RUN + FADE).min(hi));
        if start < end {
            run(x, &mut out, k * RUN, (k + 1) * RUN + FADE, e.get("semitones"));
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
    let mut last: Option<(f64, Vec<[f32; 2]>, Vec<f64>)> = None;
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
        let mut heard = vec![[0f32; 2]; bins];
        let mut size = vec![0f32; bins];
        for k in 0..bins {
            let j = (SIZE - k) % SIZE;
            let l = [re[k] + re[j], im[k] - im[j]];
            let r = [im[k] + im[j], re[j] - re[k]];
            let (pl, pr) = (l[0] * l[0] + l[1] * l[1], r[0] * r[0] + r[1] * r[1]);
            heard[k] = if pl >= pr { l } else { r };
            size[k] = pl + pr;
        }
        let mut turn = vec![0f64; bins];
        if let Some((before, was, turned)) = &last {
            let step = read - before;
            let peaks: Vec<usize> = (2..bins - 2)
                .filter(|&k| {
                    size[k] > size[k - 1] && size[k] >= size[k + 1] && size[k] > size[k - 2] && size[k] >= size[k + 2]
                })
                .collect();
            for (n, &p) in peaks.iter().enumerate() {
                let (h, w) = (heard[p], was[p]);
                let moved = ((h[1] * w[0] - h[0] * w[1]) as f64).atan2((h[0] * w[0] + h[1] * w[1]) as f64);
                let usual = TAU * p as f64 / SIZE as f64;
                let off = moved - usual * step;
                let off = off - TAU * (off / TAU).round();
                let speed = usual + if step > 0.0 { off / step } else { 0.0 };
                let angle = turned[p] - moved + speed * hop as f64;
                let lo = if n == 0 { 0 } else { (peaks[n - 1] + p) / 2 + 1 };
                let hi = if n + 1 == peaks.len() { bins } else { (p + peaks[n + 1]) / 2 + 1 };
                turn[lo..hi].fill(angle);
            }
            for k in 1..half {
                let (sin, cos) = (turn[k].sin() as f32, turn[k].cos() as f32);
                let j = SIZE - k;
                (re[k], im[k]) = (re[k] * cos - im[k] * sin, re[k] * sin + im[k] * cos);
                (re[j], im[j]) = (re[j] * cos + im[j] * sin, im[j] * cos - re[j] * sin);
            }
        }
        last = Some((read, heard, turn));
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

/// Between samples, by a cubic through the four around.
#[inline(always)]
pub fn read_at(x: &[f32], place: f64) -> f32 {
    let i = place.floor();
    let u = (place - i) as f32;
    let at = |k: isize| x.get((i as isize + k) as usize).copied().unwrap_or(0.0);
    let (a, b, c, d) = (at(-1), at(0), at(1), at(2));
    b + 0.5 * u * (c - a + u * (2.0 * a - 5.0 * b + 4.0 * c - d + u * (3.0 * (b - c) + d - a)))
}
