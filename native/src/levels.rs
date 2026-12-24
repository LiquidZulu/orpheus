//! `levels`: how loud a section is over time, in half-second windows: the mean
//! square of its mono sum, or the peak of either channel.

use std::path::Path;

use crate::{raw, Result, SR};

const WINDOW: usize = SR / 2;

pub fn run(section: &Path, peak: bool) -> Result<()> {
    let file = raw::Raw::open(section)?;
    let data = file.read(0, file.frames)?;
    for w in data.chunks_exact(WINDOW) {
        if peak {
            println!("{:e}", w.iter().flatten().fold(0f32, |m, s| m.max(s.abs())));
            continue;
        }
        let squares = w.iter().map(|[l, r]| ((*l as f64 + *r as f64) / 2.0).powi(2));
        println!("{:e}", squares.sum::<f64>() / WINDOW as f64);
    }
    Ok(())
}
