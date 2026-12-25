//! Filters: recursive ones in second-order sections, and equalizers of any
//! shape by convolution.

use std::f64::consts::PI;

use super::fft::Fft;
use super::math::{to_db, to_gain};
use super::{Effect, Sound};
use crate::curve::{steps, Curve};
use crate::SR;

/// A second-order section: b0 b1 b2 a1 a2, with a0 at 1.
pub type Section = [f64; 5];

pub trait Design {
    fn normal(b: [f64; 3], a: [f64; 3]) -> Section;
    fn lowpass(hz: f64, q: f64) -> Section;
    fn highpass(hz: f64, q: f64) -> Section;
    fn notch(hz: f64, q: f64) -> Section;
    /// Both slopes as steep as they get without a bump.
    fn shelf(hz: f64, db: f64, high: bool) -> Section;
}

fn angle(hz: f64) -> (f64, f64) {
    (2.0 * PI * hz.clamp(1.0, SR as f64 * 0.49) / SR as f64).sin_cos()
}

impl Design for Section {
    fn normal(b: [f64; 3], a: [f64; 3]) -> Section {
        [b[0] / a[0], b[1] / a[0], b[2] / a[0], a[1] / a[0], a[2] / a[0]]
    }

    fn lowpass(hz: f64, q: f64) -> Section {
        let (sin, cos) = angle(hz);
        let alpha = sin / (2.0 * q);
        Section::normal(
            [(1.0 - cos) / 2.0, 1.0 - cos, (1.0 - cos) / 2.0],
            [1.0 + alpha, -2.0 * cos, 1.0 - alpha],
        )
    }

    fn highpass(hz: f64, q: f64) -> Section {
        let (sin, cos) = angle(hz);
        let alpha = sin / (2.0 * q);
        Section::normal(
            [(1.0 + cos) / 2.0, -(1.0 + cos), (1.0 + cos) / 2.0],
            [1.0 + alpha, -2.0 * cos, 1.0 - alpha],
        )
    }

    fn notch(hz: f64, q: f64) -> Section {
        let (sin, cos) = angle(hz);
        let alpha = sin / (2.0 * q);
        Section::normal([1.0, -2.0 * cos, 1.0], [1.0 + alpha, -2.0 * cos, 1.0 - alpha])
    }

    fn shelf(hz: f64, db: f64, high: bool) -> Section {
        let a = 10f64.powf(db / 40.0);
        let (sin, cos) = angle(hz);
        let s = 2.0 * a.sqrt() * sin / 2f64.sqrt();
        let c = if high { -cos } else { cos };
        let k = if high { -1.0 } else { 1.0 };
        Section::normal(
            [
                a * ((a + 1.0) - (a - 1.0) * c + s),
                k * 2.0 * a * ((a - 1.0) - (a + 1.0) * c),
                a * ((a + 1.0) - (a - 1.0) * c - s),
            ],
            [
                (a + 1.0) + (a - 1.0) * c + s,
                k * -2.0 * ((a - 1.0) + (a + 1.0) * c),
                (a + 1.0) + (a - 1.0) * c - s,
            ],
        )
    }
}

/// Sections one after another, for both channels.
pub struct Biquads {
    sections: Vec<Section>,
    memory: Vec<[[f64; 2]; 2]>,
}

impl Biquads {
    pub fn new(sections: Vec<Section>) -> Biquads {
        let memory = vec![[[0.0; 2]; 2]; sections.len()];
        Biquads { sections, memory }
    }

    pub fn run(&mut self, x: &mut Sound) {
        let len = x.len();
        self.stretch(x, 0, len);
    }

    fn stretch(&mut self, x: &mut Sound, at: usize, n: usize) {
        let [left, right] = &mut x.ch;
        for (l, r) in left[at..at + n].iter_mut().zip(&mut right[at..at + n]) {
            let mut v = [*l as f64, *r as f64];
            for ([b0, b1, b2, a1, a2], [m1, m2]) in self.sections.iter().zip(&mut self.memory) {
                for c in 0..2 {
                    let y = b0 * v[c] + m1[c];
                    m1[c] = b1 * v[c] - a1 * y + m2[c];
                    m2[c] = b2 * v[c] - a2 * y;
                    v[c] = y;
                }
            }
            (*l, *r) = (v[0] as f32, v[1] as f32);
        }
    }
}

/// Run sections that are designed from settings: once, or again at each step
/// if any of those moves.
fn filter(x: &mut Sound, settings: &[&Curve], design: impl Fn(&[f64]) -> Vec<Section>) {
    let at = |frame| design(&settings.iter().map(|c| c.at(frame)).collect::<Vec<_>>());
    let mut filter = Biquads::new(at(x.from));
    if settings.iter().all(|c| !c.moves()) {
        return filter.run(x);
    }
    for (i, n, frame) in steps(x.from, x.len()) {
        filter.sections = at(frame);
        filter.stretch(x, i, n);
    }
}

pub fn bass_treble(x: &mut Sound, e: &Effect) {
    filter(x, &[e.get("bass_db"), e.get("treble_db")], |v| {
        vec![Section::shelf(250.0, v[0], false), Section::shelf(4000.0, v[1], true)]
    });
}

pub fn shelf(x: &mut Sound, e: &Effect) {
    let high = e.word("side") == "high";
    filter(x, &[e.get("hz"), e.get("gain_db")], |v| vec![Section::shelf(v[0], v[1], high)]);
}

pub fn notch(x: &mut Sound, e: &Effect) {
    filter(x, &[e.get("hz"), e.get("q")], |v| vec![Section::notch(v[0], v[1])]);
}

/// The Qs of the sections of a Butterworth filter of an even order.
fn butterworth(order: usize) -> impl Iterator<Item = f64> {
    (0..order / 2).map(move |k| 0.5 / (PI * (2 * k + 1) as f64 / (2 * order) as f64).sin())
}

pub fn pass(x: &mut Sound, e: &Effect, high: bool) {
    let order = (e.first("rolloff", x.from) / 6.0) as usize;
    filter(x, &[e.get("hz")], |v| {
        if order < 2 {
            return vec![one_pole(v[0], high)];
        }
        let make = if high { Section::highpass } else { Section::lowpass };
        butterworth(order).map(|q| make(v[0], q)).collect()
    });
}

fn one_pole(hz: f64, high: bool) -> Section {
    let w = (PI * hz.clamp(1.0, SR as f64 * 0.49) / SR as f64).tan();
    let b = if high { [1.0, -1.0, 0.0] } else { [w, w, 0.0] };
    Section::normal(b, [1.0 + w, w - 1.0, 0.0])
}

/// Butterworth and both Chebyshevs, by the bilinear transform of the textbook
/// analogue filters.
pub fn classic(x: &mut Sound, e: &Effect) {
    let order = e.first("order", x.from).round() as usize;
    let (high, family) = (e.word("side") == "high", e.word("family"));
    let ripple = e.first("ripple_db", x.from);
    let stop = e.first("stop_db", x.from);
    filter(x, &[e.get("hz")], |v| {
        let warped = (PI * v[0].clamp(5.0, SR as f64 * 0.49) / SR as f64).tan();
        let n = order as f64;
        let a = match family {
            "chebyshev 1" => (1.0 / (10f64.powf(ripple / 10.0) - 1.0).sqrt()).asinh() / n,
            "chebyshev 2" => (10f64.powf(stop / 10.0) - 1.0).sqrt().asinh() / n,
            _ => 0.0,
        };
        let mut out = Vec::new();
        for k in 0..order.div_ceil(2) {
            let theta = PI * (2 * k + 1) as f64 / (2.0 * n);
            // a pole -s + iw of the analogue lowpass at 1, and a zero at iz
            let (mut s, mut w) = match family {
                "butterworth" => (theta.sin(), theta.cos()),
                _ => (a.sinh() * theta.sin(), a.cosh() * theta.cos()),
            };
            let mut z = None;
            if family == "chebyshev 2" {
                let size = s * s + w * w;
                (s, w) = (s / size, w / size);
                z = Some(1.0 / theta.cos());
            }
            let odd = order % 2 == 1 && k == order / 2;
            // a high pass turns every frequency upside down
            if high {
                let size = s * s + w * w;
                (s, w) = (s / size, w / size);
                z = z.map(|z: f64| 1.0 / z);
            }
            let (s, w) = (s * warped, w * warped);
            out.push(if odd {
                let b = if high { [1.0, -1.0, 0.0] } else { [s, s, 0.0] };
                Section::normal(b, [1.0 + s, s - 1.0, 0.0])
            } else {
                let size = s * s + w * w;
                let den = [1.0 + 2.0 * s + size, 2.0 * (size - 1.0), 1.0 - 2.0 * s + size];
                let num = match z.map(|z| (z * warped).powi(2)) {
                    Some(zz) => {
                        let g = if high { 1.0 } else { size / zz };
                        [g * (1.0 + zz), g * 2.0 * (zz - 1.0), g * (1.0 + zz)]
                    }
                    None if high => [1.0, -2.0, 1.0],
                    None => [size, 2.0 * size, size],
                };
                Section::normal(num, den)
            });
        }
        // an even Chebyshev 1 has its ripple below 0 dB
        if family == "chebyshev 1" && order % 2 == 0 {
            let down = 10f64.powf(-ripple / 20.0);
            out[0][..3].iter_mut().for_each(|b| *b *= down);
        }
        out
    });
}

// ------------------------------------------------------------- convolution

/// Length of the filters: fine enough for a band at 31 Hz.
const TAPS: usize = 8192;
const SIZE: usize = 4 * TAPS;

/// Filter with whatever gain (dB by Hz) `curve` gives at a frame. The filter is
/// symmetric, so nothing is delayed.
fn equalize(x: &mut Sound, moves: bool, curve: impl Fn(usize) -> Vec<(f64, f64)>) {
    let mut fft = Fft::new(SIZE);
    let mut out = x.same_size();
    let (mut re, mut im) = (vec![0f32; SIZE], vec![0f32; SIZE]);
    let mut filter = |gains: &[f32], re: &mut [f32], im: &mut [f32]| {
        fft.forward(re, im);
        re.iter_mut().zip(gains).for_each(|(v, g)| *v *= g);
        im.iter_mut().zip(gains).for_each(|(v, g)| *v *= g);
        fft.inverse(re, im);
    };
    if !moves {
        // one stretch after another; what the filter smears around the ends of a
        // stretch is wrong and left out
        let gains = response(&curve(x.from));
        let good = SIZE - TAPS;
        for at in (0..x.len()).step_by(good) {
            for (part, ch) in [&mut re, &mut im].into_iter().zip(&x.ch) {
                let (skip, start) = ((TAPS / 2).saturating_sub(at), at.saturating_sub(TAPS / 2));
                let n = (SIZE - skip).min(ch.len() - start);
                part[..skip].fill(0.0);
                part[skip..skip + n].copy_from_slice(&ch[start..start + n]);
                part[skip + n..].fill(0.0);
            }
            filter(&gains, &mut re, &mut im);
            let n = good.min(x.len() - at);
            for (part, out) in [&re, &im].into_iter().zip(&mut out.ch) {
                out[at..at + n].copy_from_slice(&part[TAPS / 2..TAPS / 2 + n]);
            }
        }
        x.ch = out.ch;
        return;
    }
    // windows that overlap, each with a filter of its own, which lets it move
    const HOP: usize = 8192;
    let window: Vec<f32> =
        (0..2 * HOP).map(|i| (PI * (i as f64 + 0.5) / (2 * HOP) as f64).sin().powi(2) as f32).collect();
    let first = (x.from / HOP).saturating_sub(1);
    for k in first..=(x.from + x.len()) / HOP {
        let start = k as isize * HOP as isize - x.from as isize;
        let lo = (-start).max(0) as usize;
        let hi = (x.len() as isize - start).clamp(lo as isize, 2 * HOP as isize) as usize;
        re.fill(0.0);
        im.fill(0.0);
        for (part, ch) in [&mut re, &mut im].into_iter().zip(&x.ch) {
            for i in lo..hi {
                // before the first window there is nothing to fade in from
                let w = if k == 0 && i < HOP { 1.0 } else { window[i] };
                part[i + TAPS / 2] = ch[(start + i as isize) as usize] * w;
            }
        }
        filter(&response(&curve(k * HOP + HOP)), &mut re, &mut im);
        let start = start - (TAPS / 2) as isize;
        let lo = (-start).max(0) as usize;
        let hi = (x.len() as isize - start).clamp(lo as isize, (2 * HOP + TAPS) as isize) as usize;
        let at = (start + lo as isize) as usize;
        for (part, out) in [&re, &im].into_iter().zip(&mut out.ch) {
            out[at..at + hi - lo].iter_mut().zip(&part[lo..hi]).for_each(|(o, v)| *o += v);
        }
    }
    x.ch = out.ch;
}

/// The gain of every bin, for a filter of TAPS. A filter of that length cannot
/// follow every turn of the curve: each bin gets the mean of those around it,
/// as if its impulse response were faded out over the TAPS.
fn response(curve: &[(f64, f64)]) -> Vec<f32> {
    const REACH: usize = 24; // bins to either side
    let half = SIZE / 2;
    // straight between the points, over the logarithm of Hz
    let mut next = 0;
    let points: Vec<(f32, f32)> = curve.iter().map(|(hz, db)| (to_db(*hz as f32), *db as f32)).collect();
    let mut raw: Vec<f32> = (0..=half + REACH)
        .map(|k| {
            let place = to_db((k.min(2 * half - k).max(1) as f64 * SR as f64 / SIZE as f64) as f32);
            if k <= half {
                while next < points.len() && points[next].0 <= place {
                    next += 1;
                }
            }
            match next {
                0 => points[0].1,
                n if n == points.len() => points[n - 1].1,
                n => {
                    let ((p0, d0), (p1, d1)) = (points[n - 1], points[n]);
                    d0 + (d1 - d0) * ((place - p0) / (p1 - p0)).clamp(0.0, 1.0)
                }
            }
        })
        .collect();
    raw.iter_mut().for_each(|v| *v = to_gain(*v));
    // the spectrum of a Hann window of TAPS, in bins of SIZE
    let kernel: Vec<f32> = {
        let sinc = |v: f64| if v.abs() < 1e-9 { 1.0 } else { (PI * v).sin() / (PI * v) };
        let hann = |b: i32| {
            let v = b as f64 * TAPS as f64 / SIZE as f64;
            sinc(v) + 0.5 * (sinc(v - 1.0) + sinc(v + 1.0))
        };
        let all: Vec<f64> = (-(REACH as i32)..=REACH as i32).map(hann).collect();
        let sum: f64 = all.iter().sum();
        all.iter().map(|v| (v / sum) as f32).collect()
    };
    let around: Vec<f32> = (1..=REACH).rev().map(|k| raw[k]).chain(raw.iter().copied()).collect();
    let mut out = vec![0f32; SIZE];
    for (k, o) in out[..=half].iter_mut().enumerate() {
        let near: &[f32; 2 * REACH + 1] = around[k..k + 2 * REACH + 1].try_into().unwrap();
        *o = near.iter().zip(&kernel).map(|(v, w)| v * w).sum();
    }
    let (low, high) = out.split_at_mut(half + 1);
    high.iter_mut().zip(low[1..half].iter().rev()).for_each(|(h, l)| *h = *l);
    out
}

pub const GRAPHIC: [f64; 10] =
    [31.0, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0];

pub fn graphic_eq(x: &mut Sound, e: &Effect) {
    let bands = GRAPHIC.map(|hz| (hz, e.get(&format!("hz_{hz}"))));
    equalize(x, bands.iter().any(|(_, c)| c.moves()), |frame| {
        // smooth between the bands
        (0..=120)
            .map(|i| {
                let hz = 20.0 * 1000f64.powf(i as f64 / 120.0);
                let place = (hz / 31.25).log2().clamp(0.0, 9.0);
                let k = (place as usize).min(8);
                let u = place - k as f64;
                let (a, b) = (bands[k].1.at(frame), bands[k + 1].1.at(frame));
                (hz, a + (b - a) * u * u * (3.0 - 2.0 * u))
            })
            .collect()
    });
}

/// `hz_1 db_1 hz_2 db_2...`: straight lines on a logarithmic axis.
pub fn filter_curve(x: &mut Sound, e: &Effect) {
    let points: Vec<(&Curve, &Curve)> = (1..=8)
        .map(|i| (e.get(&format!("hz_{i}")), e.get(&format!("db_{i}"))))
        .collect();
    equalize(x, points.iter().any(|(h, d)| h.moves() || d.moves()), |frame| {
        let mut curve: Vec<(f64, f64)> =
            points.iter().map(|(h, d)| (h.at(frame).max(1.0), d.at(frame))).collect();
        curve.sort_by(|a, b| a.0.total_cmp(&b.0));
        curve
    });
}
