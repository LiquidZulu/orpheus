//! Effects on the spectrum: short windows, transformed, changed and laid back
//! over each other. The windows stand on a grid that counts from the start of
//! the song.

use std::f64::consts::PI;

use super::fft::Fft;
use super::{from_db, keep, Effect, Sound};
use crate::SR;

/// Call `change(frame, re, im)` on the spectrum of each window of `size` whose
/// neighbour starts `hop` later (a quarter), left and right as its two parts.
fn windows(x: &mut Sound, size: usize, mut change: impl FnMut(usize, &mut [f32], &mut [f32])) {
    let hop = size / 4;
    let window = half_window(size);
    let mut fft = Fft::new(size);
    let mut out = x.same_size();
    let (mut re, mut im) = (vec![0f32; size], vec![0f32; size]);
    let from = x.from as isize;
    let first = from.div_euclid(hop as isize) - 3;
    let last = (from + x.len() as isize) / hop as isize;
    for k in first..=last {
        let start = k * hop as isize - from;
        load(x, start, &window, &mut re, &mut im);
        if re.iter().chain(&im).all(|s| *s == 0.0) {
            continue;
        }
        fft.forward(&mut re, &mut im);
        change((k * hop as isize + size as isize / 2).max(0) as usize, &mut re, &mut im);
        fft.inverse(&mut re, &mut im);
        lay(&mut out, start, &window, 0.5, &re, &im);
    }
    x.ch = out.ch;
}

/// The root of a Hann window: applied before and after.
fn half_window(size: usize) -> Vec<f32> {
    (0..size).map(|i| (PI * i as f64 / size as f64).sin() as f32).collect()
}

pub fn load(x: &Sound, start: isize, window: &[f32], re: &mut [f32], im: &mut [f32]) {
    let (lo, hi) = inside(start, window.len(), x.len());
    for part in [&mut *re, &mut *im] {
        part[..lo].fill(0.0);
        part[hi..].fill(0.0);
    }
    for i in lo..hi {
        let at = (start + i as isize) as usize;
        re[i] = x.ch[0][at] * window[i];
        im[i] = x.ch[1][at] * window[i];
    }
}

pub fn lay(out: &mut Sound, start: isize, window: &[f32], scale: f32, re: &[f32], im: &[f32]) {
    let (lo, hi) = inside(start, window.len(), out.len());
    for i in lo..hi {
        let at = (start + i as isize) as usize;
        out.ch[0][at] += re[i] * window[i] * scale;
        out.ch[1][at] += im[i] * window[i] * scale;
    }
}

/// Which part of a window that starts at `start` lies within `len`.
fn inside(start: isize, size: usize, len: usize) -> (usize, usize) {
    let lo = (-start).clamp(0, size as isize) as usize;
    let hi = (len as isize - start).clamp(lo as isize, size as isize) as usize;
    (lo, hi)
}

/// The power in bin `k` of both channels together.
#[inline(always)]
fn power(re: &[f32], im: &[f32], k: usize) -> f32 {
    let j = (re.len() - k) % re.len();
    (re[k] * re[k] + im[k] * im[k] + re[j] * re[j] + im[j] * im[j]) / 2.0
}

#[inline(always)]
fn gain(re: &mut [f32], im: &mut [f32], k: usize, g: f32) {
    let j = (re.len() - k) % re.len();
    re[k] *= g;
    im[k] *= g;
    if j != k {
        re[j] *= g;
        im[j] *= g;
    }
}

const FINE: usize = 2048;

pub fn noise_reduction(x: &mut Sound, e: &Effect) {
    let bins = FINE / 2 + 1;
    let release = keep(0.06).powi(FINE as i32 / 4) as f32;
    let smooth = e.first("smoothing", x.from).round() as usize;
    let residue = e.word("hear") == "what is removed";
    let mut open = vec![0f32; bins];
    // a sine of the usual level comes to this much in its bin
    let unit = (FINE as f32 / 4.0 * 2.0).powi(2);
    windows(x, FINE, |frame, re, im| {
        let threshold = from_db(e.get("threshold").at(frame)).powi(2) as f32 * unit;
        let closed = from_db(-e.get("reduction_db").at(frame)) as f32;
        for k in 0..bins {
            let is_open = if power(re, im, k) > threshold { 1.0 } else { 0.0 };
            open[k] = if is_open > open[k] { 1.0 } else { is_open + (open[k] - is_open) * release };
        }
        for k in 0..bins {
            let (lo, hi) = (k.saturating_sub(smooth), (k + smooth).min(bins - 1));
            let near = open[lo..=hi].iter().sum::<f32>() / (hi - lo + 1) as f32;
            let g = closed + (1.0 - closed) * near;
            gain(re, im, k, if residue { 1.0 - g } else { g });
        }
    });
}

/// What is the same in both channels, taken out or left alone.
pub fn center(x: &mut Sound, e: &Effect) {
    let isolate = e.word("action") == "isolate";
    let bin = |hz: f64| (hz / SR as f64 * FINE as f64).round() as usize;
    windows(x, FINE, |frame, re, im| {
        let strength = e.get("strength").at(frame) as f32;
        let (lo, hi) = (bin(e.get("low_hz").at(frame)), bin(e.get("high_hz").at(frame)));
        for k in 0..=FINE / 2 {
            if k < lo || k > hi {
                if isolate {
                    gain(re, im, k, 0.0);
                }
                continue;
            }
            let j = (FINE - k) % FINE;
            let (lr, li) = (re[k] + re[j], im[k] - im[j]);
            let (rr, ri) = (im[k] + im[j], re[j] - re[k]);
            let total = lr * lr + li * li + rr * rr + ri * ri;
            let alike = if total > 0.0 { 2.0 * (lr * rr + li * ri) / total } else { 0.0 };
            // 0 where only one channel has it, or they are opposite
            let middle = alike.max(0.0).powf(4.0 / strength.max(0.05));
            gain(re, im, k, if isolate { middle } else { 1.0 - middle });
        }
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
    // the key's levels at every window, to be read beside this track's
    let mut heard = Vec::new();
    let mut listen = Sound { ch: key.ch.clone(), from: key.from };
    windows(&mut listen, COARSE, |frame, re, im| {
        let levels: Vec<f32> = edges
            .windows(2)
            .map(|w| (w[0]..w[1]).map(|k| power(re, im, k)).sum::<f32>())
            .collect();
        heard.push((frame, levels));
    });
    let mut dry = Sound { ch: x.ch.clone(), from: x.from };
    let release = keep(e.first("release_ms", x.from) / 1000.0).powi(COARSE as i32 / 4) as f32;
    let hiss = e.get("noise");
    let mut levels = vec![0f32; edges.len() - 1];
    let mut seen = 0;
    windows(x, COARSE, |frame, re, im| {
        while seen < heard.len() && heard[seen].0 < frame {
            seen += 1;
        }
        let now = heard.get(seen).filter(|h| h.0 == frame);
        let amount = hiss.at(frame) as f32;
        let unit = (COARSE as f32).powi(2) / 8.0;
        for (b, w) in edges.windows(2).enumerate() {
            let level = now.map_or(0.0, |h| h.1[b]) / unit;
            levels[b] = level.max(levels[b] * release);
            let own = (w[0]..w[1]).map(|k| power(re, im, k)).sum::<f32>() / unit;
            // evened out half way, or a dull carrier would only say the vowels
            let g = (levels[b] / (own + 0.02).sqrt()).sqrt() * 2.0;
            for k in w[0]..w[1] {
                gain(re, im, k, g);
                if amount > 0.0 {
                    let size = (levels[b] * unit / (w[1] - w[0]) as f32).sqrt() * amount;
                    let (sin, cos) = turn(frame, k);
                    re[k] += cos * size;
                    im[k] += sin * size;
                    re[COARSE - k] += cos * size;
                    im[COARSE - k] -= sin * size;
                }
            }
        }
        for k in (0..edges[0]).chain(edges[edges.len() - 1]..=COARSE / 2) {
            gain(re, im, k, 0.0);
        }
    });
    dry.blend(x, e.get("mix"));
    x.ch = dry.ch;
}

/// A direction by chance, always the same one for the same window and bin.
#[inline(always)]
fn turn(window: usize, bin: usize) -> (f32, f32) {
    let mut h = (window as u32).wrapping_mul(0x9e37_79b1) ^ (bin as u32).wrapping_mul(0x85eb_ca6b);
    h = (h ^ (h >> 15)).wrapping_mul(0x2c1b_3c6d);
    h = (h ^ (h >> 12)).wrapping_mul(0x297a_2d39);
    h ^= h >> 15;
    (h as f32 / u32::MAX as f32 * std::f32::consts::TAU).sin_cos()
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
        for b in 1..size / 2 {
            let (sin, cos) = turn(k as usize, b);
            let j = size - b;
            (re[b], im[b]) = (re[b] * cos - im[b] * sin, re[b] * sin + im[b] * cos);
            (re[j], im[j]) = (re[j] * cos + im[j] * sin, im[j] * cos - re[j] * sin);
        }
        fft.inverse(&mut re, &mut im);
        // what overlaps has nothing to do with each other, so powers add up;
        // the first window took half of its power away
        lay(&mut out, k * hop as isize - from, &window, 2f32.sqrt(), &re, &im);
    }
    x.blend(&out, e.get("mix"));
}

