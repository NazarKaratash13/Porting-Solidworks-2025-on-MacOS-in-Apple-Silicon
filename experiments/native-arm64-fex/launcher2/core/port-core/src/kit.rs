//! Installation kits: a folder (or a mounted ISO) with a vendor installer. The launcher recognises the
//! product and version before anything is copied, so the wizard can say "complete" or name what is missing.

use crate::catalog::{self, Product};
use crate::{CoreError, CoreResult};
use serde::Serialize;
use std::path::{Path, PathBuf};

#[derive(Debug, Serialize, PartialEq)]
pub struct KitReport {
    pub path: String,
    pub product: Option<String>,
    pub year: Option<u32>,
    /// "SP5" when the folder says so.
    pub edition: Option<String>,
    /// The installer to start, relative to `path`.
    pub setup: Option<String>,
    pub required_bytes: u64,
    /// "complete", "no_setup", "unknown_product", "not_found".
    pub status: String,
}

fn find_case_insensitive(dir: &Path, relative: &str) -> Option<PathBuf> {
    let mut current = dir.to_path_buf();
    for part in relative.split('/') {
        let entry = std::fs::read_dir(&current).ok()?.filter_map(|e| e.ok()).find(|e| e.file_name().to_string_lossy().eq_ignore_ascii_case(part))?;
        current = entry.path();
    }
    Some(current)
}

/// Year and service pack from names like "SOLIDWORKS 2025 SP05", "SW2025_SP5.0", "swdvd2025sp5".
pub fn parse_version(name: &str) -> (Option<u32>, Option<String>) {
    let lower = name.to_ascii_lowercase();
    let bytes = lower.as_bytes();
    let mut year = None;
    for i in 0..bytes.len().saturating_sub(3) {
        if bytes[i..i + 4].iter().all(u8::is_ascii_digit) {
            let y: u32 = lower[i..i + 4].parse().unwrap();
            let boundary = i + 4 >= bytes.len() || !bytes[i + 4].is_ascii_digit();
            if (2010..=2040).contains(&y) && boundary && (i == 0 || !bytes[i - 1].is_ascii_digit()) {
                year = Some(y);
                break;
            }
        }
    }
    let edition = lower.find("sp").and_then(|i| {
        let digits: String = lower[i + 2..].chars().skip_while(|c| *c == ' ' || *c == '_').take_while(char::is_ascii_digit).collect();
        digits.parse::<u32>().ok().map(|n| format!("SP{n}"))
    });
    (year, edition)
}

fn score(product: &Product, dir: &Path, name: &str) -> u32 {
    let lower = name.to_ascii_lowercase();
    let mut s = 0;
    for hint in &product.kit.name_hints {
        if lower.contains(hint.as_str()) {
            s += 2;
        }
    }
    for marker in &product.kit.markers {
        if find_case_insensitive(dir, marker).is_some() {
            s += 3;
        }
    }
    s
}

pub fn inspect(path: &str) -> CoreResult<KitReport> {
    let root = Path::new(path);
    if !root.exists() {
        return Ok(KitReport { path: path.into(), product: None, year: None, edition: None, setup: None, required_bytes: 0, status: "not_found".into() });
    }
    if !root.is_dir() {
        return Err(CoreError::new("kit_not_folder", "mount the image first"));
    }
    // The installer is at the top or one folder down (a folder that holds the unpacked ISO).
    let mut candidates = vec![root.to_path_buf()];
    if let Ok(entries) = std::fs::read_dir(root) {
        candidates.extend(entries.filter_map(|e| e.ok()).map(|e| e.path()).filter(|p| p.is_dir()).take(32));
    }
    let name = root.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
    let mut best: Option<(u32, &Product, PathBuf)> = None;
    for dir in &candidates {
        let dir_name = format!("{name} {}", dir.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default());
        for p in &catalog::catalog().products {
            let s = score(p, dir, &dir_name);
            if s > 0 && best.as_ref().map_or(true, |b| s > b.0) {
                best = Some((s, p, dir.clone()));
            }
        }
    }
    let Some((_, product, dir)) = best else {
        let has_setup = candidates.iter().any(|d| find_case_insensitive(d, "setup.exe").is_some());
        return Ok(KitReport {
            path: path.into(),
            product: None,
            year: None,
            edition: None,
            setup: None,
            required_bytes: 0,
            status: if has_setup { "unknown_product" } else { "no_setup" }.into(),
        });
    };
    let setup = product.kit.setup.iter().find_map(|s| find_case_insensitive(&dir, s));
    let label = format!("{name} {}", dir.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default());
    let (year, edition) = parse_version(&label);
    Ok(KitReport {
        path: path.into(),
        product: Some(product.id.clone()),
        year: year.or(product.years.last().copied()),
        edition,
        setup: setup.as_ref().and_then(|s| s.strip_prefix(root).ok()).map(|s| s.to_string_lossy().to_string()),
        required_bytes: product.kit.required_gb * 1_000_000_000,
        status: if setup.is_some() { "complete" } else { "no_setup" }.into(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn versions_from_names() {
        assert_eq!(parse_version("SOLIDWORKS 2025 SP05"), (Some(2025), Some("SP5".into())));
        assert_eq!(parse_version("SW2025_SP5.0"), (Some(2025), Some("SP5".into())));
        assert_eq!(parse_version("swdvd2026sp1"), (Some(2026), Some("SP1".into())));
        assert_eq!(parse_version("setup"), (None, None));
    }

    #[test]
    fn folder_kit() {
        let dir = std::env::temp_dir().join(format!("port-kit-{}", std::process::id())).join("SW2025_SP5");
        std::fs::create_dir_all(dir.join("swdata")).unwrap();
        let r = inspect(dir.to_str().unwrap()).unwrap();
        assert_eq!(r.product.as_deref(), Some("solidworks"));
        assert_eq!(r.status, "no_setup");
        std::fs::write(dir.join("Setup.EXE"), b"MZ").unwrap();
        let r = inspect(dir.to_str().unwrap()).unwrap();
        assert_eq!(r.status, "complete");
        assert_eq!(r.setup.as_deref(), Some("Setup.EXE"));
        assert_eq!((r.year, r.edition.as_deref()), (Some(2025), Some("SP5")));
        std::fs::remove_dir_all(dir.parent().unwrap()).ok();
    }
}
