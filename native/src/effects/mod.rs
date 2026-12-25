//! A track's chain of effects: Audacity's repertoire, made for orpheus.
//!
//! What is true of all of them:
//!
//! - Level is relative: inside a chain, 1.0 is the track's usual RMS, so 0 dB is
//!   how loud this track usually is and a threshold means the same on any track.
//! - They get the sound from a while before to a while after the frames that are
//!   wanted (`past` and `ahead` in src/orpheus/effects.py), and what they do to a
//!   frame depends on nothing further away: pieces are made in any order.
//!   Whatever has a rhythm of its own, such as an LFO, a grid of windows or a
//!   slice of a bar, therefore counts from the start of the song.
//! - Every number may be a curve. Most follow it in steps.

mod distortion;
mod dynamics;
mod fft;
mod filters;
mod math;
mod modulation;
mod pitch;
mod repair;
mod spectral;
mod time;
#[cfg(test)]
mod tests;

use std::collections::HashMap;

use crate::curve::{steps, Curve, STEP};
use crate::raw::Section;
use crate::{Result, SR};

/// Both channels of a stretch of a song.
pub struct Sound {
    pub ch: [Vec<f32>; 2],
    /// The frame of the song it starts at.
    pub from: usize,
}

impl Sound {
    pub fn len(&self) -> usize {
        self.ch[0].len()
    }

    fn same_size(&self) -> Sound {
        Sound { ch: [vec![0.0; self.len()], vec![0.0; self.len()]], from: self.from }
    }

    /// Lay `wet` over this: all of it at a `mix` of 1.
    fn blend(&mut self, wet: &Sound, mix: &Curve) {
        for (dry, wet) in self.ch.iter_mut().zip(&wet.ch) {
            match mix.still() {
                Some(m) => {
                    let m = m as f32;
                    dry.iter_mut().zip(wet).for_each(|(d, w)| *d += (w - *d) * m);
                }
                None => {
                    for ((d, w), m) in dry.iter_mut().zip(wet).zip(mix.follow(self.from)) {
                        *d += (w - *d) * m as f32;
                    }
                }
            }
        }
    }

    fn is_silent(&self) -> bool {
        self.ch.iter().flatten().all(|s| *s == 0.0)
    }
}

/// One effect, with its settings by name, as effects.py sends them.
#[derive(Default)]
pub struct Effect {
    pub kind: String,
    numbers: HashMap<String, Curve>,
    words: HashMap<String, String>,
    /// Another track, for the effects that listen to one.
    pub key: Vec<Section>,
}

impl Effect {
    /// From `kind;name=value;name=value...`. A value that is no number is a word.
    pub fn parse(text: &str) -> Result<Effect> {
        let mut parts = text.split(';');
        let mut e = Effect { kind: parts.next().unwrap_or("").into(), ..Effect::default() };
        for part in parts {
            let (name, value) = part.split_once('=').ok_or("fx: expected name=value")?;
            match Curve::parse(value) {
                Ok(curve) => e.numbers.insert(name.into(), curve).map(|_| ()),
                Err(_) if !value.starts_with('@') => {
                    e.words.insert(name.into(), value.into()).map(|_| ())
                }
                Err(err) => return Err(format!("fx {}: {name}: {err}", e.kind).into()),
            };
        }
        Ok(e)
    }

    fn get(&self, name: &str) -> &Curve {
        self.numbers.get(name).unwrap_or_else(|| panic!("fx {}: no {name}", self.kind))
    }

    /// Where a setting is at the start; for those that are not made to move.
    fn first(&self, name: &str, from: usize) -> f64 {
        self.get(name).at(from)
    }

    /// Brings the key's usual RMS to 1.
    pub fn key_gain(&self) -> f64 {
        self.first("key_gain", 0)
    }

    /// A setting at each frame of `x`.
    fn line(&self, name: &str, x: &Sound) -> Vec<f32> {
        let curve = self.get(name);
        match curve.still() {
            Some(v) => vec![v as f32; x.len()],
            None => curve.follow(x.from).take(x.len()).map(|v| v as f32).collect(),
        }
    }

    /// The gain of a setting in dB, over a sound.
    fn turn_up(&self, name: &str, x: &mut Sound) {
        let mut gains = self.line(name, x);
        gains.iter_mut().for_each(|g| *g = math::to_gain(*g));
        for ch in &mut x.ch {
            ch.iter_mut().zip(&gains).for_each(|(s, g)| *s *= g);
        }
    }

    fn word(&self, name: &str) -> &str {
        self.words.get(name).unwrap_or_else(|| panic!("fx {}: no {name}", self.kind))
    }

    /// Frames of the song, `a/b/c...`.
    fn frames(&self, name: &str) -> Vec<f64> {
        self.word(name).split('/').skip(1).map(|v| v.parse().unwrap()).collect()
    }

    pub fn apply(&self, x: &mut Sound, key: Option<&Sound>) -> Result<()> {
        match self.kind.as_str() {
            "amplify" => dynamics::amplify(x, self),
            "compressor" => dynamics::compressor(x, self),
            "limiter" => dynamics::limiter(x, self),
            "auto_duck" => dynamics::auto_duck(x, self, key.ok_or("auto_duck: no key")?),
            "normalize" => dynamics::normalize(x, self),
            "fade" => dynamics::fade(x, self),
            "noise_gate" => dynamics::noise_gate(x, self),
            "bass_treble" => filters::bass_treble(x, self),
            "graphic_eq" => filters::graphic_eq(x, self),
            "filter_curve" => filters::filter_curve(x, self),
            "high_pass" => filters::pass(x, self, true),
            "low_pass" => filters::pass(x, self, false),
            "notch" => filters::notch(x, self),
            "shelf" => filters::shelf(x, self),
            "classic_filter" => filters::classic(x, self),
            "noise_reduction" => spectral::noise_reduction(x, self),
            "center" => spectral::center(x, self),
            "vocoder" => spectral::vocoder(x, self, key.ok_or("vocoder: no key")?),
            "smear" => spectral::smear(x, self),
            "pitch" => pitch::pitch(x, self),
            "click_removal" => repair::click_removal(x, self),
            "clip_fix" => repair::clip_fix(x, self),
            "delay" => time::delay(x, self),
            "echo" => time::echo(x, self),
            "reverb" => time::reverb(x, self),
            "reverse" => time::reverse(x, self),
            "repeat" => time::repeat(x, self),
            "tape_speed" => time::tape_speed(x, self),
            "distortion" => distortion::distortion(x, self),
            "phaser" => modulation::phaser(x, self),
            "tremolo" => modulation::tremolo(x, self),
            "wahwah" => modulation::wahwah(x, self),
            "invert" => dynamics::invert(x, self),
            other => return Err(format!("fx: no effect called '{other}'").into()),
        }
        Ok(())
    }
}

/// Run the chain. `level` is the track's usual RMS in the units of `x`, and
/// `keys` holds, for each effect that listens to another track, that one with
/// its own usual RMS at 1.
pub fn run(x: &mut Sound, chain: &[Effect], level: f64, keys: &[Option<Sound>]) -> Result<()> {
    if chain.is_empty() || level <= 0.0 || x.is_silent() {
        return Ok(()); // no effect makes something out of nothing
    }
    let _quick = NoDenormals::new();
    let scale = |x: &mut Sound, by: f32| x.ch.iter_mut().flatten().for_each(|s| *s *= by);
    scale(x, (1.0 / level) as f32);
    for (effect, key) in chain.iter().zip(keys) {
        effect.apply(x, key.as_ref())?;
    }
    scale(x, level as f32);
    Ok(())
}

/// Numbers too small to matter count as 0 while this lives. A tail that fades
/// away ends in them, and they take a processor a hundred times as long.
struct NoDenormals(#[allow(dead_code)] u32);

#[cfg(target_arch = "x86_64")]
impl NoDenormals {
    fn new() -> NoDenormals {
        let mut mode = 0u32;
        unsafe {
            std::arch::asm!("stmxcsr [{}]", in(reg) &mut mode);
            let quick = mode | 0x8040;
            std::arch::asm!("ldmxcsr [{}]", in(reg) &quick);
        }
        NoDenormals(mode)
    }
}

#[cfg(target_arch = "x86_64")]
impl Drop for NoDenormals {
    fn drop(&mut self) {
        unsafe { std::arch::asm!("ldmxcsr [{}]", in(reg) &self.0) };
    }
}

#[cfg(not(target_arch = "x86_64"))]
impl NoDenormals {
    fn new() -> NoDenormals {
        NoDenormals(0)
    }
}

/// Multiply by a gain that is known at every step of the song and goes straight
/// from one to the next.
fn ride_steps(x: &mut Sound, gain: impl Fn(usize) -> f32) {
    let mut next = gain(x.from - x.from % STEP);
    for (at, n, frame) in steps(x.from, x.len()) {
        let from = std::mem::replace(&mut next, gain(frame + STEP));
        let (rise, late) = ((next - from) / STEP as f32, x.from + at - frame);
        let [l, r] = &mut x.ch;
        for (i, (l, r)) in l[at..at + n].iter_mut().zip(&mut r[at..at + n]).enumerate() {
            let g = from + rise * (late + i) as f32;
            *l *= g;
            *r *= g;
        }
    }
}

/// `profile`: milliseconds that each effect takes for ten seconds of sound, the
/// best of a few runs.
pub fn profile(chain: &[Effect]) {
    let noise = |i: usize, k: f64| ((i as f64 * 12.9898 + k).sin() * 43758.5453).fract() as f32;
    let sound = |k: f64| Sound {
        // chords that come and go, with some air
        ch: [0.0, 1.0].map(|side| {
            (0..10 * SR)
                .map(|i| {
                    let t = i as f64 / SR as f64;
                    let tone: f64 = [110.0, 164.8, 220.0, 277.2, 880.0]
                        .iter()
                        .map(|hz| (std::f64::consts::TAU * hz * (t + side * 0.001)).sin())
                        .sum();
                    (tone * (0.6 + 0.4 * (t * k).sin())) as f32 * 0.6 + noise(i, side) * 0.2
                })
                .collect()
        }),
        from: SR * 20,
    };
    let (dry, key) = (sound(3.0), sound(7.0));
    let _quick = NoDenormals::new();
    for effect in chain {
        let best = (0..5)
            .map(|_| {
                let mut x = Sound { ch: dry.ch.clone(), from: dry.from };
                let start = std::time::Instant::now();
                effect.apply(&mut x, Some(&key)).unwrap();
                start.elapsed().as_secs_f64() * 1000.0
            })
            .fold(f64::MAX, f64::min);
        println!("{} {best:.3}", effect.kind);
    }
}

fn from_db(db: f64) -> f64 {
    10f64.powf(db / 20.0)
}

/// What a one-pole follower keeps of its distance after each frame, to cover
/// all but a third of it in `seconds`.
fn keep(seconds: f64) -> f64 {
    (-1.0 / (seconds * SR as f64).max(0.01)).exp()
}
