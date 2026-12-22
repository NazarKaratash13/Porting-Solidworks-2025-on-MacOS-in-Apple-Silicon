//! The record container of SOLIDWORKS files since 2015: named streams, each packed with raw deflate.

use miniz_oxide::inflate::decompress_to_vec_with_limit;

const MARK: [u8; 6] = [0x14, 0, 0x06, 0, 0x08, 0];
/// No stream this crate reads comes near this size; it only stops a decompression bomb.
const MAX_STREAM: usize = 1 << 30;

struct Record {
    name: String,
    start: usize,
    packed: usize,
    size: usize,
}

pub struct Container<'a> {
    data: &'a [u8],
    records: Vec<Record>,
}

impl<'a> Container<'a> {
    pub fn new(data: &'a [u8]) -> Self {
        let mut records = Vec::new();
        let mut at = 0;
        while let Some(i) = find(data, &MARK, at) {
            at = i + 1;
            if let Some(record) = record(data, i) {
                records.push(record);
            }
        }
        Container { data, records }
    }

    /// The unpacked stream. Records with a broken body are decoys and are passed over.
    pub fn stream(&self, name: &str) -> Option<Vec<u8>> {
        self.records
            .iter()
            .filter(|r| r.name == name)
            .find_map(|r| {
                let body = self.data.get(r.start..r.start + r.packed)?;
                let out = decompress_to_vec_with_limit(body, r.size.min(MAX_STREAM)).ok()?;
                (out.len() == r.size).then_some(out)
            })
    }
}

fn record(data: &[u8], i: usize) -> Option<Record> {
    let word = |at: usize| {
        data.get(at..at + 4)
            .map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]) as usize)
    };
    let (packed, size, name_len) = (word(i + 14)?, word(i + 18)?, word(i + 22)?);
    if name_len == 0 || name_len > 300 {
        return None;
    }
    let start = i + 26 + name_len;
    if start.checked_add(packed)? > data.len() {
        return None;
    }
    let name: Vec<u8> = data[i + 26..start]
        .iter()
        .map(|b| b.rotate_left(4))
        .collect();
    if name.iter().any(|&b| b < 0x20) {
        return None;
    }
    Some(Record {
        name: String::from_utf8(name).ok()?,
        start,
        packed,
        size,
    })
}

pub(crate) fn find(data: &[u8], needle: &[u8], from: usize) -> Option<usize> {
    let first = *needle.first()?;
    let mut at = from;
    loop {
        at += data.get(at..)?.iter().position(|&b| b == first)?;
        if data[at..].starts_with(needle) {
            return Some(at);
        }
        at += 1;
    }
}
