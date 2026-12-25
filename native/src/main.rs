//! orpheus-dsp: everything orpheus does to samples, one small job per run.
//!
//!   orpheus-dsp levels section=<start>:<f32> peak=<0|1>
//!   orpheus-dsp track out=<track.f32> start= frames= lead= trim= reverb= [eq=...]
//!                     [low_cut_hz= high_cut_hz= drive= level= pan= width=] section=...
//!                     [ahead= [fx=<kind>;<setting>=<value>;... [key=<start>:<f32>]...]...]
//!   orpheus-dsp block out=<block.f32> start= frames= end= total= bpm= [...] [eq=...]
//!                     [channel=<gain>:<pumped> section=...]...
//!   orpheus-dsp stems gain= level= dry=<0|1> [as block, without out=]
//!                     [channel=... [to=<part.wav>] section=...]... [texture=... [to=<wav>]]
//!   orpheus-dsp export out=<cue.wav> gain= level= in=<block.f32>...
//!   orpheus-dsp profile fx=...
//!
//! Settings may move: a number can also be a curve (curve.rs). A moving reverb
//! says with `rooms=` which amounts to blend between.
//!
//! Python composes and decides what to run (src/orpheus/takes.py). The same
//! arguments and files give the same bytes, on any number of cores.

mod block;
mod curve;
mod effects;
mod fx;
mod levels;
mod par;
mod raw;
mod wav;

use std::path::PathBuf;
use std::process::ExitCode;

use block::{Band, Block, Channel, Finish, Strip, Texture, Track};
use curve::Curve;
use effects::Effect;
use fx::Shape;
use raw::Section;

/// The only sample rate in the project (constants.SR on the Python side).
pub const SR: usize = 44100;

pub type Error = Box<dyn std::error::Error + Send + Sync>;
pub type Result<T> = std::result::Result<T, Error>;

fn main() -> ExitCode {
    let mut args: Vec<String> = std::env::args().skip(1).collect();
    // `-` for the options: there is one on each line of stdin, being too long
    // for a command line
    if args.len() == 2 && args[1] == "-" {
        args.pop();
        args.extend(std::io::stdin().lines().map_while(std::result::Result::ok));
    }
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
        [cmd, options @ ..] if cmd == "levels" => match pairs(options)?[..] {
            [("section", section), ("peak", peak)] => {
                levels::run(&Section::parse(section)?.path, peak == "1")
            }
            _ => Err("levels: expected section=... peak=...".into()),
        },
        [cmd, options @ ..] if cmd == "track" => block::track(&track_options(options)?),
        [cmd, options @ ..] if cmd == "block" => {
            let b = block_options(options)?;
            if b.out.as_os_str().is_empty() {
                return Err("block: out is required".into());
            }
            block::run(&b)
        }
        [cmd, gain, level, dry, options @ ..] if cmd == "stems" => {
            let first = [gain.clone(), level.clone(), dry.clone()];
            let [("gain", gain), ("level", level), ("dry", dry)] = pairs(&first)?[..] else {
                return Err("stems: expected gain=... level=... dry=... first".into());
            };
            let finish = Finish {
                gain: number("gain", gain)?,
                level: number("level", level)?,
                dry: dry == "1",
            };
            block::stems(&block_options(options)?, &finish)
        }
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
        [cmd, options @ ..] if cmd == "profile" => {
            let options = pairs(options)?;
            let chain: Result<Vec<_>> = options.iter().map(|(_, fx)| Effect::parse(fx)).collect();
            effects::profile(&chain?);
            Ok(())
        }
        _ => {
            Err("usage: orpheus-dsp levels|track|block|stems|export ... (see native/src/main.rs)".into())
        }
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

fn curve(key: &str, value: &str) -> Result<Curve> {
    Curve::parse(value).map_err(|e| format!("{key}: {e}").into())
}

fn numbers(key: &str, value: &str) -> Result<Vec<f64>> {
    value.split('/').map(|v| number(key, v)).collect()
}

/// `peak:<hz>:<db>:<q>`, or `low_shelf` or `high_shelf` for the first part.
fn band(value: &str) -> Result<Band> {
    let parts: Vec<&str> = value.split(':').collect();
    let [shape, hz, db, q] = parts[..] else {
        return Err(format!("eq: expected shape:hz:db:q, got '{value}'").into());
    };
    Ok(Band {
        shape: match shape {
            "peak" => Shape::Peak,
            "low_shelf" => Shape::LowShelf,
            "high_shelf" => Shape::HighShelf,
            _ => return Err(format!("eq: no shape called '{shape}'").into()),
        },
        hz: curve("eq", hz)?,
        db: curve("eq", db)?,
        q: curve("eq", q)?,
    })
}

fn track_options(args: &[String]) -> Result<Track> {
    let mut t = Track {
        out: PathBuf::new(),
        start: 0,
        frames: 0,
        lead: 0,
        ahead: 0,
        trim: 1.0,
        reverb: Curve::Still(0.0),
        rooms: Vec::new(),
        strip: Strip::default(),
        sections: Vec::new(),
        effects: Vec::new(),
    };
    for (key, value) in pairs(args)? {
        match key {
            "out" => t.out = value.into(),
            "start" => t.start = value.parse()?,
            "frames" => t.frames = value.parse()?,
            "lead" => t.lead = value.parse()?,
            "ahead" => t.ahead = value.parse()?,
            "fx" => t.effects.push(Effect::parse(value)?),
            "key" => {
                let effect = t.effects.last_mut().ok_or("key: must follow an fx")?;
                effect.key.push(Section::parse(value)?);
            }
            "eq" => t.strip.eq.push(band(value)?),
            "section" => t.sections.push(Section::parse(value)?),
            "trim" => t.trim = number(key, value)?,
            "level" => t.strip.level = number(key, value)?,
            "rooms" => t.rooms = numbers(key, value)?,
            _ => {
                *match key {
                    "reverb" => &mut t.reverb,
                    "low_cut_hz" => &mut t.strip.low_cut_hz,
                    "high_cut_hz" => &mut t.strip.high_cut_hz,
                    "drive" => &mut t.strip.drive,
                    "pan" => &mut t.strip.pan,
                    "width" => &mut t.strip.width,
                    _ => return Err(unknown(key)),
                } = curve(key, value)?;
            }
        }
    }
    if t.out.as_os_str().is_empty() || t.frames == 0 {
        return Err("track: out and frames are required".into());
    }
    Ok(t)
}

fn channel(value: &str) -> Result<Channel> {
    let (gain, pumped) = value.split_once(':').ok_or("channel: expected gain:pumped")?;
    Ok(Channel { gain: curve("channel", gain)?, pumped: pumped == "1", pieces: Vec::new(), to: None })
}

fn block_options(args: &[String]) -> Result<Block> {
    let mut b = Block {
        out: PathBuf::new(),
        start: 0,
        frames: 0,
        end: 0,
        total: 0,
        lead: 0,
        channels: Vec::new(),
        eq: Vec::new(),
        texture: None,
        bpm: 0.0,
        beats: None,
        pump: Curve::Still(0.0),
        saturation: Curve::Still(0.0),
        wow_flutter: Curve::Still(0.0),
        highpass_hz: Curve::Still(35.0),
        lowpass_hz: Curve::Still(16000.0),
        reverb: Curve::Still(0.0),
        rooms: Vec::new(),
        compress: Curve::Still(0.0),
        volume: Curve::Still(1.0),
    };
    for (key, value) in pairs(args)? {
        match key {
            "out" => b.out = value.into(),
            "start" => b.start = value.parse()?,
            "frames" => b.frames = value.parse()?,
            "end" => b.end = value.parse()?,
            "total" => b.total = value.parse()?,
            "lead" => b.lead = value.parse()?,
            "eq" => b.eq.push(band(value)?),
            "channel" => b.channels.push(channel(value)?),
            "section" => {
                let channel = b.channels.last_mut().ok_or("section: must follow a channel")?;
                channel.pieces.push(Section::parse(value)?);
            }
            "texture" => {
                let (gain, path) = value.split_once(':').ok_or("texture: expected gain:path")?;
                b.texture = Some(Texture { path: path.into(), gain: curve(key, gain)?, to: None });
            }
            "to" => {
                let to = match (&mut b.texture, b.channels.last_mut()) {
                    (Some(texture), _) => &mut texture.to,
                    (None, Some(channel)) => &mut channel.to,
                    _ => return Err("to: must follow a channel or the texture".into()),
                };
                *to = Some(value.into());
            }
            "bpm" => b.bpm = number(key, value)?,
            "beats" => b.beats = Some(curve(key, value)?),
            "rooms" => b.rooms = numbers(key, value)?,
            _ => {
                *match key {
                    "pump" => &mut b.pump,
                    "saturation" => &mut b.saturation,
                    "wow_flutter" => &mut b.wow_flutter,
                    "highpass_hz" => &mut b.highpass_hz,
                    "lowpass_hz" => &mut b.lowpass_hz,
                    "reverb" => &mut b.reverb,
                    "compress" => &mut b.compress,
                    "volume" => &mut b.volume,
                    _ => return Err(unknown(key)),
                } = curve(key, value)?;
            }
        }
    }
    if b.frames == 0 || b.total <= b.end || b.bpm <= 0.0 {
        return Err("block: frames, end, total and bpm are required".into());
    }
    Ok(b)
}
