//! Bending the wave. Corners make overtones without end, and those above half
//! the sample rate would come back as noise that has nothing to do with the
//! note: so it is done at four times the rate.

use std::f64::consts::PI;

use super::filters::{Biquads, Design, Section};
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

fn shape(kind: &str, amount: f64) -> Box<dyn Fn(f64) -> f64> {
    // 1 is the usual level: from hardly touched to all but square
    let push = 0.15 * 100f64.powf(amount);
    let power = 1.0 + 4.0 * amount;
    match kind {
        "hard clip" => Box::new(move |x| (x * push).clamp(-1.0, 1.0)),
        "soft clip" => Box::new(move |x| {
            let v = x * push;
            v / (1.0 + v.abs().powi(3)).cbrt()
        }),
        "soft overdrive" => Box::new(move |x| (x * push).tanh()),
        "medium overdrive" => Box::new(move |x| (x * push * 1.5).atan() / (PI / 2.0)),
        "hard overdrive" => Box::new(move |x| x.signum() * (1.0 - (-(x * push * 2.0).abs()).exp())),
        "cubic" => Box::new(move |x| {
            let v = (x * push * 0.7).clamp(-1.0, 1.0);
            1.5 * v - 0.5 * v * v * v
        }),
        "even harmonics" => Box::new(move |x| {
            let v = x * push * 0.8;
            (v + 0.6 * amount.sqrt()).tanh() + 0.15 * v.abs().min(1.0) * amount
        }),
        "expand and compress" => Box::new(move |x| (x * push * 1.2).sin()),
        "leveller" => Box::new(move |x| {
            // quiet things louder, but not the very quietest
            let v = x.abs();
            x.signum() * (v + 1e-4).powf(1.0 / power) * (v / (v + 0.003))
        }),
        "rectifier" => Box::new(move |x| {
            let v = (x * 0.4).clamp(-1.5, 1.5);
            if v < 0.0 { v * (1.0 - 2.0 * amount) } else { v }
        }),
        _ => Box::new(move |x| {
            // hard limiter: the cut-off tops come back a little
            let v = x * push;
            let cut = v.clamp(-1.0, 1.0);
            cut + 0.15 * (v - cut).tanh()
        }),
    }
}

/// What keeps noise of level 1 as loud as it was.
fn level(shape: &dyn Fn(f64) -> f64) -> f64 {
    let (mut power, mut mean, mut weight) = (0.0, 0.0, 0.0);
    for i in -60..=60 {
        let x = i as f64 / 15.0;
        let p = (-x * x / 2.0).exp();
        let y = shape(x);
        power += p * y * y;
        mean += p * y;
        weight += p;
    }
    1.0 / (power / weight - (mean / weight).powi(2)).max(1e-9).sqrt()
}

pub fn distortion(x: &mut Sound, e: &Effect) {
    let amount = e.first("amount", x.from).clamp(0.0, 1.0);
    let shape = shape(e.word("kind"), amount);
    let filter = between();
    let scale = level(&*shape);
    let mut wet = x.same_size();
    for (ch, out) in x.ch.iter().zip(&mut wet.ch) {
        let mut high = vec![0f32; ch.len() * TIMES];
        for i in 0..ch.len() {
            for phase in 0..TIMES {
                let mut sum = 0f32;
                for t in 0..TAPS {
                    if i >= t {
                        sum += ch[i - t] * filter[t * TIMES + phase];
                    }
                }
                high[i * TIMES + phase] = shape((sum * TIMES as f32) as f64) as f32;
            }
        }
        // back down, and both filters' delay with it
        let late = TAPS * TIMES - 1;
        for i in 0..ch.len() {
            let mut sum = 0f32;
            for (t, f) in filter.iter().enumerate() {
                let at = i * TIMES + late - t;
                if at < high.len() {
                    sum += high[at] * f;
                }
            }
            out[i] = sum * scale as f32;
        }
    }
    let mut sections = vec![Section::highpass(8.0, 0.5f64.sqrt())]; // lopsided shapes drift
    let tone = e.first("tone_hz", x.from);
    if tone < 19999.0 {
        sections.push(Section::lowpass(tone, 0.5f64.sqrt()));
    }
    Biquads::new(sections).run(&mut wet);
    let gain = from_db(e.first("output_db", x.from)) as f32;
    wet.ch.iter_mut().flatten().for_each(|s| *s *= gain);
    x.blend(&wet, e.get("mix"));
}
