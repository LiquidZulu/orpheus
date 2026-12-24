//! Data-parallel loops over std threads. Work is split into fixed-size
//! chunks and results come back in chunk order, so nothing computed here
//! depends on the number of threads.

use std::sync::Mutex;
use std::thread;

fn threads() -> usize {
    thread::available_parallelism().map_or(1, |n| n.get())
}

/// Run `f(chunk_index, chunk)` over `data` in chunks of `len`, returning
/// each chunk's result in order.
pub fn chunks_mut<T: Send, R: Send>(
    data: &mut [T],
    len: usize,
    f: impl Fn(usize, &mut [T]) -> R + Sync,
) -> Vec<R> {
    let count = data.len().div_ceil(len);
    let work = Mutex::new(data.chunks_mut(len).enumerate());
    let results = Mutex::new((0..count).map(|_| None).collect::<Vec<Option<R>>>());
    thread::scope(|s| {
        for _ in 0..threads().min(count) {
            s.spawn(|| loop {
                let Some((i, chunk)) = work.lock().unwrap().next() else {
                    return;
                };
                let r = f(i, chunk);
                results.lock().unwrap()[i] = Some(r);
            });
        }
    });
    let results = results.into_inner().unwrap();
    results.into_iter().map(|r| r.expect("every chunk ran")).collect()
}

/// Run `f(chunk_index)` for `count` chunks, returning the results in order.
pub fn indices<R: Send>(count: usize, f: impl Fn(usize) -> R + Sync) -> Vec<R> {
    chunks_mut(&mut vec![(); count], 1, |i, _| f(i))
}
