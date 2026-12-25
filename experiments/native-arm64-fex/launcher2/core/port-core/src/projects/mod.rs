//! Projects: ordinary folders of SOLIDWORKS documents with a history the launcher keeps.
//!
//! * A project is a folder the user chose. Nothing is moved, renamed or added in it: assemblies refer to paths.
//! * A version is the whole folder at one moment, so an assembly and its parts always fit together. The history
//!   is a git repository in the launcher's data folder (`projects/<id>/history.git`), not in the project: a cloud
//!   service cannot damage it, and it outlives the folder. See [`store`].
//! * Restoring first saves what is there, then replaces files, then records the result as a new version. Nothing
//!   is replaced while a document of the project is open. See [`restore`].
//! * Superseded copies are packed as differences from each other. See [`compact`].
//!
//! Every method may read many files: call them off the main thread. Methods of one project wait for each other.

pub mod compact;
pub mod document;
pub mod restore;
pub mod scan;
pub mod store;

use crate::state::Roots;
use crate::{catalog, CoreError, CoreResult};
use scan::{Known, Scan, Stamp};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::os::fd::AsRawFd;
use std::path::{Path, PathBuf};
use store::{Blob, Extra, Files, Kind, Note, State, Store, Version};

/// How often a version starts again because a file changed while it was read.
const ATTEMPTS: usize = 3;
/// Seconds without a write before an automatic version is made.
const QUIET: i64 = 10;
/// Kept free on the disk beyond what an operation needs.
const SPARE: u64 = 200 << 20;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Entry {
    pub id: String,
    pub name: String,
    pub path: String,
    /// Unix seconds.
    pub created: i64,
    #[serde(default = "yes")]
    pub automatic: bool,
    /// Automatic versions older than this many days go; None keeps them.
    #[serde(default = "month")]
    pub keep_days: Option<u32>,
    /// The document that stands for the project, chosen by the user (a path inside it).
    #[serde(default)]
    pub main: Option<String>,
    /// Taken off the list with its history kept: adding the folder again brings it back.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub removed: bool,
}

fn month() -> Option<u32> {
    Some(30)
}

fn yes() -> bool {
    true
}

#[derive(Debug, Default, Serialize, Deserialize)]
struct Registry {
    #[serde(default)]
    projects: Vec<Entry>,
}

#[derive(Debug, Serialize)]
pub struct Project {
    #[serde(flatten)]
    pub entry: Entry,
    /// The folder is there.
    pub available: bool,
    /// Numbered versions.
    pub versions: usize,
    /// Unix seconds of the newest version of any kind.
    pub last_version: Option<i64>,
}

#[derive(Debug, Clone, Serialize)]
pub struct FileRow {
    pub path: String,
    /// "part", "assembly"… for documents of the port.
    pub kind: Option<String>,
    pub size: u64,
    /// Unix seconds; None in a version, which does not keep file times.
    pub modified: Option<f64>,
    pub state: State,
    pub old_path: Option<String>,
    pub open: bool,
}

#[derive(Debug, Serialize)]
pub struct Status {
    pub files: Vec<FileRow>,
    pub changed: usize,
    pub open: Vec<String>,
    /// Links and special files, which versions do not keep.
    pub skipped: Vec<String>,
    pub next_number: u32,
    /// A restore was cut off (a crash, a power failure): the folder may mix two versions. What it held before
    /// is the newest version.
    pub interrupted: Option<restore::Interrupted>,
    /// The document that stands for the project.
    pub main: Option<String>,
}

/// What a folder would be as a project.
#[derive(Debug, Serialize)]
pub struct Inspection {
    pub path: String,
    pub files: usize,
    pub documents: usize,
    pub bytes: u64,
    /// A cloud service keeps this folder in step with other computers.
    pub cloud: bool,
}

pub(crate) fn now_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

fn now() -> i64 {
    (now_ms() / 1000) as i64
}

pub(crate) fn random_id() -> CoreResult<String> {
    use std::io::Read;
    let mut bytes = [0u8; 8];
    std::fs::File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut bytes))
        .map_err(|e| CoreError::io("random", e))?;
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

fn folder(roots: &Roots) -> PathBuf {
    roots.data.join("projects")
}

fn registry_file(roots: &Roots) -> PathBuf {
    roots.data.join("projects.json")
}

/// An unreadable list is an error, never an empty one: saving over it would lose the projects.
fn registry(roots: &Roots) -> CoreResult<Registry> {
    match std::fs::read(registry_file(roots)) {
        Ok(bytes) => Ok(serde_json::from_slice(&bytes)?),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Registry::default()),
        Err(e) => Err(CoreError::io("projects.json", e)),
    }
}

/// Holds a lock file until dropped; other threads and processes wait.
pub(crate) struct Lock(#[allow(dead_code)] std::fs::File);

fn lock(path: &Path) -> CoreResult<Lock> {
    let fail = |e| CoreError::io("lock", e);
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(fail)?;
    }
    let file = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .map_err(fail)?;
    loop {
        // SAFETY: the descriptor is open for as long as `file` lives.
        if unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX) } == 0 {
            return Ok(Lock(file));
        }
        let e = std::io::Error::last_os_error();
        if e.kind() != std::io::ErrorKind::Interrupted {
            return Err(fail(e));
        }
    }
}

fn change_registry<T>(
    roots: &Roots,
    change: impl FnOnce(&mut Registry) -> CoreResult<T>,
) -> CoreResult<T> {
    let _lock = lock(&folder(roots).join("registry.lock"))?;
    let mut r = registry(roots)?;
    let out = change(&mut r)?;
    crate::fsx::write_atomic_json(&registry_file(roots), &r)?;
    Ok(out)
}

/// Bytes read and to read of each folder that is being saved, for a progress bar.
static PROGRESS: std::sync::Mutex<BTreeMap<PathBuf, (u64, u64)>> =
    std::sync::Mutex::new(BTreeMap::new());

fn progress_of(root: &Path, value: Option<(u64, u64)>) {
    let mut all = PROGRESS.lock().unwrap_or_else(|e| e.into_inner());
    match value {
        Some(v) => all.insert(root.to_path_buf(), v),
        None => all.remove(root),
    };
}

/// How far saving the folder at `path` is, 0 to 1; None when it is not being saved.
pub fn progress(path: &str) -> Option<f64> {
    let path = std::fs::canonicalize(path).ok()?;
    let all = PROGRESS.lock().unwrap_or_else(|e| e.into_inner());
    let (done, total) = *all.get(&path)?;
    Some(done as f64 / total.max(1) as f64)
}

/// One project, locked for the time of a method.
pub struct Session {
    pub entry: Entry,
    pub root: PathBuf,
    pub home: PathBuf,
    pub store: Store,
    _lock: Lock,
}

impl Session {
    pub fn open(roots: &Roots, id: &str) -> CoreResult<Self> {
        let entry = registry(roots)?
            .projects
            .into_iter()
            .find(|p| p.id == id && !p.removed)
            .ok_or_else(|| CoreError::new("project_unknown", id.to_string()))?;
        let home = folder(roots).join(&entry.id);
        let lock = lock(&home.join("lock"))?;
        Ok(Self {
            root: PathBuf::from(&entry.path),
            store: Store::open(&home.join("history.git"))?,
            home,
            entry,
            _lock: lock,
        })
    }

    fn known_file(&self) -> PathBuf {
        self.home.join("files.json")
    }

    /// Reads the folder as a set of files without adding anything to the history.
    fn look(&self, scan: &Scan) -> CoreResult<Files> {
        let mut known = Known::load(&self.known_file());
        let mut files = Files::new();
        let mut learned = false;
        for (key, found) in &scan.files {
            let blob = match known.get(key, found) {
                Some(blob) => blob,
                None => {
                    let id = git2::Oid::hash_file(git2::ObjectType::Blob, &found.path)
                        .map_err(|e| CoreError::new("file_unreadable", format!("{key}: {e}")))?;
                    // A file that changed under the reader is read again next time.
                    let blob = Blob::new(id, found.executable);
                    if Stamp::read(&found.path).is_ok_and(|s| s == found.stamp) {
                        known.set(key, found.stamp, &blob);
                        learned = true;
                    }
                    blob
                }
            };
            files.insert(key.clone(), blob);
        }
        if learned {
            known.keep(scan);
            known.save(&self.known_file());
        }
        Ok(files)
    }

    /// Reads the folder into the history: every file is stored, and none changed meanwhile.
    pub(crate) fn capture(&self) -> CoreResult<(Scan, Files)> {
        let result = self.capture_steps();
        progress_of(&self.root, None);
        result
    }

    fn capture_steps(&self) -> CoreResult<(Scan, Files)> {
        let mut known = Known::load(&self.known_file());
        let mut busy = String::new();
        for attempt in 0..ATTEMPTS {
            if attempt > 0 {
                std::thread::sleep(std::time::Duration::from_millis(700));
            }
            let scan = scan::scan(&self.root)?;
            let new: u64 = scan
                .files
                .iter()
                .filter(|(k, f)| !known.get(k, f).is_some_and(|b| self.store.has(&b)))
                .map(|(_, f)| f.stamp.size)
                .sum();
            need_space(&self.home, new)?;
            let mut files = Files::new();
            let mut done = 0;
            for (key, found) in &scan.files {
                let blob = match known.get(key, found).filter(|b| self.store.has(b)) {
                    Some(blob) => blob,
                    None => {
                        progress_of(&self.root, Some((done, new)));
                        done += found.stamp.size;
                        let split = document_kind(key).is_some();
                        let blob = self
                            .store
                            .add(&found.path, found.executable, split)
                            .map_err(|e| {
                                CoreError::new("file_unreadable", format!("{key}: {}", e.message))
                            })?;
                        if Stamp::read(&found.path).is_ok_and(|s| s == found.stamp) {
                            known.set(key, found.stamp, &blob);
                        }
                        blob
                    }
                };
                files.insert(key.clone(), blob);
            }
            // One moment for all files: nothing may have changed since the walk began.
            let again = scan::scan(&self.root)?;
            if again.files == scan.files {
                known.keep(&scan);
                known.save(&self.known_file());
                return Ok((scan, files));
            }
            busy = first_difference(&scan, &again);
        }
        Err(CoreError::new("file_busy", busy))
    }

    pub(crate) fn head_files(&self) -> CoreResult<Files> {
        match self.store.head()? {
            Some(c) => self.store.files(&c),
            None => Ok(Files::new()),
        }
    }

    fn save(&self, kind: Kind, comment: &str, author: &str) -> CoreResult<Version> {
        let (_, files) = self.capture()?;
        let tree = self.store.write_tree(&files)?;
        let mut before = self.store.head()?;
        if kind == Kind::Auto {
            if let Some((_, auto)) = self.store.autos()?.into_iter().next() {
                if auto.parent_id(0).ok() == before.as_ref().map(|c| c.id()) {
                    before = Some(auto);
                }
            }
        }
        let same = match &before {
            Some(c) => c.tree_id() == tree.id(),
            None => files.is_empty(),
        };
        if same {
            return Err(CoreError::new("nothing_changed", self.entry.name.clone()));
        }
        let commit = self.store.record(&tree, kind, comment, author, None)?;
        self.store.version(&commit, before.as_ref())
    }
}

fn first_difference(a: &Scan, b: &Scan) -> String {
    let changed = a.files.iter().find(|(k, f)| b.files.get(*k) != Some(f));
    let new = b.files.keys().find(|k| !a.files.contains_key(*k));
    changed.map(|(k, _)| k).or(new).cloned().unwrap_or_default()
}

pub(crate) fn need_space(dir: &Path, bytes: u64) -> CoreResult<()> {
    use std::os::unix::ffi::OsStrExt;
    let Ok(path) = std::ffi::CString::new(dir.as_os_str().as_bytes()) else {
        return Ok(());
    };
    // SAFETY: `path` is a C string and `s` is large enough; statvfs only fills it.
    let mut s: libc::statvfs = unsafe { std::mem::zeroed() };
    if bytes == 0 || unsafe { libc::statvfs(path.as_ptr(), &mut s) } != 0 {
        return Ok(());
    }
    #[allow(clippy::unnecessary_cast)] // the field types differ between macOS and Linux
    let free = s.f_bavail as u64 * s.f_frsize as u64;
    if free < bytes.saturating_add(SPARE) {
        let text = format!("{bytes} bytes needed, {free} free");
        return Err(CoreError::new("no_space", text));
    }
    Ok(())
}

pub(crate) fn document_kind(path: &str) -> Option<String> {
    let ext = Path::new(path).extension()?.to_str()?.to_lowercase();
    Some(catalog::document_type(&ext)?.1.kind.clone())
}

/// Checks that a folder can be a project and returns its real path. `own`: the project being moved.
fn check_folder(roots: &Roots, path: &Path, own: Option<&str>) -> CoreResult<PathBuf> {
    let real = std::fs::canonicalize(path).map_err(|e| CoreError::io("folder", e))?;
    if !real.is_dir() {
        return Err(CoreError::new("not_found", real.display().to_string()));
    }
    let real_home = roots.home.as_ref().and_then(|h| h.canonicalize().ok());
    let data = roots
        .data
        .canonicalize()
        .unwrap_or_else(|_| roots.data.clone());
    let common = [
        "Desktop",
        "Documents",
        "Downloads",
        "Library",
        "Movies",
        "Music",
        "Pictures",
        "Public",
        "Applications",
    ];
    let broad = real.components().count() <= 2
        || real.parent() == Some(Path::new("/Volumes"))
        || real.parent() == Some(Path::new("/Users"))
        || data.starts_with(&real)
        || real.starts_with(&data)
        || real_home
            .is_some_and(|h| h.starts_with(&real) || common.iter().any(|c| h.join(c) == real));
    if broad {
        return Err(CoreError::new(
            "folder_too_broad",
            real.display().to_string(),
        ));
    }
    for p in registry(roots)?.projects {
        let other = Path::new(&p.path);
        if !p.removed
            && Some(p.id.as_str()) != own
            && (real.starts_with(other) || other.starts_with(&real))
        {
            return Err(CoreError::new("project_exists", p.name));
        }
    }
    Ok(real)
}

pub fn inspect(roots: &Roots, path: &str) -> CoreResult<Inspection> {
    let real = check_folder(roots, Path::new(path), None)?;
    let scan = scan::scan(&real)?;
    let text = real.to_string_lossy().to_string();
    let cloud = [
        "/Library/Mobile Documents/",
        "/Library/CloudStorage/",
        "/Dropbox/",
    ]
    .iter()
    .any(|c| format!("{text}/").contains(c));
    Ok(Inspection {
        files: scan.files.len(),
        documents: scan
            .files
            .keys()
            .filter(|k| document_kind(k).is_some())
            .count(),
        bytes: scan.files.values().map(|f| f.stamp.size).sum(),
        cloud,
        path: text,
    })
}

#[derive(Debug, Default, Deserialize)]
pub struct CreateRequest {
    /// The project's folder; made when it does not exist (its parent must).
    pub path: String,
    #[serde(default)]
    pub name: Option<String>,
    #[serde(default)]
    pub comment: String,
    #[serde(default)]
    pub author: String,
}

/// Makes a project of a folder and saves what is in it as version 1. An empty folder has no version yet.
pub fn create(roots: &Roots, req: &CreateRequest) -> CoreResult<Project> {
    let path = Path::new(&req.path);
    let mut made = false;
    if !path.exists() {
        std::fs::create_dir(path).map_err(|e| CoreError::io("folder", e))?;
        made = true;
    }
    let result = (|| {
        let real = check_folder(roots, path, None)?;
        let folder_name = real.file_name().map(|n| n.to_string_lossy().to_string());
        let entry = Entry {
            id: random_id()?,
            name: clean_name(req.name.as_deref())
                .or(folder_name)
                .unwrap_or_default(),
            path: real.to_string_lossy().to_string(),
            created: now(),
            automatic: true,
            keep_days: month(),
            main: None,
            removed: false,
        };
        let kept = registry(roots)?.projects.into_iter();
        if let Some(old) = kept.filter(|p| p.removed && p.path == entry.path).last() {
            return bring_back(roots, old, req);
        }
        let home = folder(roots).join(&entry.id);
        let first = (|| {
            let session = Session {
                _lock: lock(&home.join("lock"))?,
                store: Store::create(&home.join("history.git"))?,
                root: real.clone(),
                home: home.clone(),
                entry: entry.clone(),
            };
            match session.save(Kind::Saved, &req.comment, &req.author) {
                Err(e) if e.code != "nothing_changed" => Err(e),
                _ => Ok(()),
            }
        })();
        let added = first.and_then(|_| {
            change_registry(roots, |r| {
                // Another window may have added the same folder while the files were read.
                if r.projects
                    .iter()
                    .any(|p| !p.removed && p.path == entry.path)
                {
                    return Err(CoreError::new("project_exists", entry.name.clone()));
                }
                r.projects.push(entry.clone());
                Ok(())
            })
        });
        if added.is_err() {
            let _ = std::fs::remove_dir_all(&home); // only the history begun just now
        }
        added.map(|_| describe(roots, entry))
    })();
    if made && result.is_err() {
        let _ = std::fs::remove_dir(path); // refuses a folder that has anything in it
    }
    result
}

/// A folder that was a project before continues its history.
fn bring_back(roots: &Roots, old: Entry, req: &CreateRequest) -> CoreResult<Project> {
    let entry = change_registry(roots, |r| {
        let entry = r.projects.iter_mut().find(|p| p.id == old.id);
        let entry = entry.ok_or_else(|| CoreError::new("project_unknown", old.id.clone()))?;
        entry.removed = false;
        if let Some(name) = clean_name(req.name.as_deref()) {
            entry.name = name;
        }
        Ok(entry.clone())
    })?;
    match save(roots, &entry.id, &req.comment, &req.author) {
        Err(e) if e.code != "nothing_changed" => Err(e),
        _ => Ok(describe(roots, entry)),
    }
}

fn clean_name(name: Option<&str>) -> Option<String> {
    let name = name?.trim();
    (!name.is_empty()).then(|| name.chars().take(200).collect())
}

fn describe(roots: &Roots, entry: Entry) -> Project {
    let store = Store::open(&folder(roots).join(&entry.id).join("history.git")).ok();
    let numbered = store.as_ref().and_then(|s| s.numbered().ok());
    let last = numbered.iter().flatten().next().map(|c| c.time().seconds());
    let auto = store.as_ref().and_then(|s| {
        let autos = s.autos().ok()?;
        autos.first().map(|(_, c)| c.time().seconds())
    });
    Project {
        available: Path::new(&entry.path).is_dir(),
        versions: numbered.as_ref().map_or(0, |n| n.len()),
        last_version: last.max(auto),
        entry,
    }
}

pub fn list(roots: &Roots) -> CoreResult<Vec<Project>> {
    let projects = registry(roots)?.projects.into_iter();
    Ok(projects
        .filter(|p| !p.removed)
        .map(|p| describe(roots, p))
        .collect())
}

#[derive(Debug, Deserialize)]
pub struct Update {
    pub name: Option<String>,
    pub automatic: Option<bool>,
    /// 0 keeps automatic versions for ever.
    pub keep_days: Option<u32>,
    /// Empty: the launcher chooses.
    pub main: Option<String>,
    /// Where the user moved the folder.
    pub path: Option<String>,
}

pub fn update(roots: &Roots, id: &str, change: &Update) -> CoreResult<Project> {
    let path = match &change.path {
        Some(p) => Some(check_folder(roots, Path::new(p), Some(id))?),
        None => None,
    };
    let _session = Session::open(roots, id)?; // nothing reads the old folder meanwhile
    let entry = change_registry(roots, |r| {
        let entry = r
            .projects
            .iter_mut()
            .find(|p| p.id == id)
            .ok_or_else(|| CoreError::new("project_unknown", id.to_string()))?;
        if let Some(name) = clean_name(change.name.as_deref()) {
            entry.name = name;
        }
        entry.automatic = change.automatic.unwrap_or(entry.automatic);
        if let Some(days) = change.keep_days {
            entry.keep_days = (days > 0).then_some(days);
        }
        if let Some(main) = &change.main {
            entry.main = Some(main.clone()).filter(|m| !m.is_empty());
        }
        if let Some(path) = path {
            entry.path = path.to_string_lossy().to_string();
        }
        Ok(entry.clone())
    })?;
    Ok(describe(roots, entry))
}

/// Takes a project off the list; its history goes too when `forget` says so. The folder is not touched.
pub fn remove(roots: &Roots, id: &str, forget: bool) -> CoreResult<()> {
    let session = Session::open(roots, id)?;
    change_registry(roots, |r| {
        if forget {
            r.projects.retain(|p| p.id != id);
        }
        r.projects
            .iter_mut()
            .filter(|p| p.id == id)
            .for_each(|p| p.removed = true);
        Ok(())
    })?;
    if !forget {
        return Ok(());
    }
    std::fs::remove_dir_all(&session.home).map_err(|e| CoreError::io("history", e))
}

pub fn status(roots: &Roots, id: &str) -> CoreResult<Status> {
    let session = Session::open(roots, id)?;
    let interrupted = restore::recover(&session)?;
    let scan = scan::scan(&session.root)?;
    let files = session.look(&scan)?;
    let head = session.head_files()?;
    let changes = store::compare(&head, &files);
    let open = scan::open_files(&session.root, &scan);
    let by_path: BTreeMap<&str, _> = changes.iter().map(|c| (c.path.as_str(), c)).collect();
    let mut rows = Vec::new();
    for (path, found) in &scan.files {
        let change = by_path.get(path.as_str());
        rows.push(FileRow {
            path: path.clone(),
            kind: document_kind(path),
            size: found.stamp.size,
            modified: Some(found.stamp.modified as f64 / 1e9),
            state: change.map_or(State::Same, |c| c.state),
            old_path: change.and_then(|c| c.old_path.clone()),
            open: open.contains(path),
        });
    }
    for c in changes.iter().filter(|c| c.state == State::Deleted) {
        rows.push(row(&session.store, c, &head)?);
    }
    rows.sort_by(|a, b| a.path.cmp(&b.path));
    let main = main_document(&session.entry, &scan);
    Ok(Status {
        files: rows,
        changed: changes.len(),
        open,
        skipped: scan.skipped,
        next_number: session.store.next_number()?,
        interrupted,
        main,
    })
}

/// The user's choice, else the assembly named like the folder, the largest assembly, the largest part.
fn main_document(entry: &Entry, scan: &Scan) -> Option<String> {
    if let Some(main) = entry.main.as_ref().filter(|m| scan.files.contains_key(*m)) {
        return Some(main.clone());
    }
    let folder = Path::new(&entry.path).file_name()?.to_str()?;
    let rank = |path: &String| {
        let stem = Path::new(path).file_stem().and_then(|s| s.to_str());
        match document_kind(path).as_deref() {
            Some("assembly") if stem.is_some_and(|s| crate::autorecover::same_name(s, folder)) => 3,
            Some("assembly") => 2,
            Some("part") => 1,
            _ => 0,
        }
    };
    let documents = scan.files.iter().map(|(p, f)| (rank(p), f.stamp.size, p));
    let best = documents.filter(|(rank, _, _)| *rank > 0).max()?;
    Some(best.2.clone())
}

/// A file of the history, with its size from `files`.
fn row(store: &Store, change: &store::Change, files: &Files) -> CoreResult<FileRow> {
    let size = match files.get(&change.path) {
        Some(blob) => store.size(blob)?,
        None => 0,
    };
    Ok(FileRow {
        path: change.path.clone(),
        kind: document_kind(&change.path),
        size,
        modified: None,
        state: change.state,
        old_path: change.old_path.clone(),
        open: false,
    })
}

pub fn save(roots: &Roots, id: &str, comment: &str, author: &str) -> CoreResult<Version> {
    let session = Session::open(roots, id)?;
    restore::recover(&session)?;
    let version = session.save(Kind::Saved, comment, author)?;
    restore::settle(&session); // the user has looked at the folder and saved it
    Ok(version)
}

/// Saves an automatic version when the folder changed since the last version of any kind, and thins old ones.
pub fn autosave(roots: &Roots, id: &str, author: &str) -> CoreResult<Option<Version>> {
    let session = Session::open(roots, id)?;
    if !session.entry.automatic || restore::recover(&session)?.is_some() {
        return Ok(None);
    }
    // Somebody is saving right now: the next call takes the finished files.
    let quiet = (now() - QUIET) * 1_000_000_000;
    let scan = scan::scan(&session.root)?;
    if scan
        .files
        .values()
        .any(|f| (quiet..=quiet + 2 * QUIET * 1_000_000_000).contains(&f.stamp.modified))
    {
        return Err(CoreError::new("file_busy", session.entry.name.clone()));
    }
    let saved = match session.save(Kind::Auto, "", author) {
        Ok(v) => Some(v),
        Err(e) if e.code == "nothing_changed" => None,
        Err(e) => return Err(e),
    };
    thin(&session.store, now(), session.entry.keep_days)?;
    Ok(saved)
}

/// Drops automatic versions with age: all of the last day stay, then one an hour for a week, one a day for a
/// month, then one a week; those older than `keep_days` go. A version with a note, a comment or a release mark always stays.
fn thin(store: &Store, now: i64, keep_days: Option<u32>) -> CoreResult<()> {
    const DAY: i64 = 86_400;
    let mut kept = std::collections::BTreeSet::new();
    for (name, commit) in store.autos()? {
        let time = commit.time().seconds();
        let slot = match now - time {
            age if age < DAY => continue,
            age if age < 7 * DAY => Some(3600),
            age if keep_days.is_some_and(|d| age >= i64::from(d) * DAY) => None,
            age if age < 30 * DAY => Some(DAY),
            _ => Some(7 * DAY),
        };
        // Newest first: the last state of each hour, day or week stays.
        let stays = slot.is_some_and(|s| kept.insert((s, time / s)));
        if !stays && store.extra(commit.id())? == Extra::default() {
            store.drop_auto(&name)?;
        }
    }
    Ok(())
}

/// The versions, newest first; with `path`, those that changed this file.
pub fn versions(roots: &Roots, id: &str, path: Option<&str>) -> CoreResult<Vec<Version>> {
    let session = Session::open(roots, id)?;
    let all = session.store.versions()?;
    let Some(path) = path else { return Ok(all) };
    let mut out = Vec::new();
    let mut before: Option<Blob> = None;
    for v in all.into_iter().rev() {
        let blob = session
            .store
            .files(&session.store.commit(&v.id)?)?
            .get(path)
            .copied();
        if blob != before {
            out.push(v);
        }
        before = blob;
    }
    out.reverse();
    Ok(out)
}

/// The files of a version with what it changed: against the version before it, or against `against`
/// ("now" is the folder as it is).
pub fn version_files(
    roots: &Roots,
    id: &str,
    version: &str,
    against: Option<&str>,
) -> CoreResult<Vec<FileRow>> {
    let session = Session::open(roots, id)?;
    let store = &session.store;
    let commit = store.commit(version)?;
    let is = store.files(&commit)?;
    let was = match against {
        Some("now") => session.look(&scan::scan(&session.root)?)?,
        Some(other) => store.files(&store.commit(other)?)?,
        None => {
            let all = store.versions()?;
            let at = all.iter().position(|v| v.id == version);
            // An automatic version compares to the entry below it; a numbered one to the numbered one before it.
            let numbered = at.is_some_and(|i| all[i].number.is_some());
            let before = at.and_then(|i| {
                all[i + 1..]
                    .iter()
                    .find(|v| !numbered || v.kind != Kind::Auto)
            });
            match before {
                Some(v) => store.files(&store.commit(&v.id)?)?,
                None => Files::new(),
            }
        }
    };
    let changes = store::compare(&was, &is);
    let by_path: BTreeMap<&str, _> = changes.iter().map(|c| (c.path.as_str(), c)).collect();
    let mut rows = Vec::new();
    for path in is.keys() {
        let same = store::Change {
            path: path.clone(),
            state: State::Same,
            old_path: None,
        };
        let change = by_path.get(path.as_str()).copied().unwrap_or(&same);
        rows.push(row(store, change, &is)?);
    }
    for c in changes.iter().filter(|c| c.state == State::Deleted) {
        let mut gone = store::Change::clone(c);
        gone.state = State::Deleted;
        let mut r = row(store, &gone, &Files::new())?;
        // The size of a file in the folder may be unknown to the history.
        r.size = was
            .get(&c.path)
            .and_then(|b| store.size(b).ok())
            .unwrap_or(0);
        rows.push(r);
    }
    rows.sort_by(|a, b| a.path.cmp(&b.path));
    Ok(rows)
}

/// What the user adds to a version. A missing field stays as it is; an empty `release` is a mark without a name.
#[derive(Debug, Default, Deserialize)]
pub struct Annotation {
    pub comment: Option<String>,
    pub add_note: Option<String>,
    pub remove_note: Option<String>,
    pub release: Option<String>,
    #[serde(default)]
    pub remove_release: bool,
    #[serde(default)]
    pub author: String,
}

pub fn annotate(
    roots: &Roots,
    id: &str,
    version: &str,
    change: &Annotation,
) -> CoreResult<Version> {
    let session = Session::open(roots, id)?;
    let commit = session.store.commit(version)?;
    let mut extra = session.store.extra(commit.id())?;
    if let Some(comment) = &change.comment {
        extra.comment = Some(comment.trim().to_string());
    }
    if let Some(note) = &change.remove_note {
        extra.notes.retain(|n| n.id != *note);
    }
    if let Some(text) = change.add_note.as_deref().map(str::trim) {
        if !text.is_empty() {
            extra.notes.push(Note {
                id: random_id()?,
                time: now(),
                author: change.author.clone(),
                text: text.to_string(),
            });
        }
    }
    if change.remove_release {
        extra.release = None;
    } else if let Some(name) = &change.release {
        extra.release = Some(name.trim().to_string());
    }
    session.store.set_extra(commit.id(), &extra)?;
    let all = session.store.versions()?;
    all.into_iter()
        .find(|v| v.id == version)
        .ok_or_else(|| CoreError::new("version_missing", version.to_string()))
}

/// One file of a version, as a file to look at (a preview, a comparison). Returns its path in the cache.
pub fn file(roots: &Roots, id: &str, version: &str, path: &str) -> CoreResult<String> {
    let session = Session::open(roots, id)?;
    let files = session.store.files(&session.store.commit(version)?)?;
    let blob = files
        .get(path)
        .ok_or_else(|| CoreError::new("not_found", path.to_string()))?;
    let cache = session.home.join("preview");
    let dir = cache.join(blob.id.to_string());
    // The name keeps its extension: it tells Quick Look what the file is.
    let out = dir.join(path.rsplit('/').next().unwrap_or(path));
    if !out.exists() {
        trim_cache(&cache);
        let size = session.store.size(blob)?;
        std::fs::create_dir_all(&dir).map_err(|e| CoreError::io("preview", e))?;
        need_space(&dir, size)?;
        let part = dir.join(".part");
        let _ = std::fs::remove_file(&part);
        session.store.extract(*blob, &part)?;
        std::fs::rename(&part, &out).map_err(|e| CoreError::io("preview", e))?;
    }
    Ok(out.to_string_lossy().to_string())
}

/// Keeps the ten newest previews.
fn trim_cache(cache: &Path) {
    let mut dirs: Vec<_> = std::fs::read_dir(cache)
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|e| Some((e.metadata().ok()?.modified().ok()?, e.path())))
        .collect();
    dirs.sort_by(|a, b| b.cmp(a));
    for (_, dir) in dirs.into_iter().skip(9) {
        let _ = std::fs::remove_dir_all(dir);
    }
}

/// Writes a whole version into a new folder, so an assembly finds its parts there.
pub fn export(roots: &Roots, id: &str, version: &str, to: &str) -> CoreResult<()> {
    let session = Session::open(roots, id)?;
    let files = session.store.files(&session.store.commit(version)?)?;
    let to = Path::new(to);
    let parent = to
        .parent()
        .and_then(|p| p.canonicalize().ok())
        .ok_or_else(|| CoreError::new("not_found", to.display().to_string()))?;
    let name = to
        .file_name()
        .ok_or_else(|| CoreError::bad_args("no folder name"))?;
    let to = parent.join(name);
    if to.starts_with(&session.root) {
        // The copy would become part of the next version.
        return Err(CoreError::new(
            "copy_inside_project",
            to.display().to_string(),
        ));
    }
    let mut total = 0;
    for blob in files.values() {
        total += session.store.size(blob)?;
    }
    need_space(&parent, total)?;
    std::fs::create_dir(&to).map_err(|e| match e.kind() {
        std::io::ErrorKind::AlreadyExists => {
            CoreError::new("folder_exists", to.display().to_string())
        }
        _ => CoreError::io("folder", e),
    })?;
    let written = files.iter().try_for_each(|(path, blob)| {
        let target = to.join(path);
        if let Some(dir) = target.parent() {
            std::fs::create_dir_all(dir).map_err(|e| CoreError::io("folder", e))?;
        }
        session.store.extract(*blob, &target)
    });
    if written.is_err() {
        let _ = std::fs::remove_dir_all(&to); // made above, holds only this copy
    }
    written
}

/// Drops every automatic version without a note, comment or mark, then packs the history again.
pub fn free_space(roots: &Roots, id: &str) -> CoreResult<compact::Outcome> {
    let session = Session::open(roots, id)?;
    for (name, commit) in session.store.autos()? {
        if session.store.extra(commit.id())? == Extra::default() {
            session.store.drop_auto(&name)?;
        }
    }
    drop(session);
    compact::run(roots, id, true)
}

/// Names of parts and assemblies the project's assemblies use that are not in its folder: versions lack them.
pub fn outside_parts(roots: &Roots, path: &str) -> CoreResult<Vec<String>> {
    let root = check_folder(roots, Path::new(path), None)?;
    let scan = scan::scan(&root)?;
    let name = |p: &str| p.rsplit(['/', '\\']).next().unwrap_or(p).to_lowercase();
    let here: std::collections::BTreeSet<String> = scan.files.keys().map(|k| name(k)).collect();
    let mut out = BTreeMap::new();
    for (key, found) in &scan.files {
        if document_kind(key).as_deref() != Some("assembly") {
            continue;
        }
        if found.stamp.size > document::MAX_DOCUMENT {
            continue;
        }
        let Ok(data) = std::fs::read(&found.path) else {
            continue;
        };
        for used in document::references(&data) {
            if !here.contains(&name(&used)) {
                let shown = used.rsplit(['/', '\\']).next().unwrap_or(&used);
                out.insert(name(&used), shown.to_string());
            }
        }
    }
    Ok(out.into_values().collect())
}

/// Bytes the history of a project takes on disk.
pub fn history_size(roots: &Roots, id: &str) -> CoreResult<u64> {
    let home = Session::open(roots, id)?.home;
    Ok(crate::fsx::disk_usage(&home))
}

pub(crate) fn store_of(roots: &Roots, id: &str) -> CoreResult<(PathBuf, Store)> {
    let known = registry(roots)?.projects.iter().any(|p| p.id == id);
    if !known {
        return Err(CoreError::new("project_unknown", id.to_string()));
    }
    let home = folder(roots).join(id);
    let store = Store::open(&home.join("history.git"))?;
    Ok((home, store))
}

#[cfg(test)]
mod tests;
