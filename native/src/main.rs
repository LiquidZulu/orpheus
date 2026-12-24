//! orpheus-dsp: the audio kernel behind `orpheus render` and the studio.
//!
//!   orpheus-dsp stem <in.wav> <out.wav> [reverb=0.3] [match=reference.wav]
//!   orpheus-dsp mix out=<wav> duration=<s> bpm=<n> [stem=<gain>:<pumped>:<wav>]... [...]
//!
//! Python composes and decides; this does everything that touches samples.
//! Identical arguments and files give byte-identical output, whatever the
//! number of cores.

mod fx;
mod mem;
mod mix;
mod par;
mod stem;
mod wav;

use std::path::{Path, PathBuf};
use std::process::ExitCode;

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
        [cmd, input, output, options @ ..] if cmd == "stem" => {
            let mut reverb = 0.0;
            let mut reference = None;
            for (key, value) in pairs(options)? {
                match key {
                    "reverb" => reverb = number(key, value)?,
                    "match" => reference = Some(Path::new(value)),
                    _ => return Err(format!("stem: unknown option '{key}'").into()),
                }
            }
            stem::run(Path::new(input), Path::new(output), reverb, reference)
        }
        [cmd, options @ ..] if cmd == "mix" => mix::run(&mix_options(options)?),
        _ => Err("usage: orpheus-dsp stem|mix ... (see native/src/main.rs)".into()),
    }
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

fn mix_options(args: &[String]) -> Result<mix::Mix> {
    let mut m = mix::Mix {
        out: PathBuf::new(),
        stems: Vec::new(),
        duration: 0.0,
        bpm: 0.0,
        pump: 0.0,
        texture: None,
        saturation: 0.0,
        wow_flutter: 0.0,
        highpass_hz: 35.0,
        lowpass_hz: 16000.0,
        reverb: 0.0,
        compress: 0.0,
        target_rms_db: -17.0,
        master_gain: 0.9,
    };
    for (key, value) in pairs(args)? {
        match key {
            "out" => m.out = value.into(),
            "stem" => {
                let mut parts = value.splitn(3, ':');
                let (Some(gain), Some(pumped), Some(path)) =
                    (parts.next(), parts.next(), parts.next())
                else {
                    return Err(format!("stem: expected gain:pumped:path, got '{value}'").into());
                };
                m.stems.push(mix::Stem {
                    path: path.into(),
                    gain: number(key, gain)?,
                    pumped: pumped == "1",
                });
            }
            "texture" => {
                let (level, path) = value.split_once(':').ok_or("texture: expected level:path")?;
                m.texture = Some((path.into(), number(key, level)?));
            }
            _ => {
                let v = number(key, value)?;
                *match key {
                    "duration" => &mut m.duration,
                    "bpm" => &mut m.bpm,
                    "pump" => &mut m.pump,
                    "saturation" => &mut m.saturation,
                    "wow_flutter" => &mut m.wow_flutter,
                    "highpass_hz" => &mut m.highpass_hz,
                    "lowpass_hz" => &mut m.lowpass_hz,
                    "reverb" => &mut m.reverb,
                    "compress" => &mut m.compress,
                    "target_rms_db" => &mut m.target_rms_db,
                    "master_gain" => &mut m.master_gain,
                    _ => return Err(format!("mix: unknown option '{key}'").into()),
                } = v;
            }
        }
    }
    if m.out.as_os_str().is_empty() || m.duration <= 0.0 || m.bpm <= 0.0 {
        return Err("mix: out, duration and bpm are required".into());
    }
    Ok(m)
}
