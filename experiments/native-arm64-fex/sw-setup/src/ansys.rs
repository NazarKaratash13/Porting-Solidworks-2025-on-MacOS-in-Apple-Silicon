//! Prepares official ANSYS ZIP media (Student and other editions) for the launcher's native runner.
use crate::fail::{other, At, Fail, Result};
use crate::files::{resolve_existing, TempFolder};
use crate::run::{code, run, spawn, wait};
use crate::space::free_bytes;
use crate::wine::is_locale;
use crate::zip::{Archive, Entry};
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashSet};
use std::fs::{self, OpenOptions, TryLockError};
use std::io::Read;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;
use unicode_normalization::UnicodeNormalization;

const GB: u64 = 1_000_000_000;
const INSTALL_RESERVE: u64 = 60 * GB;
/// Wine prefix plus temporary files created by setup.exe.
const PROBE_RESERVE: u64 = 4 * GB;
const BOOTSTRAP: [&str; 3] = ["instcore", "manifest", "util"];
/// Any ANSYS kit (Student, Academic Research, Discovery …) has these: the setup, the bootstrap archives, a
/// manifest naming its products, and at least one product archive. The rest depends on the edition.
const REQUIRED: [&str; 3] = ["instcore/relinfo.xml", "instcore/winx64.7z", "setup.exe"];

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Action {
    Status,
    Inspect,
    Probe,
    Install,
    Run,
}

impl Action {
    pub fn parse(text: &str) -> Option<Self> {
        Some(match text {
            "status" => Action::Status,
            "inspect" => Action::Inspect,
            "probe" => Action::Probe,
            "install" => Action::Install,
            "run" => Action::Run,
            _ => return None,
        })
    }
}

pub struct Request<'a> {
    pub action: Action,
    pub root: &'a Path,
    pub runner: &'a Path,
    pub runtime: Option<&'a str>,
    pub archive: Option<&'a Path>,
    pub locale: Option<&'a str>,
    /// How much the ANSYS folders may take together; 0 for the whole disk.
    pub limit: u64,
    pub budget_roots: Vec<PathBuf>,
}

/// The files of the kit. An archive with a name that leads outside, stands twice, or is not a plain file is
/// refused as a whole.
fn members(archive: &Archive) -> Result<Vec<&Entry>> {
    let (mut seen, mut members, mut files) = (HashSet::new(), Vec::new(), BTreeSet::new());
    for item in &archive.entries {
        let name = &item.name;
        let path = name.strip_suffix('/').unwrap_or(name);
        let kind = (item.attributes >> 16) & 0o170000;
        let expected = if item.is_dir() { 0o040000 } else { 0o100000 };
        if path.split('/').any(|part| matches!(part, "" | "." | ".."))
            || name.contains(['\\', ':', '\0'])
            || (kind != 0 && kind != expected)
            || item.flags & 1 != 0
        {
            return other(format!("Unsupported ZIP entry: {name:?}"));
        }
        let key = path.nfc().collect::<String>().to_lowercase();
        if !seen.insert(key) {
            return other(format!("Duplicate ZIP entry: {name:?}"));
        }
        if !item.is_dir() {
            files.insert(path.to_lowercase());
            members.push(item);
        }
    }
    for item in &members {
        let lower = item.name.to_lowercase();
        if lower
            .match_indices('/')
            .any(|(at, _)| files.contains(&lower[..at]))
        {
            return other(format!(
                "A file shadows a directory in the archive: {}",
                item.name
            ));
        }
    }
    let absent: Vec<_> = REQUIRED
        .into_iter()
        .filter(|name| !files.contains(*name))
        .collect();
    if !absent.is_empty() {
        return other(format!(
            "Incomplete ANSYS archive. Missing: {}",
            absent.join(", ")
        ));
    }
    if !files
        .iter()
        .any(|file| file.starts_with("manifest/winx64/") && file.ends_with(".xml"))
    {
        return other("Incomplete ANSYS archive. Missing: manifest/winx64/*.xml");
    }
    let product = |file: &String| {
        file.ends_with("/winx64.7z")
            && !BOOTSTRAP.contains(&file.split('/').next().unwrap_or_default())
    };
    if !files.iter().any(product) {
        return other("Incomplete ANSYS archive. It has no product archives (winx64.7z).");
    }
    Ok(members)
}

/// What the vendor's setup needs to show its first pages, without the products.
fn bootstrap<'a>(members: &[&'a Entry]) -> Vec<&'a Entry> {
    let wanted = |item: &&&Entry| {
        item.name
            .split_once('/')
            .is_none_or(|(top, _)| BOOTSTRAP.contains(&top))
    };
    members.iter().filter(wanted).copied().collect()
}

fn copy_media(archive: &Archive, members: &[&Entry], target: &Path) -> Result<()> {
    for item in members {
        let path = target.join(&item.name);
        let folder = path.parent().unwrap_or(target);
        fs::create_dir_all(folder).at(folder)?;
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
            .at(&path)?;
        archive.unpack(item, &mut file)?;
    }
    Ok(())
}

/// Bytes that may still be used: what the disk has, within the budget of the ANSYS folders.
fn available(request: &Request) -> Result<u64> {
    let free = free_bytes(request.root).at(request.root)?;
    if request.limit == 0 {
        return Ok(free);
    }
    let mut folders = BTreeSet::from([resolve_existing(request.root)?]);
    for root in &request.budget_roots {
        folders.insert(resolve_existing(root)?);
    }
    let inner = |folder: &Path| {
        folders
            .iter()
            .any(|other| other != folder && folder.starts_with(other))
    };
    let mut du = Command::new("/usr/bin/du");
    du.arg("-sk")
        .args(folders.iter().filter(|folder| !inner(folder)))
        .stdout(Stdio::piped());
    let mut child = spawn(&mut du)?;
    let ended = wait(&mut child, "du", Some(Duration::from_secs(55)));
    if ended.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    if !ended?.success() {
        return runner_failed();
    }
    let mut listing = String::new();
    child
        .stdout
        .take()
        .map(|mut out| out.read_to_string(&mut listing))
        .transpose()?;
    let mut used = 0;
    for line in listing.lines() {
        let size = line
            .split('\t')
            .next()
            .and_then(|size| size.trim().parse::<u64>().ok());
        used += size.ok_or_else(|| Fail::Other(format!("Unexpected answer of du: {line}")))? * 1024;
    }
    Ok(free.min(request.limit.saturating_sub(used)))
}

fn runner_failed<T>() -> Result<T> {
    other("ANSYS or Wine ended with an error. See the session log.")
}

struct Runner<'a> {
    program: PathBuf,
    runtime: &'a str,
    log: PathBuf,
    locale: Option<&'a str>,
}

impl Runner<'_> {
    fn run(&self, action: &str, lab: &Path, media: &Path, room: u64) -> Result<()> {
        let mut command = Command::new(&self.program);
        command
            .arg(action)
            .arg(lab)
            .arg(self.runtime)
            .arg(media)
            .arg(room.to_string())
            .arg(&self.log);
        if let Some(locale) = self.locale {
            command
                .env("LANG", format!("{locale}.UTF-8"))
                .env("LC_ALL", format!("{locale}.UTF-8"));
        }
        if code(run(&mut command, None)?) != 0 {
            return runner_failed();
        }
        Ok(())
    }
}

pub fn perform(request: &Request) -> Result<Value> {
    if let Some(locale) = request.locale.filter(|locale| !is_locale(locale)) {
        return other(format!("Unsupported locale: {locale:?}"));
    }
    let root = request.root;
    fs::create_dir_all(root).at(root)?;
    if root.is_symlink() {
        return other("ANSYS requires a dedicated local directory.");
    }
    let program = resolve_existing(request.runner)?;
    let student = root.join("student");
    if request.action == Action::Status {
        let answer = Command::new(&program)
            .arg("status")
            .arg(&student)
            .output()
            .at(&program)?;
        if !answer.status.success() {
            return runner_failed();
        }
        return Ok(json!({"installed": answer.stdout.trim_ascii() == b"1"}));
    }
    let lock = root.join(".operation.lock");
    let mut options = OpenOptions::new();
    options
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW);
    let held = options.open(&lock).at(&lock)?;
    match held.try_lock() {
        Ok(()) => {}
        Err(TryLockError::WouldBlock) => return other("An ANSYS operation is already running."),
        Err(TryLockError::Error(error)) => return Err(error).at(&lock),
    }
    let runner = Runner {
        program,
        runtime: request.runtime.unwrap_or_default(),
        log: root.join("session.log"),
        locale: request.locale,
    };
    if request.action == Action::Run {
        runner.run("run", &student, Path::new(""), 0)?;
        return Ok(json!({}));
    }
    let archive = Archive::open(request.archive.unwrap_or(Path::new("")))?;
    let all = members(&archive)?;
    let size = |members: &[&Entry]| members.iter().map(|item| item.size).sum::<u64>();
    let first = bootstrap(&all);
    let (full, part) = (size(&all) + INSTALL_RESERVE, size(&first) + PROBE_RESERVE);
    let mut room = available(request)?;
    if request.action == Action::Inspect {
        return Ok(json!({"available": room, "required": full, "probeRequired": part}));
    }
    let probe = request.action == Action::Probe;
    if room < if probe { part } else { full } {
        return other("Not enough space within the current storage budget.");
    }
    let media = TempFolder::new(root, "setup-media-").at(root)?;
    copy_media(&archive, if probe { &first } else { &all }, &media.0)?;
    if !probe {
        // Another operation may have used disk space while the ZIP was being extracted.
        room = available(request)?;
        if room < INSTALL_RESERVE {
            return other("Not enough space for ANSYS after extracting the ZIP.");
        }
    }
    // Keep the source if native shutdown reports a failure. A child process may still need it.
    let media = media.keep();
    let (action, lab) = if probe {
        ("probe", root.join("wizard"))
    } else {
        ("install", student)
    };
    runner.run(action, &lab, &media, room)?;
    fs::remove_dir_all(&media).at(&media)?;
    Ok(json!({}))
}
