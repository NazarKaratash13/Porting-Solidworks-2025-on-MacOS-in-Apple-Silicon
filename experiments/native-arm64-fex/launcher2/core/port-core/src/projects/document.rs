//! SOLIDWORKS documents without repetition.
//!
//! A document is a list of named streams, each packed with deflate. Two saves of an assembly share most of their
//! content, but the packed bytes of a changed stream have nothing in common, so git finds no differences and a
//! history of whole files grows by a whole file each time. Here a document becomes a git folder of its streams,
//! unpacked: an unchanged stream is stored once, a changed one packs well against its predecessor.
//!
//! A stream is kept unpacked only when packing it again gives the very same bytes, checked while storing.
//! Whatever lies between those streams is kept as it is. Reading a document back checks it as a whole.
//!
//! The git folder holds `.launcher-document-<id>-<size>` (the layout; id is the git blob id of the whole file),
//! `rest` (the bytes between the streams) and the streams. A name with a leading dot never is a project's file.

use super::store::git;
use crate::{CoreError, CoreResult};
use git2::{FileMode, ObjectType, Oid, Repository, Tree};
use miniz_oxide::inflate::decompress_to_vec_with_limit;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

const MARK: &str = ".launcher-document-";
const REST: &str = "rest";
/// Starts the record of a stream (the local header of a ZIP entry with its signature left out).
const RECORD: [u8; 6] = [0x14, 0, 0x06, 0, 0x08, 0];
/// Streams below this do not repay an object of their own.
const SMALL: usize = 512;
/// A stream is held in memory twice while it is checked.
const LARGE: usize = 1 << 30;
/// Larger documents are kept as whole files.
pub const MAX_DOCUMENT: u64 = 2 << 30;
/// zlib's settings SOLIDWORKS was seen to use come first.
const SETTINGS: [(u8, u8); 6] = [(1, 8), (6, 8), (1, 9), (6, 9), (9, 8), (9, 9)];

#[derive(Serialize, Deserialize)]
struct Layout {
    /// 1
    format: u32,
    parts: Vec<Part>,
}

/// `skip` bytes of the rest, then the stream `name` packed with these settings into `packed` bytes.
#[derive(Serialize, Deserialize)]
struct Part {
    skip: usize,
    name: String,
    level: u8,
    memory: u8,
    packed: usize,
}

/// What storing a document came to, for `port-cli document-check`.
#[derive(Debug, Default, Serialize)]
pub struct Summary {
    pub size: usize,
    /// Bytes of the document in streams that are kept unpacked, their number and unpacked size.
    pub covered: usize,
    pub streams: usize,
    pub unpacked: usize,
    /// Streams that would not pack to the same bytes, with their bytes in the document.
    pub refused: usize,
    pub refused_bytes: usize,
    /// Streams by "level/memory".
    pub settings: std::collections::BTreeMap<String, usize>,
}

struct Stream {
    name: String,
    start: usize,
    end: usize,
    size: usize,
}

/// The records of a document that do not overlap, in order.
fn streams(data: &[u8]) -> Vec<Stream> {
    let word = |at: usize| {
        let b = data.get(at..at + 4)?;
        Some(u32::from_le_bytes([b[0], b[1], b[2], b[3]]) as usize)
    };
    let record = |i: usize| {
        let (packed, size, length) = (word(i + 14)?, word(i + 18)?, word(i + 22)?);
        if length == 0 || length > 300 || packed < SMALL || size > LARGE {
            return None;
        }
        let start = i + 26 + length;
        let end = start.checked_add(packed).filter(|e| *e <= data.len())?;
        // Every byte of a name is stored with its halves swapped.
        let name: Vec<u8> = data[i + 26..start]
            .iter()
            .map(|b| b.rotate_left(4))
            .collect();
        if name.iter().any(|b| *b < 0x20) {
            return None;
        }
        let name = String::from_utf8(name).ok()?;
        Some(Stream {
            name,
            start,
            end,
            size,
        })
    };
    let mut out = Vec::new();
    let mut at = 0;
    while let Some(i) = data
        .get(at..)
        .and_then(|d| memchr::memmem::find(d, &RECORD))
    {
        let i = at + i;
        at = i + 1;
        if let Some(s) = record(i) {
            // A mark inside another stream is chance; only a stream that unpacks moves the search on.
            if unpack(data, &s).is_some() {
                at = s.end;
                out.push(s);
            }
        }
    }
    out
}

fn unpack(data: &[u8], s: &Stream) -> Option<Vec<u8>> {
    let raw = decompress_to_vec_with_limit(&data[s.start..s.end], s.size).ok()?;
    (raw.len() == s.size).then_some(raw)
}

/// The settings with which zlib packs `raw` to exactly `packed`.
fn settings_for(raw: &[u8], packed: &[u8], hint: (u8, u8)) -> Option<(u8, u8)> {
    std::iter::once(hint)
        .chain(SETTINGS.into_iter().filter(|s| *s != hint))
        .find(|(level, memory)| {
            frozen_deflate::deflate(raw, *level, *memory, packed.len()).as_deref() == Some(packed)
        })
}

/// Splits a document. `keep` stores a part and gives its id.
fn split(
    data: &[u8],
    mut keep: impl FnMut(&[u8]) -> CoreResult<Oid>,
) -> CoreResult<(Layout, Vec<(String, Oid)>, Vec<u8>, Summary)> {
    let mut summary = Summary {
        size: data.len(),
        ..Default::default()
    };
    let mut layout = Layout {
        format: 1,
        parts: vec![],
    };
    let mut entries = Vec::new();
    let mut names = BTreeSet::new();
    let mut rest = Vec::new();
    let mut hint = SETTINGS[0];
    let mut at = 0;
    for s in streams(data) {
        let packed = &data[s.start..s.end];
        let Some(raw) = unpack(data, &s) else {
            continue;
        };
        let Some((level, memory)) = settings_for(&raw, packed, hint) else {
            summary.refused += 1;
            summary.refused_bytes += packed.len();
            continue;
        };
        hint = (level, memory);
        // The same stream keeps its name from version to version: git packs by name.
        let clean: String = s
            .name
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
            .collect();
        let mut name = format!("s-{clean}");
        let mut n = 2;
        while !names.insert(name.clone()) {
            name = format!("s-{clean}-{n}");
            n += 1;
        }
        entries.push((name.clone(), keep(&raw)?));
        rest.extend_from_slice(&data[at..s.start]);
        layout.parts.push(Part {
            skip: s.start - at,
            name,
            level,
            memory,
            packed: packed.len(),
        });
        at = s.end;
        summary.streams += 1;
        summary.covered += packed.len();
        summary.unpacked += raw.len();
        *summary
            .settings
            .entry(format!("{level}/{memory}"))
            .or_insert(0) += 1;
    }
    rest.extend_from_slice(&data[at..]);
    Ok((layout, entries, rest, summary))
}

/// Stores a document as a folder of its streams. None when it has none worth it: then keep the whole file.
pub fn write(repo: &Repository, data: &[u8], id: Oid) -> CoreResult<Option<Oid>> {
    let (layout, entries, rest, summary) = split(data, |raw| repo.blob(raw).map_err(git))?;
    if summary.covered < data.len() / 4 {
        return Ok(None); // blobs written for nothing go with the next clean-up
    }
    let mut b = repo.treebuilder(None).map_err(git)?;
    let blob = i32::from(FileMode::Blob);
    let mark = format!("{MARK}{id}-{}", data.len());
    let text = serde_json::to_vec(&layout)?;
    b.insert(mark, repo.blob(&text).map_err(git)?, blob)
        .map_err(git)?;
    b.insert(REST, repo.blob(&rest).map_err(git)?, blob)
        .map_err(git)?;
    for (name, id) in entries {
        b.insert(name, id, blob).map_err(git)?;
    }
    b.write().map(Some).map_err(git)
}

/// The id and size of the whole file, when `tree` is a document.
pub fn identity(tree: &Tree) -> Option<(Oid, u64)> {
    // Dots sort before letters, so the mark is the first entry.
    let entry = tree.get(0)?;
    let (id, size) = entry.name()?.strip_prefix(MARK)?.split_once('-')?;
    Some((Oid::from_str(id).ok()?, size.parse().ok()?))
}

/// Puts a document together again and checks that it is the file that was stored.
pub fn read(repo: &Repository, tree: &Tree) -> CoreResult<Vec<u8>> {
    let bad =
        |what: &str| CoreError::new("history", format!("a stored document is damaged: {what}"));
    let (id, size) = identity(tree).ok_or_else(|| bad("no layout"))?;
    let odb = repo.odb().map_err(git)?;
    let part = |name: &str| {
        let entry = tree.get_name(name).ok_or_else(|| bad(name))?;
        odb.read(entry.id()).map_err(git)
    };
    let first = tree.get(0).ok_or_else(|| bad("no layout"))?;
    let layout: Layout = serde_json::from_slice(odb.read(first.id()).map_err(git)?.data())?;
    if layout.format != 1 || size > MAX_DOCUMENT {
        return Err(bad("an unknown layout"));
    }
    let rest = part(REST)?;
    let mut rest = rest.data();
    let mut out = Vec::with_capacity(size as usize);
    for p in &layout.parts {
        if p.skip > rest.len() || out.len() as u64 + p.packed as u64 > size {
            return Err(bad("the layout does not fit"));
        }
        let (before, after) = rest.split_at(p.skip);
        out.extend_from_slice(before);
        rest = after;
        let raw = part(&p.name)?;
        let packed = frozen_deflate::deflate(raw.data(), p.level, p.memory, p.packed);
        out.extend_from_slice(&packed.ok_or_else(|| bad(&p.name))?);
    }
    out.extend_from_slice(rest);
    let real = Oid::hash_object(ObjectType::Blob, &out).map_err(git)?;
    if real != id {
        return Err(bad("the content differs"));
    }
    Ok(out)
}

/// Windows paths of the parts and assemblies an assembly uses, without those that live inside it.
pub fn references(data: &[u8]) -> Vec<String> {
    let tree = streams(data)
        .into_iter()
        .find(|s| s.name == "swXmlContents/COMPINSTANCETREE");
    let Some(xml) = tree.and_then(|s| unpack(data, &s)) else {
        return vec![];
    };
    files_of(&String::from_utf8_lossy(&xml))
}

fn files_of(xml: &str) -> Vec<String> {
    let attribute = |tag: &str, name: &str| {
        let at = tag.find(&format!(" {name}=\""))? + name.len() + 3;
        let value = &tag[at..at + tag[at..].find('"')?];
        let plain = [
            ("&lt;", "<"),
            ("&gt;", ">"),
            ("&quot;", "\""),
            ("&apos;", "'"),
            ("&amp;", "&"),
        ];
        Some(
            plain
                .iter()
                .fold(value.to_string(), |v, (a, b)| v.replace(a, b)),
        )
    };
    let tags = |name: &'static str| {
        xml.split('<')
            .filter(move |t| t.strip_prefix(name).is_some_and(|r| r.starts_with(' ')))
    };
    // A part that exists only inside the assembly has a file entry too.
    let inner: BTreeSet<String> = tags("swReference")
        .filter(|t| attribute(t, "swIsVirtualComponent").as_deref() == Some("YES"))
        .filter_map(|t| attribute(t, "swModelRef"))
        .collect();
    tags("swFile")
        .filter(|t| !attribute(t, "id").is_some_and(|id| inner.contains(&id)))
        .filter_map(|t| attribute(t, "swPath"))
        .collect()
}

/// How a document would be stored, without storing it.
pub fn check(data: &[u8]) -> CoreResult<Summary> {
    let zero = |_: &[u8]| Oid::from_str("0000000000000000000000000000000000000001").map_err(git);
    split(data, zero).map(|(_, _, _, summary)| summary)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    /// A document as SOLIDWORKS lays it out: header, records with packed streams, a tail.
    pub(crate) fn sample(streams: &[(&str, Vec<u8>)]) -> Vec<u8> {
        let mut out = b"header of a document".to_vec();
        for (name, raw) in streams {
            let packed = frozen_deflate::deflate(raw, 1, 8, raw.len() + 1000).unwrap();
            out.extend(RECORD);
            out.extend([7; 8]);
            for n in [packed.len(), raw.len(), name.len()] {
                out.extend((n as u32).to_le_bytes());
            }
            out.extend(name.bytes().map(|b| b.rotate_left(4)));
            out.extend(packed);
            out.extend(b"between");
        }
        out.extend(b"the end");
        out
    }

    /// Repeats enough to pack and not enough to vanish.
    pub(crate) fn text(seed: u32, n: usize) -> Vec<u8> {
        let mut x = seed;
        let mut out = Vec::new();
        while out.len() < n {
            x = x.wrapping_mul(1_103_515_245).wrapping_add(12_345);
            out.extend(format!("vertex {} ", x >> 20).bytes());
        }
        out.truncate(n);
        out
    }

    #[test]
    fn frozen_encoder_never_changes() {
        // If this fails, histories written before can no longer be read: undo the change to frozen-deflate.
        let raw = text(1, 300_000);
        let ids: Vec<String> = [(1, 8), (6, 8), (9, 9)]
            .into_iter()
            .map(|(l, m)| {
                let packed = frozen_deflate::deflate(&raw, l, m, raw.len()).unwrap();
                assert_eq!(
                    decompress_to_vec_with_limit(&packed, raw.len()).unwrap(),
                    raw
                );
                Oid::hash_object(ObjectType::Blob, &packed)
                    .unwrap()
                    .to_string()[..12]
                    .to_string()
            })
            .collect();
        assert_eq!(ids, ["9e9cebcc08ad", "5c639e1ab4c4", "db9536e4a60e"]);
    }

    #[test]
    fn finds_references() {
        let xml = r#"<r><swFile id="1" swPath="C:\a\Main.sldasm"/><swFile id="2" swPath="C:\a\R&amp;D.sldprt"/>
            <swFile id="3" swPath="C:\t\Inner^Main.sldprt"/>
            <swReference id="9" swModelRef="3" swIsVirtualComponent="YES"/></r>"#;
        assert_eq!(files_of(xml), ["C:\\a\\Main.sldasm", "C:\\a\\R&D.sldprt"]);
    }

    #[test]
    fn splits_and_refuses() {
        let mut data = sample(&[
            ("Contents/A", text(1, 50_000)),
            ("Contents/A", text(2, 9_000)),
            ("Preview", vec![1; 20]),
        ]);
        let s = check(&data).unwrap();
        assert_eq!((s.streams, s.refused, s.unpacked), (2, 0, 59_000));
        assert_eq!(s.settings["1/8"], 2);
        // A stream packed by another program stays as it is.
        let other = miniz_oxide::deflate::compress_to_vec(&text(3, 40_000), 7);
        data.extend(RECORD);
        data.extend([0; 8]);
        for n in [other.len(), 40_000, 1] {
            data.extend((n as u32).to_le_bytes());
        }
        data.push(b'x'.rotate_left(4));
        data.extend(&other);
        let s = check(&data).unwrap();
        assert_eq!((s.streams, s.refused), (2, 1));
        assert_eq!(check(b"not a document").unwrap().streams, 0);
        assert_eq!(check(&[]).unwrap().streams, 0);
    }
}
