//! Quick start: native images (ngen) of the .NET parts of an installed SOLIDWORKS.
//!
//! A .NET assembly without a native image is compiled each time the program loads it, and FEX then
//! translates the fresh machine code as well. Microsoft's own ngen.exe of the prefix's .NET Framework
//! compiles it once and keeps the result in the prefix's image cache. No file of SOLIDWORKS is changed, and
//! .NET itself ignores an image that no longer fits its assembly (after an update of SOLIDWORKS).
use crate::fail::{problem, At, Fail, Result};
use crate::files::{list, list_readable, name, resolve_existing, text, write_json};
use crate::locks::idle_locks;
use crate::out::progress;
use crate::pe::compilable;
use crate::product::Product;
use crate::run::{code, spawn, wait};
use crate::space::free_bytes;
use crate::toolbox::owner;
use crate::wine::{guest_path, Setup, Wine};
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::os::unix::fs::MetadataExt;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;

const FRAMEWORK: &str = "drive_c/windows/Microsoft.NET/Framework64/v4.0.30319";
const IMAGES: &str = "drive_c/windows/assembly/NativeImages_v4.0.30319_64";
/// In the prefix: what `prepare` has compiled and what it could not.
const PREPARED: &str = ".port-native-images.json";
/// Native images take a few hundred megabytes.
const SPACE: u64 = 2 << 30;
const COMPILE_TIMEOUT: Duration = Duration::from_secs(600);
/// ngen's workers can stay behind and keep Wine running.
const WORKER: &str = "mscorsvw.exe";
const WORKER_TIMEOUT: Duration = Duration::from_secs(60);

fn stem(path: &Path) -> String {
    path.file_stem()
        .map(|stem| stem.to_string_lossy().to_lowercase())
        .unwrap_or_default()
}

/// The lower-case names of the assemblies with a native image.
fn compiled(prefix: &Path) -> HashSet<String> {
    let folders = list_readable(&prefix.join(IMAGES))
        .into_iter()
        .flat_map(|folder| list_readable(&folder));
    let files = folders.flat_map(|folder| list_readable(&folder));
    files
        .filter_map(|path| name(&path).strip_suffix(".ni.dll").map(str::to_lowercase))
        .collect()
}

/// The assemblies beside the program that have no native image, by name.
fn missing(prefix: &Path, folder: &Path) -> Result<Vec<PathBuf>> {
    let done = compiled(prefix);
    let wanted = |path: &PathBuf| {
        let name = name(path).to_lowercase();
        name.ends_with(".dll")
            && !name.ends_with(".resources.dll")
            && !done.contains(&stem(path))
            && path.is_file()
            && compilable(path).unwrap_or(false)
    };
    Ok(list(folder)?.into_iter().filter(wanted).collect())
}

/// The size and date of an assembly, by which a changed one is told.
fn mark(path: &Path) -> Result<Value> {
    let state = fs::metadata(path).at(path)?;
    Ok(json!([
        state.size(),
        state.mtime() * 1_000_000_000 + state.mtime_nsec()
    ]))
}

/// What earlier runs did: the names of the assemblies they compiled, and the marks of those that ngen could
/// not compile, which are not tried again until they change.
#[derive(Default)]
struct Prepared {
    added: Vec<String>,
    refused: Map<String, Value>,
}

impl Prepared {
    fn read(prefix: &Path) -> Self {
        let data: Value = fs::read(prefix.join(PREPARED))
            .ok()
            .and_then(|data| serde_json::from_slice(&data).ok())
            .unwrap_or_default();
        let (Some(added), Some(refused)) = (data["added"].as_array(), data["refused"].as_object())
        else {
            return Self::default();
        };
        let plain = |item: &&str| {
            Path::new(item)
                .file_name()
                .is_some_and(|name| name == *item)
        };
        Prepared {
            added: added
                .iter()
                .filter_map(Value::as_str)
                .filter(plain)
                .map(String::from)
                .collect(),
            refused: refused
                .iter()
                .filter(|(_, mark)| mark.is_array())
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect(),
        }
    }

    fn write(&self, prefix: &Path, more: &[PathBuf]) -> Result<()> {
        let added: Vec<_> = self
            .added
            .iter()
            .cloned()
            .chain(more.iter().map(|path| name(path)))
            .collect();
        write_json(
            &prefix.join(PREPARED),
            &json!({"added": added, "refused": self.refused}),
        )
    }

    fn todo(&self, prefix: &Path, folder: &Path) -> Result<Vec<PathBuf>> {
        let mut work = missing(prefix, folder)?;
        work.retain(|path| match self.refused.get(&name(path)) {
            Some(refused) => mark(path).is_ok_and(|mark| mark != *refused),
            None => true,
        });
        Ok(work)
    }
}

/// Runs ngen for one assembly: (process group, status). A cancel takes effect after it: ngen is not stopped
/// halfway, and Wine's server is never killed, which could lose what it has not written yet.
fn ngen(
    session: &Wine,
    tool: &str,
    action: &str,
    assembly: &Path,
    guest: &str,
) -> Result<(u32, i32)> {
    let mut command = session.command(&session.wine)?;
    command
        .args([tool, action, guest, "/nologo"])
        .stdin(Stdio::null())
        .process_group(0);
    command.current_dir(assembly.parent().unwrap_or(&session.prefix));
    let mut child = spawn(&mut command)?;
    match wait(&mut child, "ngen", Some(COMPILE_TIMEOUT)) {
        Err(Fail::Cancelled) => {
            wait(&mut child, "ngen", Some(COMPILE_TIMEOUT))?;
            Err(Fail::Cancelled)
        }
        ended => Ok((child.id(), code(ended?))),
    }
}

/// Asks the workers (mscorsvw.exe) that have outlived their ngen to quit; only those of the given process
/// groups.
fn end_workers(groups: &HashSet<u32>) -> Result<()> {
    let listing = Command::new("/bin/ps")
        .args(["-axo", "pid=,pgid=,command="])
        .stderr(Stdio::null())
        .output()?;
    for line in String::from_utf8_lossy(&listing.stdout).lines() {
        let mut parts = line.trim_start().splitn(2, char::is_whitespace);
        let pid = parts.next().and_then(|pid| pid.parse::<libc::pid_t>().ok());
        let mut parts = parts
            .next()
            .unwrap_or_default()
            .trim_start()
            .splitn(2, char::is_whitespace);
        let group = parts.next().and_then(|group| group.parse().ok());
        let command = parts.next().unwrap_or_default();
        let (Some(pid), Some(group)) = (pid, group) else {
            continue;
        };
        if pid > 1 && groups.contains(&group) && command.to_lowercase().contains(WORKER) {
            eprintln!("stopping {command} ({pid})");
            // SAFETY: a plain kill(2); the process may already have gone.
            unsafe { libc::kill(pid, libc::SIGTERM) };
        }
    }
    Ok(())
}

fn finish_wine(session: &Wine, groups: &HashSet<u32>) -> Result<()> {
    match session.wait(Some(WORKER_TIMEOUT)) {
        Err(Fail::Timeout(_)) => {
            end_workers(groups)?;
            session.wait(Some(WORKER_TIMEOUT))
        }
        ended => ended,
    }
}

#[derive(Clone, Copy, PartialEq)]
pub enum Way {
    Compile,
    /// Only counts what is left to compile.
    Plan,
    /// Removes the images an earlier run has added.
    Undo,
}

/// Compiles the .NET parts of SOLIDWORKS that have no native image yet.
pub fn prepare(setup: &Setup, prefix: &Path, way: Way) -> Result<Value> {
    let prefix = resolve_existing(prefix)?;
    let program = prefix.join(Product::new(&owner(setup.cfg, &prefix))?.program);
    let folder = program.parent().unwrap_or(&prefix);
    let tool = prefix.join(FRAMEWORK).join("ngen.exe");
    if !tool.is_file() {
        return problem("dotnet", text(&prefix.join(FRAMEWORK)));
    }
    if way == Way::Plan {
        let prepared = Prepared::read(&prefix);
        let count = prepared.todo(&prefix, folder)?.len();
        return Ok(json!({"finished": true, "count": count, "added": prepared.added.len()}));
    }
    let undo = way == Way::Undo;
    let _locks = idle_locks(setup.cfg, &prefix)?;
    let mut prepared = Prepared::read(&prefix);
    let work = if undo {
        prepared
            .added
            .iter()
            .map(|name| folder.join(name))
            .collect()
    } else {
        prepared.todo(&prefix, folder)?
    };
    if work.is_empty() {
        return Ok(json!({"finished": true, "count": 0, "failed": 0}));
    }
    if !undo && free_bytes(&prefix).at(&prefix)? < SPACE {
        return problem("space", SPACE.to_string());
    }
    let total = work.len();
    progress(json!({"stage": "compile", "bytes": 0, "total": total}))?;
    let session = Wine::new(setup, &prefix, None, None)?;
    if !undo {
        // Recorded first, so that `undo` also finds an image whose compilation was cut off.
        prepared.write(&prefix, &work)?;
    }
    let drive_c = prefix.join("drive_c");
    let (mut groups, mut statuses) = (HashSet::new(), HashMap::new());
    let compile: Result<()> = (|| {
        let tool = guest_path("C:", &drive_c, &tool)?;
        for (index, assembly) in work.iter().enumerate() {
            let guest = guest_path("C:", &drive_c, assembly)?;
            let action = if undo { "uninstall" } else { "install" };
            let (group, status) = ngen(&session, &tool, action, assembly, &guest)?;
            groups.insert(group);
            statuses.insert(assembly, status);
            progress(json!({"stage": "compile", "bytes": index + 1, "total": total}))?;
        }
        Ok(())
    })();
    let ended = finish_wine(&session, &groups);
    // Judged at the end: an image stays as long as another one needs it.
    let images = compiled(&prefix);
    let (left, done): (Vec<_>, Vec<_>) = work
        .iter()
        .partition(|path| images.contains(&stem(path)) == undo);
    if undo {
        prepared = Prepared {
            added: left.iter().map(|path| name(path)).collect(),
            ..Default::default()
        };
    } else {
        prepared.added.extend(done.iter().map(|path| name(path)));
        for path in left
            .iter()
            .filter(|path| statuses.get(*path).is_some_and(|status| *status != 0))
        {
            prepared.refused.insert(name(path), mark(path)?);
        }
    }
    prepared.write(&prefix, &[])?;
    for path in &left {
        eprintln!("ngen {}: status {:?}", name(path), statuses.get(path));
    }
    ended?;
    compile?;
    if !undo && prepared.added.is_empty() {
        return problem("failed", format!("ngen: {}", left.len()));
    }
    Ok(json!({"finished": true, "count": done.len(), "failed": left.len()}))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::process::ExitStatusExt;

    #[test]
    fn ends_only_its_own_leftover_workers() {
        let worker = || {
            let mut command = Command::new("/bin/sh");
            command
                .args(["-c", "sleep 60; : mscorsvw.exe"])
                .process_group(0)
                .spawn()
                .unwrap()
        };
        let (mut own, mut other) = (worker(), worker());
        end_workers(&HashSet::from([own.id()])).unwrap();
        let ended =
            wait(&mut own, "worker", Some(Duration::from_secs(10))).map(|status| status.signal());
        let spared = other.try_wait().unwrap().is_none();
        for child in [&own, &other] {
            // SAFETY: the process groups that this test has made.
            unsafe { libc::kill(-(child.id() as libc::pid_t), libc::SIGKILL) };
        }
        other.wait().unwrap();
        assert_eq!(ended.unwrap(), Some(libc::SIGTERM));
        assert!(spared);
    }
}
