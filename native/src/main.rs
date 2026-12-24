//! orpheus-dsp: everything orpheus does to samples, one small job per run.
//!
//!   orpheus-dsp levels <stem.wav|section.f32> [start=<frame>]
//!   orpheus-dsp block out=<block.f32> start= frames= end= total= bpm= [...]
//!                     [stem=<trim>:<gain>:<reverb>:<pumped>:<wav>
//!                      | stem=<trim>:<gain>:<reverb>:<pumped>: section=<start>:<f32>...]...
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

use std::path::{Path, PathBuf};
use std::process::ExitCode;

use block::{Block, Source, Stem};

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
        [cmd, input, options @ ..] if cmd == "levels" => {
            let mut start = 0;
            for (key, value) in pairs(options)? {
                match key {
                    "start" => start = value.parse()?,
                    _ => return Err(unknown(key)),
                }
            }
            levels::run(Path::new(input), start)
        }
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
    let parts: Vec<&str> = value.splitn(5, ':').collect();
    let [trim, gain, reverb, pumped, path] = parts[..] else {
        return Err(format!("stem: expected trim:gain:reverb:pumped:path, got '{value}'").into());
    };
    Ok(Stem {
        trim: number("stem", trim)?,
        gain: number("stem", gain)?,
        reverb: number("stem", reverb)?,
        pumped: pumped == "1",
        source: match path {
            "" => Source::Sections(Vec::new()),
            path => Source::Whole(path.into()),
        },
    })
}

fn block_options(args: &[String]) -> Result<Block> {
    let mut b = Block {
        out: PathBuf::new(),
        start: 0,
        frames: 0,
        end: 0,
        total: 0,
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
            "threads" => b.threads = value.parse()?,
            "stem" => b.stems.push(stem(value)?),
            "section" => {
                let (start, path) = value.split_once(':').ok_or("section: expected start:path")?;
                match b.stems.last_mut().map(|s| &mut s.source) {
                    Some(Source::Sections(list)) => list.push((start.parse()?, path.into())),
                    _ => return Err("section: must follow a stem without a path".into()),
                }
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
