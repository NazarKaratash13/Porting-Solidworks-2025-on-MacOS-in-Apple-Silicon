//! Whether the chosen folder's volume has room for a new installation.
//! The figures are the ones `programs install` (install.rs) and SetupRuntime.swift enforce, so the wizard warns
//! before the step that would refuse: INSTALL_SPACE for the installer's files and the installation,
//! and room to download and unpack MetalSharp Wine when it is not there yet.
use crate::out::{Outcome, Problem};
use serde_json::json;
use std::ffi::CString;
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};

pub const INSTALL_SPACE: u64 = 25 << 30;
pub const WINE_SPACE: u64 = 6_000_000_000;

/// The folder itself, or the closest folder above it that exists: the new prefix is made inside it.
pub fn existing_ancestor(path: &Path) -> Option<PathBuf> {
    let mut p = Some(path);
    while let Some(here) = p {
        if here.is_dir() {
            return Some(here.to_path_buf());
        }
        p = here.parent();
    }
    None
}

pub fn free_bytes(path: &Path) -> std::io::Result<u64> {
    let c =
        CString::new(path.as_os_str().as_bytes()).map_err(|_| std::io::ErrorKind::InvalidInput)?;
    let mut s: libc::statvfs = unsafe { std::mem::zeroed() };
    // SAFETY: c is NUL-terminated and s is a valid out-parameter.
    if unsafe { libc::statvfs(c.as_ptr(), &mut s) } != 0 {
        return Err(std::io::Error::last_os_error());
    }
    Ok(s.f_bavail as u64 * s.f_frsize as u64)
}

pub fn needed(wine_present: bool) -> u64 {
    INSTALL_SPACE + if wine_present { 0 } else { WINE_SPACE }
}

pub fn run(target: &Path, wine_present: bool, free_override: Option<u64>) -> Outcome {
    let folder = existing_ancestor(target)
        .ok_or_else(|| Problem::new("place", target.display().to_string()))?;
    let free = match free_override {
        Some(f) => f,
        None => free_bytes(&folder).map_err(|e| Problem::new("disk", e.to_string()))?,
    };
    let need = needed(wine_present);
    Ok(json!({
        "finished": true, "path": folder, "free": free, "total": need,
        "wine": if wine_present { 0 } else { WINE_SPACE }, "ok": free >= need,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counts_wine_only_when_missing() {
        assert_eq!(needed(true), 25 << 30);
        assert_eq!(needed(false), (25 << 30) + 6_000_000_000);
    }

    #[test]
    fn walks_up_to_an_existing_folder() {
        let tmp = std::env::temp_dir();
        assert_eq!(existing_ancestor(&tmp.join("no/such/place")).unwrap(), tmp);
        assert!(free_bytes(&tmp).unwrap() > 0);
    }

    #[test]
    fn reports_short_space() {
        let v = run(&std::env::temp_dir(), false, Some(1 << 30)).unwrap();
        assert_eq!(v["ok"], false);
        let v = run(&std::env::temp_dir(), true, Some(40 << 30)).unwrap();
        assert_eq!(v["ok"], true);
    }
}
