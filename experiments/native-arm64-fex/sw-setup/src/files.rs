//! Paths, folder trees and the configuration file.
use crate::fail::{At, Fail, Result};
use crate::stop;
use serde_json::Value;
use std::ffi::OsString;
use std::fs::{self, File, Metadata, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Component, Path, PathBuf};

/// The path without doubled or trailing slashes and "." parts.
pub fn clean(path: &Path) -> PathBuf {
    path.components().collect()
}

pub fn text(path: &Path) -> String {
    path.to_string_lossy().into_owned()
}

pub fn home() -> Result<PathBuf> {
    std::env::home_dir()
        .filter(|path| !path.as_os_str().is_empty())
        .ok_or_else(|| Fail::Other("The home folder is unknown".into()))
}

/// "~/folder" of the configuration.
pub fn expand_home(path: &str) -> Result<PathBuf> {
    match path.strip_prefix('~') {
        Some("") => home(),
        Some(rest) if rest.starts_with('/') => {
            Ok(clean(&home()?.join(rest.trim_start_matches('/'))))
        }
        _ => Ok(clean(Path::new(path))),
    }
}

/// The path with every symbolic link in it followed; parts that do not exist stay as they are. Unlike
/// realpath(3) of macOS it keeps the spelling of the names, which launch.py also hashes into the name of
/// the Wine tree.
pub fn resolve(path: &Path) -> PathBuf {
    let start = std::path::absolute(path).unwrap_or_else(|_| path.to_path_buf());
    let mut rest: Vec<OsString> = Vec::new();
    let push = |rest: &mut Vec<OsString>, path: &Path| {
        for part in path.components().rev() {
            match part {
                Component::Normal(name) => rest.push(name.into()),
                Component::ParentDir => rest.push("..".into()),
                _ => {}
            }
        }
    };
    push(&mut rest, &start);
    let (mut found, mut links) = (PathBuf::from("/"), 0);
    while let Some(part) = rest.pop() {
        if part == ".." {
            found.pop();
            continue;
        }
        found.push(&part);
        if links < 40 {
            if let Ok(link) = fs::read_link(&found) {
                links += 1;
                found.pop();
                if link.is_absolute() {
                    found = PathBuf::from("/");
                }
                push(&mut rest, &link);
            }
        }
    }
    found
}

/// `resolve` of something that must exist.
pub fn resolve_existing(path: &Path) -> Result<PathBuf> {
    fs::metadata(path).at(path)?;
    Ok(resolve(path))
}

/// Whether anything has this name, a dangling link too.
pub fn lexists(path: &Path) -> bool {
    path.symlink_metadata().is_ok()
}

/// `path`, which lies in `source`, at the same place in `target`.
pub fn rebase(path: &Path, source: &Path, target: &Path) -> Option<PathBuf> {
    let rest = path.strip_prefix(source).ok()?;
    Some(target.components().chain(rest.components()).collect())
}

/// The items of a folder, by name.
pub fn list(folder: &Path) -> Result<Vec<PathBuf>> {
    let mut items = Vec::new();
    for item in fs::read_dir(folder).at(folder)? {
        items.push(item.at(folder)?.path());
    }
    items.sort();
    Ok(items)
}

/// The items of a folder that can be read, by name; none for a folder that cannot.
pub fn list_readable(folder: &Path) -> Vec<PathBuf> {
    list(folder).unwrap_or_default()
}

pub fn name(path: &Path) -> String {
    path.file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default()
}

pub fn with_name(path: &Path, name: &str) -> PathBuf {
    path.with_file_name(name)
}

/// Every item in a folder, with its path in it. Links are not followed.
pub fn walk(root: &Path, each: &mut dyn FnMut(&Path, &Metadata) -> Result<()>) -> Result<()> {
    let mut stack = vec![root.to_path_buf()];
    while let Some(folder) = stack.pop() {
        stop::check()?;
        for item in fs::read_dir(&folder).at(&folder)? {
            let path = item.at(&folder)?.path();
            let state = path.symlink_metadata().at(&path)?;
            each(path.strip_prefix(root).unwrap_or(&path), &state)?;
            if state.is_dir() {
                stack.push(path);
            }
        }
    }
    Ok(())
}

/// Deletes what it can of a folder and goes on after an item it cannot. With `cancel` a request to stop
/// leaves the rest.
pub fn remove_tree(folder: &Path, cancel: bool) -> Result<()> {
    if !folder.symlink_metadata().is_ok_and(|state| state.is_dir()) {
        return Ok(());
    }
    if cancel {
        stop::check()?;
    }
    for path in list_readable(folder) {
        if path.symlink_metadata().is_ok_and(|state| state.is_dir()) {
            remove_tree(&path, cancel)?;
        } else {
            let _ = fs::remove_file(&path);
        }
    }
    let _ = fs::remove_dir(folder);
    Ok(())
}

pub fn unlink_if_present(path: &Path) -> Result<()> {
    match fs::remove_file(path) {
        Err(error) if error.kind() != io::ErrorKind::NotFound => Err(error).at(path),
        _ => Ok(()),
    }
}

fn random_name(prefix: &str, suffix: &str) -> io::Result<String> {
    let mut bytes = [0u8; 8];
    File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    Ok(format!(
        "{prefix}{:016x}{suffix}",
        u64::from_ne_bytes(bytes)
    ))
}

/// A folder of its own, deleted with its contents when it goes out of scope.
pub struct TempFolder(pub PathBuf);

impl TempFolder {
    pub fn new(folder: &Path, prefix: &str) -> io::Result<Self> {
        let path = folder.join(random_name(prefix, "")?);
        fs::DirBuilder::new().mode(0o700).create(&path)?;
        Ok(TempFolder(path))
    }

    /// Leaves the folder to the caller.
    pub fn keep(mut self) -> PathBuf {
        std::mem::take(&mut self.0)
    }
}

impl Drop for TempFolder {
    fn drop(&mut self) {
        if !self.0.as_os_str().is_empty() {
            let _ = remove_tree(&self.0, false);
        }
    }
}

/// A private file, deleted when it goes out of scope.
pub struct TempFile {
    pub path: PathBuf,
    pub file: File,
}

impl TempFile {
    pub fn new(folder: &Path, prefix: &str, suffix: &str) -> Result<Self> {
        let path = folder.join(random_name(prefix, suffix)?);
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&path)
            .at(&path)?;
        Ok(TempFile { path, file })
    }
}

impl Drop for TempFile {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
    }
}

pub fn read_json(path: &Path) -> Result<Value> {
    let data = fs::read(path).at(path)?;
    serde_json::from_slice(&data)
        .map_err(|error| Fail::Other(format!("{}: {error}", path.display())))
}

/// Replaces a JSON file in one step. Its text is ASCII, as launch.py writes it.
pub fn write_json(path: &Path, value: &Value) -> Result<()> {
    #[cfg(test)]
    tests::fail_planned_write()?;
    let mut ascii = String::new();
    for letter in value.to_string().chars() {
        if letter.is_ascii() {
            ascii.push(letter);
        } else {
            for unit in letter.encode_utf16(&mut [0; 2]) {
                ascii.push_str(&format!("\\u{unit:04x}"));
            }
        }
    }
    let mut temp = TempFile::new(path.parent().unwrap_or(Path::new("/")), ".tmp", "")?;
    temp.file.write_all(ascii.as_bytes()).at(path)?;
    fs::rename(&temp.path, path).at(path)
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use serde_json::json;
    use std::cell::Cell;
    use std::os::unix::fs::symlink;

    thread_local! {
        /// Which of the next calls of write_json on this thread fails; 0 is none.
        pub static FAILING_WRITE: Cell<u32> = const { Cell::new(0) };
    }

    pub fn fail_planned_write() -> Result<()> {
        let left = FAILING_WRITE.get();
        FAILING_WRITE.set(left.saturating_sub(1));
        if left == 1 {
            return crate::fail::other("planned failure");
        }
        Ok(())
    }

    #[test]
    fn resolves_links_and_keeps_what_does_not_exist() {
        let temp = TempFolder::new(&resolve(&std::env::temp_dir()), "files-").unwrap();
        let root = &temp.0;
        fs::create_dir_all(root.join("real/inner")).unwrap();
        symlink("real/inner", root.join("link")).unwrap();
        symlink(root.join("gone/file"), root.join("dangling")).unwrap();
        symlink("loop", root.join("loop")).unwrap();
        assert_eq!(
            resolve(&root.join("link/../inner/new/x")),
            root.join("real/inner/new/x")
        );
        assert_eq!(resolve(&root.join("dangling")), root.join("gone/file"));
        resolve(&root.join("loop"));
        assert!(resolve_existing(&root.join("dangling")).is_err());
    }

    #[test]
    fn rebases_without_a_trailing_slash() {
        let (a, b) = (Path::new("/a/b"), Path::new("/x"));
        assert_eq!(rebase(a, a, b).unwrap().as_os_str(), "/x");
        assert_eq!(
            rebase(Path::new("/a/b/c/"), a, b).unwrap().as_os_str(),
            "/x/c"
        );
        assert_eq!(rebase(Path::new("/a/bc"), a, b), None);
    }

    #[test]
    fn json_keeps_its_order_and_is_ascii() {
        let temp = TempFolder::new(&std::env::temp_dir(), "json-").unwrap();
        let path = temp.0.join("config.json");
        let value = json!({"z": "деталь 😀", "a": [1, 2.5, null]});
        write_json(&path, &value).unwrap();
        let written = fs::read_to_string(&path).unwrap();
        assert!(written.is_ascii() && written.find("\"z\"") < written.find("\"a\""));
        assert_eq!(read_json(&path).unwrap(), value);
        assert_eq!(fs::read_dir(&temp.0).unwrap().count(), 1);
    }
}
