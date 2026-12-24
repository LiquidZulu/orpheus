//! 24-bit PCM WAV files, written a block at a time from any thread.

use std::fs::File;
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

#[inline(always)]
fn to_24(x: f32) -> i32 {
    (x.clamp(-1.0, 1.0) * 8_388_607.0).round() as i32
}
