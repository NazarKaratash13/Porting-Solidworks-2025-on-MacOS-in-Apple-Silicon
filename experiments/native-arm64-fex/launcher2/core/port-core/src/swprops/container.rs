//! The container of a SOLIDWORKS 2015+ document: a ZIP archive with its signatures replaced, 8 bytes in front,
//! names with the halves of every byte swapped, and made-up records between the real ones.
//!
//! The real records are the ones the central directory describes: name, checksum, sizes and offset agree in
//! both places. A stream is replaced by splicing its new record in and moving the offsets after it, so every
//! other byte of the file, including the made-up records, stays as SOLIDWORKS wrote it.

use crate::{CoreError, CoreResult};
use regex::bytes::Regex;
use std::sync::OnceLock;

/// Bytes 4..10 of a local header and 6..12 of a directory entry: version 20, flags 6, deflate.
const MARKER: [u8; 6] = [0x14, 0, 6, 0, 8, 0];
/// Offsets in the archive count from here.
const BASE: usize = 8;
const LOCAL: usize = 30;
const ENTRY: usize = 46;
const END: usize = 22;
const MAX_STREAM: usize = 256 << 20;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Stream {
    pub name: String,
    pub crc: u32,
    pub size: usize,
    /// Where the local header starts, and the packed data.
    local: usize,
    data: usize,
    packed: usize,
    /// Where the directory entry starts.
    entry: usize,
}

pub struct Container {
    pub bytes: Vec<u8>,
    pub streams: Vec<Stream>,
    end: usize,
}

fn u16_at(b: &[u8], at: usize) -> usize {
    u16::from_le_bytes([b[at], b[at + 1]]) as usize
}

fn u32_at(b: &[u8], at: usize) -> u32 {
    u32::from_le_bytes([b[at], b[at + 1], b[at + 2], b[at + 3]])
}

fn put32(b: &mut [u8], at: usize, value: usize) -> CoreResult<()> {
    let value = u32::try_from(value).map_err(|_| damaged("the file would be too large"))?;
    b[at..at + 4].copy_from_slice(&value.to_le_bytes());
    Ok(())
}

fn damaged(what: &str) -> CoreError {
    CoreError::new("document_structure", what)
}

pub fn crc32(data: &[u8]) -> u32 {
    let mut table = [0u32; 256];
    for (i, slot) in table.iter_mut().enumerate() {
        *slot = (0..8).fold(i as u32, |c, _| if c & 1 == 1 { 0xEDB8_8320 ^ (c >> 1) } else { c >> 1 });
    }
    !data.iter().fold(!0u32, |c, &b| table[((c ^ b as u32) & 255) as usize] ^ (c >> 8))
}

impl Container {
    pub fn parse(bytes: Vec<u8>) -> CoreResult<Self> {
        if bytes.starts_with(&[0xd0, 0xcf, 0x11, 0xe0]) {
            return Err(CoreError::new("document_old_format", "saved by SOLIDWORKS 2014 or earlier"));
        }
        let mut streams = Vec::new();
        static HITS: OnceLock<Regex> = OnceLock::new();
        let hits = HITS.get_or_init(|| Regex::new(r"(?-u)\x14\x00\x06\x00\x08\x00").unwrap());
        for hit in hits.find_iter(&bytes) {
            if let Some(stream) = hit.start().checked_sub(6).and_then(|entry| Self::stream(&bytes, entry)) {
                streams.push(stream);
            }
        }
        if streams.is_empty() {
            return Err(CoreError::new("document_unknown", "not a SOLIDWORKS document"));
        }
        // The directory: entries with one signature, and an end record that agrees with them.
        let signature = |s: &Stream| u32_at(&bytes, s.entry);
        if streams.iter().any(|s| signature(s) != signature(&streams[0])) {
            return Err(damaged("directory entries of several kinds"));
        }
        let first = streams[0].entry;
        let last = streams.last().unwrap();
        let from = last.entry + ENTRY + last.name.len();
        let ends: Vec<usize> = (from..(bytes.len() + 1).saturating_sub(END))
            .filter(|&at| {
                u32_at(&bytes, at + 4) == 0
                    && u16_at(&bytes, at + 8) == streams.len()
                    && u16_at(&bytes, at + 10) == streams.len()
                    && u32_at(&bytes, at + 12) as usize == at - first
                    && u32_at(&bytes, at + 16) as usize + BASE == first
            })
            .collect();
        let [end] = ends[..] else { return Err(damaged("no single end record matches the directory")) };
        let mut places: Vec<(usize, usize)> = streams.iter().map(|s| (s.local, s.data + s.packed)).collect();
        places.sort();
        if places.windows(2).any(|w| w[0].1 > w[1].0) || places.last().unwrap().1 > first {
            return Err(damaged("records overlap"));
        }
        Ok(Self { bytes, streams, end })
    }

    /// The stream a directory entry describes, if the local header it points at says the same.
    fn stream(b: &[u8], entry: usize) -> Option<Stream> {
        if entry + ENTRY > b.len() {
            return None;
        }
        let (length, extra, comment) = (u16_at(b, entry + 28), u16_at(b, entry + 30), u16_at(b, entry + 32));
        let local = (u32_at(b, entry + 42) as usize).checked_add(BASE)?;
        if length == 0 || extra != 0 || comment != 0 || entry + ENTRY + length > b.len() || local + LOCAL + length > entry {
            return None;
        }
        let packed = u32_at(b, entry + 20) as usize;
        let data = local + LOCAL + length;
        let same = b[local + 4..local + 10] == MARKER
            && b[local + 14..local + 26] == b[entry + 16..entry + 28]
            && u16_at(b, local + 26) == length
            && u16_at(b, local + 28) == 0
            && b[local + LOCAL..data] == b[entry + ENTRY..entry + ENTRY + length]
            && data.checked_add(packed)? <= entry;
        if !same {
            return None;
        }
        let name = b[local + LOCAL..data].iter().map(|c| c.rotate_left(4)).collect();
        Some(Stream {
            name: String::from_utf8(name).ok()?,
            crc: u32_at(b, entry + 16),
            size: u32_at(b, entry + 24) as usize,
            local,
            data,
            packed,
            entry,
        })
    }

    pub fn has(&self, name: &str) -> bool {
        self.streams.iter().any(|s| s.name == name)
    }

    fn find(&self, name: &str) -> CoreResult<&Stream> {
        let mut found = self.streams.iter().filter(|s| s.name == name);
        match (found.next(), found.next()) {
            (Some(s), None) => Ok(s),
            (None, _) => Err(CoreError::new("document_no_properties", format!("no {name}"))),
            _ => Err(damaged(&format!("several {name}"))),
        }
    }

    pub fn read(&self, name: &str) -> CoreResult<Vec<u8>> {
        let s = self.find(name)?;
        let data = miniz_oxide::inflate::decompress_to_vec_with_limit(&self.bytes[s.data..s.data + s.packed], s.size.min(MAX_STREAM))
            .map_err(|_| damaged(&format!("{name} does not unpack")))?;
        if data.len() != s.size || crc32(&data) != s.crc {
            return Err(damaged(&format!("{name} has a wrong checksum")));
        }
        Ok(data)
    }

    /// The same document with other contents in one stream.
    pub fn replace(&self, name: &str, data: &[u8]) -> CoreResult<Self> {
        let s = self.find(name)?.clone();
        let packed = miniz_oxide::deflate::compress_to_vec(data, 6);
        let mut out = Vec::with_capacity(self.bytes.len() + packed.len());
        out.extend_from_slice(&self.bytes[..s.data]);
        out.extend_from_slice(&packed);
        out.extend_from_slice(&self.bytes[s.data + s.packed..]);
        let moved = |at: usize| if at > s.local { at + packed.len() - s.packed } else { at };
        // Local header and directory entry: checksum, packed size, size.
        for at in [s.local + 14, moved(s.entry) + 16] {
            put32(&mut out, at, crc32(data) as usize)?;
            put32(&mut out, at + 4, packed.len())?;
            put32(&mut out, at + 8, data.len())?;
        }
        for other in &self.streams {
            put32(&mut out, moved(other.entry) + 42, moved(other.local) - BASE)?;
        }
        put32(&mut out, moved(self.end) + 16, moved(self.streams[0].entry) - BASE)?;
        let result = Self::parse(out)?;
        if result.streams.len() != self.streams.len() {
            return Err(damaged("records were lost"));
        }
        Ok(result)
    }

    /// The packed bytes of a stream, to prove that a stream was left alone.
    pub fn packed(&self, s: &Stream) -> &[u8] {
        &self.bytes[s.data..s.data + s.packed]
    }
}
