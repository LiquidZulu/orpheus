//! A setting: a number, or a curve that moves over the song.
//!
//! On the command line a curve is `@<frame>/<value>/<frame>/<value>...`, with
//! straight lines between the points. Python works out the easings and
//! functions (automation.py); the frames count from the start of the song, so
//! a block's idea of a setting never depends on where the block begins.

use crate::Result;

/// How often filters and the like follow a curve, in frames.
pub const STEP: usize = 32;

pub enum Curve {
    Still(f64),
    Moving { frames: Vec<f64>, values: Vec<f64> },
}

impl Curve {
    pub fn parse(text: &str) -> Result<Curve> {
        let number = |s: &str| match s.parse::<f64>() {
            Ok(v) if v.is_finite() => Ok(v),
            _ => Err(format!("'{s}' is not a finite number")),
        };
        let Some(points) = text.strip_prefix('@') else {
            return Ok(Curve::Still(number(text)?));
        };
        let numbers = points.split('/').map(number).collect::<std::result::Result<Vec<_>, _>>()?;
        if numbers.len() % 2 == 1 {
            return Err("a curve needs a value for every frame".into());
        }
        let (frames, values): (Vec<_>, Vec<_>) = numbers.chunks(2).map(|p| (p[0], p[1])).unzip();
        if frames.windows(2).any(|w| w[0] >= w[1]) {
            return Err("a curve's frames must increase".into());
        }
        Ok(Curve::Moving { frames, values })
    }

    /// The number, if it is one.
    pub fn still(&self) -> Option<f64> {
        match self {
            Curve::Still(v) => Some(*v),
            Curve::Moving { .. } => None,
        }
    }

    pub fn moves(&self) -> bool {
        self.still().is_none()
    }

    pub fn at(&self, frame: usize) -> f64 {
        self.follow(frame).next().unwrap()
    }

    /// Its value at every frame from here on.
    pub fn follow(&self, from: usize) -> impl Iterator<Item = f64> + '_ {
        let (frames, values): (&[f64], &[f64]) = match self {
            Curve::Still(v) => (&[0.0], std::slice::from_ref(v)),
            Curve::Moving { frames, values } => (frames, values),
        };
        let mut next = frames.partition_point(|&f| f <= from as f64);
        (from..).map(move |i| {
            let x = i as f64;
            while next < frames.len() && frames[next] <= x {
                next += 1;
            }
            match next {
                0 => values[0],
                n if n == frames.len() => values[n - 1],
                n => {
                    let along = (x - frames[n - 1]) / (frames[n] - frames[n - 1]);
                    values[n - 1] + (values[n] - values[n - 1]) * along
                }
            }
        })
    }
}

/// The stretches of `len` frames from `from` in which stepped settings hold:
/// (offset, length, the frame to read them at). Steps count from the start of
/// the song.
pub fn steps(from: usize, len: usize) -> impl Iterator<Item = (usize, usize, usize)> {
    let mut done = 0;
    std::iter::from_fn(move || {
        if done == len {
            return None;
        }
        let at = from + done;
        let n = (STEP - at % STEP).min(len - done);
        let step = (done, n, at - at % STEP);
        done += n;
        Some(step)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn follows_straight_lines_from_anywhere() {
        let c = Curve::parse("@10/1/20/2/21/5").unwrap();
        let all: Vec<f64> = c.follow(0).take(30).collect();
        assert_eq!((all[0], all[10], all[15], all[20], all[21], all[29]), (1.0, 1.0, 1.5, 2.0, 5.0, 5.0));
        for from in 0..30 {
            assert_eq!(c.at(from), all[from]);
        }
        assert_eq!(Curve::parse("0.5").unwrap().still(), Some(0.5));
        assert!(Curve::parse("@1/2/3").is_err());
        assert!(Curve::parse("@3/2/3/1").is_err());
    }

    #[test]
    fn steps_line_up_wherever_they_start() {
        let all: Vec<_> = steps(70, 100).collect();
        assert_eq!(all[0], (0, 26, 64));
        assert_eq!(all[1], (26, 32, 96));
        assert_eq!(all.iter().map(|s| s.1).sum::<usize>(), 100);
    }
}
