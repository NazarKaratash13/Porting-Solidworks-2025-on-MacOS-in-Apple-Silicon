//! The Toolbox models of an installation kit for an installed SOLIDWORKS.
use crate::fail::{problem, At, Result};
use crate::files::{
    list_readable, name, resolve, resolve_existing, text, unlink_if_present, with_name,
};
use crate::locks::{entries, idle_lock, lock_path, prefix_of};
use crate::moves::Progress;
use crate::out::progress;
use crate::product::Product;
use crate::space::free_bytes;
use crate::stop;
use crate::wine::{Setup, Wine};
use crate::zip::{is_archive, Archive};
use serde_json::{json, Value};
use std::fs::{self, File};
use std::path::{Path, PathBuf};

const DATA: &str = r"C:\SOLIDWORKS Data";
const INDEX: &str = "ToolboxFiles.index";
/// The add-in of the Toolbox tree in the Design Library, as "Start Up" in Tools > Add-Ins records it.
const START: [&str; 3] = [
    r"[HKEY_CURRENT_USER\Software\SolidWorks\Startup\Applications\SOLIDWORKS Toolbox Browser]",
    r#"@="{ED783340-D5DB-11d4-BD5A-00C04F019809}""#,
    "",
];

/// The configuration of the program in a prefix.
pub fn owner(cfg: &Value, prefix: &Path) -> Value {
    let place = resolve(prefix);
    let named =
        |entry: &&Value| prefix_of(entry).is_some_and(|path| resolve(Path::new(path)) == place);
    entries(cfg)
        .into_iter()
        .find(named)
        .cloned()
        .unwrap_or_else(|| json!({"prefix": text(prefix)}))
}

fn utf16(data: &[u8]) -> String {
    let big = data.starts_with(&[0xFE, 0xFF]);
    let data = data
        .strip_prefix(&[0xFF, 0xFE])
        .or(data.strip_prefix(&[0xFE, 0xFF]))
        .unwrap_or(data);
    let unit = |two: &[u8; 2]| {
        if big {
            u16::from_be_bytes(*two)
        } else {
            u16::from_le_bytes(*two)
        }
    };
    String::from_utf16_lossy(&data.as_chunks::<2>().0.iter().map(unit).collect::<Vec<_>>())
}

/// The year in "Release = 20250-40500-110".
fn release(note: &str) -> Option<i64> {
    note.split("Release").skip(1).find_map(|rest| {
        let year = rest.trim_start().strip_prefix('=')?.trim_start().get(..4)?;
        year.parse()
            .ok()
            .filter(|_| year.starts_with("20") && year.bytes().all(|b| b.is_ascii_digit()))
    })
}

/// The Toolbox archives in an installation kit: the folder of the kit, the Toolbox folder in it, or the
/// folder the kits were downloaded to.
fn kit(source: &Path, year: i64) -> Result<Vec<PathBuf>> {
    let mut folders = vec![source.join("Toolbox"), source.to_path_buf()];
    folders.extend(
        list_readable(source)
            .iter()
            .map(|path| path.join("Toolbox"))
            .filter(|path| path.exists()),
    );
    let mut found = None;
    for folder in folders {
        let archives: Vec<_> = list_readable(&folder)
            .into_iter()
            .filter(|path| name(path).ends_with(".zip") && is_archive(path))
            .collect();
        if archives.is_empty() {
            continue;
        }
        let beside = folder.parent().map(list_readable).unwrap_or_default();
        let note = beside.iter().find(|path| {
            name(path).starts_with("CheckFile_Toolbox_") && name(path).ends_with(".dat")
        });
        let marked = match note {
            Some(note) => release(&utf16(&fs::read(note).at(note)?)),
            None => None,
        };
        match marked {
            Some(other) if other != year => found = Some(other),
            _ => return Ok(archives),
        }
    }
    match found {
        Some(other) => problem("toolboxYear", format!("SOLIDWORKS {other}")),
        None => problem("toolboxKit", text(source)),
    }
}

/// The value of "Toolbox Data Location" in user.reg.
fn data_location(registry: &str, year: i64) -> Option<String> {
    let section = format!(r"[software\\solidworks\\solidworks {year}\\general]");
    let mut lines = registry
        .lines()
        .skip_while(|line| !line.to_lowercase().contains(&section));
    lines.next()?;
    let start = r#""toolbox data location"=""#;
    let line = lines
        .take_while(|line| !line.is_empty() && !line.starts_with('['))
        .find(|line| {
            line.to_ascii_lowercase().starts_with(start)
                && line.len() > start.len()
                && line.ends_with('"')
        })?;
    Some(line[start.len()..line.len() - 1].replace(r"\\", r"\"))
}

/// The Toolbox folder SOLIDWORKS is set to, and whether its setting names it. The installer running in Wine
/// may write a relative path, which the Toolbox does not find.
fn data_folder(prefix: &Path, product: &Product) -> (PathBuf, bool) {
    let registry = fs::read(prefix.join("user.reg")).unwrap_or_default();
    let value =
        data_location(&String::from_utf8_lossy(&registry), product.year).unwrap_or_default();
    let bytes = value.as_bytes();
    let named = bytes.len() > 3
        && bytes[0].is_ascii_alphabetic()
        && &bytes[1..3] == b":\\"
        && !bytes.contains(&0);
    let guest = if named { value.as_str() } else { DATA };
    let root = resolve(&prefix.join("dosdevices").join(guest[..2].to_lowercase()));
    (
        guest[2..]
            .split('\\')
            .filter(|part| !part.is_empty())
            .fold(root, |path, part| path.join(part)),
        named,
    )
}

/// Whether an installed version has Toolbox models.
pub fn ready(prefix: &Path, program: &Value) -> Result<bool> {
    let browser = data_folder(prefix, &Product::new(program)?)
        .0
        .join("browser");
    for folder in list_readable(&browser).iter().filter(|path| path.is_dir()) {
        if holds_model(folder) {
            return Ok(true);
        }
    }
    Ok(false)
}

fn holds_model(folder: &Path) -> bool {
    let items = list_readable(folder);
    items.iter().any(|path| {
        path.extension()
            .is_some_and(|kind| kind.eq_ignore_ascii_case("sldprt"))
    }) || items
        .iter()
        .any(|path| !path.is_symlink() && path.is_dir() && holds_model(path))
}

/// Where a file of an archive goes; nothing for a folder or a path that leads outside.
fn destination(name: &str) -> Option<PathBuf> {
    let name = name.split('\0').next()?.replace('\\', "/");
    if name.ends_with('/') || name.starts_with('/') || name.split('/').any(|part| part == "..") {
        return None;
    }
    let path: PathBuf = name
        .split('/')
        .filter(|part| !part.is_empty() && *part != ".")
        .collect();
    Some(path).filter(|path| !path.as_os_str().is_empty())
}

/// Unpacks the models that are not there yet: SOLIDWORKS saves the sizes the user has made in them.
fn unpack(archives: &[PathBuf], target: &Path) -> Result<u64> {
    let archives = archives
        .iter()
        .map(|path| Archive::open(path))
        .collect::<Result<Vec<_>>>()?;
    let mut members = Vec::new();
    for archive in &archives {
        for entry in &archive.entries {
            if let Some(path) = destination(&entry.name)
                .map(|path| target.join(path))
                .filter(|path| !path.exists())
            {
                members.push((archive, entry, path));
            }
        }
    }
    let total: u64 = members.iter().map(|(_, entry, _)| entry.size).sum();
    if free_bytes(target).at(target)? < total + (1 << 30) {
        return problem("space", (total + (1 << 30)).to_string());
    }
    let (mut done, mut told) = (0, Progress::new("toolbox", total));
    for (archive, entry, path) in &members {
        stop::check()?;
        if let Some(folder) = path.parent() {
            fs::create_dir_all(folder).at(folder)?;
        }
        let partial = with_name(path, &format!("{}.partial", name(path)));
        let unpacked = File::create(&partial)
            .at(&partial)
            .and_then(|mut file| archive.unpack(entry, &mut file))
            .and_then(|()| fs::rename(&partial, path).at(path));
        if unpacked.is_err() {
            unlink_if_present(&partial)?;
            unpacked?;
        }
        done += entry.size;
        told.tell(done)?;
    }
    Ok(members.len() as u64)
}

/// Gives an installed SOLIDWORKS the Toolbox models of its installation kit and starts the Toolbox with it.
pub fn toolbox(setup: &Setup, prefix: &Path, source: &Path) -> Result<Value> {
    let (prefix, source) = (resolve_existing(prefix)?, resolve_existing(source)?);
    let entry = owner(setup.cfg, &prefix);
    let product = Product::new(&entry)?;
    let _lock = idle_lock(&lock_path(&entry)?)?;
    let archives = kit(&source, product.year)?;
    let (data, named) = data_folder(&prefix, &product);
    if !list_readable(&data.join("lang"))
        .iter()
        .any(|folder| folder.join("swbrowser.sldedb").exists())
    {
        return problem("toolboxData", text(&data)); // the list of sizes, which comes with SOLIDWORKS itself
    }
    let browser = data.join("browser");
    if !browser.is_dir() {
        fs::create_dir(&browser).at(&browser)?;
    }
    progress(json!({"stage": "toolbox", "bytes": 0, "total": 1}))?;
    let count = unpack(&archives, &browser)?;
    let index = browser.join(INDEX);
    if count > 0 && index.exists() {
        fs::rename(&index, browser.join(format!("{INDEX}.old"))).at(&index)?; // SOLIDWORKS lists the folders again
    }
    progress(json!({"stage": "prefix"}))?;
    let session = Wine::new(setup, &prefix, None, None)?;
    let mut lines = START.map(String::from).to_vec();
    if !named {
        lines.push(format!(r"[{}\General]", product.file_key()));
        lines.push(format!(
            r#""Toolbox Data Location"="{}""#,
            DATA.replace('\\', r"\\")
        ));
        lines.push(String::new());
    }
    let imported = session.import_registry(&lines);
    session.stop()?;
    imported?;
    Ok(json!({"finished": true, "path": text(&browser), "count": count}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_release_of_a_kit() {
        assert_eq!(release("x\r\nRelease = 20250-40500-110\r\n"), Some(2025));
        assert_eq!(release("Release: none, Release=2024"), Some(2024));
        assert_eq!(release("Release = 1999"), None);
        assert_eq!(release("Release = 20é"), None);
    }

    #[test]
    fn reads_the_folder_from_its_own_section() {
        let registry = "[Software\\\\SolidWorks\\\\SOLIDWORKS 2024\\\\General] 1\n\"Toolbox Data Location\"=\"X\"\n\n\
                        [software\\\\SolidWorks\\\\SOLIDWORKS 2025\\\\General] 1\n#time=1\n\
                        \"toolbox data location\"=\"C:\\\\SOLIDWORKS Data\"\n\n[Other]\n";
        assert_eq!(
            data_location(registry, 2025).as_deref(),
            Some(r"C:\SOLIDWORKS Data")
        );
        assert_eq!(data_location(registry, 2024).as_deref(), Some("X"));
        assert_eq!(data_location(registry, 2023), None);
    }

    #[test]
    fn a_path_that_leads_outside_is_left_out() {
        for bad in [
            "../x.sldprt",
            "a/../../x",
            "..\\x",
            "/x",
            "\\x",
            "a/",
            "a\\",
            "",
            ".",
        ] {
            assert_eq!(destination(bad), None, "{bad:?}");
        }
        assert_eq!(
            destination("ISO\\nuts/./nut.sldprt").unwrap(),
            Path::new("ISO/nuts/nut.sldprt")
        );
    }
}
