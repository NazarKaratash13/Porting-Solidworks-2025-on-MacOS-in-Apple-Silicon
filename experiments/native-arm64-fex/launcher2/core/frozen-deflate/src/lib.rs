//! zlib's deflate encoder at version 1.4, frozen.
//!
//! A project history keeps the streams of a SOLIDWORKS document unpacked and packs them again when the document
//! is needed. That only works while the encoder gives the same bytes for ever, so it is neither the zlib of
//! macOS (Apple changes it) nor a crate that may be updated. Do not update the sources in `zlib/`.

extern "C" {
    fn frozen_deflate(
        level: i32,
        memory: i32,
        input: *const u8,
        length: usize,
        out: *mut u8,
        room: usize,
    ) -> usize;
}

/// Packs `input` as raw deflate at `level` (1 to 9) with zlib's memory level (1 to 9). None when the result
/// would be longer than `most`.
pub fn deflate(input: &[u8], level: u8, memory: u8, most: usize) -> Option<Vec<u8>> {
    if !(1..=9).contains(&level) || !(1..=9).contains(&memory) {
        return None;
    }
    let mut out = Vec::with_capacity(most);
    // SAFETY: the encoder reads `input` only and writes at most `most` bytes, all of them inside `out`.
    unsafe {
        let n = frozen_deflate(
            level.into(),
            memory.into(),
            input.as_ptr(),
            input.len(),
            out.as_mut_ptr(),
            most,
        );
        out.set_len(n);
    }
    (!out.is_empty()).then_some(out)
}
