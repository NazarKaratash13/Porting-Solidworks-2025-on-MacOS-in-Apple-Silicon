//! The C interface (header: `include/sw_drawing.h`). Panics are caught, nothing is written to disk.

use std::ffi::{c_char, CStr};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::Path;

const DONE: i32 = 0;
const NO_DATA: i32 = 1;
const UNREADABLE: i32 = 2;

/// # Safety
/// `path` is a NUL-terminated UTF-8 string; `data` and `length` are valid for writes; `skipped` is so or null.
#[no_mangle]
pub unsafe extern "C" fn sw_drawing_pdf(
    path: *const c_char,
    max_sheets: u32,
    data: *mut *mut u8,
    length: *mut usize,
    skipped: *mut u32,
) -> i32 {
    if path.is_null() || data.is_null() || length.is_null() {
        return UNREADABLE;
    }
    *data = std::ptr::null_mut();
    *length = 0;
    if !skipped.is_null() {
        *skipped = 0;
    }
    let Ok(path) = CStr::from_ptr(path).to_str() else {
        return UNREADABLE;
    };
    match catch_unwind(AssertUnwindSafe(|| {
        crate::to_pdf(Path::new(path), max_sheets as usize)
    })) {
        Ok(Ok((pdf, missing))) => {
            let pdf = pdf.into_boxed_slice();
            *length = pdf.len();
            *data = Box::into_raw(pdf) as *mut u8;
            if !skipped.is_null() {
                *skipped = missing;
            }
            DONE
        }
        Ok(Err(crate::Error::Io(_))) => UNREADABLE,
        Ok(Err(_)) | Err(_) => NO_DATA,
    }
}

/// # Safety
/// `data` and `length` come from one successful `sw_drawing_pdf`, and are freed once.
#[no_mangle]
pub unsafe extern "C" fn sw_drawing_free(data: *mut u8, length: usize) {
    if !data.is_null() {
        drop(Box::from_raw(std::ptr::slice_from_raw_parts_mut(
            data, length,
        )));
    }
}

/// Adds a folder with TrueType fonts, such as the Windows fonts of the SOLIDWORKS prefix. Call before the first
/// `sw_drawing_pdf`; folders named later are used by drawings converted later.
///
/// # Safety
/// `path` is a NUL-terminated UTF-8 string or null.
#[no_mangle]
pub unsafe extern "C" fn sw_drawing_add_fonts(path: *const c_char) {
    if path.is_null() {
        return;
    }
    if let Ok(path) = CStr::from_ptr(path).to_str() {
        let _ = catch_unwind(|| crate::fonts::add_folder(Path::new(path)));
    }
}
