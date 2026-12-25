//! File-system helpers that are slow in Swift: the size of a large folder (a Wine runtime has ~100 000 files).

use std::os::unix::fs::MetadataExt;
use std::path::Path;

/// Bytes the folder takes on disk (allocated blocks, as Finder counts), without following links.
/// Scans subfolders on several threads.
pub fn disk_usage(path: &Path) -> u64 {
    let Ok(meta) = std::fs::symlink_metadata(path) else { return 0 };
    if !meta.is_dir() {
        return meta.blocks() * 512;
    }
    let top: Vec<_> = match std::fs::read_dir(path) {
        Ok(e) => e.filter_map(|e| e.ok()).map(|e| e.path()).collect(),
        Err(_) => return 0,
    };
    let threads = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4).min(8);
    let chunk = top.len().div_ceil(threads).max(1);
    std::thread::scope(|s| {
        let handles: Vec<_> = top.chunks(chunk).map(|part| s.spawn(move || part.iter().map(|p| walk(p)).sum::<u64>())).collect();
        meta.blocks() * 512 + handles.into_iter().map(|h| h.join().unwrap_or(0)).sum::<u64>()
    })
}

fn walk(path: &Path) -> u64 {
    let Ok(meta) = std::fs::symlink_metadata(path) else { return 0 };
    let mut total = meta.blocks() * 512;
    if meta.is_dir() {
        if let Ok(entries) = std::fs::read_dir(path) {
            for e in entries.flatten() {
                total += walk(&e.path());
            }
        }
    }
    total
}

/// Writes `value` as pretty JSON, atomically.
/// `path` led from the folder `from` to `to`; None when it does not lie in `from`.
pub fn relocated(path: &str, from: &str, to: &str) -> Option<String> {
    let inside = Path::new(path).strip_prefix(from).ok()?;
    // Joining nothing would leave a slash at the end.
    let new = if inside.as_os_str().is_empty() { Path::new(to).to_path_buf() } else { Path::new(to).join(inside) };
    Some(new.to_string_lossy().to_string())
}

pub fn write_atomic_json<T: serde::Serialize>(path: &Path, value: &T) -> crate::CoreResult<()> {
    crate::state::write_atomic(path, &serde_json::to_vec_pretty(value)?)
}

#[cfg(test)]
mod tests {
    #[test]
    fn counts_files() {
        let dir = std::env::temp_dir().join(format!("port-fsx-{}", std::process::id()));
        std::fs::create_dir_all(dir.join("a/b")).unwrap();
        std::fs::write(dir.join("a/b/f"), vec![1u8; 100_000]).unwrap();
        assert!(super::disk_usage(&dir) >= 100_000);
        std::fs::remove_dir_all(dir).ok();
    }
}
