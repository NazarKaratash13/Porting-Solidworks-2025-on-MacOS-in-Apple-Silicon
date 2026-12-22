//! Custom properties of SOLIDWORKS documents ("Свойства файла"), read and written without SOLIDWORKS.
//!
//! Only typed text properties of the whole document are written. Refused, never guessed: files of
//! SOLIDWORKS 2014 and earlier, values SOLIDWORKS calculates, files open in SOLIDWORKS, and any structure
//! this code does not read back byte for byte. What a drawing shows for a linked property is stored apart
//! from the property, so a drawing keeps the old text until SOLIDWORKS opens and saves it.

mod binary;
mod container;
mod xml;

use crate::{CoreError, CoreResult};
use container::Container;
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};

const CUSTOM: &str = "docProps/custom.xml";
const BINARY: &str = "Contents/CusProps";
const INFORMATION: &str = "docProps/ISolidWorksInformation.xml";
/// `Contents/CusProps` of a document whose properties are only in the XML: an empty manager.
const EMPTY_BINARY: usize = 33;
const BACKUPS: usize = 20;

#[derive(Debug, Serialize, PartialEq)]
pub struct Property {
    pub name: String,
    pub value: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub formula: Option<String>,
    pub editable: bool,
    /// Configurations with their own value, which a drawing prefers to this one.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub configurations: Vec<String>,
}

#[derive(Debug, Serialize)]
pub struct Report {
    pub properties: Vec<Property>,
    /// None when the document can be changed, else the code of the reason.
    pub read_only: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Change {
    pub name: String,
    pub value: String,
}

/// The document's own store, when it is not only the XML. None: only the XML.
fn binary(c: &Container) -> CoreResult<Option<binary::Properties>> {
    let mark = String::from_utf8_lossy(&c.read(INFORMATION)?).into_owned();
    let mark = regex::Regex::new(r#"name="IsCPReArchEnabled" pid="\d+"><vt:i4>(\d+)<"#).unwrap().captures(&mark).map(|m| m[1] == *"1");
    let data = if c.has(BINARY) { c.read(BINARY)? } else { Vec::new() };
    match mark {
        Some(true) => binary::Properties::parse(&data).map(Some),
        _ if data.len() <= EMPTY_BINARY => Ok(None),
        // Seen in files imported from other systems: which of the two lists counts is not known.
        _ => Err(CoreError::new("document_structure", "two lists of properties without the mark")),
    }
}

fn agree(xml: &[xml::Property], binary: &binary::Properties) -> bool {
    let list: Vec<_> = binary.iter().collect();
    list.len() == xml.len() && xml.iter().all(|x| list.iter().filter(|b| b.name == x.name && b.value == x.value).count() == 1)
}

fn inspect(c: &Container) -> CoreResult<(xml::Document, Option<binary::Properties>)> {
    let xml = xml::Document::parse(c.read(CUSTOM)?)?;
    let binary = binary(c)?;
    if let Some(b) = &binary {
        if !agree(&xml.properties()?, b) {
            return Err(CoreError::new("document_structure", "the two lists of properties differ"));
        }
    }
    Ok((xml, binary))
}

fn load(path: &Path) -> CoreResult<Container> {
    Container::parse(fs::read(path).map_err(|e| CoreError::io("document", e))?)
}

/// `~$name` is there while SOLIDWORKS has the document open.
fn open_in_solidworks(path: &Path) -> bool {
    path.file_name().is_some_and(|n| path.with_file_name(format!("~${}", n.to_string_lossy())).exists())
}

pub fn read(path: &Path) -> CoreResult<Report> {
    let c = load(path)?;
    let mut blocked = inspect(&c).err().map(|e| e.code);
    if blocked.is_none() && open_in_solidworks(path) {
        blocked = Some("document_open".into());
    }
    let mut configurations = Vec::new();
    for s in &c.streams {
        if let Some(id) = s.name.strip_prefix("docProps/Config-").and_then(|n| n.strip_suffix("-Properties.xml")) {
            if !id.contains('-') {
                configurations.push((id.to_string(), xml::Document::parse(c.read(&s.name)?)?.properties()?));
            }
        }
    }
    let properties = xml::Document::parse(c.read(CUSTOM)?)?
        .properties()?
        .into_iter()
        .map(|p| Property {
            editable: blocked.is_none() && p.text && p.formula.is_none(),
            configurations: configurations.iter().filter(|(_, l)| l.iter().any(|q| q.name == p.name)).map(|(id, _)| id.clone()).collect(),
            name: p.name,
            value: p.value,
            formula: p.formula,
        })
        .collect();
    Ok(Report { properties, read_only: blocked })
}

/// The document with the changes, after proving that nothing else in it changed.
fn changed(c: &Container, changes: &[Change]) -> CoreResult<Container> {
    let (mut xml, mut binary) = inspect(c)?;
    for change in changes {
        if change.name.trim().is_empty() || change.name.chars().chain(change.value.chars()).any(char::is_control) {
            return Err(CoreError::bad_args("a property needs a name, and one line of text"));
        }
        if xml::is_formula(&change.value) {
            return Err(CoreError::new("property_formula", change.name.clone()));
        }
        xml.set(&change.name, &change.value)?;
        if let Some(b) = &mut binary {
            b.set(&change.name, &change.value)?;
        }
    }
    let mut out = c.replace(CUSTOM, &xml.into_bytes())?;
    let mut touched = vec![CUSTOM];
    if let Some(b) = binary {
        out = out.replace(BINARY, &b.serialize()?)?;
        touched.push(BINARY);
    }
    for (old, new) in c.streams.iter().zip(&out.streams) {
        let same = old.crc == new.crc && old.size == new.size && c.packed(old) == out.packed(new);
        if old.name != new.name || !(same || touched.contains(&old.name.as_str())) {
            return Err(CoreError::new("document_structure", format!("{} would change", old.name)));
        }
    }
    let after = inspect(&out)?.0.properties()?;
    if changes.iter().rev().any(|w| {
        let last = changes.iter().rev().find(|o| o.name == w.name).unwrap();
        after.iter().filter(|p| p.name == w.name && p.value == last.value).count() != 1
    }) {
        return Err(CoreError::new("document_structure", "the new values do not read back"));
    }
    Ok(out)
}

/// Writes the changes. The old file is replaced in one step, or not at all; with `backups`, a copy of it is
/// kept there first (the last 20 are kept).
pub fn write(path: &Path, changes: &[Change], backups: Option<&Path>) -> CoreResult<Report> {
    let path = &fs::canonicalize(path).map_err(|e| CoreError::io("document", e))?;
    if open_in_solidworks(path) {
        return Err(CoreError::new("document_open", "open in SOLIDWORKS"));
    }
    let stamp = |p: &Path| fs::metadata(p).and_then(|m| Ok((m.len(), m.modified()?, m.permissions().readonly()))).map_err(|e| CoreError::io("document", e));
    let before = stamp(path)?;
    if before.2 {
        return Err(CoreError::new("permission_denied", "the file is read-only"));
    }
    let old = load(path)?;
    let new = changed(&old, changes)?;
    if let Some(dir) = backups {
        backup(path, dir)?;
    }
    // A copy keeps the permissions and, on macOS, Finder tags.
    let name = path.file_name().unwrap().to_string_lossy();
    let temporary = path.with_file_name(format!(".{name}.{}.tmp", std::process::id()));
    let result = (|| {
        fs::copy(path, &temporary)?;
        let mut file = fs::OpenOptions::new().write(true).truncate(true).open(&temporary)?;
        std::io::Write::write_all(&mut file, &new.bytes)?;
        file.sync_all()?;
        fs::read(&temporary)
    })()
    .map_err(|e| CoreError::io("document", e))
    .and_then(|written| {
        if written != new.bytes {
            return Err(CoreError::new("io", "the copy reads back differently"));
        }
        if stamp(path)? != before || open_in_solidworks(path) {
            return Err(CoreError::new("document_changed", "changed by another program"));
        }
        fs::rename(&temporary, path).map_err(|e| CoreError::io("document", e))
    });
    if result.is_err() {
        fs::remove_file(&temporary).ok();
    }
    result?;
    read(path)
}

fn backup(path: &Path, dir: &Path) -> CoreResult<()> {
    let io = |e| CoreError::io("backup", e);
    fs::create_dir_all(dir).map_err(io)?;
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or(0);
    fs::copy(path, dir.join(format!("{now:015}-{}", path.file_name().unwrap().to_string_lossy()))).map_err(io)?;
    // Only files named as above are this folder's backups.
    let ours = |p: &PathBuf| {
        let n = p.file_name().unwrap_or_default().to_string_lossy().into_owned();
        n.len() > 16 && n.as_bytes()[15] == b'-' && n.as_bytes()[..15].iter().all(u8::is_ascii_digit)
    };
    let mut kept: Vec<PathBuf> = fs::read_dir(dir).map_err(io)?.flatten().map(|e| e.path()).filter(ours).collect();
    kept.sort();
    for old in kept.iter().rev().skip(BACKUPS) {
        fs::remove_file(old).ok();
    }
    Ok(())
}

#[cfg(test)]
mod tests;
