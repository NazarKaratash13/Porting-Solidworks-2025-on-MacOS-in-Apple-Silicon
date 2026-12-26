//! Reading ZIP archives of the vendors: the list as it is stored, so that a caller sees doubled and odd
//! names, and the contents with their checksums. Stored and deflated files, ZIP64, no encryption.
use crate::fail::{other, At, Result};
use std::fs::File;
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

pub struct Entry {
    /// The name as the archive spells it.
    pub name: String,
    pub size: u64,
    pub flags: u16,
    /// Unix file type and permissions in the upper half.
    pub attributes: u32,
    raw_name: Vec<u8>,
    method: u16,
    crc: u32,
    stored: u64,
    offset: u64,
}

impl Entry {
    pub fn is_dir(&self) -> bool {
        self.name.ends_with('/')
    }
}

pub struct Archive {
    path: PathBuf,
    file: File,
    pub entries: Vec<Entry>,
}

const END: usize = 22;

/// The upper half of code page 437, in which names without the UTF-8 flag are written.
const CP437: &str = "ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜ¢£¥₧ƒáíóúñÑªº¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐\
└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}";

fn number(data: &[u8], at: usize, bytes: usize) -> Option<u64> {
    let part = data.get(at..at.checked_add(bytes)?)?;
    Some(
        part.iter()
            .rev()
            .fold(0, |value, byte| value << 8 | u64::from(*byte)),
    )
}

struct Directory {
    start: u64,
    size: u64,
    /// What stands before the archive (a self-extractor): offsets count from the archive.
    before: u64,
}

/// Where the list of the archive's files is.
fn directory(file: &mut File) -> io::Result<Option<Directory>> {
    let length = file.seek(SeekFrom::End(0))?;
    let start = length.saturating_sub((END + 0xFFFF) as u64);
    file.seek(SeekFrom::Start(start))?;
    let mut tail = Vec::new();
    file.read_to_end(&mut tail)?;
    let found = tail
        .windows(4)
        .rposition(|four| four == b"PK\x05\x06")
        .filter(|at| at + END <= tail.len());
    let Some(at) = found else { return Ok(None) };
    let end = start + at as u64;
    let (mut size, mut offset, mut list_end) = (
        number(&tail, at + 12, 4).unwrap_or(0),
        number(&tail, at + 16, 4).unwrap_or(0),
        end,
    );
    if end >= 20 + 56 {
        let mut large = [0; 20 + 56];
        file.seek(SeekFrom::Start(end - large.len() as u64))?;
        file.read_exact(&mut large)?;
        if large[56..].starts_with(b"PK\x06\x07") && large.starts_with(b"PK\x06\x06") {
            size = number(&large, 40, 8).unwrap_or(0);
            offset = number(&large, 48, 8).unwrap_or(0);
            list_end -= large.len() as u64;
        }
    }
    let start = list_end.checked_sub(size).filter(|start| *start >= offset);
    Ok(start.map(|start| Directory {
        start,
        size,
        before: start - offset,
    }))
}

pub fn is_archive(path: &Path) -> bool {
    path.is_file()
        && File::open(path)
            .and_then(|mut file| directory(&mut file))
            .is_ok_and(|found| found.is_some())
}

fn decode(raw: &[u8], flags: u16) -> Option<String> {
    if flags & 0x800 != 0 {
        return String::from_utf8(raw.to_vec()).ok();
    }
    let upper: Vec<char> = CP437.chars().collect();
    Some(
        raw.iter()
            .map(|&b| {
                if b < 128 {
                    b as char
                } else {
                    upper[usize::from(b) - 128]
                }
            })
            .collect(),
    )
}

/// One record of the list, and its length.
fn entry(list: &[u8], before: u64) -> Option<(Entry, usize)> {
    if !list.starts_with(b"PK\x01\x02") {
        return None;
    }
    let field = |at, bytes| number(list, at, bytes);
    let (name, extra, comment) = (
        field(28, 2)? as usize,
        field(30, 2)? as usize,
        field(32, 2)? as usize,
    );
    let raw_name = list.get(46..46 + name)?.to_vec();
    let mut more = list.get(46 + name..46 + name + extra)?;
    let mut values = [field(24, 4)?, field(20, 4)?, field(42, 4)?]; // size, stored size, offset
    while more.len() >= 4 {
        let (kind, length) = (number(more, 0, 2)?, number(more, 2, 2)? as usize);
        let mut data = more.get(4..4 + length)?;
        if kind == 1 {
            for value in values.iter_mut().filter(|value| **value == 0xFFFF_FFFF) {
                *value = number(data, 0, 8)?;
                data = &data[8..];
            }
        }
        more = &more[4 + length..];
    }
    let flags = field(8, 2)? as u16;
    let entry = Entry {
        name: decode(&raw_name, flags)?,
        size: values[0],
        flags,
        attributes: field(38, 4)? as u32,
        raw_name,
        method: field(10, 2)? as u16,
        crc: field(16, 4)? as u32,
        stored: values[1],
        offset: values[2].checked_add(before)?,
    };
    Some((entry, 46 + name + extra + comment))
}

impl Archive {
    pub fn open(path: &Path) -> Result<Self> {
        let mut file = File::open(path).at(path)?;
        let Some(Directory {
            start,
            size,
            before,
        }) = directory(&mut file).at(path)?
        else {
            return other(format!("Not a ZIP archive: {}", path.display()));
        };
        let mut list = Vec::new();
        file.seek(SeekFrom::Start(start)).at(path)?;
        (&file).take(size).read_to_end(&mut list).at(path)?;
        let mut entries = Vec::new();
        let mut rest = &list[..];
        while !rest.is_empty() {
            let Some((entry, length)) = entry(rest, before) else {
                return other(format!("Damaged ZIP archive: {}", path.display()));
            };
            entries.push(entry);
            rest = rest.get(length..).unwrap_or_default();
        }
        Ok(Archive {
            path: path.to_path_buf(),
            file,
            entries,
        })
    }

    /// Unpacks a file of the archive; an error when it is not what the list says.
    pub fn unpack(&self, entry: &Entry, target: &mut dyn Write) -> Result<()> {
        let damaged = || {
            other(format!(
                "Damaged file {:?} in {}",
                entry.name,
                self.path.display()
            ))
        };
        if entry.flags & 1 != 0 {
            return other(format!(
                "{:?} is encrypted in {}",
                entry.name,
                self.path.display()
            ));
        }
        let mut file = &self.file;
        file.seek(SeekFrom::Start(entry.offset)).at(&self.path)?;
        let mut header = [0; 30];
        file.read_exact(&mut header).at(&self.path)?;
        let mut raw_name = vec![0; number(&header, 26, 2).unwrap_or(0) as usize];
        file.read_exact(&mut raw_name).at(&self.path)?;
        if !header.starts_with(b"PK\x03\x04") || raw_name != entry.raw_name {
            return damaged();
        }
        file.seek(SeekFrom::Current(number(&header, 28, 2).unwrap_or(0) as i64))
            .at(&self.path)?;
        let stored = file.take(entry.stored);
        let mut source: Box<dyn Read> = match entry.method {
            0 => Box::new(stored),
            8 => Box::new(flate2::read::DeflateDecoder::new(
                io::BufReader::with_capacity(1 << 18, stored),
            )),
            method => {
                let text = format!(
                    "{:?} uses ZIP compression {method}, which is not supported",
                    entry.name
                );
                return other(text);
            }
        };
        let (mut crc, mut size, mut buffer) = (flate2::Crc::new(), 0u64, vec![0; 1 << 18]);
        loop {
            let n = match source.read(&mut buffer) {
                Ok(0) => break,
                Ok(n) => n,
                Err(_) => return damaged(),
            };
            size += n as u64;
            if size > entry.size {
                return damaged();
            }
            crc.update(&buffer[..n]);
            target.write_all(&buffer[..n])?;
        }
        if size != entry.size || crc.sum() != entry.crc {
            return damaged();
        }
        Ok(())
    }
}
