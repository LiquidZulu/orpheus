//! `levels`: how loud a section is over time, as the mean square of its mono
//! sum in half-second windows.

use std::path::Path;

use crate::{raw, Result, SR};

const WINDOW: usize = SR / 2;

pub fn run(section: &Path) -> Result<()> {
    let file = raw::Raw::open(section)?;
    let data = file.read(0, file.frames)?;
    for w in data.chunks_exact(WINDOW) {
        let squares = w.iter().map(|[l, r]| ((*l as f64 + *r as f64) / 2.0).powi(2));
        println!("{:e}", squares.sum::<f64>() / WINDOW as f64);
    }
    Ok(())
}
