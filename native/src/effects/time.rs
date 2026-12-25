//! Effects that hear what was, or put it in another order.

use super::filters::{Biquads, Design, Section};
use super::math::to_gain;
use super::pitch::{read_along, read_at};
use super::{Effect, Sound};
use crate::curve::Curve;
use crate::SR;

/// The dry sound and up to 30 echoes, each a bit quieter and perhaps higher.
pub fn delay(x: &mut Sound, e: &Effect) {
    let count = e.first("echoes", x.from).round() as usize;
    let each = e.line("level_db", x);
    let semitones = e.first("semitones", x.from);
    let time = e.get("time");
    let still = time.still().map(|t| (t * SR as f64).round());
    let times: Vec<f64> = match still {
        Some(_) => Vec::new(),
        None => time.follow(x.from).take(x.len()).map(|t| t * SR as f64).collect(),
    };
    let dry = Sound { ch: x.ch.clone(), from: x.from };
    let mut heard = vec![0f32; x.len()];
    let mut away = 0.0; // in delays
    for k in 1..=count {
        away += match e.word("kind") {
            // from the full time down to a fraction of it, or the other way round
            "bouncing" => (count + 1 - k) as f64 / count as f64,
            "reverse bouncing" => k as f64 / count as f64,
            _ => 1.0,
        };
        if each[0] * k as f32 <= -100.0 && !e.get("level_db").moves() {
            break;
        }
        // no further than three octaves, as in effects.py
        let ratio = 2f64.powf((semitones * k as f64 / 12.0).clamp(-3.0, 3.0));
        for (dry, wet) in dry.ch.iter().zip(&mut x.ch) {
            match still {
                Some(time) if semitones == 0.0 => {
                    let late = (away * time).round() as usize;
                    heard[..late.min(dry.len())].fill(0.0);
                    if late < dry.len() {
                        heard[late..].copy_from_slice(&dry[..dry.len() - late]);
                    }
                }
                Some(time) => shifted(dry, (away * time).round(), x.from, ratio, &mut heard),
                None => {
                    // as if the tape ran at its usual speed: the time moves slowly
                    for (i, (h, t)) in heard.iter_mut().zip(&times).enumerate() {
                        *h = read_at(dry, i as f64 - away * t);
                    }
                    if semitones != 0.0 {
                        let plain = heard.clone();
                        shifted(&plain, 0.0, x.from, ratio, &mut heard);
                    }
                }
            }
            for ((w, h), db) in wet.iter_mut().zip(&heard).zip(&each) {
                *w += h * to_gain(db * k as f32);
            }
        }
    }
}

/// Quick and rough: two heads that run at another speed and take turns jumping
/// back to where they should be, `late` frames ago.
fn shifted(x: &[f32], late: f64, from: usize, ratio: f64, out: &mut [f32]) {
    const GRAIN: usize = SR * 6 / 100;
    let window: Vec<f32> =
        (0..GRAIN).map(|i| (std::f64::consts::PI * i as f64 / GRAIN as f64).sin().powi(2) as f32).collect();
    let mut some = [0f32; GRAIN];
    out.fill(0.0);
    for head in 0..2 {
        // grains stand on a grid that counts from the start of the song
        let offset = head * GRAIN / 2;
        let mut at = 0;
        while at < out.len() {
            let along = (from + at + offset) % GRAIN;
            let n = (GRAIN - along).min(out.len() - at);
            // half a grain in, it reads where it should
            let place = at as f64 - late + (along as f64 - GRAIN as f64 / 2.0) * (ratio - 1.0);
            read_along(x, place, ratio, &mut some[..n]);
            for ((o, s), w) in out[at..at + n].iter_mut().zip(&some).zip(&window[along..]) {
                *o += s * w;
            }
            at += n;
        }
    }
}

pub fn echo(x: &mut Sound, e: &Effect) {
    let (time, decay) = (e.get("time"), e.line("decay", x));
    if let Some(time) = time.still() {
        let late = ((time * SR as f64).round() as usize).max(1);
        for ch in &mut x.ch {
            // a delay's worth at a time only needs what is done already
            for at in (late..ch.len()).step_by(late) {
                let (done, now) = ch.split_at_mut(at);
                for ((n, d), g) in now.iter_mut().zip(&done[at - late..]).zip(&decay[at..]) {
                    *n += d * g;
                }
            }
        }
        return;
    }
    let times: Vec<f64> = time.follow(x.from).take(x.len()).map(|t| t * SR as f64).collect();
    for ch in &mut x.ch {
        for i in 0..ch.len() {
            let place = i as f64 - times[i];
            if place >= 0.0 {
                let heard = read_at(&ch[..i], place) * decay[i];
                ch[i] += heard;
            }
        }
    }
}

/// The same room as the channel's reverb (fx.rs): eight damped combs to a side,
/// then four allpasses. There, each side has combs for either input. But their
/// outputs are only added up, so the sum of the inputs can go through one set:
/// half the work.
fn room(x: &Sound, reverberance: f64, damping: f64, room: f64, pre_delay_ms: f64) -> Sound {
    const COMBS: [usize; 8] = [1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617];
    const ALLPASSES: [usize; 4] = [225, 341, 441, 556];
    const SIDES: usize = 16; // combs of the left, then of the right
    let scale = room / 100.0 * 0.9 + 0.1;
    let a = -1.0 / (1.0f64 - 0.3).ln();
    let b = 100.0 / ((1.0f64 - 0.98).ln() * a + 1.0);
    let feedback = (1.0 - ((reverberance - b) / (a * b)).exp()) as f32;
    let damp = (damping / 100.0 * 0.3 + 0.2) as f32;
    let late = (pre_delay_ms / 1000.0 * SR as f64 + 0.5) as usize;
    let spread = |i: usize, side: usize| side as f64 * if i % 2 == 0 { 12.0 } else { -12.0 };
    let mut rings: [Vec<f32>; SIDES] =
        std::array::from_fn(|i| vec![0.0; (scale * (COMBS[i % 8] as f64 + spread(i, i / 8)) + 0.5) as usize]);
    let mut at = [0usize; SIDES];
    let mut stores = [0f32; SIDES];
    let mut out = x.same_size();
    let input: Vec<f32> = x.ch[0].iter().zip(&x.ch[1]).map(|(l, r)| (l + r) * 0.015).collect();
    let mut i = late.min(input.len());
    while i < input.len() {
        // as far as no ring comes round
        let n = (0..SIDES).map(|c| rings[c].len() - at[c]).min().unwrap().min(input.len() - i);
        {
            let mut c = 0;
            let parts = rings.each_mut().map(|ring| {
                let part = &mut ring[at[c]..at[c] + n];
                c += 1;
                part
            });
            let [left, right] = &mut out.ch;
            for t in 0..n {
                let mut old = [0f32; SIDES];
                for c in 0..SIDES {
                    old[c] = parts[c][t];
                }
                let dry = input[i + t - late];
                let mut new = [0f32; SIDES];
                for c in 0..SIDES {
                    stores[c] = old[c] + (stores[c] - old[c]) * damp;
                    new[c] = dry + stores[c] * feedback;
                }
                for c in 0..SIDES {
                    parts[c][t] = new[c];
                }
                left[i + t] = old[..8].iter().sum();
                right[i + t] = old[8..].iter().sum();
            }
        }
        for c in 0..SIDES {
            at[c] = (at[c] + n) % rings[c].len();
        }
        i += n;
    }
    for (side, ch) in out.ch.iter_mut().enumerate() {
        for k in (0..4).rev() {
            let long = (ALLPASSES[k] as f64 + spread(k, side)) as usize;
            let mut ring = vec![0f32; long];
            for part in ch.chunks_mut(long) {
                for (v, cell) in part.iter_mut().zip(&mut ring) {
                    let old = *cell;
                    *cell = *v + old * 0.5;
                    *v = old - *v;
                }
            }
        }
    }
    out
}

pub fn reverb(x: &mut Sound, e: &Effect) {
    let at = |name| e.first(name, x.from);
    let mut wet = room(x, at("reverberance"), at("damping"), at("room"), at("pre_delay_ms"));
    // 100% is all of the band there is
    let tone = |percent: f64| 20.0 * (percent / 100.0).max(0.03).log10();
    let (low, high) = (tone(at("tone_low")), tone(at("tone_high")));
    if low < 0.0 || high < 0.0 {
        Biquads::new(vec![Section::shelf(200.0, low, false), Section::shelf(3000.0, high, true)]).run(&mut wet);
    }
    let mut lines = ["wet_db", "dry_db", "width"].map(|name| e.line(name, x));
    let [wet_db, dry_db, width] = &mut lines;
    let only = if e.word("dry") == "off" { 0.0 } else { 1.0 };
    wet_db.iter_mut().for_each(|g| *g = to_gain(*g) * 0.5); // as loud as the channel's
    dry_db.iter_mut().for_each(|g| *g = to_gain(*g) * only);
    width.iter_mut().for_each(|g| *g *= 0.01);
    let [xl, xr] = &mut x.ch;
    let [wl, wr] = &wet.ch;
    let sounds = xl.iter_mut().zip(xr).zip(wl.iter().zip(wr));
    for (((xl, xr), (l, r)), ((w, d), wide)) in sounds.zip(wet_db.iter().zip(dry_db).zip(width)) {
        let (mid, side) = ((l + r) * 0.5, (l - r) * 0.5 * *wide);
        *xl = *xl * *d + (mid + side) * w;
        *xr = *xr * *d + (mid - side) * w;
    }
}

/// How long one order fades into the next, against clicks.
const SEAM: usize = 220;

/// Read every slice of the song in another order: `line(slice)` is where to read
/// it from, and how fast. At a cut, the slice before goes on for a moment and
/// fades.
fn reorder(x: &mut Sound, cuts: &[f64], mix: &Curve, line: impl Fn(&[f64]) -> (f64, f64)) {
    let mut out = x.same_size();
    let cuts: Vec<f64> = cuts.iter().map(|c| c.round()).collect();
    let end = (x.from + x.len()) as f64;
    for (s, slice) in cuts.windows(2).enumerate() {
        let (lo, hi) = (slice[0].max(x.from as f64), slice[1].min(end));
        if lo >= hi {
            continue;
        }
        let at = lo as usize - x.from..hi as usize - x.from;
        let since = lo - slice[0];
        let (place, rate) = line(slice);
        for (ch, out) in x.ch.iter().zip(&mut out.ch) {
            read_along(ch, place + rate * since - x.from as f64, rate, &mut out[at.clone()]);
        }
        if s == 0 || since >= SEAM as f64 {
            continue;
        }
        let before = &cuts[s - 1..=s];
        let (place, rate) = line(before);
        let gone = lo - before[0];
        let seam = at.start..at.end.min(at.start + SEAM - since as usize);
        for (ch, out) in x.ch.iter().zip(&mut out.ch) {
            for (i, o) in out[seam.clone()].iter_mut().enumerate() {
                let fade = (since as f32 + i as f32 + 0.5) / SEAM as f32;
                let old = read_at(ch, place + rate * (gone + i as f64) - x.from as f64);
                *o = *o * fade + old * (1.0 - fade);
            }
        }
    }
    x.blend(&out, mix);
}

pub fn reverse(x: &mut Sound, e: &Effect) {
    reorder(x, &e.frames("cuts"), e.get("mix"), |slice| (slice[1] - 1.0, -1.0));
}

/// The first part of a slice, over and over. The cuts are those of the parts,
/// `times` of them to a slice.
pub fn repeat(x: &mut Sound, e: &Effect) {
    let cuts = e.frames("cuts");
    let times = e.first("times", x.from).round() as usize;
    reorder(x, &cuts, e.get("mix"), |slice| {
        let part = cuts.partition_point(|c| c.round() < slice[0]);
        (cuts[part - part % times].round(), 1.0)
    });
}

/// Slower, and so lower, from the start of each slice.
pub fn tape_speed(x: &mut Sound, e: &Effect) {
    let speed = e.first("speed", x.from);
    reorder(x, &e.frames("cuts"), e.get("mix"), |slice| (slice[0], speed));
}
