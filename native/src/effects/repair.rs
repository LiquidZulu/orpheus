//! Mending: clicks, and peaks that were cut off.

use super::math::to_gain;
use super::{Effect, Sound};
use crate::SR;

/// A click is a jump in the slope far beyond what the sound around it does.
pub fn click_removal(x: &mut Sound, e: &Effect) {
    let width = (e.first("width_ms", x.from) / 1000.0 * SR as f64).round() as usize;
    let far = 512;
    let threshold = e.line("threshold", x);
    for ch in &mut x.ch {
        let bend: Vec<f32> = (0..ch.len())
            .map(|i| {
                if i < 2 || i + 2 >= ch.len() { return 0.0 }
                (ch[i - 2] - 4.0 * ch[i - 1] + 6.0 * ch[i] - 4.0 * ch[i + 1] + ch[i + 2]).abs()
            })
            .collect();
        // the usual bend around here
        let mut sums = vec![0f64; ch.len() + 1];
        for i in 0..ch.len() {
            sums[i + 1] = sums[i] + bend[i] as f64;
        }
        let mut i = 2;
        while i + 2 < ch.len() {
            let (lo, hi) = (i.saturating_sub(far), (i + far).min(ch.len()));
            let usual = (sums[hi] - sums[lo]) / (hi - lo) as f64;
            let limit = usual as f32 * threshold[i] + 1e-4;
            if bend[i] <= limit {
                i += 1;
                continue;
            }
            let mut end = i;
            for j in i..(i + width).min(ch.len() - 2) {
                if bend[j] > limit {
                    end = j;
                }
            }
            bridge(ch, i - 1, end + 2);
            i = end + 3;
        }
    }
}

/// Samples between `a` and `b` along a cubic that leaves and arrives as the
/// sound does.
fn bridge(x: &mut [f32], a: usize, b: usize) {
    let b = b.min(x.len() - 2);
    if a < 1 || b <= a + 1 {
        return;
    }
    let long = (b - a) as f32;
    let (y0, y1) = (x[a], x[b]);
    let (s0, s1) = ((x[a] - x[a - 1]) * long, (x[b + 1] - x[b]) * long);
    for i in a + 1..b {
        let t = (i - a) as f32 / long;
        let (t2, t3) = (t * t, t * t * t);
        x[i] = (2.0 * t3 - 3.0 * t2 + 1.0) * y0 + (t3 - 2.0 * t2 + t) * s0
            + (3.0 * t2 - 2.0 * t3) * y1 + (t3 - t2) * s1;
    }
}

/// Where the sound stays above the ceiling, let it go on over it.
pub fn clip_fix(x: &mut Sound, e: &Effect) {
    let mut ceiling = e.line("threshold", x);
    ceiling.iter_mut().for_each(|c| *c = to_gain(*c));
    let mut change = e.line("reduce_db", x);
    change.iter_mut().for_each(|c| *c = to_gain(*c));
    for ch in &mut x.ch {
        let mut i = 1;
        while i + 2 < ch.len() {
            let limit = ceiling[i];
            if ch[i].abs() < limit {
                i += 1;
                continue;
            }
            let up = ch[i] > 0.0;
            let mut end = i;
            while end + 2 < ch.len() && ch[end].abs() >= limit && (ch[end] > 0.0) == up {
                end += 1;
            }
            if end - i >= 2 {
                bridge(ch, i - 1, end);
                // however steep the way in, no higher than twice the cut
                ch[i..end].iter_mut().for_each(|s| *s = s.clamp(-2.0 * limit, 2.0 * limit));
            }
            i = end.max(i + 1);
        }
        ch.iter_mut().zip(&change).for_each(|(s, g)| *s *= g);
    }
}
