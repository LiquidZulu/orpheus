//! WAV files, written a block at a time and in any order: 24-bit PCM from any
//! thread, and 32-bit float from any process.

use std::fs::{File, OpenOptions};
use std::os::unix::fs::FileExt;
use std::path::Path;

use crate::{Result, SR};

const HEADER: u64 = 44;
/// Bytes per frame: 24-bit stereo.
const FRAME: usize = 6;

pub struct Writer {
    file: File,
}

impl Writer {
    pub fn create(path: &Path, frames: usize) -> Result<Writer> {
        let file = File::create(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let data = u32::try_from(frames * FRAME).map_err(|_| "too long for a WAV file")?;
        let mut h = Vec::with_capacity(HEADER as usize);
        h.extend(b"RIFF");
        h.extend((36 + data).to_le_bytes());
        h.extend(b"WAVEfmt ");
        h.extend(16u32.to_le_bytes());
        h.extend(1u16.to_le_bytes()); // PCM
        h.extend(2u16.to_le_bytes());
        h.extend((SR as u32).to_le_bytes());
        h.extend(((SR * FRAME) as u32).to_le_bytes());
        h.extend((FRAME as u16).to_le_bytes());
        h.extend(24u16.to_le_bytes());
        h.extend(b"data");
        h.extend(data.to_le_bytes());
        file.write_all_at(&h, 0)?;
        Ok(Writer { file })
    }

    pub fn write(&self, at: usize, frames: impl ExactSizeIterator<Item = [f32; 2]>) -> Result<()> {
        let mut bytes = vec![0u8; frames.len() * FRAME];
        for (b, [l, r]) in bytes.chunks_exact_mut(FRAME).zip(frames) {
            b[..3].copy_from_slice(&to_24(l).to_le_bytes()[..3]);
            b[3..].copy_from_slice(&to_24(r).to_le_bytes()[..3]);
        }
        self.file.write_all_at(&bytes, HEADER + (at * FRAME) as u64)?;
        Ok(())
    }
}

/// A stem: floats, since a part alone may be louder than full scale where others
/// cancel it out, and whoever mixes it wants no rounding.
pub struct Floats {
    file: File,
}

impl Floats {
    const HEADER: u64 = 58;
    const FRAME: usize = 8;

    /// Made if it isn't there. The header is the same whoever writes it.
    pub fn open(path: &Path, frames: usize) -> Result<Floats> {
        let file = OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(false)
            .open(path)
            .map_err(|e| format!("{}: {e}", path.display()))?;
        let data = u32::try_from(frames * Self::FRAME).map_err(|_| "too long for a WAV file")?;
        let mut h = Vec::with_capacity(Self::HEADER as usize);
        h.extend(b"RIFF");
        h.extend((Self::HEADER as u32 - 8 + data).to_le_bytes());
        h.extend(b"WAVEfmt ");
        h.extend(18u32.to_le_bytes());
        h.extend(3u16.to_le_bytes()); // IEEE float
        h.extend(2u16.to_le_bytes());
        h.extend((SR as u32).to_le_bytes());
        h.extend(((SR * Self::FRAME) as u32).to_le_bytes());
        h.extend((Self::FRAME as u16).to_le_bytes());
        h.extend(32u16.to_le_bytes());
        h.extend(0u16.to_le_bytes());
        h.extend(b"fact"); // wanted for anything but PCM
        h.extend(4u32.to_le_bytes());
        h.extend((frames as u32).to_le_bytes());
        h.extend(b"data");
        h.extend(data.to_le_bytes());
        file.write_all_at(&h, 0)?;
        Ok(Floats { file })
    }

    pub fn write(&self, at: usize, frames: impl ExactSizeIterator<Item = [f32; 2]>) -> Result<()> {
        let mut bytes = Vec::with_capacity(frames.len() * Self::FRAME);
        frames.flatten().for_each(|s| bytes.extend(s.to_le_bytes()));
        self.file.write_all_at(&bytes, Self::HEADER + (at * Self::FRAME) as u64)?;
        Ok(())
    }
}

#[inline(always)]
fn to_24(x: f32) -> i32 {
    (x.clamp(-1.0, 1.0) * 8_388_607.0).round() as i32
}
