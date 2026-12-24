//! Filters: recursive ones in second-order sections, and equalizers of any
//! shape by convolution.

use std::f64::consts::PI;

use super::fft::Fft;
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
/// Its neighbour's window begins this long after a window.
const HOP: usize = 8192;
const SIZE: usize = 4 * HOP; // a window of 2 HOPs, and the filter's tail

/// Filter with whatever gain (dB by Hz) `curve` gives at a frame. The filter is
/// symmetric, so nothing is delayed. Windows that overlap each get their own,
/// which is how it can move.
fn equalize(x: &mut Sound, moves: bool, curve: impl Fn(usize) -> Vec<(f64, f64)>) {
    let mut fft = Fft::new(SIZE);
    let mut out = x.same_size();
    let mut gains = Vec::new();
    let first = (x.from / HOP).saturating_sub(1);
    for k in first..=(x.from + x.len()) / HOP {
        if gains.is_empty() || moves {
            gains = response(&mut fft, &curve(k * HOP + HOP));
        }
        let start = k as isize * HOP as isize - x.from as isize;
        let (mut re, mut im) = (vec![0f32; SIZE], vec![0f32; SIZE]);
        for i in 0..2 * HOP {
            let at = start + i as isize;
            if (0..x.len() as isize).contains(&at) {
                // before the first window there is nothing to fade in from
                let w = if k == 0 && i < HOP { 1.0 } else {
                    (PI * (i as f64 + 0.5) / (2 * HOP) as f64).sin().powi(2)
                } as f32;
                re[i + TAPS / 2] = x.ch[0][at as usize] * w;
                im[i + TAPS / 2] = x.ch[1][at as usize] * w;
            }
        }
        fft.forward(&mut re, &mut im);
        for ((r, i), g) in re.iter_mut().zip(&mut im).zip(&gains) {
            *r *= g;
            *i *= g;
        }
        fft.inverse(&mut re, &mut im);
        for i in 0..2 * HOP + TAPS {
            let at = start + i as isize - (TAPS / 2) as isize;
            if (0..x.len() as isize).contains(&at) {
                out.ch[0][at as usize] += re[i];
                out.ch[1][at as usize] += im[i];
            }
        }
    }
    x.ch = out.ch;
}

/// The gain of every bin, for a filter of TAPS: smoothed by that much.
fn response(fft: &mut Fft, curve: &[(f64, f64)]) -> Vec<f32> {
    let db_at = |hz: f64| {
        let next = curve.partition_point(|p| p.0 <= hz);
        if next == 0 {
            return curve[0].1;
        }
        if next == curve.len() {
            return curve[next - 1].1;
        }
        let ((h0, d0), (h1, d1)) = (curve[next - 1], curve[next]);
        d0 + (d1 - d0) * (hz / h0).ln() / (h1 / h0).ln()
    };
    let mut re: Vec<f32> = (0..SIZE)
        .map(|k| {
            let hz = k.min(SIZE - k) as f64 * SR as f64 / SIZE as f64;
            10f64.powf(db_at(hz.max(1.0)) / 20.0) as f32
        })
        .collect();
    let mut im = vec![0f32; SIZE];
    fft.inverse(&mut re, &mut im);
    for (i, (r, m)) in re.iter_mut().zip(&mut im).enumerate() {
        let far = i.min(SIZE - i) as f64 / (TAPS / 2) as f64;
        *r *= if far < 1.0 { (PI * far / 2.0).cos().powi(2) as f32 } else { 0.0 };
        *m = 0.0;
    }
    fft.forward(&mut re, &mut im);
    re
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
