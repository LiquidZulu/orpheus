//! PCM WAV files, read and written a block at a time from any thread.

use std::fs::{self, File};
use std::os::unix::fs::FileExt;
use std::path::{Path, PathBuf};

use crate::{Result, SR};

const HEADER: u64 = 44;

pub struct Reader {
    file: File,
    start: u64,
    channels: usize,
    /// Bytes per sample: 2, 3 or 4.
    pub width: usize,
    pub frames: usize,
}

impl Reader {
    pub fn open(path: &Path) -> Result<Reader> {
        Self::parse(path).map_err(|e| format!("{}: {e}", path.display()).into())
    }

    fn parse(path: &Path) -> Result<Reader> {
        let file = File::open(path)?;
        let size = file.metadata()?.len();
        let mut riff = [0u8; 12];
        file.read_exact_at(&mut riff, 0)?;
        if &riff[..4] != b"RIFF" || &riff[8..] != b"WAVE" {
            return Err("not a WAV file".into());
        }
        let mut at = 12;
        let mut format = None;
        while at + 8 <= size {
            let mut head = [0u8; 8];
            file.read_exact_at(&mut head, at)?;
            let len = u32::from_le_bytes(head[4..].try_into().unwrap()) as u64;
            at += 8;
            if &head[..4] == b"fmt " {
                let mut fmt = [0u8; 16];
                file.read_exact_at(&mut fmt, at)?;
                let u16_at = |i: usize| u16::from_le_bytes([fmt[i], fmt[i + 1]]);
                let rate = u32::from_le_bytes(fmt[4..8].try_into().unwrap());
                let encoding = u16_at(0);
                // 0xFFFE is WAVE_FORMAT_EXTENSIBLE, which sox writes for 24-bit PCM
                if encoding != 1 && encoding != 0xFFFE {
                    return Err(format!("not PCM (format {encoding})").into());
                }
                if rate as usize != SR {
                    return Err(format!("sample rate is {rate}, expected {SR}").into());
                }
                let (channels, width) = (u16_at(2) as usize, u16_at(14) as usize / 8);
                if channels == 0 || !(2..=4).contains(&width) {
                    return Err(format!("unsupported: {channels} ch, {width} bytes").into());
                }
                format = Some((channels, width));
            } else if &head[..4] == b"data" {
                let (channels, width) = format.ok_or("data before fmt")?;
                let bytes = len.min(size - at) as usize;
                let frames = bytes / (channels * width);
                return Ok(Reader { file, start: at, channels, width, frames });
            }
            at += len + (len & 1);
        }
        Err("no data chunk".into())
    }

    /// Frames from `at` as left-justified 32-bit stereo samples. Mono is
    /// doubled, channels past the second are dropped, and anything past the
    /// end of the file is silence.
    pub fn read(&self, at: usize, out: &mut [[i32; 2]]) -> Result<()> {
        let have = self.frames.saturating_sub(at).min(out.len());
        let (out, past) = out.split_at_mut(have);
        past.fill([0; 2]);
        let stride = self.channels * self.width;
        let mut bytes = vec![0u8; have * stride];
        self.file.read_exact_at(&mut bytes, self.start + (at * stride) as u64)?;
        match (self.channels, self.width) {
            (2, 2) => decode::<4>(&bytes, out, |b| [le16(b, 0), le16(b, 2)]),
            (2, 3) => decode::<6>(&bytes, out, |b| [le24(b, 0), le24(b, 3)]),
            (_, w) => {
                let sample = |b: &[u8]| {
                    let mut raw = [0u8; 4];
                    raw[4 - w..].copy_from_slice(&b[..w]);
                    i32::from_le_bytes(raw)
                };
                let right = if self.channels > 1 { w } else { 0 };
                for (o, b) in out.iter_mut().zip(bytes.chunks_exact(stride)) {
                    *o = [sample(b), sample(&b[right..])];
                }
            }
        }
        Ok(())
    }
}

#[inline(always)]
fn decode<const N: usize>(bytes: &[u8], out: &mut [[i32; 2]], f: impl Fn(&[u8; N]) -> [i32; 2]) {
    for (o, b) in out.iter_mut().zip(bytes.chunks_exact(N)) {
        *o = f(b.try_into().unwrap());
    }
}

#[inline(always)]
fn le16(b: &[u8], i: usize) -> i32 {
    i32::from_le_bytes([0, 0, b[i], b[i + 1]])
}

#[inline(always)]
fn le24(b: &[u8], i: usize) -> i32 {
    i32::from_le_bytes([0, b[i], b[i + 1], b[i + 2]])
}

/// Writes stereo PCM to a temporary file that takes its final name only in
/// `finish`, so a cache never holds a half-written render.
pub struct Writer {
    file: File,
    tmp: PathBuf,
    path: PathBuf,
    width: usize,
}

impl Writer {
    pub fn create(path: &Path, width: usize, frames: usize) -> Result<Writer> {
        let mut tmp = path.as_os_str().to_owned();
        tmp.push(format!(".{}.part", std::process::id()));
        let tmp = PathBuf::from(tmp);
        let file = File::create(&tmp).map_err(|e| format!("{}: {e}", tmp.display()))?;
        let block = 2 * width;
        let data = u32::try_from(frames * block).map_err(|_| "too long for a WAV file")?;
        let mut h = Vec::with_capacity(HEADER as usize);
        h.extend(b"RIFF");
        h.extend((36 + data).to_le_bytes());
        h.extend(b"WAVEfmt ");
        h.extend(16u32.to_le_bytes());
        h.extend(1u16.to_le_bytes());
        h.extend(2u16.to_le_bytes());
        h.extend((SR as u32).to_le_bytes());
        h.extend(((SR * block) as u32).to_le_bytes());
        h.extend((block as u16).to_le_bytes());
        h.extend((8 * width as u16).to_le_bytes());
        h.extend(b"data");
        h.extend(data.to_le_bytes());
        file.write_all_at(&h, 0)?;
        Ok(Writer { file, tmp, path: path.to_owned(), width })
    }

    /// Write frames at `at`; each sample is an integer of the file's width.
    pub fn write(&self, at: usize, frames: impl ExactSizeIterator<Item = [i32; 2]>) -> Result<()> {
        let w = self.width;
        let mut bytes = vec![0u8; frames.len() * 2 * w];
        for (b, [l, r]) in bytes.chunks_exact_mut(2 * w).zip(frames) {
            b[..w].copy_from_slice(&l.to_le_bytes()[..w]);
            b[w..].copy_from_slice(&r.to_le_bytes()[..w]);
        }
        self.file.write_all_at(&bytes, HEADER + (at * 2 * w) as u64)?;
        Ok(())
    }

    pub fn finish(self) -> Result<()> {
        fs::rename(&self.tmp, &self.path)?;
        Ok(())
    }
}

/// A float in [-1, 1] as a 24-bit integer, truncating (as numpy's astype).
#[inline(always)]
pub fn float_to_24(x: f32) -> i32 {
    (x.clamp(-1.0, 1.0) * 8_388_607.0) as i32
}
