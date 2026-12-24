//! `levels`: how loud a stem is over time, as the mean square of its mono
//! sum in half-second windows. The windows sit on the song's own grid, so
//! those of a section line up with those of a whole stem.

use std::path::Path;

use crate::{raw, wav, Result, SR};

/// Python's kernel.WINDOW_S.
const WINDOW: usize = SR / 2;

/// Prints the index of the first whole window, then every window's level.
pub fn run(input: &Path, start: usize) -> Result<()> {
    let first = start.div_ceil(WINDOW);
    let skip = first * WINDOW - start;
    let windows: Vec<f64> = if input.extension().is_some_and(|e| e == "f32") {
        let file = raw::Raw::open(input)?;
        let count = file.frames.saturating_sub(skip) / WINDOW;
        let data = file.read(skip.min(file.frames), count * WINDOW)?;
        data.chunks_exact(WINDOW)
            .map(|w| mean_square(w.iter().map(|[l, r]| (*l as f64 + *r as f64) / 2.0)))
            .collect()
    } else {
        let file = wav::Reader::open(input)?;
        let mut data = vec![[0; 2]; file.frames.saturating_sub(skip) / WINDOW * WINDOW];
        file.read(skip, &mut data)?;
        data.chunks_exact(WINDOW)
            .map(|w| mean_square(w.iter().map(|[l, r]| (*l as f64 + *r as f64) / 2f64.powi(32))))
            .collect()
    };
    print!("{first}");
    for w in windows {
        print!(" {w:e}");
    }
    println!();
    Ok(())
}

fn mean_square(mono: impl Iterator<Item = f64>) -> f64 {
    mono.map(|m| m * m).sum::<f64>() / WINDOW as f64
}
