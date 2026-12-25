//! Bending the wave. Corners make overtones without end, and those above half
//! the sample rate would come back as noise that has nothing to do with the
//! note: so it is done at four times the rate.

use std::f64::consts::PI;

use super::filters::{Biquads, Design, Section};
use super::math::{angle, exp, sine, tanh, to_db, to_gain};
use super::{from_db, Effect, Sound};

const TIMES: usize = 4;
/// Of the filter between the rates, for each of the phases.
const TAPS: usize = 16;

/// A lowpass at half of the lower rate, TAPS * TIMES long, scaled to 1.
fn between() -> Vec<f32> {
    let n = TAPS * TIMES;
    let raw: Vec<f64> = (0..n)
        .map(|i| {
            let t = i as f64 - (n - 1) as f64 / 2.0;
            let sinc = (PI * t * 0.92 / TIMES as f64).sin() / (PI * t);
            let w = 2.0 * PI * (i as f64 + 0.5) / n as f64;
            sinc * (0.42 - 0.5 * w.cos() + 0.08 * (2.0 * w).cos())
        })
        .collect();
    let sum: f64 = raw.iter().sum();
    raw.iter().map(|v| (v / sum) as f32).collect()
}

/// Bend every sample. Each kind has a loop of its own, of plain arithmetic: a
/// table would be read one sample at a time, which takes three times as long.
fn bend(kind: &str, amount: f32, x: &mut [f32]) {
    #[inline(always)]
    fn each(x: &mut [f32], f: impl Fn(f32) -> f32) {
        x.iter_mut().for_each(|v| *v = f(*v));
    }
    // 1 is the usual level: from hardly touched to all but square
    let push = 0.15 * 100f32.powf(amount);
    match kind {
        "hard clip" => each(x, |x| (x * push).clamp(-1.0, 1.0)),
        "soft clip" => each(x, |x| {
            let v = x * push;
            let v2 = v * v;
            v / (1.0 + v2 * v2).sqrt().sqrt()
        }),
        "soft overdrive" => each(x, |x| tanh(x * push)),
        "medium overdrive" => each(x, |x| angle(x * push * 1.5, 1.0) * 4.0),
        "hard overdrive" => each(x, |x| (1.0 - exp(-(x * push * 2.0).abs())).copysign(x)),
        "cubic" => each(x, |x| {
            let v = (x * push * 0.7).clamp(-1.0, 1.0);
            1.5 * v - 0.5 * v * v * v
        }),
        "even harmonics" => {
            let off = 0.6 * amount.sqrt();
            each(x, |x| {
                let v = x * push * 0.8;
                tanh(v + off) + 0.15 * v.abs().min(1.0) * amount
            });
        }
        // folds back over itself, two and a half times at most
        "expand and compress" => each(x, |x| sine((x * push * 0.19).clamp(-1.25, 1.25))),
        "leveller" => {
            // quiet things louder, but not the very quietest
            let power = 1.0 / (1.0 + 4.0 * amount);
            each(x, |x| {
                let v = x.abs();
                (to_gain(to_db(v + 1e-4) * power) * (v / (v + 0.003))).copysign(x)
            });
        }
        "rectifier" => each(x, |x| {
            let v = (x * 0.4).clamp(-1.5, 1.5);
            v.max(0.0) + v.min(0.0) * (1.0 - 2.0 * amount)
        }),
        // hard limiter: the cut-off tops come back a little
        _ => each(x, |x| {
            let v = x * push;
            let cut = v.clamp(-1.0, 1.0);
            cut + 0.15 * tanh(v - cut)
        }),
    }
}

/// What keeps noise of level 1 as loud as it was.
fn level(kind: &str, amount: f32) -> f32 {
    let mut y: Vec<f32> = (-60..=60).map(|i| i as f32 / 15.0).collect();
    let weights: Vec<f32> = y.iter().map(|x| (-x * x / 2.0).exp()).collect();
    bend(kind, amount, &mut y);
    let weight: f32 = weights.iter().sum();
    let mean = |f: fn(f32) -> f32| y.iter().zip(&weights).map(|(y, w)| f(*y) * w).sum::<f32>() / weight;
    1.0 / (mean(|y| y * y) - mean(|y| y).powi(2)).max(1e-9).sqrt()
}

/// out[i] is the sum of x[i + t] * taps[t].
fn filter(x: &[f32], taps: &[f32; TAPS], out: &mut [f32]) {
    // a sum has to wait for the last one, so there are many of them going
    const AT_ONCE: usize = 64;
    assert!(x.len() >= out.len() + TAPS + AT_ONCE);
    for (k, out) in out.chunks_mut(AT_ONCE).enumerate() {
        let x: &[f32; TAPS + AT_ONCE] = x[k * AT_ONCE..][..TAPS + AT_ONCE].try_into().unwrap();
        let mut sums = [0f32; AT_ONCE];
        for t in 0..TAPS {
            for i in 0..AT_ONCE {
                sums[i] += x[i + t] * taps[t];
            }
        }
        out.copy_from_slice(&sums[..out.len()]);
    }
}

pub fn distortion(x: &mut Sound, e: &Effect) {
    let amount = e.first("amount", x.from).clamp(0.0, 1.0);
    let (kind, amount) = (e.word("kind"), amount as f32);
    let output = from_db(e.first("output_db", x.from)) as f32 * level(kind, amount);
    let between = between();
    // The sound at four times the rate is kept as four at the old one, each a
    // quarter of a frame later than the last. Going up, each comes from its own
    // taps; going down, each adds its share.
    let up: [[f32; TAPS]; TIMES] = std::array::from_fn(|p| {
        std::array::from_fn(|t| between[(TAPS - 1 - t) * TIMES + p] * TIMES as f32)
    });
    let down: [[f32; TAPS]; TIMES] =
        std::array::from_fn(|p| std::array::from_fn(|t| between[TAPS * TIMES - 1 - p - t * TIMES]));
    let mut wet = x.same_size();
    const BLOCK: usize = 1024;
    const ROOM: usize = 2 * TAPS + 128;
    let mut some = vec![0f32; BLOCK + 2 * ROOM];
    let mut high = vec![0f32; BLOCK + 2 * ROOM];
    let mut share = vec![0f32; BLOCK];
    for (ch, out) in x.ch.iter().zip(&mut wet.ch) {
        for (b, out) in out.chunks_mut(BLOCK).enumerate() {
            // from TAPS - 1 frames before the block to some after it
            let start = b * BLOCK;
            let (skip, from) = ((TAPS - 1).saturating_sub(start), start.saturating_sub(TAPS - 1));
            let n = (some.len() - skip).min(ch.len() - from);
            some[..skip].fill(0.0);
            some[skip..skip + n].copy_from_slice(&ch[from..from + n]);
            some[skip + n..].fill(0.0);
            for p in 0..TIMES {
                filter(&some, &up[p], &mut high[..BLOCK + ROOM]);
                bend(kind, amount, &mut high[..BLOCK + ROOM]);
                filter(&high, &down[p], &mut share[..out.len()]);
                out.iter_mut().zip(&share).for_each(|(o, s)| *o += s * output);
            }
        }
    }
    let mut sections = vec![Section::highpass(8.0, 0.5f64.sqrt())]; // lopsided shapes drift
    let tone = e.first("tone_hz", x.from);
    if tone < 19999.0 {
        sections.push(Section::lowpass(tone, 0.5f64.sqrt()));
    }
    Biquads::new(sections).run(&mut wet);
    x.blend(&wet, e.get("mix"));
}
