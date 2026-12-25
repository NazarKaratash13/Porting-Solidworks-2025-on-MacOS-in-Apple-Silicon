//! Recovery after a crash: finds the auto-recover files SOLIDWORKS leaves in its prefix, restores one as a new
//! document, and keeps the launcher's own copies of them (the "vault") so a crash never costs more than one
//! auto-recover interval, even when SOLIDWORKS or Wine cleans its temporary folder.
//!
//! What SOLIDWORKS does (Tools > Options > System Options > Backup/Recover):
//! * Auto-recover: every N minutes it writes `AutoRecover of <name>.SLDPRT.swar` into
//!   `%LOCALAPPDATA%\Temp\SWBackupDirectory\swxauto` (folder configurable). A normal close deletes the file;
//!   after a crash it stays, and the next start offers it in the Document Recovery pane.
//! * Backups: up to N copies per document, in `SWBackupDirectory` or next to the original.
//!
//! In the port the prefix is `.../prefix/drive_c/users/<user>/AppData/Local/Temp/SWBackupDirectory`. Folders
//! changed in the options are read from the registry (`user.reg`) by [`registry_settings`].
//!
//! Nothing here deletes or moves a SOLIDWORKS file. Restoring copies the file to a new name; dismissing records
//! it in `autorecover-dismissed.json`. Only files inside the vault are ever removed (retention).

use crate::legacy::Program;
use crate::recents;
use crate::state::{self, Roots};
use crate::{catalog, dates, CoreError, CoreResult};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use unicode_normalization::UnicodeNormalization;

/// The prefixes SOLIDWORKS gives auto-recover files, in lower case (it may change the case). They are translated:
/// the third is what Russian SOLIDWORKS 2025 SP5 was seen to write. See [`document_of`] for other languages.
const AUTORECOVER_PREFIXES: [&str; 3] = [
    "autorecover of ",
    "autorecover_of_",
    "авто-восстановление выкл ",
];
/// A file that changed less than this many seconds ago may still be written; the vault takes it next time.
const SETTLE_SECONDS: f64 = 5.0;
const MAX_DEPTH: usize = 4;
const MAX_ENTRIES: usize = 20_000;
/// A copy whose original is unknown is offered only this long: older ones are leftovers, not a recent crash.
const ORPHAN_MAX_DAYS: f64 = 30.0;

/// File names compare equal the way a person reads them: NFC (a decomposed "й" from Finder or Wine equals
/// the composed one) and without case, in any script.
pub fn same_name(a: &str, b: &str) -> bool {
    let norm = |s: &str| s.nfc().collect::<String>().to_lowercase();
    norm(a) == norm(b)
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Candidate {
    /// Stable while the file is unchanged: what `autorecover.dismiss` takes.
    pub id: String,
    pub path: String,
    /// "autorecover" (a .swar SOLIDWORKS left), "backup" (a backup copy), "vault" (the launcher's copy).
    pub source: String,
    /// The document it belongs to, as SOLIDWORKS named it ("Propeller.SLDPRT"); empty when the name says nothing.
    pub document: String,
    /// "part", "assembly", "drawing" when the document's extension tells.
    pub kind: Option<String>,
    pub program: String,
    pub size: u64,
    /// Unix seconds.
    pub modified: f64,
    /// The recent document with the same file name, if any (the newest one).
    pub original: Option<String>,
    pub original_modified: Option<f64>,
    /// True when this copy is newer than the original on disk (or the original is gone): worth offering.
    pub newer_than_original: bool,
    /// The user has said not to offer this file again; [`documents`] still lists it.
    pub dismissed: bool,
}

/// The document of an auto-recover file, better than [`classify`] does it: behind a prefix in a language we do not
/// know, the name of a recent document tells where the document's own name begins (the longest one that fits).
/// `recent` is asked only then: listing the recent documents looks at every one of them.
fn document_of(file_name: &str, classified: String, recent: impl FnOnce() -> Vec<String>) -> String {
    // classify() returns the whole stem when it knew no prefix.
    if classified.is_empty() || file_name.len() != classified.len() + ".swar".len() {
        return classified;
    }
    let names: Vec<String> = recent()
        .iter()
        .filter_map(|r| Path::new(r).file_name().map(|n| n.to_string_lossy().to_string()))
        .collect();
    let starts = std::iter::once(0).chain(classified.match_indices(' ').map(|(i, _)| i + 1));
    for start in starts {
        let tail = &classified[start..];
        if names.iter().any(|n| same_name(n, tail)) {
            return tail.to_string();
        }
    }
    classified
}

/// `(source, document)` for a file name in a SOLIDWORKS backup folder, None for unrelated files.
pub fn classify(file_name: &str) -> Option<(&'static str, String)> {
    let lower = file_name.to_lowercase();
    if lower.ends_with(".swar") {
        let stem = &file_name[..file_name.len() - 5];
        let stem_lower = &lower[..lower.len() - 5];
        let doc = AUTORECOVER_PREFIXES
            .iter()
            .find(|p| stem_lower.starts_with(*p))
            .map(|p| stem[p.len()..].to_string())
            .unwrap_or_else(|| stem.to_string());
        return Some((
            "autorecover",
            if doc_kind(&doc).is_some() {
                doc
            } else {
                String::new()
            },
        ));
    }
    doc_kind(file_name)?;
    // "Backup (2) of Bracket.SLDPRT", "Backup of Bracket.SLDPRT" or another naming: keep what follows " of ".
    let doc = if lower.starts_with("backup") {
        lower
            .find(" of ")
            .map(|i| file_name[i + 4..].to_string())
            .unwrap_or_else(|| file_name.to_string())
    } else {
        file_name.to_string()
    };
    Some(("backup", doc))
}

fn doc_kind(name: &str) -> Option<String> {
    let ext = Path::new(name)
        .extension()?
        .to_string_lossy()
        .to_ascii_lowercase();
    let (product, doc) = catalog::document_type(&ext)?;
    (product.id == "solidworks").then(|| doc.kind.clone())
}

/// Folders where SOLIDWORKS keeps auto-recover and backup files by default, for every user of the prefix.
/// "TempSWBackupDirectory" is not a typo: in the port SOLIDWORKS was seen to record
/// `C:\users\<user>\AppData\TempSWBackupDirectory`, the temporary folder joined without a separator.
pub fn default_folders(prefix: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let Ok(users) = std::fs::read_dir(prefix.join("drive_c/users")) else {
        return out;
    };
    let mut users: Vec<PathBuf> = users.flatten().map(|e| e.path()).collect();
    users.sort();
    for user in users {
        for folder in [
            "AppData/Local/Temp/SWBackupDirectory",
            "AppData/Local/TempSWBackupDirectory",
            "AppData/TempSWBackupDirectory",
            "Local Settings/Temp/SWBackupDirectory",
            "Temp/SWBackupDirectory",
        ] {
            let dir = user.join(folder);
            if dir.is_dir() && !dir.is_symlink() {
                out.push(dir);
            }
        }
    }
    out
}

/// A value under `Software\SolidWorks\SOLIDWORKS <year>\…` or a `SolidWorks Rx` key that is about auto-recover, auto-save or backups.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct RegistryValue {
    pub key: String,
    pub name: String,
    /// The decoded string, or "dword:0000000a" as Wine wrote it.
    pub value: String,
}

const SETTING_WORDS: [&str; 5] = [
    "autosave",
    "auto save",
    "autorecover",
    "auto recover",
    "backup",
];

/// The SOLIDWORKS settings in Wine's `user.reg` that mention auto-recover, auto-save or backups. Their exact
/// names are not documented, so this lists every matching value; the launcher shows them and takes folders
/// from the string values that are Windows paths.
pub fn registry_settings(data: &[u8], year: u32) -> Vec<RegistryValue> {
    let head = format!("[Software\\\\SolidWorks\\\\SOLIDWORKS {year}");
    let text = String::from_utf8_lossy(data);
    let mut out = Vec::new();
    let mut key: Option<String> = None;
    for line in text.lines() {
        if line.starts_with('[') {
            let ours = line.starts_with(&head)
                || (line.starts_with("[Software\\\\SolidWorks") && line.contains("SolidWorks Rx"));
            key = ours.then(|| {
                let end = line.find(']').unwrap_or(line.len());
                recents::unescape(&line[1..end])
            });
            continue;
        }
        let Some(key) = &key else { continue };
        let Some((name, value)) = line.split_once("\"=") else {
            continue;
        };
        let Some(name) = name.strip_prefix('"') else {
            continue;
        };
        let name = recents::unescape(name);
        let lower = name.to_lowercase();
        if !SETTING_WORDS.iter().any(|w| lower.contains(w))
            && !key.to_lowercase().contains("backup")
        {
            continue;
        }
        let value = match value.strip_prefix('"').and_then(|v| v.strip_suffix('"')) {
            Some(s) => recents::unescape(s),
            None => value.to_string(),
        };
        out.push(RegistryValue {
            key: key.clone(),
            name,
            value,
        });
    }
    out
}

/// Folders named by [`registry_settings`] values, as Mac paths.
pub fn registry_folders(
    values: &[RegistryValue],
    prefix: &Path,
    drives: &BTreeMap<String, PathBuf>,
) -> Vec<PathBuf> {
    values
        .iter()
        .filter(|v| v.value.get(1..3) == Some(":\\"))
        .filter_map(|v| recents::mac_path(&v.value, prefix, drives))
        .filter(|p| p.is_dir() && !p.is_symlink())
        .collect()
}

/// Every SOLIDWORKS file in `folders` (recursively, without following links).
fn files_in(folders: &[PathBuf]) -> Vec<(PathBuf, std::fs::Metadata)> {
    let mut out = Vec::new();
    let mut seen = BTreeSet::new();
    let mut stack: Vec<(PathBuf, usize)> = folders.iter().map(|f| (f.clone(), 0)).collect();
    let mut entries = 0;
    while let Some((dir, depth)) = stack.pop() {
        let Ok(list) = std::fs::read_dir(&dir) else {
            continue;
        };
        for e in list.flatten() {
            entries += 1;
            if entries > MAX_ENTRIES {
                return out;
            }
            let path = e.path();
            let Ok(meta) = std::fs::symlink_metadata(&path) else {
                continue;
            };
            if meta.is_dir() {
                if depth + 1 < MAX_DEPTH {
                    stack.push((path, depth + 1));
                }
            } else if meta.is_file() && seen.insert((meta.dev(), meta.ino())) {
                out.push((path, meta));
            }
        }
    }
    out
}

fn mtime(meta: &std::fs::Metadata) -> f64 {
    meta.mtime() as f64 + meta.mtime_nsec() as f64 / 1e9
}

fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn id_of(path: &Path, meta: &std::fs::Metadata) -> String {
    let digest = Sha256::digest(format!(
        "{}\n{}\n{}.{}",
        path.display(),
        meta.len(),
        meta.mtime(),
        meta.mtime_nsec()
    ));
    digest[..8].iter().map(|b| format!("{b:02x}")).collect()
}

/// Where the launcher keeps its copies, and what it has dismissed.
pub fn vault_dir(roots: &Roots) -> PathBuf {
    roots.data.join("autorecover-vault")
}

fn dismissed_file(roots: &Roots) -> PathBuf {
    roots.data.join("autorecover-dismissed.json")
}

fn dismissed(roots: &Roots) -> BTreeMap<String, f64> {
    std::fs::read(dismissed_file(roots))
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default()
}

/// The folders to search for one SOLIDWORKS program: its defaults and those its options name.
pub fn program_folders(program: &Program, drives: &BTreeMap<String, PathBuf>) -> Vec<PathBuf> {
    let Some(prefix) = &program.prefix else {
        return vec![];
    };
    let prefix = Path::new(prefix);
    let mut folders = default_folders(prefix);
    if let Ok(reg) = std::fs::read(prefix.join("user.reg")) {
        for f in registry_folders(&registry_settings(&reg, program.year), prefix, drives) {
            if !folders.iter().any(|d| f.starts_with(d)) {
                folders.push(f);
            }
        }
    }
    folders
}

/// [`all_copies`] without the dismissed files.
pub fn scan(
    roots: &Roots,
    programs: &[Program],
    drives: &BTreeMap<String, PathBuf>,
    recent: &[String],
) -> Vec<Candidate> {
    let mut found = all_copies(roots, programs, drives, recent);
    found.retain(|c| !c.dismissed);
    found
}

/// Every copy of a document, newest first. `recent` is the recent-documents list (paths), newest first: it gives
/// each copy its original. Backups that are not newer than their original are left out.
fn all_copies(
    roots: &Roots,
    programs: &[Program],
    drives: &BTreeMap<String, PathBuf>,
    recent: &[String],
) -> Vec<Candidate> {
    let skip = dismissed(roots);
    let mut out = Vec::new();
    let mut add =
        |path: PathBuf, meta: &std::fs::Metadata, source: &str, document: String, program: &str| {
            let id = id_of(&path, meta);
            let dismissed = skip.contains_key(&id);
            let original = (!document.is_empty())
                .then(|| {
                    recent.iter().find(|r| {
                        Path::new(r)
                            .file_name()
                            .is_some_and(|n| same_name(&n.to_string_lossy(), &document))
                    })
                })
                .flatten()
                .cloned();
            let original_modified = original
                .as_ref()
                .and_then(|o| std::fs::metadata(o).ok())
                .map(|m| mtime(&m));
            let modified = mtime(meta);
            if original.is_none() && now() - modified > ORPHAN_MAX_DAYS * 86_400.0 {
                return;
            }
            let newer = original_modified.is_none_or(|o| modified > o);
            if source == "backup" && !newer {
                return;
            }
            out.push(Candidate {
                id,
                path: path.to_string_lossy().to_string(),
                source: source.to_string(),
                kind: doc_kind(&document),
                document,
                program: program.to_string(),
                size: meta.len(),
                modified,
                original,
                original_modified,
                newer_than_original: newer,
                dismissed,
            });
        };
    for program in programs.iter().filter(|p| p.product == "solidworks") {
        for (path, meta) in files_in(&program_folders(program, drives)) {
            let name = path
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_default();
            if let Some((source, mut document)) = classify(&name) {
                if source == "autorecover" {
                    // SOLIDWORKS creates the file empty and fills it a moment later.
                    if meta.len() == 0 {
                        continue;
                    }
                    document = document_of(&name, document, || recent.to_vec());
                }
                add(path, &meta, source, document, &program.id);
            }
        }
    }
    for (path, meta) in vault_files(&vault_dir(roots)) {
        let document = path
            .parent()
            .and_then(|p| p.file_name())
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        let program = path
            .parent()
            .and_then(|p| p.parent())
            .and_then(|p| p.file_name())
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();
        add(
            path,
            &meta,
            "vault",
            if doc_kind(&document).is_some() {
                document
            } else {
                String::new()
            },
            &program,
        );
    }
    out.sort_by(|a, b| {
        b.modified
            .partial_cmp(&a.modified)
            .unwrap()
            .then(a.path.cmp(&b.path))
    });
    out
}

/// One document with its copies: a row of the launcher's recovery dialog.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Document {
    /// "Propeller.SLDPRT"; empty when no file name says which document it is (then `restore` needs a name).
    pub document: String,
    pub kind: Option<String>,
    pub program: String,
    pub original: Option<String>,
    /// SOLIDWORKS left an auto-recover file newer than the original and the user has not answered yet. A normal
    /// close deletes that file, so while SOLIDWORKS is not running this means the document was not closed.
    pub left_open: bool,
    /// Its program runs now (any SOLIDWORKS, not only the selected one): its documents may be open, so
    /// nothing is offered for it (`left_open` is false) until it has gone.
    pub running: bool,
    /// What `autorecover.dismiss` takes to stop offering the document. Its copies stay in the list.
    pub offer_ids: Vec<String>,
    /// Newest first. A file SOLIDWORKS left and the launcher's copy of it are one entry, the launcher's:
    /// SOLIDWORKS may delete its own at the next start.
    pub copies: Vec<Candidate>,
}

/// The copies by document, the document with the newest copy first.
pub fn documents(
    roots: &Roots,
    programs: &[Program],
    drives: &BTreeMap<String, PathBuf>,
    recent: &[String],
) -> Vec<Document> {
    let running: BTreeSet<String> = programs
        .iter()
        .filter(|p| p.product == "solidworks" && p.prefix.as_deref().is_some_and(|d| is_running(Path::new(d))))
        .map(|p| p.id.clone())
        .collect();
    let mut out: Vec<Document> = Vec::new();
    for c in all_copies(roots, programs, drives, recent) {
        let found = out.iter().position(|d| {
            !c.document.is_empty() && d.program == c.program && same_name(&d.document, &c.document)
        });
        let i = found.unwrap_or_else(|| {
            out.push(Document {
                document: c.document.clone(),
                kind: c.kind.clone(),
                program: c.program.clone(),
                original: c.original.clone(),
                left_open: false,
                running: running.contains(&c.program),
                offer_ids: Vec::new(),
                copies: Vec::new(),
            });
            out.len() - 1
        });
        let doc = &mut out[i];
        if c.source == "autorecover" && c.newer_than_original && !c.dismissed && !doc.running {
            doc.left_open = true;
            doc.offer_ids.push(c.id.clone());
        }
        let twin = doc
            .copies
            .iter_mut()
            .find(|o| o.size == c.size && (o.modified - c.modified).abs() < 0.001);
        match twin {
            Some(t) if c.source == "vault" => *t = c,
            Some(_) => {}
            None => doc.copies.push(c),
        }
    }
    out
}

/// The marker the port's supervisor (launch.py) writes into a prefix while SOLIDWORKS of that prefix runs.
pub const SESSION_MARKER: &str = ".swv3-fex-session.json";

#[derive(Deserialize)]
struct SessionMarker {
    owner: i32,
    pid: i32,
    #[allow(dead_code)]
    started: f64,
}

/// Whether SOLIDWORKS of this prefix runs now: the supervisor's marker names a live process whose parent is
/// the supervisor (the same test as the launcher's `CADSession.isLive`, so a stale marker or a reused process
/// id does not count).
pub fn is_running(prefix: &Path) -> bool {
    let Ok(data) = std::fs::read(prefix.join(SESSION_MARKER)) else { return false };
    let Ok(m) = serde_json::from_slice::<SessionMarker>(&data) else { return false };
    m.owner > 1 && m.pid > 1 && process_is(m.pid, m.owner, m.started)
}

/// Any SOLIDWORKS program runs.
pub fn any_running(programs: &[Program]) -> bool {
    programs
        .iter()
        .filter(|p| p.product == "solidworks")
        .any(|p| p.prefix.as_deref().is_some_and(|d| is_running(Path::new(d))))
}

#[cfg(target_os = "macos")]
fn process_is(pid: i32, parent: i32, started: f64) -> bool {
    let mut info: libc::proc_bsdinfo = unsafe { std::mem::zeroed() };
    let size = std::mem::size_of::<libc::proc_bsdinfo>() as libc::c_int;
    // SAFETY: proc_pidinfo writes at most `size` bytes into `info`.
    let got = unsafe {
        libc::proc_pidinfo(pid, libc::PROC_PIDTBSDINFO, 0, &mut info as *mut _ as *mut libc::c_void, size)
    };
    if got != size || info.pbi_ppid != parent as u32 || info.pbi_uid != unsafe { libc::getuid() } {
        return false;
    }
    let birth = info.pbi_start_tvsec as f64 + info.pbi_start_tvusec as f64 / 1e6;
    (started - birth).abs() < 10.0
}

/// Elsewhere (Linux CI): the process exists and its parent is the supervisor; no birth time check.
#[cfg(not(target_os = "macos"))]
fn process_is(pid: i32, parent: i32, _started: f64) -> bool {
    let Ok(stat) = std::fs::read_to_string(format!("/proc/{pid}/stat")) else { return false };
    // "pid (name) state ppid …": the name may hold spaces and parentheses, so read after the last ')'.
    let Some(rest) = stat.rsplit_once(')').map(|(_, r)| r) else { return false };
    rest.split_whitespace().nth(1).and_then(|p| p.parse::<i32>().ok()) == Some(parent)
}

/// Stops offering these files (until they change). Never touches the files themselves.
pub fn dismiss(roots: &Roots, ids: &[String]) -> CoreResult<()> {
    let mut d = dismissed(roots);
    let at = now();
    for id in ids {
        d.insert(id.clone(), at);
    }
    // Forget entries older than 90 days: their files have long changed or gone.
    d.retain(|_, t| at - *t < 90.0 * 86_400.0);
    state::write_atomic(&dismissed_file(roots), &serde_json::to_vec(&d)?)
}

/// "2026-12-23 18-04" (UTC) for file names.
fn stamp(unix: f64) -> String {
    let secs = unix.max(0.0) as i64;
    let day = dates::format(secs.div_euclid(86_400));
    let rest = secs.rem_euclid(86_400);
    format!(
        "{day} {:02}-{:02}-{:02}",
        rest / 3600,
        rest / 60 % 60,
        rest % 60
    )
}

/// A name in `dir` that does not exist yet: "name.ext", then "name 2.ext"…
fn free_name(dir: &Path, stem: &str, ext: &str) -> PathBuf {
    let mut n = 1;
    loop {
        let name = if n == 1 {
            format!("{stem}.{ext}")
        } else {
            format!("{stem} {n}.{ext}")
        };
        let path = dir.join(name);
        if std::fs::symlink_metadata(&path).is_err() {
            return path;
        }
        n += 1;
    }
}

fn copy_atomic(from: &Path, to: &Path) -> CoreResult<()> {
    let tmp = to.with_file_name(format!(
        ".{}.part-{}",
        to.file_name().unwrap_or_default().to_string_lossy(),
        std::process::id()
    ));
    std::fs::copy(from, &tmp).map_err(|e| CoreError::io("copy", e))?;
    // Never replace a file that appeared meanwhile.
    let linked = match std::fs::hard_link(&tmp, to) {
        Ok(()) => std::fs::remove_file(&tmp).map(|_| ()).or(Ok(())),
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => Err(e),
        // A volume without hard links (exFAT, some network shares): rename, after checking the name is free.
        Err(_) if std::fs::symlink_metadata(to).is_err() => std::fs::rename(&tmp, to),
        Err(e) => Err(e),
    };
    linked.map_err(|e| {
        let _ = std::fs::remove_file(&tmp);
        CoreError::io("save", e)
    })
}

#[derive(Debug, Clone, Deserialize)]
pub struct RestoreRequest {
    pub path: String,
    /// The folder for the restored document; default: the original's folder, else the source's.
    #[serde(default)]
    pub folder: Option<String>,
    /// File name without extension; default "<document> (recovered <date time>)".
    #[serde(default)]
    pub name: Option<String>,
    /// "Bracket.SLDPRT": needed when the source file's name does not say which document it is.
    #[serde(default)]
    pub document: Option<String>,
    #[serde(default)]
    pub original: Option<String>,
}

/// Copies an auto-recover file to a new SOLIDWORKS document and returns its path. Never overwrites, and
/// never writes into `forbidden` (the folders [`scan`] reads), so a restored file is not offered again.
pub fn restore(req: &RestoreRequest, forbidden: &[PathBuf]) -> CoreResult<String> {
    let source = Path::new(&req.path);
    let meta =
        std::fs::symlink_metadata(source).map_err(|e| CoreError::io("auto-recover file", e))?;
    if !meta.is_file() {
        return Err(CoreError::new("not_a_file", req.path.clone()));
    }
    let file_name = source
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let from_name = classify(&file_name)
        .map(|(_, d)| d)
        .filter(|d| !d.is_empty());
    // A vault copy is "<date>-<hash>.swar" inside the document's folder.
    let from_folder = source
        .parent()
        .and_then(|p| p.file_name())
        .map(|n| n.to_string_lossy().to_string())
        .filter(|d| doc_kind(d).is_some());
    let document = req
        .document
        .clone()
        .or(from_name)
        .or(from_folder)
        .ok_or_else(|| CoreError::new("unknown_document", file_name.clone()))?;
    if doc_kind(&document).is_none() || document.contains('/') {
        return Err(CoreError::new("unknown_document", document));
    }
    let doc = Path::new(&document);
    let ext = doc
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    let stem = doc
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    let folder = match (&req.folder, &req.original) {
        (Some(f), _) => PathBuf::from(f),
        (None, Some(o)) if Path::new(o).parent().is_some_and(|p| p.is_dir()) => {
            Path::new(o).parent().unwrap().to_path_buf()
        }
        _ => {
            return Err(CoreError::new(
                "folder_required",
                "no folder and no original folder",
            ))
        }
    };
    let real = std::fs::canonicalize(&folder).unwrap_or_else(|_| folder.clone());
    if forbidden
        .iter()
        .any(|f| real.starts_with(std::fs::canonicalize(f).unwrap_or_else(|_| f.clone())))
    {
        return Err(CoreError::new(
            "forbidden_folder",
            folder.to_string_lossy().to_string(),
        ));
    }
    if !folder.is_dir() {
        return Err(CoreError::new(
            "not_found",
            folder.to_string_lossy().to_string(),
        ));
    }
    let name = match &req.name {
        Some(n) if !n.trim().is_empty() && !n.contains('/') => n.trim().to_string(),
        Some(_) => return Err(CoreError::bad_args("name")),
        None => format!("{stem} (recovered {})", stamp(mtime(&meta))),
    };
    let target = free_name(&folder, &name, &ext);
    copy_atomic(source, &target)?;
    Ok(target.to_string_lossy().to_string())
}

// ---------------------------------------------------------------------------------------------------------
// The vault: the launcher's own copies of auto-recover files.

#[derive(Debug, Clone, Deserialize)]
pub struct VaultPolicy {
    /// Copies kept per document.
    #[serde(default = "default_keep")]
    pub keep: usize,
    /// Copies older than this are removed, except the newest of each document.
    #[serde(default = "default_days")]
    pub max_age_days: f64,
    /// The whole vault; the oldest copies go first.
    #[serde(default = "default_bytes")]
    pub max_bytes: u64,
}

fn default_keep() -> usize {
    10
}
fn default_days() -> f64 {
    30.0
}
fn default_bytes() -> u64 {
    2 << 30
}

impl Default for VaultPolicy {
    fn default() -> Self {
        Self {
            keep: default_keep(),
            max_age_days: default_days(),
            max_bytes: default_bytes(),
        }
    }
}

#[derive(Debug, Clone, Default, Serialize, PartialEq)]
pub struct SnapshotResult {
    /// Copies added this time.
    pub saved: Vec<String>,
    /// Files that were still being written; taken next time.
    pub busy: usize,
    /// Old copies removed by the retention policy.
    pub removed: usize,
    /// Auto-recover files currently left by SOLIDWORKS.
    pub found: usize,
    /// Files that could not be copied, with the reason; the others are copied anyway.
    pub failed: Vec<String>,
}

/// Vault copies are `<program>/<document>/<YYYY-MM-DD HH-MM-SS>-<hash>.swar`.
fn is_vault_copy(name: &str) -> bool {
    name.ends_with(".swar")
        && name.len() > 30
        && name.as_bytes()[4] == b'-'
        && name.as_bytes()[19] == b'-'
}

fn vault_files(vault: &Path) -> Vec<(PathBuf, std::fs::Metadata)> {
    files_in(&[vault.to_path_buf()])
        .into_iter()
        .filter(|(p, _)| {
            p.file_name()
                .is_some_and(|n| is_vault_copy(&n.to_string_lossy()))
        })
        .collect()
}

fn safe_component(name: &str) -> String {
    let s: String = name
        .chars()
        .map(|c| {
            if c == '/' || c == '\0' || c.is_control() {
                '_'
            } else {
                c
            }
        })
        .collect();
    let s = s.trim_start_matches('.').to_string();
    if s.is_empty() {
        "unnamed".into()
    } else {
        s
    }
}

fn hash_file(path: &Path) -> std::io::Result<String> {
    let mut f = std::fs::File::open(path)?;
    let mut h = Sha256::new();
    let mut buf = vec![0u8; 1 << 16];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
    }
    Ok(h.finalize()[..6]
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect())
}

/// Copies every new auto-recover file of the programs into the vault, then applies the retention policy.
/// The launcher calls it every minute while SOLIDWORKS runs and once after it exits. `recent` lists the recent
/// documents; it is called at most once, and only for a file name with an unknown prefix.
pub fn snapshot(
    roots: &Roots,
    programs: &[Program],
    drives: &BTreeMap<String, PathBuf>,
    policy: &VaultPolicy,
    recent: impl Fn() -> Vec<String>,
) -> CoreResult<SnapshotResult> {
    let known_recent = std::cell::OnceCell::new();
    let vault = vault_dir(roots);
    let mut result = SnapshotResult::default();
    let at = now();
    for program in programs.iter().filter(|p| p.product == "solidworks") {
        for (path, meta) in files_in(&program_folders(program, drives)) {
            let name = path
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_default();
            let Some(("autorecover", document)) = classify(&name) else {
                continue;
            };
            result.found += 1;
            if at - mtime(&meta) < SETTLE_SECONDS {
                result.busy += 1;
                continue;
            }
            // Left empty: SOLIDWORKS died before it wrote anything.
            if meta.len() == 0 {
                continue;
            }
            let document = document_of(&name, document, || known_recent.get_or_init(&recent).clone());
            let doc_folder = if document.is_empty() {
                name.trim_end_matches(".swar").to_string()
            } else {
                document
            };
            let dir = vault
                .join(safe_component(&program.id))
                .join(safe_component(&doc_folder));
            // Called every minute: do not read a large file again only to find out that it is the same.
            let taken = stamp(mtime(&meta));
            let unchanged = std::fs::read_dir(&dir).is_ok_and(|l| {
                l.flatten().any(|e| {
                    e.file_name().to_string_lossy().starts_with(&taken)
                        && e.metadata().is_ok_and(|m| {
                            m.len() == meta.len() && (mtime(&m) - mtime(&meta)).abs() < 0.001
                        })
                })
            });
            if unchanged {
                continue;
            }
            let hash = match hash_file(&path) {
                Ok(h) => h,
                Err(e) => {
                    result.failed.push(format!("{}: {e}", path.display()));
                    continue;
                }
            };
            let known = std::fs::read_dir(&dir)
                .map(|l| {
                    l.flatten().any(|e| {
                        e.file_name()
                            .to_string_lossy()
                            .ends_with(&format!("-{hash}.swar"))
                    })
                })
                .unwrap_or(false);
            if known {
                continue;
            }
            let target = dir.join(format!("{taken}-{hash}.swar"));
            let copied = std::fs::create_dir_all(&dir)
                .map_err(|e| CoreError::io("vault", e))
                .and_then(|_| copy_atomic(&path, &target));
            if let Err(e) = copied {
                result.failed.push(format!("{}: {e}", path.display()));
                continue;
            }
            // Keep the source's time: retention and the recovery list go by it.
            if let Ok(f) = std::fs::File::options().write(true).open(&target) {
                let _ = f.set_modified(
                    UNIX_EPOCH + std::time::Duration::from_secs_f64(mtime(&meta).max(0.0)),
                );
            }
            // Written while we copied: drop it, the next round takes the finished file.
            let after = std::fs::symlink_metadata(&path).ok();
            if after.is_none_or(|a| {
                a.len() != meta.len()
                    || a.mtime_nsec() != meta.mtime_nsec()
                    || a.mtime() != meta.mtime()
            }) {
                let _ = std::fs::remove_file(&target);
                result.busy += 1;
                continue;
            }
            result.saved.push(target.to_string_lossy().to_string());
        }
    }
    result.removed = prune(&vault, policy, at);
    Ok(result)
}

/// Applies the retention policy to the vault; returns how many copies it removed.
pub fn prune(vault: &Path, policy: &VaultPolicy, at: f64) -> usize {
    let mut by_doc: BTreeMap<PathBuf, Vec<(PathBuf, f64, u64)>> = BTreeMap::new();
    for (path, meta) in vault_files(vault) {
        // The name starts with the time: sort by it, not by mtime, which copies keep from the source.
        by_doc
            .entry(path.parent().unwrap_or(vault).to_path_buf())
            .or_default()
            .push((path, mtime(&meta), meta.len()));
    }
    let mut removed = 0;
    // (path, mtime, size, newest of its document): the newest copy of a document is never removed.
    let mut kept: Vec<(PathBuf, f64, u64, bool)> = Vec::new();
    for (_, mut copies) in by_doc {
        copies.sort_by(|a, b| b.0.file_name().cmp(&a.0.file_name()));
        for (i, c) in copies.into_iter().enumerate() {
            let too_old = i > 0 && at - c.1 > policy.max_age_days * 86_400.0;
            if i >= policy.keep.max(1) || too_old {
                if std::fs::remove_file(&c.0).is_ok() {
                    removed += 1;
                }
            } else {
                kept.push((c.0, c.1, c.2, i == 0));
            }
        }
    }
    let mut total: u64 = kept.iter().map(|c| c.2).sum();
    kept.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap());
    for c in kept.into_iter().filter(|c| !c.3) {
        if total <= policy.max_bytes {
            break;
        }
        if std::fs::remove_file(&c.0).is_ok() {
            total -= c.2;
            removed += 1;
        }
    }
    // Empty document folders.
    if let Ok(programs) = std::fs::read_dir(vault) {
        for p in programs.flatten() {
            if let Ok(docs) = std::fs::read_dir(p.path()) {
                for d in docs.flatten() {
                    let _ = std::fs::remove_dir(d.path());
                }
            }
        }
    }
    removed
}

/// What the launcher knows about auto-recover for one program: folders, the registry values, files left.
#[derive(Debug, Clone, Serialize)]
pub struct Status {
    pub program: String,
    pub folders: Vec<String>,
    pub registry: Vec<RegistryValue>,
    pub autorecover_files: usize,
}

pub fn status(programs: &[Program], drives: &BTreeMap<String, PathBuf>) -> Vec<Status> {
    programs
        .iter()
        .filter(|p| p.product == "solidworks")
        .map(|p| {
            let prefix = p.prefix.as_deref().map(Path::new);
            let registry = prefix
                .and_then(|d| std::fs::read(d.join("user.reg")).ok())
                .map(|r| registry_settings(&r, p.year))
                .unwrap_or_default();
            let folders = program_folders(p, drives);
            let autorecover_files = files_in(&folders)
                .iter()
                .filter(|(f, _)| {
                    f.file_name()
                        .is_some_and(|n| n.to_string_lossy().to_lowercase().ends_with(".swar"))
                })
                .count();
            Status {
                program: p.id.clone(),
                folders: folders
                    .iter()
                    .map(|f| f.to_string_lossy().to_string())
                    .collect(),
                registry,
                autorecover_files,
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp(name: &str) -> PathBuf {
        let dir =
            std::env::temp_dir().join(format!("port-autorecover-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn program(prefix: &Path) -> Program {
        Program {
            id: "solidworks.main".into(),
            product: "solidworks".into(),
            year: 2025,
            edition: String::new(),
            prefix: Some(prefix.to_string_lossy().to_string()),
            executable: None,
            status: "verified".into(),
            is_default: true,
            source: "legacy".into(),
            legacy_id: None,
            last_launch: None,
            name: None,
        }
    }

    fn set_mtime(path: &Path, unix: i64) {
        let t = SystemTime::UNIX_EPOCH + std::time::Duration::from_secs(unix as u64);
        std::fs::File::options()
            .write(true)
            .open(path)
            .unwrap()
            .set_modified(t)
            .unwrap();
    }

    #[test]
    fn stamps() {
        assert_eq!(stamp(1_700_000_600.0), "2023-11-14 22-23-20");
    }

    #[test]
    fn names() {
        assert_eq!(
            classify("AutoRecover Of Propeller.SLDPRT.swar"),
            Some(("autorecover", "Propeller.SLDPRT".into()))
        );
        assert_eq!(
            classify("autorecover of вал.sldasm.SWAR"),
            Some(("autorecover", "вал.sldasm".into()))
        );
        assert_eq!(
            classify("Авто-восстановление Выкл Большой вал.SLDPRT.swar"),
            Some(("autorecover", "Большой вал.SLDPRT".into()))
        );
        // A prefix we do not know stays until the recent documents tell the name.
        assert_eq!(
            classify("Автовосстановление Деталь1.SLDPRT.swar"),
            Some(("autorecover", "Автовосстановление Деталь1.SLDPRT".into()))
        );
        assert_eq!(
            classify("~tmp123.swar"),
            Some(("autorecover", String::new()))
        );
        assert_eq!(
            classify("Backup (2) of Bracket.SLDDRW"),
            Some(("backup", "Bracket.SLDDRW".into()))
        );
        assert_eq!(
            classify("Bracket.SLDPRT"),
            Some(("backup", "Bracket.SLDPRT".into()))
        );
        assert_eq!(classify("notes.txt"), None);
        assert_eq!(classify("model.step"), None);
    }

    #[test]
    fn a_recent_document_tells_the_name_behind_an_unknown_prefix() {
        let recent = || {
            ["/a/вал.SLDPRT", "/a/Большой Вал.sldprt", "/b/Shaft.SLDPRT"]
                .map(String::from)
                .to_vec()
        };
        let doc = |file: &str| document_of(file, classify(file).unwrap().1, recent);
        // The longest name that fits, in the spelling of the file.
        assert_eq!(doc("Préfixe de большой вал.SLDPRT.swar"), "большой вал.SLDPRT");
        // Only at a space, and only the same kind of document.
        assert_eq!(doc("Préfixe Подвал.SLDPRT.swar"), "Préfixe Подвал.SLDPRT");
        assert_eq!(doc("Préfixe вал.SLDASM.swar"), "Préfixe вал.SLDASM");
        // A known prefix is enough: another document's name must not shorten this one.
        assert_eq!(doc("AutoRecover of Big Shaft.SLDPRT.swar"), "Big Shaft.SLDPRT");
        assert_eq!(doc("~tmp123.swar"), "");
    }

    #[test]
    fn translated_and_empty_files() {
        let dir = temp("translated");
        let base = now() as i64 - 7_200;
        let prefix = dir.join("prefix");
        let auto = prefix.join("drive_c/users/me/AppData/Local/Temp/SWBackupDirectory/swxauto2025");
        std::fs::create_dir_all(&auto).unwrap();
        let mut recent = Vec::new();
        for (name, file) in [
            ("Вал.SLDPRT", "Авто-восстановление Выкл Вал.SLDPRT.swar"),
            ("Рама.SLDASM", "Préfixe inconnu Рама.SLDASM.swar"),
            ("Пусто.SLDPRT", "Авто-восстановление Выкл Пусто.SLDPRT.swar"),
        ] {
            let original = dir.join(name);
            std::fs::write(&original, b"old").unwrap();
            set_mtime(&original, base);
            recent.push(original.to_string_lossy().to_string());
            let content = if name.starts_with("Пусто") { "" } else { file };
            std::fs::write(auto.join(file), content).unwrap();
            set_mtime(&auto.join(file), base + 600);
        }
        let roots = Roots {
            data: dir.join("data"),
            legacy: None,
            logs: dir.join("logs"),
            preview: false,
            home: None,
        };
        let programs = vec![program(&prefix)];
        let policy = VaultPolicy::default();
        let s = snapshot(&roots, &programs, &BTreeMap::new(), &policy, || recent.clone()).unwrap();
        assert_eq!((s.saved.len(), s.busy, s.failed.len()), (2, 0, 0), "{s:?}");
        let mut found = documents(&roots, &programs, &BTreeMap::new(), &recent);
        found.sort_by(|a, b| a.document.cmp(&b.document));
        assert_eq!(found.len(), 2, "{found:?}");
        for (d, original) in found.iter().zip(&recent) {
            assert_eq!(d.original.as_ref(), Some(original));
            // SOLIDWORKS's file and the vault's copy are one entry.
            assert!(d.left_open && d.copies.len() == 1 && d.copies[0].source == "vault");
        }
        let restored = restore(
            &RestoreRequest {
                path: found[0].copies[0].path.clone(),
                folder: None,
                name: None,
                document: None,
                original: found[0].original.clone(),
            },
            &[],
        )
        .unwrap();
        assert!(restored.contains("/Вал (recovered "), "{restored}");
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn registry() {
        let reg = "[Software\\\\SolidWorks\\\\SOLIDWORKS 2025\\\\General] 1734000000\n\"Auto Recover Interval\"=dword:0000000a\n\"Backup Directory\"=\"D:\\\\SWBackup\"\n\"Units\"=dword:00000001\n\n[Software\\\\SolidWorks\\\\SOLIDWORKS 2024\\\\General]\n\"AutoSave\"=dword:00000001\n[Software\\\\SolidWorks\\\\SOLIDWORKS 2025\\\\Backup]\n\"Copies\"=dword:00000002\n";
        let v = registry_settings(reg.as_bytes(), 2025);
        assert_eq!(v.len(), 3);
        assert_eq!(v[0].name, "Auto Recover Interval");
        assert_eq!(v[0].value, "dword:0000000a");
        assert_eq!(v[1].value, "D:\\SWBackup");
        assert_eq!(v[1].key, "Software\\SolidWorks\\SOLIDWORKS 2025\\General");
        assert_eq!(v[2].name, "Copies");
        let dir = temp("reg");
        std::fs::create_dir_all(dir.join("d/SWBackup")).unwrap();
        let mut drives = BTreeMap::new();
        drives.insert("D".to_string(), dir.join("d"));
        assert_eq!(
            registry_folders(&v, Path::new("/p"), &drives),
            [dir.join("d/SWBackup")]
        );
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn scan_restore_dismiss_and_vault() {
        let dir = temp("scan");
        // Recent times: the vault drops copies older than 30 days.
        let base = now() as i64 - 7_200;
        let prefix = dir.join("prefix");
        let auto = prefix.join("drive_c/users/me/AppData/Local/Temp/SWBackupDirectory/swxauto");
        std::fs::create_dir_all(&auto).unwrap();
        let docs = dir.join("docs");
        std::fs::create_dir_all(&docs).unwrap();
        let original = docs.join("Propeller.SLDPRT");
        std::fs::write(&original, b"old").unwrap();
        set_mtime(&original, base);
        let swar = auto.join("AutoRecover of Propeller.SLDPRT.swar");
        std::fs::write(&swar, b"recovered geometry").unwrap();
        set_mtime(&swar, base + 600);
        // An older backup than the original is not offered.
        std::fs::write(
            auto.parent().unwrap().join("Backup of Propeller.SLDPRT"),
            b"b",
        )
        .unwrap();
        set_mtime(
            &auto.parent().unwrap().join("Backup of Propeller.SLDPRT"),
            base - 600,
        );
        std::fs::write(auto.join("readme.txt"), b"x").unwrap();

        let roots = Roots {
            data: dir.join("data"),
            legacy: None,
            logs: dir.join("logs"),
            preview: true,
            home: None,
        };
        let programs = vec![program(&prefix)];
        let drives = BTreeMap::new();
        let recent = vec![original.to_string_lossy().to_string()];

        let found = scan(&roots, &programs, &drives, &recent);
        assert_eq!(found.len(), 1, "{found:?}");
        let c = &found[0];
        assert_eq!(
            (c.source.as_str(), c.document.as_str(), c.kind.as_deref()),
            ("autorecover", "Propeller.SLDPRT", Some("part"))
        );
        assert_eq!(c.original.as_deref(), Some(original.to_str().unwrap()));
        assert!(c.newer_than_original);

        // Restore next to the original, twice: never overwrites, the source stays.
        assert_eq!(
            restore(
                &RestoreRequest {
                    path: c.path.clone(),
                    folder: None,
                    name: None,
                    document: None,
                    original: None
                },
                &[]
            )
            .unwrap_err()
            .code,
            "folder_required"
        );
        let forbidden = vec![
            auto.parent().unwrap().to_path_buf(),
            roots.data.join("autorecover-vault"),
        ];
        assert_eq!(
            restore(
                &RestoreRequest {
                    path: c.path.clone(),
                    folder: Some(auto.to_string_lossy().to_string()),
                    name: None,
                    document: None,
                    original: None
                },
                &forbidden
            )
            .unwrap_err()
            .code,
            "forbidden_folder"
        );
        let req = RestoreRequest {
            path: c.path.clone(),
            folder: None,
            name: None,
            document: None,
            original: c.original.clone(),
        };
        let first = restore(&req, &forbidden).unwrap();
        let second = restore(&req, &forbidden).unwrap();
        assert_ne!(first, second);
        assert!(
            first.starts_with(docs.to_str().unwrap()) && first.ends_with(".SLDPRT"),
            "{first}"
        );
        assert!(
            first.contains(&format!("(recovered {})", stamp((base + 600) as f64))),
            "{first}"
        );
        assert_eq!(std::fs::read(&first).unwrap(), b"recovered geometry");
        assert_eq!(std::fs::read(&original).unwrap(), b"old");
        assert!(swar.exists());
        let named = restore(
            &RestoreRequest {
                name: Some("Винт".into()),
                ..req.clone()
            },
            &forbidden,
        )
        .unwrap();
        assert!(named.ends_with("/Винт.SLDPRT"));
        assert_eq!(
            restore(
                &RestoreRequest {
                    name: Some("../x".into()),
                    ..req.clone()
                },
                &forbidden
            )
            .unwrap_err()
            .code,
            "bad_arguments"
        );
        let unnamed = auto.join("~tmp1.swar");
        std::fs::write(&unnamed, b"?").unwrap();
        assert_eq!(
            restore(
                &RestoreRequest {
                    path: unnamed.to_string_lossy().to_string(),
                    ..req.clone()
                },
                &forbidden
            )
            .unwrap_err()
            .code,
            "unknown_document"
        );
        std::fs::remove_file(&unnamed).unwrap();

        // The vault keeps one copy per content, and survives SOLIDWORKS deleting its file.
        let policy = VaultPolicy::default();
        let s = snapshot(&roots, &programs, &drives, &policy, Vec::new).unwrap();
        assert_eq!((s.found, s.saved.len(), s.busy), (1, 1, 0));
        assert!(
            s.saved[0].contains(&format!(
                "/solidworks.main/Propeller.SLDPRT/{}-",
                stamp((base + 600) as f64)
            )),
            "{s:?}"
        );
        assert_eq!(
            snapshot(&roots, &programs, &drives, &policy, Vec::new)
                .unwrap()
                .saved
                .len(),
            0
        );
        std::fs::write(&swar, b"recovered geometry, later").unwrap();
        set_mtime(&swar, base + 1_200);
        assert_eq!(
            snapshot(&roots, &programs, &drives, &policy, Vec::new)
                .unwrap()
                .saved
                .len(),
            1
        );
        // A file being written right now waits for the next round.
        std::fs::write(auto.join("AutoRecover of Shaft.SLDPRT.swar"), b"half").unwrap();
        let s = snapshot(&roots, &programs, &drives, &policy, Vec::new).unwrap();
        assert_eq!((s.saved.len(), s.busy), (0, 1));
        std::fs::remove_file(auto.join("AutoRecover of Shaft.SLDPRT.swar")).unwrap();

        std::fs::remove_file(&swar).unwrap();
        let found = scan(&roots, &programs, &drives, &recent);
        assert_eq!(found.len(), 2);
        assert!(found.iter().all(|c| c.source == "vault"
            && c.document == "Propeller.SLDPRT"
            && c.program == "solidworks.main"));
        let from_vault = restore(
            &RestoreRequest {
                path: found[0].path.clone(),
                folder: Some(docs.to_string_lossy().to_string()),
                name: None,
                document: None,
                original: None,
            },
            &forbidden,
        )
        .unwrap();
        assert_eq!(
            std::fs::read(&from_vault).unwrap(),
            b"recovered geometry, later"
        );

        dismiss(&roots, &[found[0].id.clone()]).unwrap();
        assert_eq!(scan(&roots, &programs, &drives, &recent).len(), 1);

        // A copy with no known original is offered for 30 days only.
        let old = auto.join("AutoRecover of Old.SLDPRT.swar");
        std::fs::write(&old, b"old").unwrap();
        set_mtime(&old, base - 900 * 86_400);
        let fresh = auto.join("AutoRecover of Fresh.SLDPRT.swar");
        std::fs::write(&fresh, b"fresh").unwrap();
        set_mtime(&fresh, base);
        let found = scan(&roots, &programs, &drives, &recent);
        assert!(found
            .iter()
            .any(|c| c.document == "Fresh.SLDPRT" && c.original.is_none()));
        assert!(!found.iter().any(|c| c.document == "Old.SLDPRT"));

        // One unreadable or uncopyable file does not stop the others: here Bad's vault folder is a file.
        let bad = auto.join("AutoRecover of Bad.SLDPRT.swar");
        std::fs::write(&bad, b"bad").unwrap();
        set_mtime(&bad, base);
        std::fs::write(
            roots
                .data
                .join("autorecover-vault/solidworks.main/Bad.SLDPRT"),
            b"in the way",
        )
        .unwrap();
        let s = snapshot(&roots, &programs, &drives, &policy, Vec::new).unwrap();
        assert_eq!(s.failed.len(), 1, "{s:?}");
        assert!(s.failed[0].contains("Bad.SLDPRT"));
        assert!(
            s.saved.iter().any(|p| p.contains("/Fresh.SLDPRT/")),
            "{s:?}"
        );
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn documents_group_copies_and_stay_after_an_answer() {
        let dir = temp("documents");
        let base = now() as i64 - 7_200;
        let prefix = dir.join("prefix");
        // The folder as the port's SOLIDWORKS records it, without a separator after "Temp".
        let auto = prefix.join("drive_c/users/me/AppData/TempSWBackupDirectory/swxauto");
        std::fs::create_dir_all(&auto).unwrap();
        let original = dir.join("Propeller.SLDPRT");
        std::fs::write(&original, b"old").unwrap();
        set_mtime(&original, base);
        let swar = auto.join("AutoRecover of Propeller.SLDPRT.swar");
        let roots = Roots {
            data: dir.join("data"),
            legacy: None,
            logs: dir.join("logs"),
            preview: false,
            home: None,
        };
        let programs = vec![program(&prefix)];
        let drives = BTreeMap::new();
        let recent = vec![original.to_string_lossy().to_string()];
        let list = || documents(&roots, &programs, &drives, &recent);
        let policy = VaultPolicy::default();
        for (content, at) in [(&b"first"[..], base + 600), (b"second", base + 1_200)] {
            std::fs::write(&swar, content).unwrap();
            set_mtime(&swar, at);
            let s = snapshot(&roots, &programs, &drives, &policy, Vec::new).unwrap();
            assert_eq!(s.saved.len(), 1, "{s:?}");
        }
        let s = snapshot(&roots, &programs, &drives, &policy, Vec::new).unwrap();
        assert_eq!((s.found, s.saved.len()), (1, 0));

        // SOLIDWORKS's file and the launcher's copy of it are one entry, and the launcher's path is given.
        let found = list();
        assert_eq!(found.len(), 1, "{found:?}");
        let d = &found[0];
        assert!(d.left_open);
        assert_eq!(d.offer_ids.len(), 1);
        assert_eq!(d.original.as_deref(), original.to_str());
        assert_eq!(d.copies.len(), 2);
        assert!(d.copies.iter().all(|c| c.source == "vault"));
        assert!(d.copies[0].modified > d.copies[1].modified);

        // Answered: not offered again, both copies still listed. A later auto-recover file is offered.
        dismiss(&roots, &d.offer_ids).unwrap();
        let d = list().remove(0);
        assert!(!d.left_open && d.offer_ids.is_empty());
        assert_eq!(d.copies.len(), 2);
        std::fs::write(&swar, b"third").unwrap();
        set_mtime(&swar, base + 1_800);
        assert!(list()[0].left_open);

        // Saved after the auto-recover file: nothing to offer.
        set_mtime(&original, base + 2_400);
        assert!(!list()[0].left_open);
        set_mtime(&original, base);

        // A normal close deletes the file: the launcher's copies alone are not offered.
        std::fs::remove_file(&swar).unwrap();
        let d = list().remove(0);
        assert!(!d.left_open);
        assert_eq!(d.copies.len(), 2);

        // Files that do not say which document they are stay apart.
        for n in ["~a.swar", "~b.swar"] {
            std::fs::write(auto.join(n), n).unwrap();
            set_mtime(&auto.join(n), base);
        }
        let unnamed = list().into_iter().filter(|d| d.document.is_empty()).count();
        assert_eq!(unnamed, 2);
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn registry_names_the_folder_of_rx() {
        let reg = b"[Software\\\\SolidWorks\\\\SolidWorks Rx\\\\sm] 1\n\"SWX Backup Folder\"=\"C:\\\\Backups\"\n[Software\\\\Other\\\\SolidWorks Rx] 1\n\"Backup\"=\"C:\\\\x\"\n";
        let v = registry_settings(reg, 2025);
        assert_eq!(v.len(), 1, "{v:?}");
        assert_eq!(v[0].value, "C:\\Backups");
    }

    #[test]
    fn running_programs_are_not_offered() {
        let dir = temp("running");
        let base = now() as i64 - 7_200;
        let prefix = dir.join("prefix");
        let auto = prefix.join("drive_c/users/me/AppData/Local/Temp/SWBackupDirectory/swxauto");
        std::fs::create_dir_all(&auto).unwrap();
        let original = dir.join("Shaft.SLDPRT");
        std::fs::write(&original, b"old").unwrap();
        set_mtime(&original, base);
        let swar = auto.join("AutoRecover of Shaft.SLDPRT.swar");
        std::fs::write(&swar, b"newer").unwrap();
        set_mtime(&swar, base + 600);
        let roots = Roots { data: dir.join("data"), legacy: None, logs: dir.join("logs"), preview: false, home: None };
        let programs = vec![program(&prefix)];
        let recent = vec![original.to_string_lossy().to_string()];
        let docs = || documents(&roots, &programs, &BTreeMap::new(), &recent).remove(0);
        assert!(!is_running(&prefix) && !any_running(&programs));
        assert!(docs().left_open && !docs().running);

        // A live process whose parent is the named supervisor: this test process and its parent.
        let me = std::process::id() as i32;
        let parent = std::os::unix::process::parent_id() as i32;
        let marker = |owner: i32, pid: i32| {
            std::fs::write(prefix.join(SESSION_MARKER), format!("{{\"owner\":{owner},\"pid\":{pid},\"started\":{}}}", now()))
                .unwrap()
        };
        marker(parent, me);
        if cfg!(not(target_os = "macos")) {
            assert!(is_running(&prefix) && any_running(&programs));
            let d = docs();
            assert!(d.running && !d.left_open && d.offer_ids.is_empty());
            assert_eq!(d.copies.len(), 1);
        }
        // Stale markers: another parent, a process that does not exist, a damaged file.
        marker(parent + 1, me);
        assert!(!is_running(&prefix));
        marker(parent, i32::MAX - 1);
        assert!(!is_running(&prefix));
        std::fs::write(prefix.join(SESSION_MARKER), b"{").unwrap();
        assert!(!is_running(&prefix));
        assert!(docs().left_open);
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn names_compare_like_people_read_them() {
        // Composed "й" (U+0439) in upper case vs decomposed "и" + U+0306 in lower case.
        assert!(same_name("ВАЛ-\u{419}.SLDPRT", "вал-\u{438}\u{306}.sldprt"));
        assert!(same_name("Ёлка.SLDASM", "е\u{308}лка.sldasm"));
        assert!(!same_name("Вал.SLDPRT", "Вал.SLDASM"));
    }

    #[test]
    fn the_newest_copy_survives_the_size_cap() {
        let dir = temp("cap");
        let doc = dir.join("solidworks.main/Big.SLDASM");
        std::fs::create_dir_all(&doc).unwrap();
        let p = doc.join("2026-12-01 10-00-00-000000.swar");
        std::fs::write(&p, vec![0u8; 1000]).unwrap();
        set_mtime(&p, 1_000_000);
        let policy = VaultPolicy {
            keep: 9,
            max_age_days: 30.0,
            max_bytes: 10,
        };
        assert_eq!(prune(&dir, &policy, 1_000_000.0 + 400.0 * 86_400.0), 0);
        assert!(p.exists());
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn retention() {
        let dir = temp("prune");
        let doc = dir.join("solidworks.main/Part.SLDPRT");
        std::fs::create_dir_all(&doc).unwrap();
        for i in 0..5 {
            let p = doc.join(format!("2026-12-0{} 10-00-00-00000{i}.swar", i + 1));
            std::fs::write(&p, vec![0u8; 100]).unwrap();
            set_mtime(&p, 1_000_000 + i as i64 * 86_400);
        }
        std::fs::write(doc.join("note.swar"), b"not ours").unwrap();
        let at = 1_000_000.0 + 4.0 * 86_400.0;
        assert_eq!(
            prune(
                &dir,
                &VaultPolicy {
                    keep: 3,
                    max_age_days: 30.0,
                    max_bytes: u64::MAX
                },
                at
            ),
            2
        );
        assert_eq!(
            prune(
                &dir,
                &VaultPolicy {
                    keep: 9,
                    max_age_days: 1.5,
                    max_bytes: u64::MAX
                },
                at
            ),
            1
        );
        assert_eq!(
            prune(
                &dir,
                &VaultPolicy {
                    keep: 9,
                    max_age_days: 30.0,
                    max_bytes: 100
                },
                at
            ),
            1
        );
        let left: Vec<_> = std::fs::read_dir(&doc)
            .unwrap()
            .flatten()
            .map(|e| e.file_name().to_string_lossy().to_string())
            .collect();
        assert_eq!(left.len(), 2, "{left:?}");
        assert!(left.contains(&"2026-12-05 10-00-00-000004.swar".to_string()));
        assert!(left.contains(&"note.swar".to_string()));
        std::fs::remove_dir_all(dir).ok();
    }
}
