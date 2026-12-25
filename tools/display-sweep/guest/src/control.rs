//! Pause and stop, asked for by files in the run root (see sweep_core::control).

use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::OnceLock;

use sweep_core::control as files;

static ROOT: OnceLock<PathBuf> = OnceLock::new();

pub fn init(root: &str) {
    let _ = ROOT.set(PathBuf::from(root));
}

fn there(name: &str) -> bool {
    ROOT.get().is_some_and(|root| root.join(name).exists())
}

pub fn pause_requested() -> bool {
    there(files::PAUSE)
}

/// A stop asked for by file counts like Ctrl+C.
pub fn stopping() -> bool {
    if there(files::STOP) {
        crate::sweep::STOP.store(true, Ordering::SeqCst);
    }
    crate::sweep::STOP.load(Ordering::SeqCst)
}

/// The work on the current window is to be cut short: a pause or a stop was asked for. The
/// window is then closed as usual, and the walk waits before the next command.
pub fn cut() -> bool {
    stopping() || pause_requested()
}

/// Tell whoever asked that the walk stands still (or goes again).
pub fn standing(yes: bool) {
    let Some(root) = ROOT.get() else { return };
    let marker = root.join(files::PAUSED);
    let _ = if yes { std::fs::write(marker, "") } else { std::fs::remove_file(marker) };
}
