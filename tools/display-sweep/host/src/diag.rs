//! What is kept of a crash or a hang, before Wine is stopped: the processes, a stack sample of
//! SOLIDWORKS, pictures of its windows, the last events, its journal, new dump files and the ends
//! of the logs. Everything goes into diag/NN-KIND/ of the run folder and stays on this Mac.

use std::fs;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::time::SystemTime;

/// The last `limit` bytes of a file.
pub fn tail(path: &Path, limit: u64) -> Option<Vec<u8>> {
    let mut file = fs::File::open(path).ok()?;
    let length = file.metadata().ok()?.len();
    file.seek(SeekFrom::Start(length.saturating_sub(limit))).ok()?;
    let mut out = Vec::new();
    file.take(limit).read_to_end(&mut out).ok()?;
    Some(out)
}

/// Files under `root` (at most `depth` folders down) that `wanted` accepts and that changed
/// after `since`; the newest first, at most `limit`.
pub fn recent(root: &Path, depth: u32, since: SystemTime, limit: usize, wanted: &dyn Fn(&str) -> bool) -> Vec<PathBuf> {
    fn walk(dir: &Path, depth: u32, since: SystemTime, wanted: &dyn Fn(&str) -> bool, out: &mut Vec<(SystemTime, PathBuf)>) {
        let Ok(entries) = fs::read_dir(dir) else { return };
        for entry in entries.flatten() {
            // A link (My Documents in a Wine prefix points at the Mac's own folders) is not followed.
            let Ok(kind) = entry.file_type() else { continue };
            if kind.is_dir() && depth > 0 {
                walk(&entry.path(), depth - 1, since, wanted, out);
            } else if kind.is_file() && wanted(&entry.file_name().to_string_lossy().to_ascii_lowercase()) {
                if let Some(changed) = entry.metadata().ok().and_then(|m| m.modified().ok()).filter(|t| *t >= since) {
                    out.push((changed, entry.path()));
                }
            }
        }
    }
    let mut out = Vec::new();
    walk(root, depth, since, wanted, &mut out);
    out.sort_by(|a, b| b.0.cmp(&a.0));
    out.into_iter().take(limit).map(|(_, p)| p).collect()
}

/// Copy the files of a crash: journal (the last commands SOLIDWORKS logged), dumps and logs.
pub fn collect_files(into: &Path, prefix: &Path, logs: &Path, run: &Path, since: SystemTime) {
    const MB: u64 = 1024 * 1024;
    let keep = |from: &Path, name: String, limit: u64| {
        if let Some(bytes) = tail(from, limit) {
            let _ = fs::write(into.join(name), bytes);
        }
    };
    let users = prefix.join("drive_c/users");
    for (i, journal) in recent(&users, 7, since, 2, &|n| n == "swxjrnl.swj").iter().enumerate() {
        keep(journal, format!("journal-{i}.swj"), 2 * MB);
    }
    for (i, dump) in recent(&users, 7, since, 3, &|n| n.ends_with(".dmp")).iter().enumerate() {
        if fs::metadata(dump).is_ok_and(|m| m.len() <= 64 * MB) {
            let _ = fs::copy(dump, into.join(format!("dump-{i}.dmp")));
        }
    }
    for log in recent(logs, 1, since, 4, &|n| n.ends_with(".log") || n.ends_with(".txt")) {
        if let Some(name) = log.file_name() {
            keep(&log, format!("log-{}", name.to_string_lossy()), MB);
        }
    }
    keep(&run.join("events.jsonl"), "events-tail.jsonl".into(), 64 * 1024);
    keep(&run.join("guest-stderr.log"), "guest-stderr-tail.log".into(), 64 * 1024);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_crash_keeps_the_journal_new_dumps_and_log_ends() {
        let root = std::env::temp_dir().join(format!("sweep-diag-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let journal = root.join("prefix/drive_c/users/me/AppData/Roaming/SOLIDWORKS/SOLIDWORKS 2025");
        let logs = root.join("logs");
        for d in [&journal, &logs, &root.join("run"), &root.join("out")] {
            fs::create_dir_all(d).unwrap();
        }
        fs::write(journal.join("swxJRNL.swj"), "last command").unwrap();
        fs::write(journal.join("old.txt"), "x").unwrap();
        fs::write(logs.join("launch.log"), "a".repeat(2_000_000)).unwrap();
        fs::write(root.join("run/events.jsonl"), "{}\n").unwrap();
        collect_files(&root.join("out"), &root.join("prefix"), &logs, &root.join("run"), SystemTime::UNIX_EPOCH);
        assert_eq!(fs::read_to_string(root.join("out/journal-0.swj")).unwrap(), "last command");
        assert_eq!(fs::metadata(root.join("out/log-launch.log")).unwrap().len(), 1024 * 1024);
        assert!(root.join("out/events-tail.jsonl").is_file() && !root.join("out/dump-0.dmp").exists());
        // Nothing older than the run is taken.
        let future = SystemTime::now() + std::time::Duration::from_secs(3600);
        assert!(recent(&root.join("prefix"), 8, future, 5, &|_| true).is_empty());
        let _ = fs::remove_dir_all(&root);
    }
}
