//! Huge pages for the long buffers: fewer page faults, about 10% off a stem.

/// Ask for huge pages under a buffer that has not been touched yet
/// (`vec![0; n]` for a large n). Only a hint: it cannot change the contents.
pub fn huge<T>(v: Vec<T>) -> Vec<T> {
    #[cfg(target_os = "linux")]
    {
        const PAGE: usize = 4096;
        const MADV_HUGEPAGE: i32 = 14;
        extern "C" {
            fn madvise(addr: *mut std::ffi::c_void, len: usize, advice: i32) -> i32;
        }
        let start = (v.as_ptr() as usize).next_multiple_of(PAGE);
        let end = (v.as_ptr() as usize + std::mem::size_of_val(v.as_slice())) / PAGE * PAGE;
        if end > start {
            // SAFETY: the pages lie wholly inside the vector's own allocation,
            // and this advice never alters memory; failure is harmless.
            unsafe { madvise(start as *mut _, end - start, MADV_HUGEPAGE) };
        }
    }
    v
}
