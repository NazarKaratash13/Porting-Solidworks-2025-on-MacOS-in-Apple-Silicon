//! Moving a folder of the installation to another place or disk, and going back.
use crate::fail::{other, problem, At, Fail, Result};
use crate::files::{
    clean, home, lexists, name, read_json, rebase, remove_tree, resolve, resolve_existing, text,
    walk, with_name, write_json, TempFolder,
};
use crate::locks::{idle_locks, lock_programs};
use crate::out::progress;
use crate::run::{spawn, wait};
use crate::space::free_bytes;
use crate::stop;
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::ffi::OsString;
use std::fs::{self, File};
use std::io::{BufRead, BufReader, Read};
use std::os::unix::fs::{symlink, MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::time::{Duration, Instant};
use unicode_normalization::UnicodeNormalization;

const MOVING: &str = "moving";
/// Folders left at their old place by `move --keep-old`: [{"from", "to", "id"}]
const MOVED: &str = "moved";
const MARGIN: u64 = 1 << 30;

/// Progress lines, four a second at most.
pub struct Progress {
    stage: &'static str,
    total: u64,
    told: Option<Instant>,
}

impl Progress {
    pub fn new(stage: &'static str, total: u64) -> Self {
        Progress {
            stage,
            total,
            told: None,
        }
    }

    pub fn tell(&mut self, done: u64) -> Result<()> {
        if self
            .told
            .is_none_or(|told| told.elapsed() > Duration::from_millis(250))
        {
            self.told = Some(Instant::now());
            progress(json!({"stage": self.stage, "bytes": done, "total": self.total}))?;
        }
        Ok(())
    }
}

/// The configuration with every path in `source` led to `target`.
fn rewritten(value: &Value, source: &Path, target: &Path) -> Value {
    match value {
        Value::Object(map) => map
            .iter()
            .map(|(key, item)| (key.clone(), rewritten(item, source, target)))
            .collect(),
        Value::Array(list) => list
            .iter()
            .map(|item| rewritten(item, source, target))
            .collect(),
        Value::String(path) if path.starts_with('/') => {
            let path = Path::new(path);
            let moved =
                rebase(path, source, target).or_else(|| rebase(&resolve(path), source, target));
            moved.map_or_else(|| value.clone(), |moved| text(&moved).into())
        }
        _ => value.clone(),
    }
}

/// Whether any path of a configuration lies in `folder`.
fn uses(value: &Value, folder: &Path) -> bool {
    match value {
        Value::Object(map) => map.values().any(|item| uses(item, folder)),
        Value::Array(list) => list.iter().any(|item| uses(item, folder)),
        Value::String(path) if path.starts_with('/') => {
            Path::new(path).starts_with(folder) || resolve(Path::new(path)).starts_with(folder)
        }
        _ => false,
    }
}

/// The bytes of a file from the disk itself, not from the cache a copy has just filled.
fn open_uncached(path: &Path) -> std::io::Result<File> {
    let file = File::open(path)?;
    #[cfg(target_os = "macos")]
    {
        use std::os::fd::AsRawFd;
        // SAFETY: a plain fcntl on a descriptor that is open here.
        if unsafe { libc::fcntl(file.as_raw_fd(), libc::F_NOCACHE, 1) } == -1 {
            return Err(std::io::Error::last_os_error());
        }
    }
    Ok(file)
}

fn fill(file: &mut File, buffer: &mut [u8]) -> std::io::Result<usize> {
    let mut have = 0;
    while have < buffer.len() {
        match file.read(&mut buffer[have..])? {
            0 => break,
            n => have += n,
        }
    }
    Ok(have)
}

fn same_contents(first: &Path, second: &Path, stopped: &AtomicBool) -> Result<bool> {
    let (mut a, mut b) = (
        open_uncached(first).at(first)?,
        open_uncached(second).at(second)?,
    );
    let (mut left, mut right) = (vec![0; 1 << 20], vec![0; 1 << 20]);
    while !stopped.load(Ordering::Relaxed) {
        let (n, m) = (
            fill(&mut a, &mut left).at(first)?,
            fill(&mut b, &mut right).at(second)?,
        );
        if left[..n] != right[..m] {
            return Ok(false);
        }
        if n == 0 {
            break;
        }
    }
    Ok(true)
}

#[derive(PartialEq)]
enum Kind {
    Link(PathBuf),
    File { mode: u32, size: u64 },
    Folder { mode: u32 },
}

/// What has to be the same in a copy, and the name each item has on its disk. Finder's .DS_Store files may
/// change at any time, and an HFS+ disk spells accented names its own way.
fn described(root: &Path) -> Result<HashMap<OsString, (PathBuf, Kind)>> {
    let mut items = HashMap::new();
    walk(root, &mut |path, state| {
        if name(path) == ".DS_Store" {
            return Ok(());
        }
        let key = match path.to_str() {
            Some(text) => text.nfc().collect::<String>().into(),
            None => path.as_os_str().to_os_string(),
        };
        let mode = state.mode() & 0o7777;
        let kind = if state.is_symlink() {
            Kind::Link(fs::read_link(root.join(path)).at(path)?)
        } else if state.is_file() {
            Kind::File {
                mode,
                size: state.len(),
            }
        } else if state.is_dir() {
            Kind::Folder { mode }
        } else {
            return Ok(()); // a socket or a pipe has no content: ditto leaves it out and Wine makes it again
        };
        items.insert(key, (path.to_path_buf(), kind));
        Ok(())
    })?;
    Ok(items)
}

/// Compares a finished copy with its source, file by file.
fn verify(source: &Path, target: &Path) -> Result<()> {
    let (items, copies) = (described(source)?, described(target)?);
    if items.len() != copies.len() {
        return problem("verify", "");
    }
    let (mut files, mut total) = (Vec::new(), 0);
    for (key, (path, kind)) in &items {
        match copies.get(key) {
            Some((copied, other)) if other == kind => {
                if let Kind::File { size, .. } = kind {
                    files.push((path, copied, *size));
                    total += size;
                }
            }
            _ => return problem("verify", text(path)),
        }
    }
    let (next, stopped) = (AtomicUsize::new(0), AtomicBool::new(false));
    let (sender, results) = mpsc::channel();
    std::thread::scope(|scope| {
        for _ in 0..4 {
            let sender = sender.clone();
            let (files, next, stopped) = (&files, &next, &stopped);
            scope.spawn(move || {
                while !stopped.load(Ordering::Relaxed) {
                    let index = next.fetch_add(1, Ordering::Relaxed);
                    let Some((path, copied, _)) = files.get(index) else {
                        break;
                    };
                    let same = same_contents(&source.join(path), &target.join(copied), stopped);
                    if sender.send((index, same)).is_err() {
                        break;
                    }
                }
            });
        }
        drop(sender);
        let (mut done, mut told) = (0, Progress::new("verify", total));
        let result = loop {
            match results.recv_timeout(Duration::from_millis(100)) {
                Ok((index, Ok(true))) => done += files[index].2,
                Ok((index, Ok(false))) => break problem("verify", text(files[index].0)),
                Ok((_, Err(error))) => break Err(error),
                Err(RecvTimeoutError::Disconnected) => break Ok(()),
                Err(RecvTimeoutError::Timeout) => {}
            }
            if let Err(error) = stop::check().and_then(|()| told.tell(done)) {
                break Err(error);
            }
        };
        stopped.store(true, Ordering::Relaxed);
        result
    })
}

/// The size in a line of `ditto -V`: "1234 bytes for ./file".
fn line_bytes(line: &str) -> u64 {
    let digits = |at: usize| {
        line[..at]
            .bytes()
            .rev()
            .take_while(u8::is_ascii_digit)
            .count()
    };
    let found = line
        .match_indices(" bytes")
        .map(|(at, _)| &line[at - digits(at)..at])
        .find(|part| !part.is_empty());
    found.and_then(|part| part.parse().ok()).unwrap_or(0)
}

/// ditto keeps links, permissions, extended attributes and signatures. Elsewhere (the tests on Linux) cp
/// takes its place.
fn copy_command(source: &Path, target: &Path) -> Command {
    let mut command = if cfg!(target_os = "macos") {
        let mut ditto = Command::new("/usr/bin/ditto");
        ditto.arg("-V");
        ditto
    } else {
        let mut cp = Command::new("cp");
        cp.arg("-a");
        cp
    };
    command
        .arg(source)
        .arg(target)
        .stdout(Stdio::null())
        .stderr(Stdio::piped());
    command
}

pub fn copy(source: &Path, target: &Path) -> Result<()> {
    let mut total = 0;
    walk(source, &mut |_, state| {
        total += if state.is_file() { state.len() } else { 0 };
        Ok(())
    })?;
    let mut child = spawn(&mut copy_command(source, target))?;
    let (sender, lines) = mpsc::channel();
    let errors = child.stderr.take();
    let reader = std::thread::spawn(move || {
        let Some(mut errors) = errors.map(BufReader::new) else {
            return;
        };
        let mut line = Vec::new();
        while errors.read_until(b'\n', &mut line).is_ok_and(|n| n > 0) {
            if sender
                .send(line_bytes(&String::from_utf8_lossy(&line)))
                .is_err()
            {
                break;
            }
            line.clear();
        }
    });
    let (mut done, mut told) = (0u64, Progress::new("copy", total));
    let result = loop {
        match lines.recv_timeout(Duration::from_millis(100)) {
            Ok(bytes) => done += bytes,
            Err(RecvTimeoutError::Disconnected) => break wait(&mut child, "The copy", None),
            Err(RecvTimeoutError::Timeout) => {}
        }
        if let Err(error) = stop::check().and_then(|()| told.tell(done.min(total))) {
            break Err(error);
        }
    };
    if result.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    drop(lines);
    let _ = reader.join();
    if result?.success() {
        return Ok(());
    }
    problem("copy", "")
}

/// Leads the absolute links that pointed into the moved folder to its new place.
pub fn relink(root: &Path, source: &Path, target: &Path) -> Result<()> {
    let mut links = Vec::new();
    walk(root, &mut |path, state| {
        if state.is_symlink() {
            links.push(root.join(path));
        }
        Ok(())
    })?;
    for path in links {
        let link = fs::read_link(&path).at(&path)?;
        if let Some(moved) = rebase(&link, source, target).filter(|_| link.is_absolute()) {
            fs::remove_file(&path).at(&path)?;
            symlink(moved, &path).at(&path)?;
        }
    }
    Ok(())
}

/// What a prefix needs of its disk: links, permissions, and private files.
fn probe(folder: &Path) -> std::io::Result<bool> {
    let temp = TempFolder::new(folder, ".solidworks-check-")?;
    let probe = temp.0.join("probe");
    fs::write(&probe, b"")?;
    fs::set_permissions(&probe, fs::Permissions::from_mode(0o700))?;
    symlink("probe", temp.0.join("link"))?;
    fs::hard_link(&probe, temp.0.join("hard"))?;
    Ok(fs::metadata(&probe)?.mode() & 0o7777 == 0o700)
}

fn check_destination(source: &Path, folder: &Path, target: &Path) -> Result<()> {
    if !folder.is_dir() {
        return problem("missing", text(folder));
    }
    if lexists(target) {
        return problem("exists", text(target));
    }
    if folder.starts_with(source) {
        return problem("inside", text(folder));
    }
    let library = home()?.join("Library");
    let synced = [
        library.join("Mobile Documents"),
        library.join("CloudStorage"),
    ];
    if folder.starts_with("/Applications") || synced.iter().any(|place| folder.starts_with(place)) {
        // launch.py refuses /Applications, and iCloud would take files away.
        return problem("place", text(folder));
    }
    match probe(folder) {
        Ok(true) => {}
        Ok(false) => return problem("disk", text(folder)),
        Err(error) => {
            let unsupported = [libc::ENOTSUP, libc::EPERM, libc::EINVAL];
            let known = error
                .raw_os_error()
                .is_some_and(|code| unsupported.contains(&code));
            return problem(if known { "disk" } else { "write" }, text(folder));
        }
    }
    if fs::metadata(source).at(source)?.dev() != fs::metadata(folder).at(folder)?.dev() {
        let mut needed = MARGIN;
        walk(source, &mut |_, state| {
            needed += state.blocks() * 512;
            Ok(())
        })?;
        if free_bytes(folder).at(folder)? < needed {
            return problem("space", needed.to_string());
        }
    }
    Ok(())
}

fn records(config: &Value) -> Vec<Value> {
    config[MOVED].as_array().cloned().unwrap_or_default()
}

fn without(config: &Value, key: &str) -> Value {
    let pairs = config
        .as_object()
        .into_iter()
        .flatten()
        .filter(|(name, _)| *name != key);
    Value::Object(
        pairs
            .map(|(name, value)| (name.clone(), value.clone()))
            .collect::<Map<_, _>>(),
    )
}

/// The configuration led from `source` to `target`; `kept` joins the old folders that remain.
fn redirected(config: &Value, source: &Path, target: &Path, kept: Option<Value>) -> Value {
    let mut old = records(config);
    for record in &mut old {
        // Only where a folder has gone to follows this move; its old place stays what it is.
        record["to"] = rewritten(&record["to"], source, target);
    }
    old.extend(kept);
    let mut changed = rewritten(&without(config, MOVED), source, target);
    if !old.is_empty() {
        changed[MOVED] = old.into();
    }
    changed
}

fn kept_folder(path: &Path, target: &Path) -> Result<Value> {
    let id = fs::metadata(path).at(path)?.ino();
    Ok(json!({"from": text(path), "to": text(target), "id": id}))
}

fn field(record: &Value, key: &str) -> Result<PathBuf> {
    let path = record[key].as_str().map(PathBuf::from);
    path.ok_or_else(|| Fail::Other(format!("The record of a move lacks {key:?}")))
}

fn configuration(path: &Path) -> Result<Value> {
    let config = read_json(path)?;
    if !config.is_object() {
        return other(format!("{} is not a configuration", path.display()));
    }
    Ok(config)
}

fn copy_into_place(source: &Path, folder: &Path, target: &Path) -> Result<()> {
    let partial = folder.join(format!(".{}.partial", name(target)));
    if partial.exists() {
        remove_tree(&partial, false)?; // of a move that was cut off
    }
    let result = (|| {
        copy(source, &partial)?;
        verify(source, &partial)?;
        relink(&partial, source, target)?;
        fs::rename(&partial, target).at(target)
    })();
    if result.is_err() {
        remove_tree(&partial, false)?;
    }
    result
}

/// Moves a folder of the installation and leads the launcher's configuration to it.
///
/// On the same disk it is renamed. To another disk it is copied and compared, and the old folder goes only
/// after the configuration names the new one; until then everything works from the old place. With
/// `keep_old` it does not go at all: `restore` returns to it, `discard` deletes it.
pub fn relocate(
    config_path: &Path,
    source: &Path,
    folder: &Path,
    new_name: Option<&str>,
    keep_old: bool,
) -> Result<Value> {
    let (source, folder) = (resolve_existing(source)?, resolve_existing(folder)?);
    let target = folder.join(new_name.map_or_else(|| name(&source), String::from));
    let config = configuration(config_path)?;
    let locks = lock_programs(&config)?;
    check_destination(&source, &folder, &target)?;
    let copied =
        fs::metadata(&source).at(&source)?.dev() != fs::metadata(&folder).at(&folder)?.dev();
    let kept = if copied && keep_old {
        Some(kept_folder(&source, &target)?)
    } else {
        None
    };
    let changed = redirected(&config, &source, &target, kept);
    let mut journal = config.clone();
    journal[MOVING] = json!({"from": text(&source), "to": text(&target)});
    write_json(config_path, &journal)?;
    let moved = (|| {
        if copied {
            copy_into_place(&source, &folder, &target)?;
        } else {
            fs::rename(&source, &target).at(&target)?;
            relink(&target, &source, &target)?;
        }
        write_json(config_path, &changed)
    })();
    if let Err(error) = moved {
        if source.exists() {
            remove_tree(&target, false)?; // the copy: there was nothing at that place
        } else if target.exists() {
            fs::rename(&target, &source).at(&source)?;
            relink(&source, &target, &source)?;
        }
        write_json(config_path, &config)?;
        return Err(error);
    }
    if source.exists() && !keep_old {
        // The move is complete: a cancel only leaves the rest of the old folder, which is reported.
        let _ = progress(json!({"stage": "clean"}));
        let _ = remove_tree(&source, true);
    }
    drop(locks);
    let left = source.exists().then(|| text(&source));
    Ok(json!({"finished": true, "path": text(&target), "left": left}))
}

/// The number of the record about the folder `old`, which a move has left behind.
fn kept_index(config: &Value, old: &Path) -> Result<usize> {
    let old = text(&clean(old));
    let index = records(config)
        .iter()
        .position(|record| record["from"] == old.as_str());
    index.map_or_else(|| problem("missing", old), Ok)
}

/// A real folder at `path`, and the one that was recorded, not another put there since.
fn present(path: &Path, id: &Value) -> bool {
    path.symlink_metadata()
        .is_ok_and(|state| state.is_dir() && (id.is_null() || *id == state.ino()))
}

/// The locks of a prefix that no configuration names any more. Other folders have none: a lock file inside
/// the Wine bundle would break its signature.
fn lock_left(config: &Value, folder: &Path) -> Result<Vec<File>> {
    if folder.join("system.reg").is_file() {
        return idle_locks(config, folder);
    }
    Ok(Vec::new())
}

/// Goes back to the folder a move has left at its old place. The copy stays and becomes the one left over.
pub fn restore(config_path: &Path, old: &Path) -> Result<Value> {
    let mut config = configuration(config_path)?;
    let index = kept_index(&config, old)?;
    let mut others = records(&config);
    let record = others.remove(index);
    let (source, target) = (field(&record, "from")?, field(&record, "to")?);
    if !present(&source, &record["id"]) {
        return problem("missing", text(&source));
    }
    let _locks = (lock_programs(&config)?, lock_left(&config, &source)?);
    config[MOVED] = others.into();
    // A copy on a disk that is not connected cannot be deleted from here: it is not kept track of.
    let copy = if present(&target, &Value::Null) {
        Some(kept_folder(&target, &source)?)
    } else {
        None
    };
    let left = copy.is_some().then(|| text(&target));
    write_json(config_path, &redirected(&config, &target, &source, copy))?;
    Ok(json!({"finished": true, "path": text(&source), "left": left}))
}

/// Deletes the folder a move has left at its old place, which the user has confirmed.
pub fn discard(config_path: &Path, old: &Path) -> Result<Value> {
    let config = configuration(config_path)?;
    let index = kept_index(&config, old)?;
    let mut others = records(&config);
    let record = others.remove(index);
    let (source, target) = (field(&record, "from")?, field(&record, "to")?);
    let mut rest = without(&config, MOVED);
    let mut locks = Vec::new();
    if present(&source, &record["id"]) {
        if !present(&target, &Value::Null) {
            return problem("missing", text(&target)); // the only copy at hand is the old one
        }
        let used = uses(&rest, &source) || others.iter().any(|item| uses(&item["to"], &source));
        if used || target.starts_with(&source) {
            return problem("inside", text(&source));
        }
        locks.extend(lock_programs(&config)?);
        locks.extend(lock_left(&config, &source)?);
        progress(json!({"stage": "clean"}))?;
        remove_tree(&source, true)?;
    }
    // Something else at that place is not ours to delete: only the record goes.
    let left = present(&source, &record["id"]);
    if !left {
        if !others.is_empty() {
            rest[MOVED] = others.into();
        }
        write_json(config_path, &rest)?;
    }
    Ok(json!({"finished": true, "path": text(&target), "left": left.then(|| text(&source))}))
}

/// Finishes a move that was interrupted between the folder and the configuration.
pub fn recover(config_path: &Path) -> Result<Value> {
    let config = configuration(config_path)?;
    let record = &config[MOVING];
    if !record.is_null() {
        let (source, target) = (field(record, "from")?, field(record, "to")?);
        let mut settled = without(&config, MOVING);
        if target.exists() && !source.exists() {
            relink(&target, &source, &target)?;
            settled = redirected(&settled, &source, &target, None);
        } else if target.exists() {
            // The compared copy was in place and only the configuration was missing.
            settled = redirected(
                &settled,
                &source,
                &target,
                Some(kept_folder(&source, &target)?),
            );
        } else {
            remove_tree(
                &with_name(&target, &format!(".{}.partial", name(&target))),
                false,
            )?;
        }
        write_json(config_path, &settled)?;
    }
    Ok(json!({"finished": true}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_sizes_ditto_reports() {
        assert_eq!(line_bytes("1234 bytes for ./a"), 1234);
        assert_eq!(line_bytes("copying file ./no bytes here ... 77 bytes"), 77);
        assert_eq!(line_bytes("copying file ./x ... "), 0);
    }

    #[test]
    fn a_copy_that_differs_is_found() {
        let temp = TempFolder::new(&resolve(&std::env::temp_dir()), "verify-").unwrap();
        let (source, target) = (temp.0.join("source"), temp.0.join("target"));
        fs::create_dir_all(source.join("lang")).unwrap();
        for index in 0..40 {
            fs::write(source.join(format!("lang/й{index}.txt")), vec![index; 5000]).unwrap();
        }
        symlink("lang", source.join("link")).unwrap();
        copy(&source, &target).unwrap();
        verify(&source, &target).unwrap();
        fs::write(target.join(".DS_Store"), "Finder").unwrap();
        verify(&source, &target).unwrap();
        // The same size, one other byte.
        let mut data = vec![7; 5000];
        data[4999] = 8;
        fs::write(target.join("lang/й7.txt"), data).unwrap();
        assert!(matches!(verify(&source, &target), Err(Fail::Problem(p)) if p.code == "verify"));
        fs::write(target.join("lang/й7.txt"), vec![7; 5000]).unwrap();
        verify(&source, &target).unwrap();
        fs::set_permissions(
            target.join("lang/й7.txt"),
            fs::Permissions::from_mode(0o755),
        )
        .unwrap();
        assert!(verify(&source, &target).is_err());
    }

    #[test]
    fn a_move_that_cannot_be_recorded_goes_back() {
        let temp = TempFolder::new(&resolve(&std::env::temp_dir()), "back-").unwrap();
        let (source, folder) = (temp.0.join("source"), temp.0.join("place"));
        fs::create_dir_all(source.join("drive_c")).unwrap();
        fs::create_dir(&folder).unwrap();
        symlink(source.join("drive_c"), source.join("link")).unwrap();
        let config_path = temp.0.join("config.json");
        let config = json!({"prefix": text(&source)});
        write_json(&config_path, &config).unwrap();
        // The journal is written; the configuration that names the new place is not.
        crate::files::tests::FAILING_WRITE.set(2);
        assert!(relocate(&config_path, &source, &folder, None, false).is_err());
        assert_eq!(crate::files::read_json(&config_path).unwrap(), config);
        assert_eq!(
            fs::read_link(source.join("link")).unwrap(),
            source.join("drive_c")
        );
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 0);
    }
}
