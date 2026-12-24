//! Effects that hear what was, or put it in another order.

use super::filters::{Biquads, Design, Section};
use super::pitch::read_at;
use super::{from_db, Effect, Sound};
use crate::curve::Curve;
use crate::fx::{self, Reverb};
use crate::SR;

/// The dry sound and up to 30 echoes, each a bit quieter and perhaps higher.
pub fn delay(x: &mut Sound, e: &Effect) {
    let count = e.first("echoes", x.from).round() as usize;
    let each = e.get("level_db");
    let semitones = e.first("semitones", x.from);
    let time = e.get("time");
    let dry = Sound { ch: x.ch.clone(), from: x.from };
    let mut away = 0.0; // in delays
    for k in 1..=count {
        away += match e.word("kind") {
            // from the full time down to a fraction of it, or the other way round
            "bouncing" => (count + 1 - k) as f64 / count as f64,
            "reverse bouncing" => k as f64 / count as f64,
            _ => 1.0,
        };
        // no further than three octaves, as in effects.py
        let ratio = 2f64.powf((semitones * k as f64 / 12.0).clamp(-3.0, 3.0));
        for i in 0..x.len() {
            let frame = x.from + i;
            let gain = from_db(each.at(frame) * k as f64) as f32;
            let place = i as f64 - away * time.at(frame) * SR as f64;
            for c in 0..2 {
                x.ch[c][i] += gain
                    * if semitones == 0.0 {
                        read_at(&dry.ch[c], place)
                    } else {
                        shifted(&dry.ch[c], place, frame, ratio)
                    };
            }
        }
    }
}

/// Quick and rough: two heads that run at another speed and take turns jumping
/// back to where they should be.
#[inline(always)]
fn shifted(x: &[f32], place: f64, frame: usize, ratio: f64) -> f32 {
    const GRAIN: f64 = 0.06 * SR as f64;
    let turn = (frame as f64 / GRAIN).fract();
    let head = |t: f64| {
        let w = (std::f64::consts::PI * t).sin().powi(2) as f32;
        read_at(x, place + (t - 0.5) * GRAIN * (ratio - 1.0)) * w
    };
    head(turn) + head((turn + 0.5).fract())
}

pub fn echo(x: &mut Sound, e: &Effect) {
    let (time, decay) = (e.get("time"), e.get("decay"));
    for i in 0..x.len() {
        let frame = x.from + i;
        let place = i as f64 - time.at(frame) * SR as f64;
        if place < 0.0 {
            continue;
        }
        let gain = decay.at(frame) as f32;
        for c in 0..2 {
            let heard = read_at(&x.ch[c][..i], place) * gain;
            x.ch[c][i] += heard;
        }
    }
}

pub fn reverb(x: &mut Sound, e: &Effect) {
    let at = |name| e.first(name, x.from);
    let settings = Reverb {
        reverberance: at("reverberance"),
        damping: at("damping"),
        room: at("room"),
        pre_delay_ms: at("pre_delay_ms"),
    };
    // in the reverb's own numbers, where one is full scale; it is linear
    const UNIT: f64 = (1u32 << 24) as f64;
    let data: Vec<fx::Frame> =
        x.ch[0].iter().zip(&x.ch[1]).map(|(l, r)| [l, r].map(|s| (*s as f64 * UNIT) as i32)).collect();
    let back = (fx::FULL_SCALE / UNIT * 0.5) as f32;
    let mut wet = Sound {
        ch: [0, 1].map(|side| fx::wet(&data, &settings, side).iter().map(|s| s * back).collect()),
        from: x.from,
    };
    // 100% is all of the band there is
    let tone = |percent: f64| 20.0 * (percent / 100.0).max(0.03).log10();
    let (low, high) = (tone(at("tone_low")), tone(at("tone_high")));
    if low < 0.0 || high < 0.0 {
        Biquads::new(vec![Section::shelf(200.0, low, false), Section::shelf(3000.0, high, true)]).run(&mut wet);
    }
    let (wet_db, dry_db, width) = (e.get("wet_db"), e.get("dry_db"), e.get("width"));
    let mut gains = wet_db.follow(x.from).zip(dry_db.follow(x.from)).zip(width.follow(x.from));
    let only = e.word("dry") == "off";
    for i in 0..x.len() {
        let ((w, d), wide) = gains.next().unwrap();
        let (w, d) = (from_db(w) as f32, if only { 0.0 } else { from_db(d) as f32 });
        let (l, r) = (wet.ch[0][i], wet.ch[1][i]);
        let (mid, side) = ((l + r) / 2.0, (l - r) / 2.0 * (wide / 100.0) as f32);
        x.ch[0][i] = x.ch[0][i] * d + (mid + side) * w;
        x.ch[1][i] = x.ch[1][i] * d + (mid - side) * w;
    }
}

/// How long one order fades into the next, against clicks.
const SEAM: usize = 220;

/// Read every slice of the song in another order: `place(slice, since)` is
/// where to read, `since` frames into it. At a cut, the slice before goes on for
/// a moment and fades.
fn reorder(x: &mut Sound, cuts: &[f64], mix: &Curve, place: impl Fn(&[f64], f64) -> f64) {
    let mut out = x.same_size();
    for (s, slice) in cuts.windows(2).enumerate() {
        let lo = (slice[0].round() as usize).max(x.from);
        let hi = (slice[1].round() as usize).min(x.from + x.len());
        for frame in lo..hi {
            let since = frame as f64 - slice[0].round();
            let read = |slice: &[f64], since: f64, c: usize| {
                read_at(&x.ch[c], place(slice, since) - x.from as f64)
            };
            let fade = ((since as f32 + 0.5) / SEAM as f32).min(1.0);
            for c in 0..2 {
                let mut v = read(slice, since, c);
                if fade < 1.0 && s > 0 {
                    let before = &cuts[s - 1..=s];
                    v = v * fade + read(before, since + (slice[0] - before[0]).round(), c) * (1.0 - fade);
                }
                out.ch[c][frame - x.from] = v;
            }
        }
    }
    x.blend(&out, mix);
}

pub fn reverse(x: &mut Sound, e: &Effect) {
    reorder(x, &e.frames("cuts"), e.get("mix"), |slice, since| slice[1].round() - 1.0 - since);
}

/// The first part of a slice, over and over. The cuts are those of the parts,
/// `times` of them to a slice.
pub fn repeat(x: &mut Sound, e: &Effect) {
    let cuts = e.frames("cuts");
    let times = e.first("times", x.from).round() as usize;
    // which part of its slice the first cut is
    let first = e.first("first", x.from) as usize;
    let starts: Vec<f64> =
        (0..cuts.len()).map(|i| cuts[i.saturating_sub((first + i) % times)]).collect();
    let start_of = |cut: f64| starts[cuts.partition_point(|c| *c < cut)];
    reorder(x, &cuts, e.get("mix"), |slice, since| start_of(slice[0]).round() + since);
}

/// Slower, and so lower, from the start of each slice.
pub fn tape_speed(x: &mut Sound, e: &Effect) {
    let speed = e.first("speed", x.from);
    reorder(x, &e.frames("cuts"), e.get("mix"), |slice, since| slice[0].round() + since * speed);
}
