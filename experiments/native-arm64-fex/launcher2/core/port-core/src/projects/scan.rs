//! What a project folder holds now: a walk of its files, their identity, and which of them are open.

use super::store::Blob;
use crate::{CoreError, CoreResult};
use git2::Oid;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use unicode_normalization::UnicodeNormalization;

/// More files than this is not a CAD project but somebody's whole disk.
pub const MAX_FILES: usize = 50_000;
const MAX_DEPTH: usize = 40;

/// Changes whenever the content does: every write moves the change time, which a program cannot set back.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct Stamp {
    pub size: u64,
    pub modified: i64,
    pub changed: i64,
    pub inode: u64,
}

impl Stamp {
    pub fn of(meta: &std::fs::Metadata) -> Self {
        Self {
            size: meta.len(),
            modified: meta.mtime() * 1_000_000_000 + meta.mtime_nsec(),
            changed: meta.ctime() * 1_000_000_000 + meta.ctime_nsec(),
            inode: meta.ino(),
        }
    }

    pub fn read(path: &Path) -> CoreResult<Self> {
        std::fs::symlink_metadata(path)
            .map(|m| Self::of(&m))
            .map_err(|e| CoreError::io(&path.display().to_string(), e))
    }

    /// The same file apart from its change time, which a rename moves too.
    pub fn same_content(&self, other: &Self) -> bool {
        (self.size, self.modified, self.inode) == (other.size, other.modified, other.inode)
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Found {
    /// As the disk spells it; the key of [`Scan::files`] is the composed (NFC) form.
    pub path: PathBuf,
    pub stamp: Stamp,
    pub executable: bool,
}

#[derive(Debug, Default, PartialEq)]
pub struct Scan {
    /// Path inside the project, with "/" between folders.
    pub files: BTreeMap<String, Found>,
    /// Links and special files, which history does not keep.
    pub skipped: Vec<String>,
    /// Paths that have a "~$" file beside them.
    pub locks: BTreeSet<String>,
}

/// Files that are not the user's work: hidden ones, lock files, auto-recover files, Windows leftovers.
fn ignored(name: &str) -> bool {
    let lower = name.to_lowercase();
    name.starts_with('.')
        || name.starts_with("~$")
        || lower.ends_with(".swar")
        || ["thumbs.db", "desktop.ini", "icon\r"].contains(&lower.as_str())
}

/// Walks the folder without following links. An unreadable folder is an error: a version that silently lacks
/// files would delete them on the way back.
pub fn scan(root: &Path) -> CoreResult<Scan> {
    if !root.is_dir() {
        return Err(CoreError::new(
            "project_missing",
            root.display().to_string(),
        ));
    }
    let mut out = Scan::default();
    let mut owners = BTreeSet::new();
    walk(root, "", 0, &mut out, &mut owners)?;
    // A lock file shortens nothing in SOLIDWORKS; Office drops the first two letters of long names.
    let locked = |key: &str| {
        let (dir, name) = key.rsplit_once('/').unwrap_or(("", key));
        let short: String = name.chars().skip(2).collect();
        owners.contains(&(dir.to_string(), name.to_lowercase()))
            || owners.contains(&(dir.to_string(), short.to_lowercase()))
    };
    out.locks = out.files.keys().filter(|k| locked(k)).cloned().collect();
    Ok(out)
}

fn walk(
    dir: &Path,
    prefix: &str,
    depth: usize,
    out: &mut Scan,
    owners: &mut BTreeSet<(String, String)>,
) -> CoreResult<()> {
    let fail = |e| CoreError::io(&dir.display().to_string(), e);
    if depth > MAX_DEPTH {
        return Err(CoreError::new(
            "project_too_large",
            dir.display().to_string(),
        ));
    }
    for entry in std::fs::read_dir(dir).map_err(fail)? {
        let entry = entry.map_err(fail)?;
        let Ok(raw) = entry.file_name().into_string() else {
            out.skipped.push(entry.path().display().to_string());
            continue;
        };
        let name: String = raw.nfc().collect();
        if let Some(owner) = name.strip_prefix("~$") {
            owners.insert((prefix.to_string(), owner.to_lowercase()));
        }
        if ignored(&name) {
            continue;
        }
        let key = if prefix.is_empty() {
            name
        } else {
            format!("{prefix}/{name}")
        };
        let path = entry.path();
        let meta = match std::fs::symlink_metadata(&path) {
            Ok(m) => m,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue, // gone since the listing
            Err(e) => return Err(CoreError::io(&key, e)),
        };
        if meta.is_dir() {
            walk(&path, &key, depth + 1, out, owners)?;
        } else if meta.is_file() {
            // Windows programs may mark a document executable; that is not a change of it.
            let document = super::document_kind(&key).is_some();
            let found = Found {
                path,
                stamp: Stamp::of(&meta),
                executable: meta.mode() & 0o100 != 0 && !document,
            };
            if out.files.insert(key.clone(), found).is_some() {
                // Two names that differ only in how "й" is encoded; no Mac disk can hold both.
                return Err(CoreError::new("io", format!("two files named {key}")));
            }
            if out.files.len() > MAX_FILES {
                return Err(CoreError::new(
                    "project_too_large",
                    format!("more than {MAX_FILES} files"),
                ));
            }
        } else {
            out.skipped.push(key);
        }
    }
    Ok(())
}

/// The content of each file when it was last read, so an unchanged file is not read again.
#[derive(Debug, Default, Serialize, Deserialize)]
pub struct Known(BTreeMap<String, Memory>);

#[derive(Debug, Serialize, Deserialize)]
struct Memory {
    stamp: Stamp,
    id: String,
    /// The folder of a document's streams in the history.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    packed: Option<String>,
}

impl Known {
    pub fn load(path: &Path) -> Self {
        std::fs::read(path)
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default()
    }

    /// Losing this file only costs time, so a failure to write it is no error.
    pub fn save(&self, path: &Path) {
        if let Ok(bytes) = serde_json::to_vec(self) {
            let _ = crate::state::write_atomic(path, &bytes);
        }
    }

    pub fn get(&self, key: &str, found: &Found) -> Option<Blob> {
        let m = self.0.get(key).filter(|m| m.stamp == found.stamp)?;
        let mut blob = Blob::new(Oid::from_str(&m.id).ok()?, found.executable);
        if let Some(tree) = &m.packed {
            blob.packed = Some((Oid::from_str(tree).ok()?, found.stamp.size));
        }
        Some(blob)
    }

    pub fn set(&mut self, key: &str, stamp: Stamp, blob: &Blob) {
        let id = blob.id.to_string();
        let packed = blob.packed.map(|(tree, _)| tree.to_string());
        self.0.insert(key.to_string(), Memory { stamp, id, packed });
    }

    pub fn keep(&mut self, scan: &Scan) {
        self.0.retain(|k, _| scan.files.contains_key(k));
    }
}

/// The files a program holds. SOLIDWORKS keeps every document it has loaded open, parts of an assembly too, and
/// puts a "~$" file beside it. A crash leaves the "~$" files behind, so they count only while the program runs.
pub fn open_files(root: &Path, scan: &Scan) -> Vec<String> {
    let running = running_programs();
    let mut out: BTreeSet<String> = scan
        .locks
        .iter()
        .filter(|k| held(k, running.as_deref()))
        .cloned()
        .collect();
    // On its own sign, whatever the process is called: any Wine process that has a document open counts.
    if running.is_none_or(|r| r.contains("wine") || r.contains(SOLIDWORKS)) {
        out.extend(
            held_by_wine(root)
                .into_iter()
                .filter(|k| scan.files.contains_key(k)),
        );
    }
    out.into_iter().collect()
}

const SOLIDWORKS: &str = "sldworks.exe";

/// Paths inside `root` that a Wine process or its server has open, by `lsof` (0.1 s).
fn held_by_wine(root: &Path) -> Vec<String> {
    let out = std::process::Command::new("/usr/sbin/lsof")
        .args(["-nP", "-Fn", "-c", "/sldworks/i", "-c", "/wine/i"])
        .output()
        .map(|o| o.stdout)
        .unwrap_or_default();
    paths_inside(&out, root)
}

fn paths_inside(lsof: &[u8], root: &Path) -> Vec<String> {
    let root: String = format!("{}/", root.display()).nfc().collect();
    lsof.split(|b| *b == b'\n')
        .filter_map(|l| {
            let path = unescape(l.strip_prefix(b"n")?);
            let path: String = String::from_utf8_lossy(&path).nfc().collect();
            path.strip_prefix(&root).map(str::to_string)
        })
        .collect()
}

/// An app started from Finder has no UTF-8 locale, and there `lsof` writes other letters than English as "\xd0".
fn unescape(text: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(text.len());
    let mut rest = text;
    while let Some((&first, tail)) = rest.split_first() {
        let hex = tail
            .strip_prefix(b"x")
            .and_then(|t| std::str::from_utf8(t.get(..2)?).ok())
            .and_then(|h| u8::from_str_radix(h, 16).ok());
        let (byte, after) = match (first, hex) {
            (b'\\', Some(byte)) => (byte, &tail[3..]),
            (b'\\', None) if tail.first() == Some(&b'\\') => (b'\\', &tail[1..]),
            _ => (first, tail),
        };
        out.push(byte);
        rest = after;
    }
    out
}

/// `running`: the names of all programs in lower case; None when they are unknown, then a lock counts.
fn held(key: &str, running: Option<&str>) -> bool {
    let Some(running) = running else { return true };
    let ext = key.rsplit('.').next().unwrap_or("").to_lowercase();
    let cad = crate::catalog::document_type(&ext).is_some();
    let owners: &[&str] = if cad {
        &[SOLIDWORKS]
    } else {
        &["excel", "word", "powerpoint", "powerpnt"]
    };
    owners.iter().any(|o| running.contains(o))
}

pub fn solidworks_running() -> bool {
    running_programs().is_none_or(|r| r.contains(SOLIDWORKS))
}

/// One name a line, in lower case. A Windows program is a process called "wine" on macOS; its own name is in the
/// arguments. Only those of Wine count: the arguments of others may name SLDWORKS.exe for any reason.
fn running_programs() -> Option<String> {
    let names = ps("ucomm=")?;
    if !names.contains("wine") {
        return Some(names);
    }
    let wine: BTreeSet<&str> = names
        .lines()
        .filter_map(|l| l.trim_start().split_once(' '))
        .filter(|(_, name)| name.contains("wine"))
        .map(|(pid, _)| pid)
        .collect();
    let arguments = ps("args=")?;
    let windows: Vec<&str> = arguments
        .lines()
        .filter_map(|l| l.trim_start().split_once(' '))
        .filter(|(pid, _)| wine.contains(pid))
        .flat_map(|(_, arguments)| exe_names(arguments))
        .collect();
    Some(format!("{names}\n{}", windows.join("\n")))
}

/// "wine c:\\cad\\sldworks.exe /r" gives "sldworks.exe".
fn exe_names(arguments: &str) -> impl Iterator<Item = &str> {
    arguments.match_indices(".exe").map(|(i, dot)| {
        let start = arguments[..i].rfind(['\\', '/', '"']).map_or(0, |n| n + 1);
        &arguments[start..i + dot.len()]
    })
}

/// A line for each process: its number and what was asked, in lower case.
fn ps(what: &str) -> Option<String> {
    let out = std::process::Command::new("/bin/ps")
        .args(["-axww", "-o", "pid=", "-o", what])
        .output()
        .ok()?;
    out.status
        .success()
        .then(|| String::from_utf8_lossy(&out.stdout).to_lowercase())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_lsof() {
        let text = "p12\nf5\nn/w/Проект/a/Вал.SLDPRT\nf6\nn/w/Проект 2/b\nn/dev/null\n";
        assert_eq!(
            paths_inside(text.as_bytes(), Path::new("/w/Проект")),
            ["a/Вал.SLDPRT"]
        );
        // Without a UTF-8 locale, and with a letter that macOS stores in two parts.
        let text = br"n/w/\xd0\x9f/\xd0\xb8\xcc\x86 \\x41.SLDPRT";
        assert_eq!(paths_inside(text, Path::new("/w/П")), [r"й \x41.SLDPRT"]);
    }

    #[test]
    fn finds_windows_programs() {
        let names = |a| exe_names(a).collect::<Vec<_>>();
        assert_eq!(
            names(r"/opt/wine c:\program files\cad\sldworks.exe /r"),
            ["sldworks.exe"]
        );
        assert_eq!(names(r"c:\windows\system32\services.exe"), ["services.exe"]);
        assert!(names("wineserver").is_empty());
    }

    #[test]
    fn stale_locks_do_not_count() {
        assert!(held("a/Part.SLDPRT", Some("launchd\nsldworks.exe\n")));
        assert!(!held("a/Part.SLDPRT", Some("microsoft excel")));
        assert!(held("Table.xlsx", Some("microsoft excel")));
        assert!(!held("Table.xlsx", Some("sldworks.exe")));
        assert!(held("Part.SLDPRT", None));
    }
}
