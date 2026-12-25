//! Headerless interleaved little-endian f32 stereo: how sections, textures
//! and blocks are stored between steps.

use std::fs::{self, File};
use std::os::unix::fs::FileExt;
use std::path::{Path, PathBuf};

use crate::Result;

const FRAME: usize = 8;

/// A stretch of a stem.
pub struct Section {
    /// Its first frame in the song.
    pub start: usize,
    pub path: PathBuf,
}

impl Section {
    /// From `start:path`.
    pub fn parse(text: &str) -> Result<Section> {
        let (start, path) = text.split_once(':').ok_or("section: expected start:path")?;
        Ok(Section { start: start.parse()?, path: path.into() })
    }
}

pub struct Raw {
    file: File,
    pub frames: usize,
}

impl Raw {
    pub fn open(path: &Path) -> Result<Raw> {
        let file = File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let frames = file.metadata()?.len() as usize / FRAME;
        Ok(Raw { file, frames })
    }

    pub fn read(&self, at: usize, frames: usize) -> Result<Vec<[f32; 2]>> {
        let mut bytes = vec![0u8; frames * FRAME];
        self.file.read_exact_at(&mut bytes, (at * FRAME) as u64)?;
        let float = |b: &[u8]| f32::from_le_bytes(b.try_into().unwrap());
        Ok(bytes.chunks_exact(FRAME).map(|b| [float(&b[..4]), float(&b[4..])]).collect())
    }
}

/// Write the frames, then `trailer`, if any, as a little-endian f64.
pub fn write(path: &Path, frames: &[[f32; 2]], trailer: Option<f64>) -> Result<()> {
    let mut bytes = Vec::with_capacity(frames.len() * FRAME + 8);
    for [l, r] in frames {
        bytes.extend(l.to_le_bytes());
        bytes.extend(r.to_le_bytes());
    }
    if let Some(trailer) = trailer {
        bytes.extend(trailer.to_le_bytes());
    }
    fs::write(path, bytes).map_err(|e| format!("{}: {e}", path.display()).into())
}
