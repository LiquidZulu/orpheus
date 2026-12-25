//! Decibels by the thousand. Good to a ten-thousandth of a dB, and written so that
//! the compiler does eight at a time: calls into the maths library it cannot.

/// 20 * log10(x), for x above 0.
#[inline(always)]
pub fn to_db(x: f32) -> f32 {
    let bits = x.to_bits() as i32;
    let exponent = (bits >> 23) - 127;
    let m = f32::from_bits((bits & 0x7f_ffff | 0x3f80_0000) as u32); // 1..2
    let s = (m - 1.0) / (m + 1.0);
    let s2 = s * s;
    let ln = 2.0 * s * (1.0 + s2 * (1.0 / 3.0 + s2 * (0.2 + s2 * (1.0 / 7.0 + s2 / 9.0))));
    const PER_OCTAVE: f32 = 6.020_6;
    PER_OCTAVE * exponent as f32 + ln * 8.685_89
}

/// The gain for a number of dB.
#[inline(always)]
pub fn to_gain(db: f32) -> f32 {
    let x = (db * (1.0 / 6.020_6)).clamp(-120.0, 120.0);
    let whole = (x + 0.5).floor();
    let f = (x - whole) * std::f32::consts::LN_2;
    let e = 1.0 + f * (1.0 + f * (0.5 + f * (1.0 / 6.0 + f * (1.0 / 24.0 + f * (1.0 / 120.0 + f / 720.0)))));
    // whole is within -120..=120
    let exponent = unsafe { whole.to_int_unchecked::<i32>() };
    e * f32::from_bits(((exponent + 127) << 23) as u32)
}

/// The angle of (x, y), in turns: -0.5..=0.5.
#[inline(always)]
pub fn angle(y: f32, x: f32) -> f32 {
    // fitted to atan(t) / 2 pi for t in 0..1
    const FIT: [f32; 9] = [
        0.159_154_93, -0.053_050_476, 0.031_808_556, -0.022_538_28, 0.016_709_54, -0.011_514_531,
        0.006_331_267, -0.002_291_983, 0.000_390_984_6,
    ];
    let (ax, ay) = (x.abs(), y.abs());
    let t = ax.min(ay) / ax.max(ay).max(1e-30);
    let t2 = t * t;
    let eighth = t * FIT.iter().rev().fold(0.0, |sum, c| sum * t2 + c);
    let quarter = if ay > ax { 0.25 - eighth } else { eighth };
    let half = if x < 0.0 { 0.5 - quarter } else { quarter };
    if y < 0.0 { -half } else { half }
}

/// The sine of a number of turns, where `sin_cos` would be one at a time.
#[inline(always)]
pub fn sine(turns: f32) -> f32 {
    let t = turns - (turns + 0.5).floor();
    // the quarters beyond the peaks are mirrored
    let t = if t.abs() > 0.25 { 0.5f32.copysign(t) - t } else { t };
    let a = t * std::f32::consts::TAU;
    let a2 = a * a;
    a * (1.0 + a2 * (-1.0 / 6.0 + a2 * (1.0 / 120.0 + a2 * (-1.0 / 5040.0 + a2 / 362_880.0))))
}

/// e to the x.
#[inline(always)]
pub fn exp(x: f32) -> f32 {
    to_gain(x * 8.685_89)
}

#[inline(always)]
pub fn tanh(x: f32) -> f32 {
    let e = exp(-2.0 * x.abs());
    ((1.0 - e) / (1.0 + e)).copysign(x)
}

/// Sine and cosine of a number of turns.
#[inline(always)]
pub fn sin_cos(turns: f32) -> (f32, f32) {
    let quarters = turns * 4.0;
    let q = (quarters + 0.5).floor();
    let a = (quarters - q) * std::f32::consts::FRAC_PI_2;
    let a2 = a * a;
    let sin = a * (1.0 + a2 * (-1.0 / 6.0 + a2 * (1.0 / 120.0 - a2 / 5040.0)));
    let cos = 1.0 + a2 * (-0.5 + a2 * (1.0 / 24.0 + a2 * (-1.0 / 720.0 + a2 / 40320.0)));
    match q as i32 & 3 {
        0 => (sin, cos),
        1 => (cos, -sin),
        2 => (-sin, -cos),
        _ => (-cos, sin),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn angles_are_close_too() {
        for i in -5000..5000 {
            let turns = i as f64 / 1000.0;
            let (sin, cos) = (turns * std::f64::consts::TAU).sin_cos();
            let (s, c) = sin_cos(turns as f32);
            assert!((s as f64 - sin).abs() < 5e-6 && (c as f64 - cos).abs() < 5e-6, "{turns}");
            let back = angle((sin * 3.0) as f32, (cos * 3.0) as f32) as f64;
            let off = back - turns;
            assert!((off - off.round()).abs() < 5e-6, "{turns} {back}");
            assert!((sine(turns as f32) as f64 - sin).abs() < 1e-5, "{turns}");
            assert!((tanh(turns as f32) as f64 - turns.tanh()).abs() < 1e-5, "{turns}");
        }
    }

    #[test]
    fn close_to_the_library() {
        for i in -2000..2000 {
            let db = i as f32 / 20.0;
            let gain = 10f32.powf(db / 20.0);
            assert!((to_gain(db) / gain - 1.0).abs() < 1e-5, "{db}");
            assert!((to_db(gain) - db).abs() < 2e-4, "{db} {}", to_db(gain));
        }
    }
}
