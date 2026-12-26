//! The launch lock of a prefix, which launch.py holds for as long as SOLIDWORKS runs.
use crate::fail::{other, problem, At, Result};
use crate::files::{clean, expand_home, resolve};
use crate::stop;
use serde_json::Value;
use std::collections::BTreeSet;
use std::fs::{File, OpenOptions, TryLockError};
use std::io::ErrorKind;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

const LOCK: &str = ".swv3-fex.lock";

/// The configurations of all installed programs: the main one and `programs`.
pub fn entries(config: &Value) -> Vec<&Value> {
    let more = config["programs"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|item| item.is_object());
    std::iter::once(config).chain(more).collect()
}

/// The prefix of a configuration, if it names one.
pub fn prefix_of(entry: &Value) -> Option<&str> {
    entry["prefix"].as_str().filter(|text| !text.is_empty())
}

pub fn lock_path(entry: &Value) -> Result<PathBuf> {
    match entry["lock"].as_str().filter(|text| !text.is_empty()) {
        Some(lock) => expand_home(lock),
        None => match prefix_of(entry) {
            Some(prefix) => Ok(expand_home(prefix)?.join(LOCK)),
            None => other("The configuration names no prefix"),
        },
    }
}

/// All configured launch locks for this prefix, plus the default lock. Two names of one file are refused:
/// taking the same lock twice would never succeed. The last part of a name is not followed, because
/// opening a lock refuses links.
pub fn prefix_lock_paths(config: &Value, prefix: &Path) -> Result<Vec<PathBuf>> {
    let place = resolve(&expand_home(&prefix.to_string_lossy())?);
    let mut paths = vec![place.join(LOCK)];
    for entry in entries(config) {
        if let Some(value) = prefix_of(entry) {
            if resolve(&expand_home(value)?) == place {
                paths.push(lock_path(entry)?);
            }
        }
    }
    let canonical: BTreeSet<PathBuf> = paths
        .iter()
        .filter_map(|path| Some(resolve(path.parent()?).join(path.file_name()?)))
        .collect();
    let mut identities = BTreeSet::new();
    for path in &canonical {
        if let Ok(state) = path.symlink_metadata() {
            if state.is_file() && !identities.insert((state.dev(), state.ino())) {
                return other(format!(
                    "Multiple lock paths refer to the same file: {}",
                    path.display()
                ));
            }
        }
    }
    Ok(canonical.into_iter().collect())
}

fn open(path: &Path) -> std::io::Result<File> {
    OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(path)
}

/// Holds a prefix's launch lock, so that nothing starts in it; nothing when its folder is gone.
pub fn idle_lock(path: &Path) -> Result<Option<File>> {
    let file = match open(path) {
        Err(error) if error.kind() == ErrorKind::NotFound => return Ok(None),
        opened => opened.at(path)?,
    };
    match file.try_lock() {
        Ok(()) => Ok(Some(file)),
        Err(TryLockError::WouldBlock) => problem("busy", ""),
        Err(TryLockError::Error(error)) => Err(error).at(path),
    }
}

pub fn idle_locks(config: &Value, prefix: &Path) -> Result<Vec<File>> {
    let mut held = Vec::new();
    for path in prefix_lock_paths(config, prefix)? {
        held.extend(idle_lock(&path)?);
    }
    Ok(held)
}

/// Holds the locks of all installed programs: none runs, and none starts meanwhile.
pub fn lock_programs(config: &Value) -> Result<Vec<File>> {
    // A lock may lie in the folder that moves, so it is held through its file, not its name.
    let mut paths = BTreeSet::new();
    for entry in entries(config) {
        if let Some(prefix) = prefix_of(entry) {
            paths.extend(prefix_lock_paths(config, &clean(Path::new(prefix)))?);
        }
    }
    let mut held = Vec::new();
    for path in paths {
        held.extend(idle_lock(&path)?);
    }
    Ok(held)
}

/// One session at a time for a prefix. The last one needs some seconds after SOLIDWORKS has gone.
pub fn session_locks(config: &Value, prefix: &Path) -> Result<Vec<File>> {
    let mut held = Vec::new();
    for path in prefix_lock_paths(config, prefix)? {
        let file = open(&path).at(&path)?;
        let end = Instant::now() + Duration::from_secs(45);
        loop {
            match file.try_lock() {
                Ok(()) => break,
                Err(TryLockError::Error(error)) => return Err(error).at(&path),
                Err(TryLockError::WouldBlock) if Instant::now() >= end => {
                    return other(
                        "Another SOLIDWORKS session is using this installation. Quit it and try again.",
                    );
                }
                Err(TryLockError::WouldBlock) => {
                    for _ in 0..10 {
                        stop::check()?;
                        std::thread::sleep(Duration::from_millis(50));
                    }
                }
            }
        }
        held.push(file);
    }
    Ok(held)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::files::TempFolder;
    use serde_json::json;
    use std::fs;

    fn folder() -> TempFolder {
        TempFolder::new(&resolve(&std::env::temp_dir()), "locks-").unwrap()
    }

    #[test]
    fn hard_linked_locks_are_refused() {
        let temp = folder();
        let (first, second) = (temp.0.join("first.lock"), temp.0.join("second.lock"));
        fs::write(&first, "").unwrap();
        fs::hard_link(&first, &second).unwrap();
        let config = json!({"prefix": temp.0, "lock": first, "programs": [{"prefix": temp.0, "lock": second}]});
        assert!(prefix_lock_paths(&config, &temp.0)
            .unwrap_err()
            .message()
            .contains("same file"));
    }

    #[test]
    fn a_lock_that_is_a_link_is_not_followed() {
        let temp = folder();
        let (target, link) = (temp.0.join("user-file"), temp.0.join("external.lock"));
        fs::write(&target, "keep").unwrap();
        std::os::unix::fs::symlink(&target, &link).unwrap();
        let config = json!({"prefix": temp.0, "lock": link});
        assert!(prefix_lock_paths(&config, &temp.0).unwrap().contains(&link));
        assert!(idle_lock(&link).is_err());
        assert!(session_locks(&config, &temp.0).is_err());
        assert_eq!(fs::read_to_string(&target).unwrap(), "keep");
    }

    #[test]
    fn one_lock_with_two_spellings_is_taken_once() {
        let temp = folder();
        let alias = temp.0.join("alias");
        std::os::unix::fs::symlink(&temp.0, &alias).unwrap();
        let config = json!({"prefix": temp.0, "lock": temp.0.join("shared.lock"),
                            "programs": [{"prefix": alias, "lock": alias.join("shared.lock")}, "junk"]});
        assert_eq!(
            prefix_lock_paths(&config, &temp.0).unwrap(),
            [temp.0.join(LOCK), temp.0.join("shared.lock")]
        );
    }
}
