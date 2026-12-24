//! Effects that swing. `phase` counts their turns from the start of the song
//! (effects.py): by the clock, or in time with the music.

use std::f64::consts::PI;

use super::{from_db, Effect, Sound};
use crate::curve::steps;
use crate::SR;

/// A wave from -1 to 1 over one turn.
fn wave(kind: &str, turn: f64) -> f64 {
    let t = turn.rem_euclid(1.0);
    match kind {
        "triangle" => 1.0 - 4.0 * ((t + 0.25).fract() - 0.5).abs(),
        "sawtooth" => 2.0 * t - 1.0,
        "inverse sawtooth" => 1.0 - 2.0 * t,
        "square" => if t < 0.5 { 1.0 } else { -1.0 },
        _ => (2.0 * PI * t).sin(),
    }
}

pub fn tremolo(x: &mut Sound, e: &Effect) {
    let kind = e.word("wave");
    let start = e.first("start", x.from) / 360.0;
    // corners are rounded off over a few ms, or they would click
    let soft = super::keep(0.002);
    let mut held = None;
    let mut settings = e.get("phase").follow(x.from).zip(e.get("depth").follow(x.from));
    for i in 0..x.len() {
        let (turn, depth) = settings.next().unwrap();
        let want = 1.0 - depth * (0.5 - 0.5 * wave(kind, turn + start));
        let was = held.unwrap_or(want);
        let g = want + (was - want) * soft;
        held = Some(g);
        x.ch[0][i] *= g as f32;
        x.ch[1][i] *= g as f32;
    }
}

/// Notches that wander up and down, from allpass filters in a row.
pub fn phaser(x: &mut Sound, e: &Effect) {
    let stages = (e.first("stages", x.from) / 2.0).round() as usize * 2;
    let start = e.first("start", x.from) / 360.0;
    let (phase, depth, feedback) = (e.get("phase"), e.get("depth"), e.get("feedback"));
    let mix = e.get("mix");
    let mut memory = vec![[0f32; 2]; stages];
    let mut back = [0f32; 2];
    let coefficient = |frame: usize| {
        let swing = 0.5 + 0.5 * wave("sine", phase.at(frame) + start);
        // between 200 Hz and four octaves up
        let hz = 200.0 * 2f64.powf(4.5 * (swing * depth.at(frame)));
        let w = (PI * hz / SR as f64).tan();
        ((w - 1.0) / (w + 1.0)) as f32
    };
    for (at, n, frame) in steps(x.from, x.len()) {
        let (a0, a1) = (coefficient(frame), coefficient(frame + crate::curve::STEP));
        let (feed, wet) = (feedback.at(frame) as f32, mix.at(frame) as f32);
        for i in at..at + n {
            let along = (x.from + i - frame) as f32 / crate::curve::STEP as f32;
            let a = a0 + (a1 - a0) * along;
            for c in 0..2 {
                let dry = x.ch[c][i];
                let mut v = dry + back[c] * feed;
                for m in &mut memory {
                    let y = a * v + m[c];
                    m[c] = v - a * y;
                    v = y;
                }
                back[c] = v;
                x.ch[c][i] = dry + (v - dry) * wet;
            }
        }
    }
}

/// A resonant filter that opens and closes.
pub fn wahwah(x: &mut Sound, e: &Effect) {
    let start = e.first("start", x.from) / 360.0;
    let (phase, depth, mix) = (e.get("phase"), e.get("depth"), e.get("mix"));
    let gain = from_db(e.first("output_db", x.from)) as f32;
    let mut memory = [[0f32; 2]; 2];
    for (at, n, frame) in steps(x.from, x.len()) {
        let swing = wave("sine", phase.at(frame) + start);
        let hz = e.get("hz").at(frame) * 2f64.powf(2.0 * depth.at(frame) * swing);
        let g = (PI * hz.clamp(20.0, 18000.0) / SR as f64).tan() as f32;
        let k = 1.0 / e.get("resonance").at(frame) as f32;
        let a = 1.0 / (1.0 + g * (g + k));
        let wet = mix.at(frame) as f32;
        for i in at..at + n {
            for c in 0..2 {
                // Zavalishin's state variable filter, which may be moved about
                let [m1, m2] = &mut memory[c];
                let v0 = x.ch[c][i];
                let v3 = v0 - *m2;
                let v1 = a * (*m1 + g * v3);
                let v2 = *m2 + g * v1;
                *m1 = 2.0 * v1 - *m1;
                *m2 = 2.0 * v2 - *m2;
                // the band around it, and what is below
                let y = (v2 * 0.5 + v1 * k.sqrt()) * gain;
                x.ch[c][i] = v0 + (y - v0) * wet;
            }
        }
    }
}
