//! The C interface (header: `app/Sources/CPortCore/include/port_core.h`).
//!
//! One function for every method keeps the ABI stable while the API grows. A call returns
//! `{"ok": <result>}` or `{"error": {"code": "...", "message": "..."}}`; the caller frees the string with
//! `port_core_free`. Panics are caught, never cross into Swift.

use crate::api;
use crate::error::CoreError;
use serde_json::{json, Value};
use std::ffi::{c_char, CStr, CString};
use std::panic::{catch_unwind, AssertUnwindSafe};

fn respond(result: Result<Value, CoreError>) -> *mut c_char {
    let body = match result {
        Ok(v) => json!({ "ok": v }),
        Err(e) => json!({ "error": e }),
    };
    CString::new(body.to_string()).unwrap_or_else(|_| CString::new("{\"error\":{\"code\":\"nul\",\"message\":\"\"}}").unwrap()).into_raw()
}

/// # Safety
/// `method` and `args` are NUL-terminated UTF-8 strings or null.
#[no_mangle]
pub unsafe extern "C" fn port_core_call(method: *const c_char, args: *const c_char) -> *mut c_char {
    let outcome = catch_unwind(AssertUnwindSafe(|| {
        if method.is_null() {
            return Err(CoreError::bad_args("no method"));
        }
        let method = CStr::from_ptr(method).to_str().map_err(|_| CoreError::bad_args("method is not UTF-8"))?;
        let args: Value = if args.is_null() {
            Value::Null
        } else {
            let text = CStr::from_ptr(args).to_str().map_err(|_| CoreError::bad_args("args are not UTF-8"))?;
            if text.is_empty() { Value::Null } else { serde_json::from_str(text)? }
        };
        api::dispatch(method, &args)
    }));
    respond(outcome.unwrap_or_else(|_| Err(CoreError::new("panic", "the core failed; see the log"))))
}

/// # Safety
/// `ptr` comes from `port_core_call` and is freed once.
#[no_mangle]
pub unsafe extern "C" fn port_core_free(ptr: *mut c_char) {
    if !ptr.is_null() {
        drop(CString::from_raw(ptr));
    }
}

/// The library version, a static string.
#[no_mangle]
pub extern "C" fn port_core_version() -> *const c_char {
    concat!(env!("CARGO_PKG_VERSION"), "\0").as_ptr() as *const c_char
}
