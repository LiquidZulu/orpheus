//! Effects on how loud things are.

use std::collections::VecDeque;

use super::filters::{Biquads, Design, Section};
use super::{from_db, keep, Effect, Sound};
use crate::curve::{steps, Curve};
use crate::SR;

/// Multiply both channels by a gain that is worked out frame by frame.
fn ride(x: &mut Sound, gains: &[f32]) {
    for ch in &mut x.ch {
        ch.iter_mut().zip(gains).for_each(|(s, g)| *s *= g);
    }
}

fn ride_db(x: &mut Sound, db: &[f32]) {
    let gains: Vec<f32> = db.iter().map(|&db| from_db(db as f64) as f32).collect();
    ride(x, &gains);
}

pub fn amplify(x: &mut Sound, e: &Effect) {
    let gain = e.get("gain_db");
    match gain.still() {
        Some(db) => {
            let gain = from_db(db) as f32;
            x.ch.iter_mut().flatten().for_each(|s| *s *= gain);
        }
        None => {
            let db: Vec<f32> = gain.follow(x.from).take(x.len()).map(|db| db as f32).collect();
            ride_db(x, &db);
        }
    }
}

/// `gain` is measured on the busiest section, by stems.py.
pub fn normalize(x: &mut Sound, e: &Effect) {
    let gain = e.first("gain", x.from);
    for (i, db) in e.get("level").follow(x.from).take(x.len()).enumerate() {
        let g = (gain * from_db(db)) as f32;
        x.ch[0][i] *= g;
        x.ch[1][i] *= g;
    }
}

pub fn invert(x: &mut Sound, e: &Effect) {
    let which = e.word("channel");
    for (ch, side) in x.ch.iter_mut().zip(["left", "right"]) {
        if which == "both" || which == side {
            ch.iter_mut().for_each(|s| *s = -*s);
        }
    }
}

/// The louder channel, in dB.
fn level_db(x: &Sound) -> Vec<f32> {
    let [l, r] = &x.ch;
    l.iter().zip(r).map(|(l, r)| 20.0 * l.abs().max(r.abs()).max(1e-6).log10()).collect()
}

/// How far a level is over a threshold, easing in over the knee.
#[inline(always)]
fn over(level: f32, threshold: f32, knee: f32) -> f32 {
    let over = level - threshold;
    if over <= -knee / 2.0 {
        0.0
    } else if over >= knee / 2.0 {
        over
    } else {
        (over + knee / 2.0).powi(2) / (2.0 * knee)
    }
}

/// Where the peaks of music are, in dB over its RMS.
const USUAL_PEAK: f32 = 9.0;

pub fn compressor(x: &mut Sound, e: &Effect) {
    let level = level_db(x);
    let look = (e.first("lookahead_ms", x.from) / 1000.0 * SR as f64) as usize;
    let mut db = vec![0f32; x.len()];
    let mut held = 0f32; // the gain so far, without the makeup
    for (at, n, frame) in steps(x.from, x.len()) {
        let now = |name| e.get(name).at(frame) as f32;
        let (threshold, knee, makeup) = (now("threshold"), now("knee"), now("makeup_db"));
        let slope = 1.0 / now("ratio") - 1.0;
        // what the peaks of a track at its usual level lose, they get back, so
        // that the makeup says how much louder it all gets
        let back = -slope * over(USUAL_PEAK, threshold, knee);
        let attack = keep(now("attack_ms") as f64 / 1000.0) as f32;
        let release = keep(now("release_ms") as f64 / 1000.0) as f32;
        for i in at..at + n {
            let heard = level[(i + look).min(level.len() - 1)];
            let want = slope * over(heard, threshold, knee);
            let keep = if want < held { attack } else { release };
            held = want + (held - want) * keep;
            db[i] = held + back + makeup;
        }
    }
    ride_db(x, &db);
}

/// Nothing gets past the ceiling: the gain comes down over the lookahead, so
/// that it is there when the peak is, and without a corner to hear.
pub fn limiter(x: &mut Sound, e: &Effect) {
    let push = e.get("gain_db").follow(x.from);
    let mut level = level_db(x);
    level.iter_mut().zip(push).for_each(|(l, g)| *l += g as f32);
    let look = ((e.first("lookahead_ms", x.from) / 1000.0 * SR as f64) as usize).max(1);
    let ceilings = e.get("ceiling");
    let knee = e.first("knee", x.from) as f32;
    let release = keep(e.first("release_ms", x.from) / 1000.0) as f32;
    // what each frame needs; a knee starts below the ceiling to end at it
    let want: Vec<f32> = level
        .iter()
        .zip(ceilings.follow(x.from))
        .map(|(&l, c)| -over(l, c as f32 - knee / 2.0, knee).max(l - c as f32).max(0.0))
        .collect();
    // the most that any frame up to `look` ahead needs, which then lets go slowly
    let mut queue: VecDeque<usize> = VecDeque::new();
    let mut held = 0f32;
    let mut lowest = vec![0f32; x.len()];
    let mut next = 0;
    for i in 0..x.len() {
        while next < x.len() && next <= i + look {
            while queue.back().is_some_and(|&j| want[j] >= want[next]) {
                queue.pop_back();
            }
            queue.push_back(next);
            next += 1;
        }
        while queue.front().is_some_and(|&j| j < i) {
            queue.pop_front();
        }
        let w = want[*queue.front().unwrap()];
        held = if w < held { w } else { w + (held - w) * release };
        lowest[i] = held;
    }
    // and averaged over as long: at the peak, all of the average is at its need
    let mut sum = 0f64;
    let mut db = vec![0f32; x.len()];
    for i in 0..x.len() {
        sum += lowest[i] as f64;
        if i > look {
            sum -= lowest[i - look - 1] as f64;
        }
        db[i] = (sum / (look + 1).min(i + 1) as f64) as f32;
    }
    db.iter_mut().zip(e.get("gain_db").follow(x.from)).for_each(|(d, g)| *d += g as f32);
    ride_db(x, &db);
}

/// The level of a sound over the last 10 ms or so, in dB.
fn loudness_db(x: &Sound) -> Vec<f32> {
    let keep = keep(0.005) as f32;
    let mut power = 0f32;
    let [l, r] = &x.ch;
    l.iter()
        .zip(r)
        .map(|(l, r)| {
            let now = (l * l + r * r) / 2.0;
            power = now + (power - now) * keep;
            10.0 * power.max(1e-12).log10()
        })
        .collect()
}

/// 1 where `level` is above the threshold or was until `hold` ago, 0 elsewhere,
/// going from one to the other in the given times.
fn gate(level: &[f32], from: usize, threshold: &Curve, hold_s: f64, rise_s: f64, fall_s: f64) -> Vec<f32> {
    // a one-pole follower is all but there after three times its constant
    let (rise, fall) = (keep(rise_s / 3.0) as f32, keep(fall_s / 3.0) as f32);
    let hold = (hold_s * SR as f64) as usize;
    let (mut open, mut left) = (0f32, 0usize);
    level
        .iter()
        .zip(threshold.follow(from))
        .map(|(&l, t)| {
            left = if l > t as f32 { hold + 1 } else { left.saturating_sub(1) };
            let want = if left > 0 { 1.0 } else { 0.0 };
            open = want + (open - want) * if want > open { rise } else { fall };
            open
        })
        .collect()
}

pub fn auto_duck(x: &mut Sound, e: &Effect, key: &Sound) {
    let at = |name| e.first(name, x.from);
    let ducked = gate(
        &loudness_db(key), x.from, e.get("threshold"), at("pause_ms") / 1000.0,
        at("fade_down_ms") / 1000.0, at("fade_up_ms") / 1000.0,
    );
    let db: Vec<f32> =
        ducked.iter().zip(e.get("amount_db").follow(x.from)).map(|(d, a)| d * a as f32).collect();
    ride_db(x, &db);
}

pub fn noise_gate(x: &mut Sound, e: &Effect) {
    let at = |name| e.first(name, x.from);
    let open = gate(
        &loudness_db(x), x.from, e.get("threshold"), at("hold_ms") / 1000.0,
        at("attack_ms") / 1000.0, at("release_ms") / 1000.0,
    );
    let db: Vec<f32> = open
        .iter()
        .zip(e.get("reduction_db").follow(x.from))
        .map(|(o, r)| (o - 1.0) * r as f32)
        .collect();
    let hz = at("above_hz");
    if hz < 20.0 {
        return ride_db(x, &db);
    }
    // only what is above: the rest is taken out, and put back as it was
    let mut low = Sound { ch: x.ch.clone(), from: x.from };
    Biquads::new(vec![Section::lowpass(hz, 0.5f64.sqrt()); 2]).run(&mut low);
    for (s, l) in x.ch.iter_mut().zip(&low.ch) {
        s.iter_mut().zip(l).for_each(|(s, l)| *s -= l);
    }
    ride_db(x, &db);
    for (s, l) in x.ch.iter_mut().zip(&low.ch) {
        s.iter_mut().zip(l).for_each(|(s, l)| *s += l);
    }
}

/// In at the start of the song and out at its end. A studio fade also gets
/// duller as it goes, the way sound does with distance.
pub fn fade(x: &mut Sound, e: &Effect) {
    let at = |name| e.first(name, x.from);
    let (rise, fall) = (at("in_s") * SR as f64, at("out_s") * SR as f64);
    let end = at("end");
    let shape = |t: f64| match e.word("shape") {
        "linear" => t,
        "smooth" => t * t * (3.0 - 2.0 * t),
        "slow start" => t.powi(3),
        _ => 1.0 - (1.0 - t).powi(3), // fast start
    };
    let along = |frame: f64, length: f64| if length <= 0.0 { 1.0 } else { (frame / length).clamp(0.0, 1.0) };
    if (x.from as f64) >= rise && ((x.from + x.len()) as f64) < end - fall {
        return;
    }
    if e.word("style") == "studio" && (x.from + x.len()) as f64 > end - fall {
        let mut keep = [0f32; 2];
        for i in 0..x.len() {
            let left = along(end - (x.from + i) as f64, fall);
            if left >= 1.0 {
                keep = [x.ch[0][i], x.ch[1][i]];
                continue;
            }
            // from all there is down to 100 Hz
            let hz = 100.0 * 200f64.powf(left);
            let open = 1.0 - (-2.0 * std::f64::consts::PI * hz / SR as f64).exp();
            for c in 0..2 {
                keep[c] += (x.ch[c][i] - keep[c]) * open as f32;
                x.ch[c][i] = keep[c];
            }
        }
    }
    let gains: Vec<f32> = (0..x.len())
        .map(|i| {
            let frame = (x.from + i) as f64;
            (shape(along(frame, rise)) * shape(along(end - frame, fall))) as f32
        })
        .collect();
    ride(x, &gains);
}
