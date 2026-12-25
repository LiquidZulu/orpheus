//! Effects on how loud things are.

use super::filters::{Biquads, Design, Section};
use super::math::{to_db, to_gain};
use super::{from_db, keep, ride_steps, Effect, Sound};
use crate::curve::steps;
use crate::SR;

/// Multiply both channels by a gain that is worked out frame by frame.
fn ride(x: &mut Sound, gains: &[f32]) {
    for ch in &mut x.ch {
        ch.iter_mut().zip(gains).for_each(|(s, g)| *s *= g);
    }
}

fn ride_db(x: &mut Sound, mut db: Vec<f32>) {
    db.iter_mut().for_each(|v| *v = to_gain(*v));
    ride(x, &db);
}

pub fn amplify(x: &mut Sound, e: &Effect) {
    let gain = e.get("gain_db");
    match gain.still() {
        Some(db) => {
            let gain = from_db(db) as f32;
            x.ch.iter_mut().flatten().for_each(|s| *s *= gain);
        }
        None => {
            let db = e.line("gain_db", x);
            ride_db(x, db);
        }
    }
}

/// `gain` is measured on the busiest section, by stems.py.
pub fn normalize(x: &mut Sound, e: &Effect) {
    let more = 20.0 * e.first("gain", x.from).log10() as f32;
    let mut db = e.line("level", x);
    db.iter_mut().for_each(|d| *d += more);
    ride_db(x, db);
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
    l.iter().zip(r).map(|(l, r)| to_db(l.abs().max(r.abs()).max(1e-6))).collect()
}

/// How far a level is over a threshold, easing in over the knee.
#[inline(always)]
fn over(level: f32, threshold: f32, knee: f32) -> f32 {
    let over = level - threshold;
    let knee = knee.max(0.01);
    let into = (over + knee / 2.0).clamp(0.0, knee);
    into * into / (2.0 * knee) + (over - knee / 2.0).max(0.0)
}

/// Where the peaks of music are, in dB over its RMS.
const USUAL_PEAK: f32 = 9.0;

pub fn compressor(x: &mut Sound, e: &Effect) {
    let mut level = level_db(x);
    let look = (e.first("lookahead_ms", x.from) / 1000.0 * SR as f64) as usize;
    level.resize(x.len() + look, *level.last().unwrap());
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
        let more = back + makeup;
        for (d, &heard) in db[at..at + n].iter_mut().zip(&level[at + look..]) {
            *d = slope * over(heard, threshold, knee);
        }
        for d in &mut db[at..at + n] {
            // no branch: which way it goes is anyone's guess
            let keep = release + (attack - release) * (*d < held) as u8 as f32;
            held = *d + (held - *d) * keep;
            *d = held + more;
        }
    }
    ride_db(x, db);
}

/// Nothing gets past the ceiling: the gain comes down over the lookahead, so
/// that it is there when the peak is, and without a corner to hear.
pub fn limiter(x: &mut Sound, e: &Effect) {
    let push = e.line("gain_db", x);
    let mut level = level_db(x);
    level.iter_mut().zip(&push).for_each(|(l, g)| *l += g);
    let look = ((e.first("lookahead_ms", x.from) / 1000.0 * SR as f64) as usize).max(1);
    let ceilings = e.line("ceiling", x);
    let knee = e.first("knee", x.from) as f32;
    let release = keep(e.first("release_ms", x.from) / 1000.0) as f32;
    // what each frame needs; a knee starts below the ceiling to end at it
    let want: Vec<f32> = level
        .iter()
        .zip(&ceilings)
        .map(|(&l, c)| -over(l, c - knee / 2.0, knee).max(l - c).max(0.0))
        .collect();
    // the most that any frame up to `look` ahead needs, which then lets go slowly
    let mut lowest = lowest_ahead(&want, look + 1);
    let mut held = 0f32;
    for w in &mut lowest {
        held = (*w + (held - *w) * release).min(*w);
        *w = held;
    }
    // and averaged over as long: at the peak, all of the average is at its need
    let window = look + 1;
    let mut sum = 0f64;
    let mut db = vec![0f32; x.len()];
    let start = window.min(x.len());
    for i in 0..start {
        sum += lowest[i] as f64;
        db[i] = (sum / (i + 1) as f64) as f32;
    }
    let share = 1.0 / window as f64;
    for ((d, new), old) in db[start..].iter_mut().zip(&lowest[start..]).zip(&lowest) {
        sum += *new as f64 - *old as f64;
        *d = (sum * share) as f32;
    }
    db.iter_mut().zip(&push).for_each(|(d, g)| *d += g);
    ride_db(x, db);
}

/// The least of each `window` of values, from each on. By van Herk's trick, which
/// takes the same time for any window: it is the least to the end of one stretch
/// or from the start of the next.
fn lowest_ahead(x: &[f32], window: usize) -> Vec<f32> {
    let (mut to_end, mut from_start) = (x.to_vec(), x.to_vec());
    for (e, s) in to_end.chunks_mut(window).zip(from_start.chunks_mut(window)) {
        for i in (1..e.len()).rev() {
            e[i - 1] = e[i - 1].min(e[i]);
        }
        for i in 1..s.len() {
            s[i] = s[i].min(s[i - 1]);
        }
    }
    let last = x.len() - 1;
    let end = from_start[last];
    for (i, e) in to_end.iter_mut().enumerate() {
        *e = e.min(if i + window <= last { from_start[i + window - 1] } else { end });
    }
    to_end
}

/// The level of a sound over the last 10 ms or so, in dB.
fn loudness_db(x: &Sound) -> Vec<f32> {
    let keep = keep(0.005) as f32;
    let mut power = 0f32;
    let [l, r] = &x.ch;
    let mut out: Vec<f32> = l
        .iter()
        .zip(r)
        .map(|(l, r)| {
            let now = (l * l + r * r) / 2.0;
            power = now + (power - now) * keep;
            power
        })
        .collect();
    out.iter_mut().for_each(|p| *p = 0.5 * to_db(p.max(1e-12)));
    out
}

/// 1 where `level` is above the threshold or was until `hold` ago, 0 elsewhere,
/// going from one to the other in the given times.
fn gate(level: &[f32], threshold: &[f32], hold_s: f64, rise_s: f64, fall_s: f64) -> Vec<f32> {
    // a one-pole follower is all but there after three times its constant
    let (rise, fall) = (keep(rise_s / 3.0) as f32, keep(fall_s / 3.0) as f32);
    let hold = (hold_s * SR as f64) as usize;
    let (mut open, mut left) = (0f32, 0usize);
    level
        .iter()
        .zip(threshold)
        .map(|(l, t)| {
            left = if l > t { hold + 1 } else { left.saturating_sub(1) };
            let want = if left > 0 { 1.0 } else { 0.0 };
            open = want + (open - want) * if left > 0 { rise } else { fall };
            open
        })
        .collect()
}

pub fn auto_duck(x: &mut Sound, e: &Effect, key: &Sound) {
    let at = |name| e.first(name, x.from);
    let ducked = gate(
        &loudness_db(key), &e.line("threshold", x), at("pause_ms") / 1000.0,
        at("fade_down_ms") / 1000.0, at("fade_up_ms") / 1000.0,
    );
    let db: Vec<f32> =
        ducked.iter().zip(e.line("amount_db", x)).map(|(d, a)| d * a).collect();
    ride_db(x, db);
}

pub fn noise_gate(x: &mut Sound, e: &Effect) {
    let at = |name| e.first(name, x.from);
    let open = gate(
        &loudness_db(x), &e.line("threshold", x), at("hold_ms") / 1000.0,
        at("attack_ms") / 1000.0, at("release_ms") / 1000.0,
    );
    let db: Vec<f32> = open
        .iter()
        .zip(e.line("reduction_db", x))
        .map(|(o, r)| (o - 1.0) * r)
        .collect();
    let hz = at("above_hz");
    if hz < 20.0 {
        return ride_db(x, db);
    }
    // only what is above: the rest is taken out, and put back as it was
    let mut low = Sound { ch: x.ch.clone(), from: x.from };
    Biquads::new(vec![Section::lowpass(hz, 0.5f64.sqrt()); 2]).run(&mut low);
    for (s, l) in x.ch.iter_mut().zip(&low.ch) {
        s.iter_mut().zip(l).for_each(|(s, l)| *s -= l);
    }
    ride_db(x, db);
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
        let mut held = [0f32; 2];
        for (at, n, frame) in steps(x.from, x.len()) {
            let left = along(end - frame as f64, fall);
            // from all there is down to 100 Hz
            let hz = 100.0 * 200f64.powf(left);
            let open = 1.0 - (-2.0 * std::f64::consts::PI * hz / SR as f64).exp();
            let open = if left >= 1.0 { 1.0 } else { open as f32 };
            for (ch, held) in x.ch.iter_mut().zip(&mut held) {
                for s in &mut ch[at..at + n] {
                    *held += (*s - *held) * open;
                    *s = *held;
                }
            }
        }
    }
    ride_steps(x, |frame| {
        let frame = frame as f64;
        (shape(along(frame, rise)) * shape(along(end - frame, fall))) as f32
    });
}
