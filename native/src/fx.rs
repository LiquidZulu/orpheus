//! The four sox effects orpheus uses, ported to match sox 14.4.2 sample for
//! sample: reverb, highpass/lowpass, and compand. They work in place on
//! left-justified 32-bit samples and round between stages as sox does.
//!
//! Derived from SoX (reverb.c, biquads.c, compand.c, compandt.c), copyright
//! its authors and licensed under the GNU LGPL 2.1 or later; this file is
//! under the same licence. The reverb design is freeverb, by Jezar at
//! Dreampoint.

use std::f64::consts::{LN_10, PI};

use crate::curve::steps;
use crate::SR;

pub type Frame = [i32; 2];

const FULL_SCALE: f64 = 2_147_483_648.0;

/// Round half away from zero, saturating at the i32 limits.
#[inline(always)]
fn round(x: f64) -> i32 {
    (x + if x < 0.0 { -0.5 } else { 0.5 }) as i32
}

/// A 32-bit sample rounded to `width` bytes.
#[cfg(test)]
fn to_width(s: i32, width: usize) -> i32 {
    let drop = 32 - 8 * width as u32;
    if drop == 0 {
        return s;
    }
    s.saturating_add(1 << (drop - 1)) >> drop
}

// ---------------------------------------------------------------- reverb

const COMBS: [usize; 8] = [1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617];
const ALLPASSES: [usize; 4] = [225, 341, 441, 556];
const STEREO_SPREAD: isize = 12;
/// Frames per step; shorter than every allpass, so a step never reads what
/// it wrote and the allpass loops vectorize.
const STEP: usize = 128;

pub struct Reverb {
    /// Percent.
    pub reverberance: f64,
    /// Percent.
    pub damping: f64,
    /// Percent.
    pub room: f64,
    pub pre_delay_ms: f64,
}

/// A ring of stereo samples: each of the two input channels has its own
/// filters, but of equal length, so they run side by side.
struct Delay {
    buf: Vec<[f32; 2]>,
    pos: usize,
}

impl Delay {
    fn new(len: usize) -> Delay {
        Delay { buf: vec![[0.0; 2]; len], pos: 0 }
    }

    /// Frames until the ring wraps.
    fn room(&self) -> usize {
        self.buf.len() - self.pos
    }

    fn advance(&mut self, n: usize) {
        self.pos += n;
        if self.pos == self.buf.len() {
            self.pos = 0;
        }
    }
}

pub fn reverb(data: &mut [Frame], p: &Reverb) {
    let (left, right) = (wet(data, p, 0), wet(data, p, 1));
    for ((x, l), r) in data.iter_mut().zip(&left).zip(&right) {
        for (s, w) in x.iter_mut().zip([l, r]) {
            let dry = *s as f32 / FULL_SCALE as f32;
            *s = round((dry + 0.5 * w) as f64 * FULL_SCALE);
        }
    }
}

/// A reverb that changes as it goes. How large a room is cannot change while
/// it rings, so there are several, each a (reverb, how much of it is heard at
/// each frame), all listening all the time.
pub fn moving_reverb(data: &mut [Frame], rooms: &[(Reverb, Vec<f32>)]) {
    let mut sum = vec![[0f32; 2]; data.len()];
    for (room, heard) in rooms.iter().filter(|(_, heard)| heard.iter().any(|&w| w > 0.0)) {
        let (left, right) = (wet(data, room, 0), wet(data, room, 1));
        for (((s, l), r), w) in sum.iter_mut().zip(left).zip(right).zip(heard) {
            s[0] += l * w;
            s[1] += r * w;
        }
    }
    for (x, w) in data.iter_mut().zip(sum) {
        for (s, w) in x.iter_mut().zip(w) {
            *s = round((*s as f32 / FULL_SCALE as f32 + 0.5 * w) as f64 * FULL_SCALE);
        }
    }
}

/// One output channel's reverberation: the sum of both inputs' filter banks.
fn wet(input: &[Frame], p: &Reverb, side: isize) -> Vec<f32> {
    let scale = p.room / 100.0 * 0.9 + 0.1;
    let a = -1.0 / (1.0f64 - 0.3).ln();
    let b = 100.0 / ((1.0f64 - 0.98).ln() * a + 1.0);
    let feedback = (1.0 - ((p.reverberance - b) / (a * b)).exp()) as f32;
    let damping = (p.damping / 100.0 * 0.3 + 0.2) as f32;
    let gain = 0.015f32;
    let delay = (p.pre_delay_ms / 1000.0 * SR as f64 + 0.5) as usize;

    // the two sides differ by a spread that alternates in sign down the bank
    let spread = |i: usize| side * if i % 2 == 0 { STEREO_SPREAD } else { -STEREO_SPREAD };
    let mut combs = CombBank::new(std::array::from_fn(|i| {
        (scale * (COMBS[i] as isize + spread(i)) as f64 + 0.5) as usize
    }));
    let mut allpasses: [Delay; 4] =
        std::array::from_fn(|i| Delay::new((ALLPASSES[i] as isize + spread(i)) as usize));

    let mut out = vec![0.0f32; input.len()];
    let mut dry = [[0.0f32; 2]; STEP];
    let mut sum = [[0.0f32; 2]; STEP];
    let mut at = 0;
    while at < input.len() {
        let n = STEP.min(combs.room()).min(input.len() - at);
        let (dry, sum) = (&mut dry[..n], &mut sum[..n]);
        for (t, d) in dry.iter_mut().enumerate() {
            *d = match (at + t).checked_sub(delay) {
                Some(j) => input[j].map(|s| s as f32 / FULL_SCALE as f32),
                None => [0.0; 2],
            };
        }
        combs.run(dry, sum, feedback, damping);
        for ap in allpasses.iter_mut().rev() {
            let mut done = 0;
            while done < n {
                let m = (n - done).min(ap.room());
                let cells = &mut ap.buf[ap.pos..ap.pos + m];
                for (x, cell) in sum[done..done + m].iter_mut().zip(cells) {
                    for c in 0..2 {
                        let old = cell[c];
                        cell[c] = x[c] + old * 0.5;
                        x[c] = old - x[c];
                    }
                }
                ap.advance(m);
                done += m;
            }
        }
        for (o, [l, r]) in out[at..at + n].iter_mut().zip(sum) {
            *o = *l * gain + *r * gain;
        }
        at += n;
    }
    out
}

/// Eight parallel damped combs. Their outputs are added from the last to the
/// first: float addition is not associative, and this is sox's order.
///
/// Measured alternatives that lost: one shared ring of 16-lane rows, and
/// flushing denormals.
struct CombBank {
    combs: [Delay; 8],
    stores: [[f32; 2]; 8],
}

impl CombBank {
    fn new(lengths: [usize; 8]) -> CombBank {
        CombBank { combs: lengths.map(Delay::new), stores: [[0.0; 2]; 8] }
    }

    /// Frames until some comb wraps: the most `run` takes at once.
    fn room(&self) -> usize {
        self.combs.iter().map(Delay::room).min().unwrap()
    }

    fn run(&mut self, dry: &[[f32; 2]], sum: &mut [[f32; 2]], feedback: f32, damping: f32) {
        let n = dry.len();
        assert_eq!(sum.len(), n);
        let mut stores = self.stores;
        let rings = self.combs.each_mut().map(|d| &mut d.buf[d.pos..d.pos + n]);
        for t in 0..n {
            let mut old = [[0.0f32; 2]; 8];
            for i in 0..8 {
                old[i] = rings[i][t];
            }
            let mut new = [[0.0f32; 2]; 8];
            for i in 0..8 {
                for c in 0..2 {
                    stores[i][c] = old[i][c] + (stores[i][c] - old[i][c]) * damping;
                    new[i][c] = dry[t][c] + stores[i][c] * feedback;
                }
            }
            let mut acc = [0.0f32; 2];
            for i in (0..8).rev() {
                rings[i][t] = new[i];
                acc[0] += old[i][0];
                acc[1] += old[i][1];
            }
            sum[t] = acc;
        }
        self.stores = stores;
        for d in &mut self.combs {
            d.advance(n);
        }
    }
}

// --------------------------------------------------------------- filters

/// A second-order Butterworth section, for both channels.
pub struct Biquad {
    b: [f64; 3],
    a: [f64; 2],
    x1: [f64; 2],
    x2: [f64; 2],
    y1: [f64; 2],
    y2: [f64; 2],
}

impl Biquad {
    pub fn highpass(hz: f64) -> Biquad {
        Self::new(hz, |cos| [(1.0 + cos) / 2.0, -(1.0 + cos), (1.0 + cos) / 2.0])
    }

    pub fn lowpass(hz: f64) -> Biquad {
        Self::new(hz, |cos| [(1.0 - cos) / 2.0, 1.0 - cos, (1.0 - cos) / 2.0])
    }

    fn new(hz: f64, numerator: impl Fn(f64) -> [f64; 3]) -> Biquad {
        let w0 = 2.0 * PI * hz / SR as f64;
        let alpha = w0.sin() / (2.0 * 0.5f64.sqrt());
        let a0 = 1.0 + alpha;
        Biquad {
            b: numerator(w0.cos()).map(|b| b / a0),
            a: [-2.0 * w0.cos() / a0, (1.0 - alpha) / a0],
            x1: [0.0; 2],
            x2: [0.0; 2],
            y1: [0.0; 2],
            y2: [0.0; 2],
        }
    }

    /// One band of an equalizer (the Audio EQ Cookbook's, by Robert
    /// Bristow-Johnson). web/shapes.js draws the same curves.
    pub fn band(shape: Shape, hz: f64, db: f64, q: f64) -> Biquad {
        let a = 10f64.powf(db / 40.0);
        let w0 = 2.0 * PI * hz / SR as f64;
        let (cos, alpha) = (w0.cos(), w0.sin() / (2.0 * q));
        let shelf = 2.0 * a.sqrt() * alpha;
        let (b, a) = match shape {
            Shape::Peak => (
                [1.0 + alpha * a, -2.0 * cos, 1.0 - alpha * a],
                [1.0 + alpha / a, -2.0 * cos, 1.0 - alpha / a],
            ),
            Shape::LowShelf => (
                [
                    a * ((a + 1.0) - (a - 1.0) * cos + shelf),
                    2.0 * a * ((a - 1.0) - (a + 1.0) * cos),
                    a * ((a + 1.0) - (a - 1.0) * cos - shelf),
                ],
                [
                    (a + 1.0) + (a - 1.0) * cos + shelf,
                    -2.0 * ((a - 1.0) + (a + 1.0) * cos),
                    (a + 1.0) + (a - 1.0) * cos - shelf,
                ],
            ),
            Shape::HighShelf => (
                [
                    a * ((a + 1.0) + (a - 1.0) * cos + shelf),
                    -2.0 * a * ((a - 1.0) + (a + 1.0) * cos),
                    a * ((a + 1.0) + (a - 1.0) * cos - shelf),
                ],
                [
                    (a + 1.0) - (a - 1.0) * cos + shelf,
                    2.0 * ((a - 1.0) - (a + 1.0) * cos),
                    (a + 1.0) - (a - 1.0) * cos - shelf,
                ],
            ),
        };
        Biquad {
            b: b.map(|b| b / a[0]),
            a: [a[1] / a[0], a[2] / a[0]],
            x1: [0.0; 2],
            x2: [0.0; 2],
            y1: [0.0; 2],
            y2: [0.0; 2],
        }
    }

    #[inline(always)]
    fn tick(&mut self, frame: Frame) -> Frame {
        let ([b0, b1, b2], [a1, a2]) = (self.b, self.a);
        let x = frame.map(|s| s as f64);
        let y: [f64; 2] = std::array::from_fn(|c| {
            x[c] * b0 + self.x1[c] * b1 + self.x2[c] * b2 - self.y1[c] * a1 - self.y2[c] * a2
        });
        self.x2 = self.x1;
        self.x1 = x;
        self.y2 = self.y1;
        self.y1 = y;
        y.map(round)
    }
}

#[derive(Clone, Copy)]
pub enum Shape {
    Peak,
    LowShelf,
    HighShelf,
}

/// Run the filters one after another over `data`.
pub fn filter(data: &mut [Frame], mut highpass: Biquad, lowpass: Option<Biquad>) {
    match lowpass {
        Some(mut lowpass) => {
            for f in data {
                *f = lowpass.tick(highpass.tick(*f));
            }
        }
        None => {
            for f in data {
                *f = highpass.tick(*f);
            }
        }
    }
}

/// A filter that changes as it goes: `design` makes it anew at each step, and
/// what it remembers carries over.
pub fn moving_filter(data: &mut [Frame], from: usize, design: impl Fn(usize) -> Biquad) {
    let mut filter: Option<Biquad> = None;
    for (at, n, frame) in steps(from, data.len()) {
        let mut next = design(frame);
        if let Some(old) = filter {
            (next.x1, next.x2, next.y1, next.y2) = (old.x1, old.x2, old.y1, old.y2);
        }
        data[at..at + n].iter_mut().for_each(|f| *f = next.tick(*f));
        filter = Some(next);
    }
}

// --------------------------------------------------------------- compand

const ATTACK_S: f64 = 0.02;
const DECAY_S: f64 = 0.20;
const KNEE_DB: f64 = 6.0;
/// The curve is flat below this level and then slopes to `-drop` at 0 dB.
const THRESHOLD_DB: f64 = -25.0;
/// Where sox starts the flat part: the first point (-70) less two knees.
const FLOOR_DB: f64 = -82.0;

/// sox `compand 0.02,0.20 6:-70,-70,-25,-25,0,-drop`: one level follower for
/// both channels, and gain reduction above the threshold with a soft knee.
/// `unity` is the sample value that counts as 0 dB. `along` gets the same gain.
pub fn compand(data: &mut [Frame], along: &mut [Vec<Frame>], drop_db: f64, unity: f64) {
    if drop_db <= 0.0 {
        return; // a straight line: unity gain
    }
    follow_level(data, along, Curve::new(drop_db), unity, 0, |_| None);
}

/// `compand` with a drop that changes as it goes.
pub fn moving_compand(
    data: &mut [Frame],
    along: &mut [Vec<Frame>],
    unity: f64,
    from: usize,
    drop_db: impl Fn(usize) -> f64,
) {
    let curve = |frame| Curve::new(drop_db(frame).max(1e-6));
    follow_level(data, along, curve(from), unity, from, |frame| Some(curve(frame)));
}

/// `change` gives the curve for each step, or none to keep the one there is.
fn follow_level(
    data: &mut [Frame],
    along: &mut [Vec<Frame>],
    mut curve: Curve,
    unity: f64,
    from: usize,
    change: impl Fn(usize) -> Option<Curve>,
) {
    let rate = |seconds: f64| 1.0 - (-1.0 / (SR as f64 * seconds)).exp();
    let (attack, decay) = (rate(ATTACK_S), rate(DECAY_S));
    let mut level = 1.0;
    for (at, n, frame) in steps(from, data.len()) {
        if let Some(next) = change(frame) {
            curve = next;
        }
        for (i, f) in data[at..at + n].iter_mut().enumerate() {
            let peak = f[0].unsigned_abs().max(f[1].unsigned_abs()) as f64 / unity;
            let delta = peak - level;
            level += delta * if delta > 0.0 { attack } else { decay };
            let gain = curve.gain(level);
            *f = f.map(|s| (s as f64 * gain) as i32);
            for other in &mut *along {
                other[at + i] = other[at + i].map(|s| (s as f64 * gain) as i32);
            }
        }
    }
}

/// The transfer curve in natural logs: flat, quadratic knee, straight line.
struct Curve {
    floor_level: f64,
    floor_gain: f64,
    knee: Point,
    knee_a: f64,
    knee_b: f64,
    line: Point,
    slope: f64,
}

#[derive(Clone, Copy)]
struct Point {
    x: f64,
    y: f64,
}

impl Curve {
    fn new(drop_db: f64) -> Curve {
        let ln = LN_10 / 20.0;
        let radius = KNEE_DB * LN_10 / 20.0;
        let first = Point { x: FLOOR_DB * ln, y: 0.0 };
        let corner = Point { x: THRESHOLD_DB * ln, y: 0.0 };
        let last = Point { x: 0.0, y: -drop_db * ln };
        let slope = (last.y - corner.y) / (last.x - corner.x);

        let polar = |from: Point, to: Point| {
            let (dx, dy) = (to.x - from.x, to.y - from.y);
            (dy.atan2(dx), (dx.powf(2.0) + dy.powf(2.0)).sqrt())
        };
        let (theta, len) = polar(first, corner);
        let r = radius.min(len);
        let knee = Point { x: corner.x - r * theta.cos(), y: corner.y - r * theta.sin() };
        let (theta, len) = polar(corner, last);
        let r = radius.min(len / 2.0);
        let line = Point { x: corner.x + r * theta.cos(), y: corner.y + r * theta.sin() };

        let centre_x = (knee.x + corner.x + line.x) / 3.0;
        let centre_y = (knee.y + corner.y + line.y) / 3.0;
        let (in1, out1) = (centre_x - knee.x, centre_y - knee.y);
        let (in2, out2) = (line.x - knee.x, line.y - knee.y);
        let knee_a = (out2 / in2 - out1 / in1) / (in2 - in1);
        let knee_b = out1 / in1 - knee_a * in1;
        Curve {
            floor_level: knee.x.exp(),
            floor_gain: knee.y.exp(),
            knee,
            knee_a,
            knee_b,
            line,
            slope,
        }
    }

    #[inline(always)]
    fn gain(&self, level: f64) -> f64 {
        if level <= self.floor_level {
            return self.floor_gain;
        }
        let x = level.ln();
        if x > self.line.x {
            (self.line.y + (x - self.line.x) * self.slope).exp()
        } else {
            let x = x - self.knee.x;
            (self.knee.y + x * (self.knee_a * x + self.knee_b)).exp()
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A second of noise in loud, quiet and medium bursts: enough to clip
    /// every stage and to move the compressor through its whole curve.
    fn bursts() -> Vec<Frame> {
        let mut x: u32 = 12345;
        let mut sample = |i: usize| {
            x = x.wrapping_mul(1_103_515_245).wrapping_add(12345);
            (((x as i32) >> 8) / [1, 40, 8][i / 4410 % 3]) << 8
        };
        (0..SR).map(|i| [sample(i), sample(i)]).collect()
    }

    /// FNV-1a of the samples as sox writes them to a 24-bit file.
    fn hash(data: &[Frame]) -> u64 {
        data.iter()
            .flatten()
            .flat_map(|s| to_width(*s, 3).to_le_bytes().into_iter().take(3))
            .fold(0xcbf29ce484222325, |h, b| (h ^ b as u64).wrapping_mul(0x100000001b3))
    }

    // The expected hashes come from sox 14.4.2 itself, run with -D -R on the
    // same samples and the arguments in each comment.

    /// `reverb 14 50 60 100 8 0`
    fn glue() -> Reverb {
        Reverb { reverberance: 14.0, damping: 50.0, room: 60.0, pre_delay_ms: 8.0 }
    }

    #[test]
    fn reverb_matches_sox() {
        let mut x = bursts();
        reverb(&mut x, &glue());
        assert_eq!(hash(&x), 0x2927e4062ef2750a);
    }

    /// `highpass 35 lowpass 9000`
    #[test]
    fn filters_match_sox() {
        let mut x = bursts();
        filter(&mut x, Biquad::highpass(35.0), Some(Biquad::lowpass(9000.0)));
        assert_eq!(hash(&x), 0x66e5a12a2e625b55);
    }

    /// `compand 0.02,0.20 6:-70,-70,-25,-25,0,-2.8`
    #[test]
    fn compand_matches_sox() {
        let mut x = bursts();
        compand(&mut x, &mut [], 2.8, FULL_SCALE);
        assert_eq!(hash(&x), 0xfe1efe87345f5f54);
    }

    #[test]
    fn whole_chain_matches_sox() {
        let mut x = bursts();
        filter(&mut x, Biquad::highpass(35.0), Some(Biquad::lowpass(9000.0)));
        reverb(&mut x, &glue());
        compand(&mut x, &mut [], 2.8, FULL_SCALE);
        assert_eq!(hash(&x), 0x57476e308e5658e2);
    }
}
