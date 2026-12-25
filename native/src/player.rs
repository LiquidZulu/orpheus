//! Plays a list of events on a fluidsynth synth, for src/orpheus/synth.py.
//!
//! A library, and the only part of the kernel that is one: Python has the synth.
//! Following a curve takes hundreds of calls for each second of sound, and from
//! Python every one of them has to wait its turn among the other threads. The
//! functions come as pointers, so there is nothing to link against.

use std::ffi::{c_int, c_void};

type Synth = *mut c_void;

/// fluid_synth_noteon, _noteoff, _set_gen and _write_float.
#[repr(C)]
pub struct Functions {
    note_on: unsafe extern "C" fn(Synth, c_int, c_int, c_int) -> c_int,
    note_off: unsafe extern "C" fn(Synth, c_int, c_int) -> c_int,
    set_gen: unsafe extern "C" fn(Synth, c_int, c_int, f32) -> c_int,
    #[allow(clippy::type_complexity)]
    write: unsafe extern "C" fn(
        Synth, c_int, *mut c_void, c_int, c_int, *mut c_void, c_int, c_int,
    ) -> c_int,
}

#[repr(C)]
pub struct Event {
    /// Frames from the start of `out`.
    at: c_int,
    /// 0: note off, 1: note on, 2: a generator's new value.
    kind: c_int,
    /// The pitch, or the generator.
    what: c_int,
    /// The velocity, or the value.
    value: f32,
}

/// Fills `out` with `frames` of interleaved stereo.
///
/// # Safety
/// `events` points to `count` of them in order of time, `out` has room for
/// `frames`, and nothing else uses the synth meanwhile.
#[no_mangle]
pub unsafe extern "C" fn orpheus_play(
    functions: *const Functions,
    synth: Synth,
    channel: c_int,
    events: *const Event,
    count: usize,
    out: *mut f32,
    frames: c_int,
) {
    let f = &*functions;
    let write = |from: c_int, to: c_int| {
        if to > from {
            let buffer = out.add(from as usize * 2).cast();
            (f.write)(synth, to - from, buffer, 0, 2, buffer, 1, 2);
        }
    };
    let mut at = 0;
    for e in std::slice::from_raw_parts(events, count) {
        if e.at >= frames {
            break;
        }
        write(at, e.at);
        at = at.max(e.at);
        match e.kind {
            0 => (f.note_off)(synth, channel, e.what),
            1 => (f.note_on)(synth, channel, e.what, e.value as c_int),
            _ => (f.set_gen)(synth, channel, e.what, e.value),
        };
    }
    write(at, frames);
}
