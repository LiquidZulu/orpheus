//! `stem`: one raw stem render to its cached form, with reverb, and for aux
//! stems the gain that matches the loudness of the GM fallback.

use std::path::Path;

use crate::fx::{self, Frame, Reverb};
use crate::{mem, par, wav, Result, SR};

const CHUNK: usize = 1 << 14;
/// Loudness is measured over windows this long...
const WINDOW: usize = SR / 2;
/// ...that are within this many dB of the loudest one: long rests don't count.
const ACTIVE_DB: f64 = 30.0;
/// -1 dBFS.
const PEAK_LIMIT: f64 = 0.891;

pub fn run(input: &Path, output: &Path, reverb: f64, reference: Option<&Path>) -> Result<()> {
    let (mut data, width) = load(input)?;
    if reverb > 0.01 {
        let amount = reverb.clamp(0.0, 1.0);
        fx::reverb(
            &mut data,
            &Reverb {
                reverberance: (amount * 70.0).round_ties_even(),
                damping: 50.0,
                room: (40.0 + amount * 50.0).round_ties_even(),
                pre_delay_ms: 12.0,
            },
        );
    }
    let Some(reference) = reference else {
        return save(output, width, &data, |s| fx::to_width(s, width));
    };
    let scale = 2f32.powi(8 * width as i32 - 1);
    let gain = matching_gain(&data, &load(reference)?.0) as f32;
    save(output, 3, &data, |s| wav::float_to_24(fx::to_width(s, width) as f32 / scale * gain))
}

fn load(path: &Path) -> Result<(Vec<Frame>, usize)> {
    let reader = wav::Reader::open(path)?;
    let mut data = mem::huge(vec![[0; 2]; reader.frames]);
    par::chunks_mut(&mut data, CHUNK, |i, chunk| reader.read(i * CHUNK, chunk))
        .into_iter()
        .collect::<Result<()>>()?;
    Ok((data, reader.width))
}

fn save(path: &Path, width: usize, data: &[Frame], f: impl Fn(i32) -> i32 + Sync) -> Result<()> {
    let writer = wav::Writer::create(path, width, data.len())?;
    par::indices(data.len().div_ceil(CHUNK), |i| {
        let chunk = &data[i * CHUNK..data.len().min((i + 1) * CHUNK)];
        writer.write(i * CHUNK, chunk.iter().map(|x| x.map(&f)))
    })
    .into_iter()
    .collect::<Result<()>>()?;
    writer.finish()
}

/// The gain that brings `x` to the active loudness of `reference` without
/// clipping. 1 when either is silent.
fn matching_gain(x: &[Frame], reference: &[Frame]) -> f64 {
    let (lx, lr) = (active_rms(x), active_rms(reference));
    if lx <= 1e-9 || lr <= 1e-9 {
        return 1.0;
    }
    let peak = x.iter().flatten().map(|s| s.unsigned_abs()).max().unwrap_or(0);
    let peak = peak as f64 / 2f64.powi(31);
    (lr / lx).min(PEAK_LIMIT / peak)
}

/// RMS over the windows where the stem is actually playing.
fn active_rms(x: &[Frame]) -> f64 {
    let windows = par::indices(x.len() / WINDOW, |i| {
        let window = &x[i * WINDOW..(i + 1) * WINDOW];
        let squares = window.iter().map(|[l, r]| {
            let mono = (*l as f64 + *r as f64) / 2f64.powi(32);
            mono * mono
        });
        squares.sum::<f64>() / WINDOW as f64
    });
    let top = windows.iter().copied().fold(0.0, f64::max);
    if top <= 0.0 {
        return 0.0;
    }
    let floor = top * 10f64.powf(-ACTIVE_DB / 10.0);
    let active: Vec<f64> = windows.into_iter().filter(|w| *w >= floor).collect();
    (active.iter().sum::<f64>() / active.len() as f64).sqrt()
}
