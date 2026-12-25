//! A complex Fourier transform. Two real channels go in as the two parts of
//! one complex signal, so most effects handle stereo with a single transform.
//!
//! Stockham's, four points at a time: it sorts as it goes, from one buffer to
//! the other, and its inner loops run over neighbours, which is what vector
//! units want. Ten times as fast as the textbook's, which was here before.

use std::f64::consts::PI;

pub struct Fft {
    size: usize,
    /// Each pass of four has its own factors: w, w^2 and w^3.
    passes: Vec<[Vec<[f32; 2]>; 3]>,
    re: Vec<f32>,
    im: Vec<f32>,
}

impl Fft {
    pub fn new(size: usize) -> Fft {
        assert!(size.is_power_of_two());
        let mut passes = Vec::new();
        let mut n = size;
        while n >= 4 {
            passes.push([1, 2, 3].map(|power| {
                (0..n / 4)
                    .map(|p| {
                        let (sin, cos) = (-2.0 * PI * (p * power) as f64 / n as f64).sin_cos();
                        [cos as f32, sin as f32]
                    })
                    .collect()
            }));
            n /= 4;
        }
        Fft { size, passes, re: vec![0.0; size], im: vec![0.0; size] }
    }

    pub fn forward(&mut self, re: &mut [f32], im: &mut [f32]) {
        let size = self.size;
        let (re, im) = (&mut re[..size], &mut im[..size]);
        let mut stride = 1;
        let mut here = true; // which buffer the numbers are in
        for pass in &self.passes {
            if here {
                fours(stride, pass, re, im, &mut self.re, &mut self.im);
            } else {
                fours(stride, pass, &self.re, &self.im, re, im);
            }
            here = !here;
            stride *= 4;
        }
        if stride < size {
            // one factor of two is left
            if here {
                twos(re, im, &mut self.re, &mut self.im);
            } else {
                twos(&self.re, &self.im, re, im);
            }
            here = !here;
        }
        if !here {
            re.copy_from_slice(&self.re);
            im.copy_from_slice(&self.im);
        }
    }

    pub fn inverse(&mut self, re: &mut [f32], im: &mut [f32]) {
        self.forward(im, re); // swapped parts turn it around
        let scale = 1.0 / self.size as f32;
        re.iter_mut().for_each(|v| *v *= scale);
        im.iter_mut().for_each(|v| *v *= scale);
    }
}

/// `x` in quarters, each read from start to end; `y` in groups of four.
fn fours(stride: usize, factors: &[Vec<[f32; 2]>; 3], xr: &[f32], xi: &[f32], yr: &mut [f32], yi: &mut [f32]) {
    let quarter = xr.len() / 4;
    let (r0, rest) = xr.split_at(quarter);
    let (r1, rest) = rest.split_at(quarter);
    let (r2, r3) = rest.split_at(quarter);
    let (i0, rest) = xi.split_at(quarter);
    let (i1, rest) = rest.split_at(quarter);
    let (i2, i3) = rest.split_at(quarter);
    let [f1, f2, f3] = factors;
    let butterfly = |k: usize, w1: [f32; 2], w2: [f32; 2], w3: [f32; 2]| {
        let (ar, ai) = (r0[k] + r2[k], i0[k] + i2[k]);
        let (br, bi) = (r0[k] - r2[k], i0[k] - i2[k]);
        let (cr, ci) = (r1[k] + r3[k], i1[k] + i3[k]);
        // times -i
        let (dr, di) = (i1[k] - i3[k], r3[k] - r1[k]);
        let turn = |r: f32, i: f32, [c, s]: [f32; 2]| (r * c - i * s, r * s + i * c);
        ((ar + cr, ai + ci), turn(br + dr, bi + di, w1), turn(ar - cr, ai - ci, w2), turn(br - dr, bi - di, w3))
    };
    if stride == 1 {
        for (p, (yr, yi)) in yr.chunks_exact_mut(4).zip(yi.chunks_exact_mut(4)).enumerate().take(quarter) {
            let (a, b, c, d) = butterfly(p, f1[p], f2[p], f3[p]);
            (yr[0], yr[1], yr[2], yr[3]) = (a.0, b.0, c.0, d.0);
            (yi[0], yi[1], yi[2], yi[3]) = (a.1, b.1, c.1, d.1);
        }
        return;
    }
    for (p, (yr, yi)) in yr.chunks_exact_mut(4 * stride).zip(yi.chunks_exact_mut(4 * stride)).enumerate() {
        let (w1, w2, w3) = (f1[p], f2[p], f3[p]);
        let (yr0, rest) = yr.split_at_mut(stride);
        let (yr1, rest) = rest.split_at_mut(stride);
        let (yr2, yr3) = rest.split_at_mut(stride);
        let (yi0, rest) = yi.split_at_mut(stride);
        let (yi1, rest) = rest.split_at_mut(stride);
        let (yi2, yi3) = rest.split_at_mut(stride);
        let at = p * stride;
        // the same lengths for all, so that the loop needs no checks
        let (r0, r1, r2, r3) = (&r0[at..][..stride], &r1[at..][..stride], &r2[at..][..stride], &r3[at..][..stride]);
        let (i0, i1, i2, i3) = (&i0[at..][..stride], &i1[at..][..stride], &i2[at..][..stride], &i3[at..][..stride]);
        for q in 0..stride {
            let (ar, ai) = (r0[q] + r2[q], i0[q] + i2[q]);
            let (br, bi) = (r0[q] - r2[q], i0[q] - i2[q]);
            let (cr, ci) = (r1[q] + r3[q], i1[q] + i3[q]);
            let (dr, di) = (i1[q] - i3[q], r3[q] - r1[q]);
            (yr0[q], yi0[q]) = (ar + cr, ai + ci);
            let (r, i) = (br + dr, bi + di);
            (yr1[q], yi1[q]) = (r * w1[0] - i * w1[1], r * w1[1] + i * w1[0]);
            let (r, i) = (ar - cr, ai - ci);
            (yr2[q], yi2[q]) = (r * w2[0] - i * w2[1], r * w2[1] + i * w2[0]);
            let (r, i) = (br - dr, bi - di);
            (yr3[q], yi3[q]) = (r * w3[0] - i * w3[1], r * w3[1] + i * w3[0]);
        }
    }
}

fn twos(xr: &[f32], xi: &[f32], yr: &mut [f32], yi: &mut [f32]) {
    let half = xr.len() / 2;
    for (x, y) in [(xr, yr), (xi, yi)] {
        let ((a, b), (sum, difference)) = (x.split_at(half), y.split_at_mut(half));
        for k in 0..half {
            sum[k] = a[k] + b[k];
            difference[k] = a[k] - b[k];
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_the_definition() {
        for bits in 1..=9 {
            let n = 1 << bits;
            let noise = |i: usize, k: f64| ((i as f64 * 12.9898 + k).sin() * 43758.5453).fract() as f32;
            let (x, y): (Vec<f32>, Vec<f32>) = (0..n).map(|i| (noise(i, 0.0), noise(i, 1.0))).unzip();
            let (mut re, mut im) = (x.clone(), y.clone());
            let mut fft = Fft::new(n);
            fft.forward(&mut re, &mut im);
            for k in 0..n {
                let (mut a, mut b) = (0f64, 0f64);
                for t in 0..n {
                    let (s, c) = (-2.0 * PI * (k * t % n) as f64 / n as f64).sin_cos();
                    a += x[t] as f64 * c - y[t] as f64 * s;
                    b += x[t] as f64 * s + y[t] as f64 * c;
                }
                assert!((a - re[k] as f64).abs() < 1e-3 && (b - im[k] as f64).abs() < 1e-3, "{n} {k}");
            }
            fft.inverse(&mut re, &mut im);
            assert!(re.iter().zip(&x).chain(im.iter().zip(&y)).all(|(a, b)| (a - b).abs() < 1e-5));
        }
    }
}
