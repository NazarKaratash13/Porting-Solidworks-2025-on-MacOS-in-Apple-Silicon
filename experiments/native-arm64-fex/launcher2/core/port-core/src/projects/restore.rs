//! Going back to a version without losing anything.
//!
//! 1. No document of the project may be open: SOLIDWORKS would write its copy over the restored file.
//! 2. The folder is saved as a version if it differs from the newest one.
//! 3. Every file to bring back is unpacked and checked in a hidden folder inside the project (the same disk).
//! 4. Files to replace move into that folder, each checked to be the one that was saved; then the new ones move
//!    in. A failure moves everything back.
//! 5. The result is recorded as a new version.
//!
//! A crash in step 4 leaves the hidden folder with a plan; [`recover`] puts back what is missing.

use super::scan::{self, Scan, Stamp};
use super::store::{self, Files, Kind, State, Version};
use super::{need_space, Session};
use crate::state::Roots;
use crate::{CoreError, CoreResult};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

const STAGING: &str = ".launcher-restore";
const PLAN: &str = "plan.json";
const MARK: &str = "interrupted.json";

#[derive(Debug, Deserialize)]
pub struct Request {
    pub version: String,
    /// Only these files; None restores the whole project and removes files the version does not have.
    #[serde(default)]
    pub paths: Option<Vec<String>>,
    #[serde(default)]
    pub comment: String,
    #[serde(default)]
    pub author: String,
}

/// A restore that did not finish. Restoring `version` again finishes it, restoring `before` undoes it.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Interrupted {
    pub version: String,
    pub paths: Option<Vec<String>>,
    /// The version that holds what the folder had before.
    pub before: String,
}

/// Where the files that were moved out belong (relative paths as the disk spells them), by their number.
#[derive(Default, Serialize, Deserialize)]
struct Plan {
    old: Vec<PathBuf>,
}

pub fn run(roots: &Roots, id: &str, req: &Request) -> CoreResult<Version> {
    let session = Session::open(roots, id)?;
    let interrupted = recover(&session)?;
    let store = &session.store;
    let source = store.commit(&req.version)?;
    let wanted = store.files(&source)?;
    refuse_open(&session.root, &scan::scan(&session.root)?)?;

    let (scan, now) = session.capture()?;
    let target = match &req.paths {
        None => wanted,
        Some(paths) => {
            let mut target = now.clone();
            for path in paths {
                let blob = wanted
                    .get(path)
                    .ok_or_else(|| CoreError::new("not_found", path.clone()))?;
                // On a Mac disk "part" and "Part" are one file: the version's spelling replaces the present one.
                target.retain(|k, _| !same_file(k, path) || k == path);
                target.insert(path.clone(), *blob);
            }
            target
        }
    };
    if target == now {
        if let (Some(_), Some(head)) = (interrupted, store.head()?) {
            // A cut-off restore had in fact put every file in place, or none.
            settle(&session);
            if now == store.files(&head)? {
                return store.version(&head, head.parent(0).ok().as_ref());
            }
            let commit = store.record(
                &store.write_tree(&now)?,
                Kind::Restored,
                &req.comment,
                &req.author,
                Some(&store.label(&source)),
            )?;
            return store.version(&commit, Some(&head));
        }
        return Err(CoreError::new(
            "nothing_changed",
            session.entry.name.clone(),
        ));
    }
    let from = store.label(&source);
    let tree = store.write_tree(&target)?;
    if now != session.head_files()? {
        let current = store.write_tree(&now)?;
        store.record(&current, Kind::BeforeRestore, "", &req.author, Some(&from))?;
    }
    let mark = Interrupted {
        version: req.version.clone(),
        paths: req.paths.clone(),
        before: store
            .head()?
            .map(|c| c.id().to_string())
            .unwrap_or_default(),
    };
    replace(&session, &scan, &now, &target, &mark)?;
    let before = store.head()?;
    let commit = store.record(
        &tree,
        Kind::Restored,
        &req.comment,
        &req.author,
        Some(&from),
    )?;
    settle(&session);
    store.version(&commit, before.as_ref())
}

fn same_file(a: &str, b: &str) -> bool {
    a.to_lowercase() == b.to_lowercase()
}

fn refuse_open(root: &Path, scan: &Scan) -> CoreResult<()> {
    let open = scan::open_files(root, scan);
    if open.is_empty() {
        return Ok(());
    }
    // One path a line: the app lists them.
    Err(CoreError::new("files_open", open.join("\n")))
}

fn replace(
    session: &Session,
    scan: &Scan,
    now: &Files,
    target: &Files,
    mark: &Interrupted,
) -> CoreResult<()> {
    let root = &session.root;
    let io = |what: &str| {
        let what = what.to_string();
        move |e| CoreError::io(&what, e)
    };
    let changes = store::compare(now, target);
    let mut out: Vec<&str> = Vec::new(); // leave the folder
    let mut into: Vec<&str> = Vec::new(); // enter it
    for c in &changes {
        if c.state != State::Added {
            out.push(c.old_path.as_deref().unwrap_or(&c.path));
        }
        if c.state != State::Deleted {
            into.push(&c.path);
        }
    }
    let mut bytes = 0;
    for path in &into {
        bytes += session.store.size(&target[*path])?;
    }
    need_space(root, bytes)?;

    let staging = root.join(STAGING);
    std::fs::create_dir(&staging).map_err(io("restore folder"))?;
    let plan = Plan {
        old: out
            .iter()
            .map(|p| relative(root, &scan.files[*p].path))
            .collect(),
    };
    let prepared = (|| {
        for (i, path) in into.iter().enumerate() {
            session
                .store
                .extract(target[*path], &staging.join(format!("new-{i}")))?;
        }
        let file = staging.join(PLAN);
        std::fs::write(&file, serde_json::to_vec(&plan)?).map_err(io("restore plan"))?;
        std::fs::File::open(&file)
            .and_then(|f| f.sync_all())
            .map_err(io("restore plan"))?;
        // From here on a crash leaves the project between two versions.
        crate::fsx::write_atomic_json(&session.home.join(MARK), mark)?;
        // Unpacking took time: someone may have opened a document meanwhile.
        let again = scan::scan(root)?;
        refuse_open(root, &again)?;
        if again.files != scan.files {
            let path = super::first_difference(scan, &again);
            return Err(CoreError::new("file_busy", path));
        }
        Ok(())
    })();
    if let Err(e) = prepared {
        let _ = std::fs::remove_dir_all(&staging); // holds only unpacked copies so far
        settle(session);
        return Err(e);
    }

    let mut placed: Vec<PathBuf> = Vec::new();
    let mut moved = 0;
    let done = (|| {
        for (i, path) in out.iter().enumerate() {
            let found = &scan.files[*path];
            let old = staging.join(format!("old-{i}"));
            std::fs::rename(&found.path, &old).map_err(io(path))?;
            moved = i + 1;
            if !Stamp::read(&old)?.same_content(&found.stamp) {
                return Err(CoreError::new("file_busy", path.to_string()));
            }
        }
        for (i, path) in into.iter().enumerate() {
            let to = root.join(path);
            make_folder(root, path)?;
            if std::fs::symlink_metadata(&to).is_ok() {
                // Something history does not keep (a link, a file made this second) is in the way.
                return Err(CoreError::new("file_busy", path.to_string()));
            }
            std::fs::rename(staging.join(format!("new-{i}")), &to).map_err(io(path))?;
            placed.push(to);
        }
        Ok(())
    })();
    if let Err(e) = done {
        for (i, path) in placed.iter().enumerate() {
            let _ = std::fs::rename(path, staging.join(format!("new-{i}")));
        }
        if put_back(root, &staging, &plan, moved) {
            let _ = std::fs::remove_dir_all(&staging);
            settle(session);
        }
        return Err(e);
    }
    let _ = std::fs::remove_dir_all(&staging);
    for path in &plan.old {
        remove_empty_folders(root, path);
    }
    Ok(())
}

fn relative(root: &Path, path: &Path) -> PathBuf {
    path.strip_prefix(root).unwrap_or(path).to_path_buf()
}

/// Makes the folders above a file, refusing to pass through a link out of the project.
fn make_folder(root: &Path, path: &str) -> CoreResult<()> {
    let mut dir = root.to_path_buf();
    let parts: Vec<&str> = path.split('/').collect();
    for part in &parts[..parts.len() - 1] {
        dir.push(part);
        match std::fs::symlink_metadata(&dir) {
            Ok(m) if m.is_dir() => {}
            Ok(_) => return Err(CoreError::new("file_busy", dir.display().to_string())),
            Err(_) => std::fs::create_dir(&dir).map_err(|e| CoreError::io(path, e))?,
        }
    }
    Ok(())
}

/// Folders the removed files leave empty go too; `remove_dir` refuses any other.
fn remove_empty_folders(root: &Path, path: &Path) {
    let mut dir = path.parent();
    while let Some(d) = dir.filter(|d| !d.as_os_str().is_empty()) {
        if std::fs::remove_dir(root.join(d)).is_err() {
            return;
        }
        dir = d.parent();
    }
}

/// Returns the files that were moved out to places that are empty. True when none is left behind.
fn put_back(root: &Path, staging: &Path, plan: &Plan, count: usize) -> bool {
    let mut all = true;
    for (i, path) in plan.old.iter().enumerate().take(count) {
        let old = staging.join(format!("old-{i}"));
        let to = root.join(path);
        if old.exists() {
            all &= std::fs::symlink_metadata(&to).is_err() && std::fs::rename(&old, &to).is_ok();
        }
    }
    all
}

/// Cleans up after a restore that a crash cut off and says whether the user should look at the folder: it may
/// mix two versions. What it held before the restore is the newest version, so nothing is lost.
pub(crate) fn recover(session: &Session) -> CoreResult<Option<Interrupted>> {
    let staging = session.root.join(STAGING);
    if staging.is_dir() && !staging.is_symlink() {
        let plan: Option<Plan> = std::fs::read(staging.join(PLAN))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok());
        if let Some(plan) = plan.filter(|p| p.old.iter().all(|p| inside(p))) {
            // A place that is taken holds the restored file already; the old one is in the history.
            put_back(&session.root, &staging, &plan, plan.old.len());
        }
        std::fs::remove_dir_all(&staging).map_err(|e| CoreError::io("restore folder", e))?;
    }
    let mark = std::fs::read(session.home.join(MARK)).ok();
    Ok(mark.and_then(|b| serde_json::from_slice(&b).ok()))
}

fn inside(path: &Path) -> bool {
    path.components()
        .all(|c| matches!(c, std::path::Component::Normal(_)))
}

/// Forgets the interruption.
pub(crate) fn settle(session: &Session) {
    let _ = std::fs::remove_file(session.home.join(MARK));
}
