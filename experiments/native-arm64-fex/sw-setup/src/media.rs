//! Checks a SOLIDWORKS Installation Manager kit without executing any of its files.
//! A port of setup_media.py: the same required files, the same version marker and the same messages.
use crate::out::Problem;
use serde_json::json;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};

const REQUIRED: [&str; 4] = [
    "setup.exe",
    "swdata99.id",
    "sldim/sldim.exe",
    "swwi/data/solidworks.msi",
];
/// Folders of the kit's prerequisites the launcher can use instead of a download from Microsoft.
const PREREQUISITES: [(&str, &str); 4] = [
    ("webview2", "webview2"),
    ("vcredist", "vc"),
    ("dotnet", "dotnet"),
    ("msxml", "msxml"),
];

#[derive(Debug, PartialEq)]
pub struct Media {
    pub setup: PathBuf,
    pub year: u32,
    pub service_pack: String,
    pub bytes: u64,
    pub prerequisites: Vec<String>,
}

/// Matches Windows spelling on a case-sensitive volume. An ambiguous name or a symbolic link is no match:
/// the kit must not lead outside itself.
pub fn member(root: &Path, path: &str) -> Option<PathBuf> {
    let mut found = root.to_path_buf();
    for part in path.split('/') {
        if !found.is_dir() {
            return None;
        }
        let wanted = part.to_lowercase();
        let mut matches = fs::read_dir(&found)
            .ok()?
            .filter_map(Result::ok)
            .filter(|e| e.file_name().to_string_lossy().to_lowercase() == wanted)
            .map(|e| e.path());
        let first = matches.next()?;
        if matches.next().is_some() || fs::symlink_metadata(&first).ok()?.file_type().is_symlink() {
            return None;
        }
        found = first;
    }
    Some(found)
}

fn nonempty_file(path: &Path) -> bool {
    fs::metadata(path)
        .map(|m| m.is_file() && m.len() > 0)
        .unwrap_or(false)
}

/// The release in swdata99.id, for example "SOLIDWORKS 2025 SP5.0": (2025, 5).
pub fn marker_version(raw: &[u8]) -> Option<(u32, u32)> {
    let text = if raw.len() >= 2 && (raw[..2] == [0xff, 0xfe] || raw[..2] == [0xfe, 0xff]) {
        let little = raw[0] == 0xff;
        let units: Vec<u16> = raw[2..]
            .as_chunks::<2>()
            .0
            .iter()
            .map(|&c| {
                if little {
                    u16::from_le_bytes(c)
                } else {
                    u16::from_be_bytes(c)
                }
            })
            .collect();
        String::from_utf16_lossy(&units)
    } else {
        raw.iter()
            .map(|&b| if b.is_ascii() { b as char } else { '\u{fffd}' })
            .collect()
    };
    let lower = text.to_lowercase();
    let mut from = 0;
    while let Some(pos) = lower[from..].find("solidworks") {
        let start = from + pos;
        from = start + "solidworks".len();
        // \b before the word
        if start > 0
            && lower[..start]
                .chars()
                .last()
                .is_some_and(|c| c.is_alphanumeric() || c == '_')
        {
            continue;
        }
        if let Some(v) = version_after(&lower[from..]) {
            return Some(v);
        }
    }
    None
}

/// `\s+(20\d\d)\s+SP\s*(\d{1,2})(\.\d+)?\b` at the start of `rest`.
fn version_after(rest: &str) -> Option<(u32, u32)> {
    let s = rest;
    let t = s.trim_start();
    if t.len() == s.len() {
        return None;
    }
    let year: String = t.chars().take(4).collect();
    if year.len() != 4 || !year.starts_with("20") || !year.chars().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let after_year = &t[4..];
    let u = after_year.trim_start();
    if u.len() == after_year.len() || !u.starts_with("sp") {
        return None;
    }
    let v = u[2..].trim_start();
    let digits: String = v.chars().take_while(|c| c.is_ascii_digit()).collect();
    if digits.is_empty() || digits.len() > 2 {
        return None;
    }
    let mut tail = &v[digits.len()..];
    if let Some(rest) = tail.strip_prefix('.') {
        let minor = rest.chars().take_while(|c| c.is_ascii_digit()).count();
        if minor > 0 {
            tail = &rest[minor..];
        }
    }
    if tail
        .chars()
        .next()
        .is_some_and(|c| c.is_alphanumeric() || c == '_')
    {
        return None;
    }
    Some((year.parse().ok()?, digits.parse().ok()?))
}

fn size_of(root: &Path) -> u64 {
    let mut total = 0;
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.filter_map(Result::ok) {
            let Ok(meta) = entry.metadata() else { continue };
            if meta.is_dir() {
                stack.push(entry.path());
            } else if meta.is_file() {
                total += meta.len();
            }
        }
    }
    total
}

pub fn inspect(selection: &Path, year: u32) -> Result<Media, Problem> {
    let selection = fs::canonicalize(selection)
        .map_err(|_| Problem::new("media", "The selected media is no longer there."))?;
    let root = if selection.is_dir() {
        selection.clone()
    } else {
        selection.parent().unwrap_or(&selection).to_path_buf()
    };
    let setup = member(&root, "setup.exe");
    if !selection.is_dir() && Some(&selection) != setup.as_ref() {
        return Err(Problem::new(
            "media",
            "Choose the top-level setup.exe or its media folder.",
        ));
    }
    let missing: Vec<&str> = REQUIRED
        .iter()
        .copied()
        .filter(|p| !member(&root, p).is_some_and(|f| nonempty_file(&f)))
        .collect();
    if !missing.is_empty() {
        return Err(Problem::new(
            "media",
            format!("Download and share all files in Installation Manager. Missing from this folder: {}", missing.join(", ")),
        ));
    }
    let data = member(&root, "swwi/data").expect("checked above");
    let has_cab = fs::read_dir(&data).is_ok_and(|entries| {
        entries.filter_map(Result::ok).any(|e| {
            let p = e.path();
            fs::symlink_metadata(&p).is_ok_and(|m| m.is_file())
                && p.extension()
                    .is_some_and(|x| x.to_string_lossy().eq_ignore_ascii_case("cab"))
        })
    });
    if !has_cab {
        return Err(Problem::new(
            "media",
            "The SOLIDWORKS cabinet files are missing from swwi/data.",
        ));
    }
    let mut raw = Vec::new();
    fs::File::open(member(&root, "swdata99.id").expect("checked above"))
        .and_then(|f| f.take(4096).read_to_end(&mut raw))
        .map_err(|e| Problem::new("media", format!("Could not read swdata99.id: {e}")))?;
    let (actual, sp) = marker_version(&raw).ok_or_else(|| {
        Problem::new(
            "media",
            "Could not identify the release from swdata99.id. Choose the full vendor download.",
        )
    })?;
    if actual != year {
        return Err(Problem::new(
            "media",
            format!("This kit is SOLIDWORKS {actual} SP{sp}; you selected {year}."),
        ));
    }
    if year == 2025 && sp != 5 {
        return Err(Problem::new(
            "media",
            format!("The validated 2025 kit is SP5. This download contains SP{sp}."),
        ));
    }
    let mut prerequisites = Vec::new();
    if let Some(folder) = member(&root, "prerequisites").filter(|p| p.is_dir()) {
        let names: Vec<String> = fs::read_dir(&folder)
            .map(|e| {
                e.filter_map(Result::ok)
                    .map(|e| e.file_name().to_string_lossy().to_lowercase())
                    .collect()
            })
            .unwrap_or_default();
        for (needle, id) in PREREQUISITES {
            if names.iter().any(|n| n.contains(needle)) {
                prerequisites.push(id.to_string());
            }
        }
    }
    Ok(Media {
        setup: setup.expect("checked above"),
        year: actual,
        service_pack: sp.to_string(),
        bytes: size_of(&root),
        prerequisites,
    })
}

pub fn run(selection: &Path, year: u32) -> crate::out::Outcome {
    let m = inspect(selection, year)?;
    Ok(json!({
        "finished": true, "path": m.setup, "year": m.year, "service_pack": m.service_pack,
        "total": m.bytes, "prerequisites": m.prerequisites,
    }))
}

/// A kit with the layout and marker of SOLIDWORKS 2025 SP5 and nothing of SOLIDWORKS in it: a few bytes
/// of placeholder text per file. The launcher's trial mode checks it like a real kit.
pub fn sample(folder: &Path) -> crate::out::Outcome {
    let kit = folder.join("SOLIDWORKS 2025 SP5 (trial)");
    let made = (|| -> std::io::Result<()> {
        for d in [
            "sldim",
            "swwi/data",
            "prerequisites/WebView2",
            "prerequisites/VCRedist",
        ] {
            fs::create_dir_all(kit.join(d))?;
        }
        for f in [
            "setup.exe",
            "sldim/sldim.exe",
            "swwi/data/solidworks.msi",
            "swwi/data/data1.cab",
        ] {
            fs::write(
                kit.join(f),
                b"Placeholder for the launcher's trial mode. Not a SOLIDWORKS file.\n",
            )?;
        }
        fs::write(
            kit.join("swdata99.id"),
            b"SOLIDWORKS 2025 SP5.0 (trial placeholder)\n",
        )
    })();
    made.map_err(|e| Problem::new("write", e.to_string()))?;
    run(&kit, 2025)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_ascii_and_utf16_markers() {
        assert_eq!(marker_version(b"SOLIDWORKS 2025 SP5.0"), Some((2025, 5)));
        assert_eq!(
            marker_version(b"x SolidWorks  2024   sp 3 y"),
            Some((2024, 3))
        );
        let utf16: Vec<u8> = [0xff, 0xfe]
            .into_iter()
            .chain(
                "SOLIDWORKS 2025 SP5"
                    .encode_utf16()
                    .flat_map(|u| u.to_le_bytes()),
            )
            .collect();
        assert_eq!(marker_version(&utf16), Some((2025, 5)));
    }

    #[test]
    fn rejects_lookalike_markers() {
        assert_eq!(marker_version(b"MySOLIDWORKS 2025 SP5"), None);
        assert_eq!(marker_version(b"SOLIDWORKS 2025 SP"), None);
        assert_eq!(marker_version(b"SOLIDWORKS 2025 SP123"), None);
        assert_eq!(marker_version(b"SOLIDWORKS 1999 SP5"), None);
        assert_eq!(marker_version(b"SOLIDWORKS2025 SP5"), None);
        assert_eq!(marker_version(b"SOLIDWORKS 2025 SP5x"), None);
    }
}
