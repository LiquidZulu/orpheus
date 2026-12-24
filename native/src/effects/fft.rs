//! A complex Fourier transform. Two real channels go in as the two parts of
//! one complex signal, so most effects handle stereo with a single transform.

use std::f64::consts::PI;

pub struct Fft {
    size: usize,
    cos: Vec<f32>,
    sin: Vec<f32>,
    order: Vec<u32>,
}

impl Fft {
    pub fn new(size: usize) -> Fft {
        assert!(size.is_power_of_two());
        let bits = size.trailing_zeros();
        let angle = |i: usize| -2.0 * PI * i as f64 / size as f64;
        Fft {
            size,
            cos: (0..size / 2).map(|i| angle(i).cos() as f32).collect(),
            sin: (0..size / 2).map(|i| angle(i).sin() as f32).collect(),
            order: (0..size as u32).map(|i| i.reverse_bits() >> (32 - bits)).collect(),
        }
    }

    pub fn forward(&mut self, re: &mut [f32], im: &mut [f32]) {
        for (i, &j) in self.order.iter().enumerate() {
            let j = j as usize;
            if i < j {
                re.swap(i, j);
                im.swap(i, j);
            }
        }
        let mut half = 1;
        while half < self.size {
            let stride = self.size / (2 * half);
            for start in (0..self.size).step_by(2 * half) {
                for k in 0..half {
                    let (c, s) = (self.cos[k * stride], self.sin[k * stride]);
                    let (i, j) = (start + k, start + k + half);
                    let (x, y) = (re[j] * c - im[j] * s, re[j] * s + im[j] * c);
                    (re[j], im[j]) = (re[i] - x, im[i] - y);
                    (re[i], im[i]) = (re[i] + x, im[i] + y);
                }
            }
            half *= 2;
        }
    }

    pub fn inverse(&mut self, re: &mut [f32], im: &mut [f32]) {
        self.forward(im, re); // swapped parts turn it around
        let scale = 1.0 / self.size as f32;
        re.iter_mut().chain(im).for_each(|v| *v *= scale);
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
