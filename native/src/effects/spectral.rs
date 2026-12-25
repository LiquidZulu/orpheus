//! Effects on the spectrum: short windows, transformed, changed and laid back
//! over each other. The windows stand on a grid that counts from the start of
//! the song.

use std::f64::consts::PI;

use super::fft::Fft;
use super::math::{to_db, to_gain};
use super::{from_db, keep, Effect, Sound};
use crate::SR;

/// Call `change(frame, re, im)` on the spectrum of each window of `size` whose
/// neighbour starts `hop` later (a quarter), left and right as its two parts.
fn windows(x: &mut Sound, size: usize, mut change: impl FnMut(usize, &mut [f32], &mut [f32])) {
    let window = half_window(size);
    let mut out = x.same_size();
    let mut back = Fft::new(size);
    spectra(x, size, |start, frame, re, im| {
        change(frame, re, im);
        back.inverse(re, im);
        lay(&mut out, start, &window, 0.5, re, im);
    });
    x.ch = out.ch;
}

/// The same without a way back: `heard(start, frame, re, im)`.
fn spectra(x: &Sound, size: usize, mut heard: impl FnMut(isize, usize, &mut [f32], &mut [f32])) {
    let hop = size as isize / 4;
    let window = half_window(size);
    let mut fft = Fft::new(size);
    let (mut re, mut im) = (vec![0f32; size], vec![0f32; size]);
    let from = x.from as isize;
    for k in from.div_euclid(hop) - 3..=(from + x.len() as isize) / hop {
        let start = k * hop - from;
        load(x, start, &window, &mut re, &mut im);
        if re.iter().chain(&im).all(|s| *s == 0.0) {
            continue;
        }
        fft.forward(&mut re, &mut im);
        heard(start, (k * hop + size as isize / 2).max(0) as usize, &mut re, &mut im);
    }
}

/// The root of a Hann window: applied before and after.
fn half_window(size: usize) -> Vec<f32> {
    (0..size).map(|i| (PI * i as f64 / size as f64).sin() as f32).collect()
}

pub fn load(x: &Sound, start: isize, window: &[f32], re: &mut [f32], im: &mut [f32]) {
    let (lo, hi) = inside(start, window.len(), x.len());
    let at = if lo < hi { (start + lo as isize) as usize } else { 0 };
    for (part, ch) in [re, im].into_iter().zip(&x.ch) {
        part[..lo].fill(0.0);
        part[hi..].fill(0.0);
        for ((p, s), w) in part[lo..hi].iter_mut().zip(&ch[at..]).zip(&window[lo..hi]) {
            *p = s * w;
        }
    }
}

pub fn lay(out: &mut Sound, start: isize, window: &[f32], scale: f32, re: &[f32], im: &[f32]) {
    let (lo, hi) = inside(start, window.len(), out.len());
    let at = if lo < hi { (start + lo as isize) as usize } else { 0 };
    for (part, out) in [re, im].into_iter().zip(&mut out.ch) {
        for ((o, p), w) in out[at..].iter_mut().zip(&part[lo..hi]).zip(&window[lo..hi]) {
            *o += p * w * scale;
        }
    }
}

/// Which part of a window that starts at `start` lies within `len`.
fn inside(start: isize, size: usize, len: usize) -> (usize, usize) {
    let lo = (-start).clamp(0, size as isize) as usize;
    let hi = (len as isize - start).clamp(0, size as isize) as usize;
    if lo < hi { (lo, hi) } else { (lo, lo) }
}

/// The power in every bin up to the middle, both channels together.
fn powers(re: &[f32], im: &[f32], out: &mut [f32]) {
    let half = re.len() / 2;
    let one = |k: usize| re[k] * re[k] + im[k] * im[k];
    (out[0], out[half]) = (one(0), one(half));
    let (up, down) = (1..half, half + 1..2 * half);
    let there = re[up.clone()].iter().zip(&im[up]);
    let mirrored = re[down.clone()].iter().zip(&im[down]).rev();
    for ((o, (a, b)), (c, d)) in out[1..half].iter_mut().zip(there).zip(mirrored) {
        *o = (a * a + b * b + c * c + d * d) * 0.5;
    }
}

/// Multiply every bin, given the gains up to the middle.
fn weigh(re: &mut [f32], im: &mut [f32], gains: &[f32]) {
    let half = re.len() / 2;
    for part in [re, im] {
        let (low, high) = part.split_at_mut(half + 1);
        low.iter_mut().zip(gains).for_each(|(v, g)| *v *= g);
        high.iter_mut().zip(gains[1..half].iter().rev()).for_each(|(v, g)| *v *= g);
    }
}

const FINE: usize = 2048;

pub fn noise_reduction(x: &mut Sound, e: &Effect) {
    let bins = FINE / 2 + 1;
    let release = keep(0.06).powi(FINE as i32 / 4) as f32;
    let smooth = e.first("smoothing", x.from).round() as usize;
    let residue = e.word("hear") == "what is removed";
    let (mut open, mut gains) = (vec![0f32; bins], vec![0f32; bins]);
    let mut sums = vec![0f32; bins + 2 * smooth + 1];
    // the lowest and highest bins have fewer around them
    let shares: Vec<f32> = (0..bins)
        .map(|k| 1.0 / ((k + smooth).min(bins - 1) - k.saturating_sub(smooth) + 1) as f32)
        .collect();
    // a sine of the usual level comes to this much in its bin
    let unit = (FINE as f32 / 4.0 * 2.0).powi(2);
    windows(x, FINE, |frame, re, im| {
        let threshold = from_db(e.get("threshold").at(frame)).powi(2) as f32 * unit;
        let closed = from_db(-e.get("reduction_db").at(frame)) as f32;
        powers(re, im, &mut gains);
        for (o, p) in open.iter_mut().zip(&gains) {
            *o = (*o * release).max((*p > threshold) as u8 as f32);
        }
        // the mean of those around, from running sums
        let mut sum = 0f32;
        for (i, s) in sums[1..].iter_mut().enumerate() {
            sum += if i >= smooth && i < bins + smooth { open[i - smooth] } else { 0.0 };
            *s = sum;
        }
        let ends = sums.iter().zip(&sums[2 * smooth + 1..]);
        for ((g, (lo, hi)), share) in gains.iter_mut().zip(ends).zip(&shares) {
            let v = closed + (1.0 - closed) * ((hi - lo) * share).clamp(0.0, 1.0);
            *g = if residue { 1.0 - v } else { v };
        }
        weigh(re, im, &gains);
    });
}

/// What is the same in both channels, taken out or left alone.
pub fn center(x: &mut Sound, e: &Effect) {
    let isolate = e.word("action") == "isolate";
    let bin = |hz: f64| (hz / SR as f64 * FINE as f64).round() as usize;
    let half = FINE / 2;
    let mut gains = vec![0f32; half + 1];
    windows(x, FINE, |frame, re, im| {
        let steep = 4.0 / (e.get("strength").at(frame) as f32).max(0.05);
        let (lo, hi) = (bin(e.get("low_hz").at(frame)).max(1), bin(e.get("high_hz").at(frame)).min(half - 1));
        gains.fill(if isolate { 0.0 } else { 1.0 });
        if lo <= hi {
            let mirror = FINE - hi..FINE - lo + 1;
            let there = re[lo..=hi].iter().zip(&im[lo..=hi]);
            let mirrored = re[mirror.clone()].iter().zip(&im[mirror]).rev();
            for ((g, (rk, ik)), (rj, ij)) in gains[lo..=hi].iter_mut().zip(there).zip(mirrored) {
                let (lr, li) = (rk + rj, ik - ij);
                let (rr, ri) = (ik + ij, rj - rk);
                let total = lr * lr + li * li + rr * rr + ri * ri + 1e-20;
                // 0 where only one channel has it, or they are opposite
                let alike = (2.0 * (lr * rr + li * ri) / total).max(1e-6);
                let middle = to_gain(to_db(alike) * steep);
                *g = if isolate { middle } else { 1.0 - middle };
            }
        }
        weigh(re, im, &gains);
    });
}

const COARSE: usize = 1024;

/// The key's loudness, band by band, laid on this track.
pub fn vocoder(x: &mut Sound, e: &Effect, key: &Sound) {
    let bands = e.first("bands", x.from).round() as usize;
    // evenly spaced to the ear, from 60 Hz to 12 kHz
    let mel = |hz: f64| (1.0 + hz / 700.0).ln();
    let edge = |i: usize| {
        let m = mel(60.0) + (mel(12000.0) - mel(60.0)) * i as f64 / bands as f64;
        (700.0 * (m.exp() - 1.0) / SR as f64 * COARSE as f64).round() as usize
    };
    let mut edges: Vec<usize> = (0..=bands).map(edge).collect();
    edges.dedup();
    // The key's levels at every window, to be read beside this track's.
    let count = edges.len() - 1;
    let in_bands = |powers: &[f32], out: &mut [f32]| {
        for (o, w) in out.iter_mut().zip(edges.windows(2)) {
            *o = powers[w[0]..w[1]].iter().sum();
        }
    };
    let half = COARSE / 2;
    let mut power = vec![0f32; half + 1];
    let (mut frames, mut heard) = (Vec::new(), Vec::new());
    spectra(key, COARSE, |_, frame, re, im| {
        powers(re, im, &mut power);
        frames.push(frame);
        let at = heard.len();
        heard.resize(at + count, 0f32);
        in_bands(&power, &mut heard[at..]);
    });
    let mut dry = Sound { ch: x.ch.clone(), from: x.from };
    let release = keep(e.first("release_ms", x.from) / 1000.0).powi(COARSE as i32 / 4) as f32;
    let hiss = e.get("noise");
    let (mut levels, mut own) = (vec![0f32; count], vec![0f32; count]);
    let mut gains = vec![0f32; half + 1];
    let mut seen = 0;
    windows(x, COARSE, |frame, re, im| {
        while seen < frames.len() && frames[seen] < frame {
            seen += 1;
        }
        let now = frames.get(seen).filter(|f| **f == frame);
        let amount = hiss.at(frame) as f32;
        let unit = (COARSE as f32).powi(2) / 8.0;
        powers(re, im, &mut power);
        in_bands(&power, &mut own);
        for (b, w) in edges.windows(2).enumerate() {
            let level = now.map_or(0.0, |_| heard[seen * count + b]) / unit;
            levels[b] = level.max(levels[b] * release);
            // evened out half way, or a dull carrier would only say the vowels
            let g = (levels[b] / (own[b] / unit + 0.02).sqrt()).sqrt() * 2.0;
            gains[w[0]..w[1]].fill(g);
        }
        weigh(re, im, &gains);
        if amount <= 0.0 {
            return;
        }
        for (b, w) in edges.windows(2).enumerate() {
            let size = (levels[b] * unit / (w[1] - w[0]) as f32).sqrt() * amount;
            for k in w[0].max(1)..w[1] {
                let (sin, cos) = turn(frame, k);
                re[k] += cos * size;
                im[k] += sin * size;
                re[COARSE - k] += cos * size;
                im[COARSE - k] -= sin * size;
            }
        }
    });
    dry.blend(x, e.get("mix"));
    x.ch = dry.ch;
}

/// A direction by chance, always the same one for the same window and bin. By a
/// parabola and its square, near enough to a sine for chance.
#[inline(always)]
fn turn(window: usize, bin: usize) -> (f32, f32) {
    let mut h = (window as u32).wrapping_mul(0x9e37_79b1) ^ (bin as u32).wrapping_mul(0x85eb_ca6b);
    h = (h ^ (h >> 15)).wrapping_mul(0x2c1b_3c6d);
    h = (h ^ (h >> 12)).wrapping_mul(0x297a_2d39);
    h ^= h >> 15;
    let wave = |h: u32| {
        let t = h as i32 as f32 * (1.0 / 2_147_483_648.0); // half turns, -1..1
        let y = 4.0 * t * (1.0 - t.abs());
        y * (0.775 + 0.225 * y.abs())
    };
    (wave(h), wave(h.wrapping_add(1 << 30)))
}

/// Paulstretch: long windows whose phases are forgotten, so that only the
/// colour of the sound is left. Within each slice it runs `stretch` times
/// slower, to be in time again at the next.
pub fn smear(x: &mut Sound, e: &Effect) {
    let size = ((e.first("window_s", x.from) * SR as f64) as usize).next_power_of_two();
    let hop = size / 2;
    let window = half_window(size);
    let mut fft = Fft::new(size);
    let cuts = e.frames("cuts");
    let mut out = x.same_size();
    let (mut re, mut im) = (vec![0f32; size], vec![0f32; size]);
    let from = x.from as isize;
    for k in from.div_euclid(hop as isize) - 1..=(from + x.len() as isize) / hop as isize {
        let middle = (k * hop as isize + size as isize / 2) as f64;
        let stretch = e.get("stretch").at(middle.max(0.0) as usize);
        let next = cuts.partition_point(|c| *c <= middle);
        let slice = if next > 0 { cuts[next - 1] } else { middle };
        let read = slice + (middle - slice) / stretch;
        load(x, read as isize - size as isize / 2 - from, &window, &mut re, &mut im);
        if re.iter().chain(&im).all(|s| *s == 0.0) {
            continue;
        }
        fft.forward(&mut re, &mut im);
        let half = size / 2;
        let (re_low, re_high) = re.split_at_mut(half + 1);
        let (im_low, im_high) = im.split_at_mut(half + 1);
        let low = re_low[1..half].iter_mut().zip(&mut im_low[1..half]);
        let high = re_high.iter_mut().zip(im_high).rev();
        for (b, ((r, i), (rj, ij))) in low.zip(high).enumerate() {
            let (sin, cos) = turn(k as usize, b + 1);
            (*r, *i) = (*r * cos - *i * sin, *r * sin + *i * cos);
            (*rj, *ij) = (*rj * cos + *ij * sin, *ij * cos - *rj * sin);
        }
        fft.inverse(&mut re, &mut im);
        // what overlaps has nothing to do with each other, so powers add up;
        // the first window took half of its power away
        lay(&mut out, k * hop as isize - from, &window, 2f32.sqrt(), &re, &im);
    }
    x.blend(&out, e.get("mix"));
}

