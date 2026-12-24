//! orpheus-dsp: everything orpheus does to samples, one small job per run.
//!
//!   orpheus-dsp levels section=<start>:<f32>
//!   orpheus-dsp block out=<block.f32> start= frames= end= total= bpm= [...]
//!                     [stem=<trim>:<gain>:<reverb>:<pumped> [low_cut_hz= high_cut_hz=
//!                      drive= level= pan= width=] [section=...]...]...
//!   orpheus-dsp export out=<cue.wav> gain= level= in=<block.f32>...
//!
//! Python composes and decides what to run (src/orpheus/takes.py). The same
//! arguments and files give the same bytes, on any number of cores.

mod block;
mod fx;
mod levels;
mod par;
mod raw;
mod wav;

use std::path::PathBuf;
use std::process::ExitCode;

use block::{Block, Stem, Strip};
use raw::Section;

/// The only sample rate in the project (constants.SR on the Python side).
pub const SR: usize = 44100;

pub type Error = Box<dyn std::error::Error + Send + Sync>;
pub type Result<T> = std::result::Result<T, Error>;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("orpheus-dsp: {e}");
            ExitCode::FAILURE
        }
    }
}

fn run(args: &[String]) -> Result<()> {
    match args {
        [cmd, option] if cmd == "levels" => match option.split_once('=') {
            Some(("section", section)) => levels::run(&Section::parse(section)?.path),
            _ => Err("levels: expected section=...".into()),
        },
        [cmd, options @ ..] if cmd == "block" => block::run(&block_options(options)?),
        [cmd, options @ ..] if cmd == "export" => {
            let (mut out, mut blocks) = (PathBuf::new(), Vec::new());
            let (mut gain, mut level) = (1.0, 1.0);
            for (key, value) in pairs(options)? {
                match key {
                    "out" => out = value.into(),
                    "in" => blocks.push(PathBuf::from(value)),
                    "gain" => gain = number(key, value)?,
                    "level" => level = number(key, value)?,
                    _ => return Err(unknown(key)),
                }
            }
            block::export(&out, &blocks, gain, level)
        }
        _ => Err("usage: orpheus-dsp levels|block|export ... (see native/src/main.rs)".into()),
    }
}

fn unknown(key: &str) -> Error {
    format!("unknown option '{key}'").into()
}

fn pairs(args: &[String]) -> Result<Vec<(&str, &str)>> {
    args.iter()
        .map(|a| a.split_once('=').ok_or_else(|| format!("expected key=value, got '{a}'").into()))
        .collect()
}

fn number(key: &str, value: &str) -> Result<f64> {
    match value.parse::<f64>() {
        Ok(v) if v.is_finite() => Ok(v),
        _ => Err(format!("{key}: '{value}' is not a finite number").into()),
    }
}

fn stem(value: &str) -> Result<Stem> {
    let parts: Vec<&str> = value.split(':').collect();
    let [trim, gain, reverb, pumped] = parts[..] else {
        return Err(format!("stem: expected trim:gain:reverb:pumped, got '{value}'").into());
    };
    Ok(Stem {
        trim: number("stem", trim)?,
        gain: number("stem", gain)?,
        reverb: number("stem", reverb)?,
        pumped: pumped == "1",
        strip: Strip::default(),
        sections: Vec::new(),
    })
}

fn block_options(args: &[String]) -> Result<Block> {
    let mut b = Block {
        out: PathBuf::new(),
        start: 0,
        frames: 0,
        end: 0,
        total: 0,
        lead: 0,
        stems: Vec::new(),
        texture: None,
        bpm: 0.0,
        pump: 0.0,
        saturation: 0.0,
        wow_flutter: 0.0,
        highpass_hz: 35.0,
        lowpass_hz: 16000.0,
        reverb: 0.0,
        compress: 0.0,
        threads: 1,
    };
    for (key, value) in pairs(args)? {
        match key {
            "out" => b.out = value.into(),
            "start" => b.start = value.parse()?,
            "frames" => b.frames = value.parse()?,
            "end" => b.end = value.parse()?,
            "total" => b.total = value.parse()?,
            "lead" => b.lead = value.parse()?,
            "threads" => b.threads = value.parse()?,
            "stem" => b.stems.push(stem(value)?),
            "section" => {
                let stem = b.stems.last_mut().ok_or("section: must follow a stem")?;
                stem.sections.push(Section::parse(value)?);
            }
            "low_cut_hz" | "high_cut_hz" | "drive" | "level" | "pan" | "width" => {
                let strip = &mut b.stems.last_mut().ok_or("strip: must follow a stem")?.strip;
                *match key {
                    "low_cut_hz" => &mut strip.low_cut_hz,
                    "high_cut_hz" => &mut strip.high_cut_hz,
                    "drive" => &mut strip.drive,
                    "level" => &mut strip.level,
                    "pan" => &mut strip.pan,
                    _ => &mut strip.width,
                } = number(key, value)?;
            }
            "texture" => {
                let (gain, path) = value.split_once(':').ok_or("texture: expected gain:path")?;
                b.texture = Some((path.into(), number(key, gain)?));
            }
            _ => {
                *match key {
                    "bpm" => &mut b.bpm,
                    "pump" => &mut b.pump,
                    "saturation" => &mut b.saturation,
                    "wow_flutter" => &mut b.wow_flutter,
                    "highpass_hz" => &mut b.highpass_hz,
                    "lowpass_hz" => &mut b.lowpass_hz,
                    "reverb" => &mut b.reverb,
                    "compress" => &mut b.compress,
                    _ => return Err(unknown(key)),
                } = number(key, value)?;
            }
        }
    }
    if b.out.as_os_str().is_empty() || b.frames == 0 || b.total <= b.end || b.bpm <= 0.0 {
        return Err("block: out, frames, end, total and bpm are required".into());
    }
    Ok(b)
}
