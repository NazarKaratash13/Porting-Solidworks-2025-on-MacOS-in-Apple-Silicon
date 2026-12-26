//! Cancelling: the launcher terminates the helper (SIGTERM), and the helper cleans up before it goes.
//!
//! The first signal is delivered once, as `Fail::Cancelled` from the next `check()`. Later ones change
//! nothing, so repeated clicks on "Cancel" do not interrupt the cleanup.
use crate::fail::{Fail, Result};
use std::sync::atomic::{AtomicBool, Ordering};

static REQUESTED: AtomicBool = AtomicBool::new(false);
static DELIVERED: AtomicBool = AtomicBool::new(false);

extern "C" fn request(_signal: libc::c_int) {
    REQUESTED.store(true, Ordering::SeqCst);
}

pub fn listen() {
    // SAFETY: the handler only stores to an atomic, and the zeroed sigaction is filled in before use.
    // A program that is started gets the default action back, because exec resets handlers.
    unsafe {
        let mut action: libc::sigaction = std::mem::zeroed();
        action.sa_sigaction = request as *const () as libc::sighandler_t;
        action.sa_flags = libc::SA_RESTART;
        libc::sigemptyset(&mut action.sa_mask);
        libc::sigaction(libc::SIGTERM, &action, std::ptr::null_mut());
        libc::sigaction(libc::SIGINT, &action, std::ptr::null_mut());
    }
}

pub fn check() -> Result<()> {
    if REQUESTED.load(Ordering::SeqCst) && !DELIVERED.swap(true, Ordering::SeqCst) {
        return Err(Fail::Cancelled);
    }
    Ok(())
}
