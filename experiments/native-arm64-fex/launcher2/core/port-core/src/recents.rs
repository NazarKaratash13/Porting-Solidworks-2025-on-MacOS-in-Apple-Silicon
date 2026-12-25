//! Recent documents: those opened through the launcher or Finder (`recents.json`, the 0.7.x format) merged
//! with the "Recent File List" each SOLIDWORKS keeps in the registry of its prefix (`user.reg`).

use crate::legacy::Program;
use crate::state::{self, Roots};
use crate::{catalog, CoreResult};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

/// Seconds between 1970-01-01 and 2001-01-01: recents.json stores Foundation reference dates.
const REFERENCE: f64 = 978_307_200.0;
pub const LIMIT: usize = 40;

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Store {
    #[serde(default)]
    pub opened: BTreeMap<String, f64>,
    #[serde(default)]
    pub hidden: BTreeMap<String, f64>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Entry {
    pub path: String,
    pub name: String,
    pub ext: String,
    pub product: String,
    pub kind: String,
    pub parent: String,
    /// When it was last opened, Unix seconds.
    pub opened: f64,
    pub exists: bool,
    pub size: Option<u64>,
    pub modified: Option<f64>,
    /// Changes whenever the file does (device, inode, times, size): preview caches key on it.
    pub revision: Option<String>,
}

fn read_store(path: &Path) -> Store {
    std::fs::read(path).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default()
}

/// The store this launcher writes, merged with 0.7.x's in a preview build (read only).
pub fn store(roots: &Roots) -> Store {
    let mut own = read_store(&roots.recents_file());
    if roots.preview {
        if let Some(legacy) = roots.legacy_file("recents.json") {
            let old = read_store(&legacy);
            for (k, v) in old.opened {
                let e = own.opened.entry(k).or_insert(v);
                *e = e.max(v);
            }
            for (k, v) in old.hidden {
                let e = own.hidden.entry(k).or_insert(v);
                *e = e.max(v);
            }
        }
    }
    own
}

fn save(roots: &Roots, store: &Store) -> CoreResult<()> {
    state::write_atomic(&roots.recents_file(), &serde_json::to_vec(store)?)
}

pub fn now_reference() -> f64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs_f64()).unwrap_or(0.0) - REFERENCE
}

pub fn record(roots: &Roots, paths: &[String]) -> CoreResult<()> {
    let mut s = read_store(&roots.recents_file());
    let now = now_reference();
    for p in paths {
        let real = std::fs::canonicalize(p).map(|p| p.to_string_lossy().to_string()).unwrap_or(p.clone());
        s.opened.insert(real.clone(), now);
        s.hidden.remove(&real);
    }
    let mut kept: Vec<(String, f64)> = s.opened.into_iter().collect();
    kept.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap());
    kept.truncate(4 * LIMIT);
    s.opened = kept.into_iter().collect();
    save(roots, &s)
}

pub fn hide(roots: &Roots, path: &str) -> CoreResult<()> {
    let mut s = read_store(&roots.recents_file());
    s.opened.remove(path);
    s.hidden.insert(path.to_string(), now_reference());
    save(roots, &s)
}

/// Leads the documents of a moved folder to its new place.
pub fn moved(roots: &Roots, from: &str, to: &str) -> CoreResult<()> {
    let old = read_store(&roots.recents_file());
    let follow = |paths: &BTreeMap<String, f64>| -> BTreeMap<String, f64> {
        paths.iter().map(|(path, at)| (crate::fsx::relocated(path, from, to).unwrap_or_else(|| path.clone()), *at)).collect()
    };
    let new = Store { opened: follow(&old.opened), hidden: follow(&old.hidden) };
    if new.opened == old.opened && new.hidden == old.hidden { Ok(()) } else { save(roots, &new) }
}

/// The documents to show, newest first.
pub fn list(roots: &Roots, programs: &[Program], drives: &BTreeMap<String, PathBuf>, limit: usize) -> Vec<Entry> {
    let s = store(roots);
    let mut dates = s.opened.clone();
    // Each SOLIDWORKS program contributes its registry list.
    for p in programs.iter().filter(|p| p.product == "solidworks") {
        let Some(prefix) = &p.prefix else { continue };
        let Ok(data) = std::fs::read(Path::new(prefix).join("user.reg")) else { continue };
        let (paths, changed) = solidworks_list(&data, p.year);
        let mut time = changed;
        for win in paths {
            let Some(mac) = mac_path(&win, Path::new(prefix), drives) else { continue };
            let key = mac.to_string_lossy().to_string();
            let own = s.opened.get(&key).copied();
            if own.is_some_and(|o| o > changed) {
                continue;
            }
            time = (time - 1.0).min(own.unwrap_or(f64::MAX));
            let e = dates.entry(key).or_insert(time);
            *e = e.max(time);
        }
    }
    let mut sorted: Vec<(String, f64)> = dates
        .into_iter()
        .filter(|(path, date)| s.hidden.get(path).map_or(true, |h| date > h))
        .collect();
    sorted.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap().then(a.0.cmp(&b.0)));

    let mut out = Vec::new();
    for (path, date) in sorted {
        let p = Path::new(&path);
        let ext = p.extension().map(|e| e.to_string_lossy().to_ascii_lowercase()).unwrap_or_default();
        let Some((product, doc)) = catalog::document_type(&ext) else { continue };
        let meta = std::fs::metadata(p).ok();
        out.push(Entry {
            name: p.file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_default(),
            parent: p.parent().map(|d| d.to_string_lossy().to_string()).unwrap_or_default(),
            product: product.id.clone(),
            kind: doc.kind.clone(),
            opened: date + REFERENCE,
            exists: meta.is_some(),
            size: meta.as_ref().map(|m| m.len()),
            modified: meta.as_ref().map(|m| m.mtime() as f64 + m.mtime_nsec() as f64 / 1e9),
            revision: meta.as_ref().map(|m| {
                format!("{} {} {}.{} {}.{} {}", m.dev(), m.ino(), m.mtime(), m.mtime_nsec(), m.ctime(), m.ctime_nsec(), m.len())
            }),
            ext,
            path,
        });
        if out.len() == limit {
            break;
        }
    }
    out
}

/// File1, File2… of "Recent File List" in Wine's user.reg, and the section's change time (reference date).
pub fn solidworks_list(data: &[u8], year: u32) -> (Vec<String>, f64) {
    let head = format!("[Software\\\\SolidWorks\\\\SOLIDWORKS {year}\\\\Recent File List]");
    let text = String::from_utf8_lossy(data);
    let Some(start) = text.find(&head) else { return (vec![], f64::MIN) };
    let section = &text[start + head.len()..];
    let mut files: BTreeMap<u32, String> = BTreeMap::new();
    let mut changed = f64::MIN;
    for line in section.lines().skip(1) {
        if line.starts_with('[') {
            break;
        }
        if let Some(hex) = line.strip_prefix("#time=") {
            if let Ok(ticks) = u64::from_str_radix(hex.trim(), 16) {
                changed = ticks as f64 / 1e7 - 11_644_473_600.0 - REFERENCE; // FILETIME → reference date
            }
            continue;
        }
        let Some((name, value)) = line.split_once("\"=\"") else { continue };
        let Some(n) = name.strip_prefix("\"File").and_then(|n| n.parse::<u32>().ok()) else { continue };
        let Some(value) = value.strip_suffix('"') else { continue };
        let path = unescape(value);
        if !path.is_empty() {
            files.insert(n, path);
        }
    }
    (files.into_values().collect(), changed)
}

/// Wine writes `\\`, `\"` and `\x` + up to four hex digits of a UTF-16 unit.
pub fn unescape(text: &str) -> String {
    let mut units: Vec<u16> = Vec::new();
    let chars: Vec<char> = text.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        i += 1;
        if c != '\\' || i >= chars.len() {
            let mut buf = [0u16; 2];
            units.extend_from_slice(c.encode_utf16(&mut buf));
            continue;
        }
        let next = chars[i];
        i += 1;
        if next == 'x' {
            let digits: String = chars[i..].iter().take(4).take_while(|c| c.is_ascii_hexdigit()).collect();
            i += digits.len();
            if let Ok(u) = u16::from_str_radix(&digits, 16) {
                units.push(u);
            }
        } else {
            let mut buf = [0u16; 2];
            units.extend_from_slice(next.encode_utf16(&mut buf));
        }
    }
    String::from_utf16_lossy(&units)
}

/// The Mac file of a Windows path: C: is in the prefix, the others are drives of the session.
pub fn mac_path(win: &str, prefix: &Path, drives: &BTreeMap<String, PathBuf>) -> Option<PathBuf> {
    let mut chars = win.chars();
    let letter = chars.next()?.to_ascii_uppercase().to_string();
    if !win.get(1..3).is_some_and(|s| s == ":\\") || win.len() <= 3 {
        return None;
    }
    let root = if letter == "C" { prefix.join("drive_c") } else { drives.get(&letter)?.clone() };
    let mut out = root;
    for part in win[3..].split('\\').filter(|p| !p.is_empty()) {
        out.push(part);
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn documents_follow_a_moved_folder() {
        let dir = std::env::temp_dir().join(format!("port-core-recents-moved-{}", std::process::id()));
        let roots = Roots { data: dir.clone(), legacy: None, logs: dir.join("logs"), preview: false, home: None };
        record(&roots, &["/old/docs/a.SLDPRT".into(), "/old/docs-b/c.SLDPRT".into()]).unwrap();
        hide(&roots, "/old/docs/b.SLDPRT").unwrap();
        moved(&roots, "/old/docs", "/new").unwrap();
        let s = store(&roots);
        assert_eq!(s.opened.keys().collect::<Vec<_>>(), ["/new/a.SLDPRT", "/old/docs-b/c.SLDPRT"]);
        assert_eq!(s.hidden.keys().collect::<Vec<_>>(), ["/new/b.SLDPRT"]);
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn registry_list() {
        let reg = "[Software\\\\SolidWorks\\\\SOLIDWORKS 2025\\\\Recent File List] 1734000000\n#time=1db4f6e2a3b4c5d\n\"File1\"=\"W:\\\\Projects\\\\Motor.SLDASM\"\n\"File2\"=\"C:\\\\FexFixtures\\\\\\x0432\\x0430\\x043b.SLDPRT\"\n\n[Other]\n";
        let (files, changed) = solidworks_list(reg.as_bytes(), 2025);
        assert_eq!(files, ["W:\\Projects\\Motor.SLDASM", "C:\\FexFixtures\\вал.SLDPRT"]);
        assert!(changed > 0.0);
        let mut drives = BTreeMap::new();
        drives.insert("W".to_string(), PathBuf::from("/Users/u/Documents/SOLIDWORKS ARM64"));
        assert_eq!(
            mac_path(&files[0], Path::new("/p"), &drives).unwrap(),
            PathBuf::from("/Users/u/Documents/SOLIDWORKS ARM64/Projects/Motor.SLDASM")
        );
        assert_eq!(mac_path(&files[1], Path::new("/p"), &drives).unwrap(), PathBuf::from("/p/drive_c/FexFixtures/вал.SLDPRT"));
        assert!(mac_path("Q:\\x.sldprt", Path::new("/p"), &drives).is_none());
    }
}
