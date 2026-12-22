//! Static reading of PE imports and exports. Nothing here runs the file.
//!
//! PE files are untrusted input (AGENTS.md rule 10): every offset is bounds-checked, every
//! table has a count limit, and only the headers and the sections that hold the import and
//! export directories are read from disk, so a 20 GB installation is not loaded into memory.

use std::collections::BTreeSet;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::Path;

pub const MAX_FILE: u64 = 512 * 1024 * 1024;
const MAX_SECTIONS: usize = 96;
const MAX_DESCRIPTORS: usize = 4096;
const MAX_THUNKS: usize = 65536;
const MAX_EXPORTS: usize = 131072;
// C++ names of the 3DEXPERIENCE libraries inside SOLIDWORKS run to well over 1 KB.
const MAX_NAME: usize = 8192;
const HEADER_BYTES: u64 = 64 * 1024;

#[derive(Debug)]
pub struct PeError(pub String);

impl std::fmt::Display for PeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for PeError {}

fn err<T>(text: impl Into<String>) -> Result<T, PeError> {
    Err(PeError(text.into()))
}

/// One imported symbol: a name, or an ordinal when the importer names none.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize)]
pub enum Symbol {
    Name(String),
    Ordinal(u16),
}

impl std::fmt::Display for Symbol {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Symbol::Name(name) => f.write_str(name),
            Symbol::Ordinal(n) => write!(f, "#{n}"),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Import {
    /// Lower-case DLL name as written in the importer, such as "user32.dll".
    pub dll: String,
    pub symbol: Symbol,
    /// Delay-loaded imports fail at the first call instead of at load time.
    pub delayed: bool,
}

#[derive(Debug, Clone, Default)]
pub struct Exports {
    pub names: BTreeSet<String>,
    pub ordinals: BTreeSet<u16>,
    /// Forwarded names: (exported name, "target.dll", target symbol).
    pub forwards: Vec<(String, String, Symbol)>,
    /// Code exports by address: (RVA, name), sorted; for naming a sampled address in the DLL.
    pub addresses: Vec<(u32, String)>,
}

#[derive(Debug, Clone)]
pub struct Image {
    pub machine: u16,
    pub pe32_plus: bool,
    pub is_dll: bool,
    /// The "Wine builtin DLL" marker Wine writes after the DOS header.
    pub wine_builtin: bool,
    pub imports: Vec<Import>,
    pub exports: Exports,
    /// Functions of the COFF symbol table (RVA, name), sorted, when the file was not stripped:
    /// static functions too, so a sampled address gets its real name.
    pub symbols: Vec<(u32, String)>,
}

#[derive(Clone, Copy)]
struct Section {
    va: u32,
    vsize: u32,
    raw: u32,
    rawsize: u32,
}

/// Reads byte ranges of one file on demand and keeps whole sections it has already read.
struct Reader<R> {
    source: R,
    len: u64,
    head: Vec<u8>,
    sections: Vec<Section>,
    cache: Vec<Option<Vec<u8>>>,
}

impl<R: Read + Seek> Reader<R> {
    fn new(mut source: R, len: u64) -> Result<Self, PeError> {
        let take = len.min(HEADER_BYTES) as usize;
        let mut head = vec![0; take];
        source.seek(SeekFrom::Start(0)).map_err(|e| PeError(e.to_string()))?;
        source.read_exact(&mut head).map_err(|e| PeError(e.to_string()))?;
        Ok(Reader { source, len, head, sections: Vec::new(), cache: Vec::new() })
    }

    fn section_of(&self, rva: u32) -> Option<usize> {
        self.sections.iter().position(|s| {
            let size = s.vsize.max(s.rawsize);
            rva >= s.va && (rva - s.va) < size
        })
    }

    fn load(&mut self, index: usize) -> Result<&[u8], PeError> {
        if self.cache[index].is_none() {
            let s = self.sections[index];
            let size = s.rawsize.min(s.vsize.max(s.rawsize)) as u64;
            if s.raw as u64 + size > self.len {
                return err("section data lies outside the file");
            }
            let mut data = vec![0; size as usize];
            self.source.seek(SeekFrom::Start(s.raw as u64)).map_err(|e| PeError(e.to_string()))?;
            self.source.read_exact(&mut data).map_err(|e| PeError(e.to_string()))?;
            self.cache[index] = Some(data);
        }
        Ok(self.cache[index].as_deref().unwrap())
    }

    /// Bytes at an RVA, at most `want` long (fewer at the end of the section's file data).
    fn at(&mut self, rva: u32, want: usize) -> Result<&[u8], PeError> {
        let Some(index) = self.section_of(rva) else {
            // Headers are mapped at RVA 0 too.
            if (rva as usize) < self.head.len() {
                let end = (rva as usize + want).min(self.head.len());
                return Ok(&self.head[rva as usize..end]);
            }
            return err(format!("RVA {rva:#x} is outside every section"));
        };
        let start = (rva - self.sections[index].va) as usize;
        let data = self.load(index)?;
        if start >= data.len() {
            return err(format!("RVA {rva:#x} points into uninitialized data"));
        }
        let end = (start + want).min(data.len());
        Ok(&data[start..end])
    }

    fn u16(&mut self, rva: u32) -> Result<u16, PeError> {
        let b = self.at(rva, 2)?;
        if b.len() < 2 {
            return err("truncated u16");
        }
        Ok(u16::from_le_bytes([b[0], b[1]]))
    }

    fn u32(&mut self, rva: u32) -> Result<u32, PeError> {
        let b = self.at(rva, 4)?;
        if b.len() < 4 {
            return err("truncated u32");
        }
        Ok(u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
    }

    fn u64(&mut self, rva: u32) -> Result<u64, PeError> {
        let b = self.at(rva, 8)?;
        if b.len() < 8 {
            return err("truncated u64");
        }
        Ok(u64::from_le_bytes(b[..8].try_into().unwrap()))
    }

    fn cstr(&mut self, rva: u32) -> Result<String, PeError> {
        let b = self.at(rva, MAX_NAME)?;
        let end = b.iter().position(|&c| c == 0).ok_or_else(|| PeError("unterminated name".into()))?;
        let text = &b[..end];
        if text.is_empty() || !text.iter().all(|&c| (0x20..0x7f).contains(&c)) {
            return err("name is empty or not printable ASCII");
        }
        Ok(String::from_utf8_lossy(text).into_owned())
    }
}

fn head_u16(head: &[u8], at: usize) -> Result<u16, PeError> {
    head.get(at..at + 2).map(|b| u16::from_le_bytes([b[0], b[1]])).ok_or_else(|| PeError("truncated header".into()))
}

fn head_u32(head: &[u8], at: usize) -> Result<u32, PeError> {
    head.get(at..at + 4)
        .map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
        .ok_or_else(|| PeError("truncated header".into()))
}

fn head_u64(head: &[u8], at: usize) -> Result<u64, PeError> {
    head.get(at..at + 8)
        .map(|b| u64::from_le_bytes(b.try_into().unwrap()))
        .ok_or_else(|| PeError("truncated header".into()))
}

/// Parse a PE file from disk.
pub fn read(path: &Path) -> Result<Image, PeError> {
    let file = File::open(path).map_err(|e| PeError(e.to_string()))?;
    let len = file.metadata().map_err(|e| PeError(e.to_string()))?.len();
    if len > MAX_FILE {
        return err(format!("file exceeds the {MAX_FILE}-byte limit"));
    }
    parse(file, len)
}

/// Parse a PE file held in memory (tests and small files).
pub fn parse_bytes(bytes: &[u8]) -> Result<Image, PeError> {
    parse(std::io::Cursor::new(bytes), bytes.len() as u64)
}

fn parse<R: Read + Seek>(source: R, len: u64) -> Result<Image, PeError> {
    let mut r = Reader::new(source, len)?;
    let head = r.head.clone();
    if head.len() < 0x40 || &head[..2] != b"MZ" {
        return err("missing MZ header");
    }
    let wine_builtin = head.get(0x40..0x40 + 17) == Some(b"Wine builtin DLL\0".as_slice())
        || head.get(0x40..0x40 + 16) == Some(b"Wine builtin DLL".as_slice());
    let pe = head_u32(&head, 0x3c)? as usize;
    if head.get(pe..pe + 4) != Some(b"PE\0\0".as_slice()) {
        return err("missing PE signature");
    }
    let coff = pe + 4;
    let machine = head_u16(&head, coff)?;
    let nsections = head_u16(&head, coff + 2)? as usize;
    let optional_size = head_u16(&head, coff + 16)? as usize;
    let characteristics = head_u16(&head, coff + 18)?;
    let opt = coff + 20;
    let magic = head_u16(&head, opt)?;
    let pe32_plus = match magic {
        0x20b => true,
        0x10b => false,
        _ => return err(format!("unknown optional header magic {magic:#x}")),
    };
    let image_base = if pe32_plus { head_u64(&head, opt + 24)? } else { head_u32(&head, opt + 28)? as u64 };
    let (count_at, dirs_at) = if pe32_plus { (opt + 108, opt + 112) } else { (opt + 92, opt + 96) };
    let ndirs = (head_u32(&head, count_at)? as usize).min(16);
    let dir = |index: usize| -> Result<(u32, u32), PeError> {
        if index >= ndirs || dirs_at + index * 8 + 8 > opt + optional_size {
            return Ok((0, 0));
        }
        Ok((head_u32(&head, dirs_at + index * 8)?, head_u32(&head, dirs_at + index * 8 + 4)?))
    };
    let (export_rva, export_size) = dir(0)?;
    let (import_rva, _) = dir(1)?;
    let (delay_rva, _) = dir(13)?;
    if nsections > MAX_SECTIONS {
        return err("too many sections");
    }
    let table = opt + optional_size;
    let mut executable = Vec::new();
    for i in 0..nsections {
        let at = table + i * 40;
        r.sections.push(Section {
            vsize: head_u32(&head, at + 8)?,
            va: head_u32(&head, at + 12)?,
            rawsize: head_u32(&head, at + 16)?,
            raw: head_u32(&head, at + 20)?,
        });
        executable.push(head_u32(&head, at + 36)? & 0x2000_0000 != 0);
    }
    r.cache = vec![None; r.sections.len()];
    let symbols = read_symbols(&mut r, head_u32(&head, coff + 8)?, head_u32(&head, coff + 12)?, &executable).unwrap_or_default();

    let mut imports = Vec::new();
    if import_rva != 0 {
        for i in 0..MAX_DESCRIPTORS {
            let at = import_rva + (i * 20) as u32;
            let original = r.u32(at)?;
            let name = r.u32(at + 12)?;
            let first = r.u32(at + 16)?;
            if original == 0 && name == 0 && first == 0 {
                break;
            }
            let dll = r.cstr(name)?.to_ascii_lowercase();
            let thunks = if original != 0 { original } else { first };
            read_thunks(&mut r, thunks, pe32_plus, 0, &dll, false, &mut imports)?;
        }
    }
    if delay_rva != 0 {
        for i in 0..MAX_DESCRIPTORS {
            let at = delay_rva + (i * 32) as u32;
            let attributes = r.u32(at)?;
            let name = r.u32(at + 4)?;
            let names = r.u32(at + 16)?;
            if name == 0 && names == 0 {
                break;
            }
            // Attribute bit 0 clear: the old form with virtual addresses instead of RVAs.
            let base = if attributes & 1 == 0 { image_base } else { 0 };
            let rebase = |v: u32| -> Result<u32, PeError> {
                (v as u64).checked_sub(base).and_then(|x| u32::try_from(x).ok()).ok_or_else(|| PeError("bad delay VA".into()))
            };
            let dll = r.cstr(rebase(name)?)?.to_ascii_lowercase();
            read_thunks(&mut r, rebase(names)?, pe32_plus, base, &dll, true, &mut imports)?;
        }
    }

    let mut exports = Exports::default();
    if export_rva != 0 {
        read_exports(&mut r, export_rva, export_size, &mut exports)?;
    }
    Ok(Image { machine, pe32_plus, is_dll: characteristics & 0x2000 != 0, wine_builtin, imports, exports, symbols })
}

fn read_thunks<R: Read + Seek>(
    r: &mut Reader<R>,
    start: u32,
    wide: bool,
    base: u64,
    dll: &str,
    delayed: bool,
    out: &mut Vec<Import>,
) -> Result<(), PeError> {
    let step = if wide { 8 } else { 4 };
    for i in 0..MAX_THUNKS {
        let at = start.checked_add((i * step) as u32).ok_or_else(|| PeError("thunk overflow".into()))?;
        let value = if wide { r.u64(at)? } else { r.u32(at)? as u64 };
        if value == 0 {
            return Ok(());
        }
        let by_ordinal = if wide { value >> 63 == 1 } else { value >> 31 == 1 };
        let symbol = if by_ordinal {
            Symbol::Ordinal((value & 0xffff) as u16)
        } else {
            let rva = value.checked_sub(if delayed { base } else { 0 }).ok_or_else(|| PeError("bad hint VA".into()))?;
            let rva = u32::try_from(rva & 0x7fff_ffff).map_err(|_| PeError("bad hint RVA".into()))?;
            Symbol::Name(r.cstr(rva + 2)?)
        };
        out.push(Import { dll: dll.to_string(), symbol, delayed });
    }
    err("import thunk table has no terminator")
}

/// The COFF symbol table at the file offset `at`: symbols in executable sections, as (RVA, name).
fn read_symbols<R: Read + Seek>(r: &mut Reader<R>, at: u32, count: u32, executable: &[bool]) -> Result<Vec<(u32, String)>, PeError> {
    const MAX_SYMBOLS: u64 = 4_000_000;
    if at == 0 || count == 0 || count as u64 > MAX_SYMBOLS {
        return Ok(Vec::new());
    }
    let table = count as u64 * 18;
    if at as u64 + table + 4 > r.len {
        return Ok(Vec::new());
    }
    let mut raw = vec![0u8; table as usize + 4];
    r.source.seek(SeekFrom::Start(at as u64)).map_err(|e| PeError(e.to_string()))?;
    r.source.read_exact(&mut raw).map_err(|e| PeError(e.to_string()))?;
    let strings_len = u32::from_le_bytes(raw[table as usize..].try_into().unwrap()) as u64;
    let mut strings = Vec::new();
    if (4..64 * 1024 * 1024).contains(&strings_len) && at as u64 + table + strings_len <= r.len {
        strings = vec![0u8; strings_len as usize - 4];
        r.source.read_exact(&mut strings).map_err(|e| PeError(e.to_string()))?;
    }
    let mut out = Vec::new();
    let mut i = 0usize;
    while i < count as usize {
        let e = &raw[i * 18..i * 18 + 18];
        let aux = e[17] as usize;
        let value = u32::from_le_bytes(e[8..12].try_into().unwrap());
        let section = i16::from_le_bytes(e[12..14].try_into().unwrap());
        let class = e[16];
        // External (2), static (3) and function (101) symbols in an executable section.
        if section >= 1 && executable.get(section as usize - 1) == Some(&true) && matches!(class, 2 | 3 | 101) {
            let name = if e[..4] == [0, 0, 0, 0] {
                let offset = u32::from_le_bytes(e[4..8].try_into().unwrap()) as usize;
                offset.checked_sub(4).and_then(|o| strings.get(o..)).map(|t| {
                    String::from_utf8_lossy(&t[..t.iter().position(|&c| c == 0).unwrap_or(t.len())]).into_owned()
                })
            } else {
                Some(String::from_utf8_lossy(&e[..e[..8].iter().position(|&c| c == 0).unwrap_or(8)]).into_owned())
            };
            // Section names (".text") and local labels are no functions.
            if let Some(name) = name.filter(|n| !n.is_empty() && !n.starts_with('.') && !n.starts_with(".L") && !n.starts_with("$")) {
                out.push((r.sections[section as usize - 1].va.wrapping_add(value), name));
            }
        }
        i += 1 + aux;
    }
    out.sort();
    out.dedup_by(|a, b| a.0 == b.0);
    Ok(out)
}

fn read_exports<R: Read + Seek>(r: &mut Reader<R>, rva: u32, size: u32, out: &mut Exports) -> Result<(), PeError> {
    let base = r.u32(rva + 16)?;
    let functions = r.u32(rva + 20)? as usize;
    let names = r.u32(rva + 24)? as usize;
    let functions_at = r.u32(rva + 28)?;
    let names_at = r.u32(rva + 32)?;
    let ordinals_at = r.u32(rva + 36)?;
    if functions > MAX_EXPORTS || names > MAX_EXPORTS {
        return err("too many exports");
    }
    let forwarded = |target: u32| target >= rva && target < rva.saturating_add(size);
    let mut named_index = vec![None; functions];
    for i in 0..names {
        let at = r.u32(names_at + (i * 4) as u32)?;
        // One unreadable name must not hide the other exports.
        let Ok(name) = r.cstr(at) else { continue };
        let index = r.u16(ordinals_at + (i * 2) as u32)? as usize;
        if index < functions {
            named_index[index] = Some(name.clone());
        }
        out.names.insert(name);
    }
    for (index, name) in named_index.into_iter().enumerate() {
        let target = r.u32(functions_at + (index * 4) as u32)?;
        if target == 0 {
            continue;
        }
        let ordinal = base.wrapping_add(index as u32);
        if ordinal <= u16::MAX as u32 {
            out.ordinals.insert(ordinal as u16);
        }
        if forwarded(target) {
            let Ok(text) = r.cstr(target) else { continue };
            if let Some((module, symbol)) = text.split_once('.') {
                let module = module.to_ascii_lowercase();
                let module = if module.contains('.') { module } else { format!("{module}.dll") };
                let symbol = match symbol.strip_prefix('#').and_then(|n| n.parse().ok()) {
                    Some(n) => Symbol::Ordinal(n),
                    None => Symbol::Name(symbol.to_string()),
                };
                let exported = name.unwrap_or_else(|| format!("#{ordinal}"));
                out.forwards.push((exported, module, symbol));
            }
        } else if let Some(name) = name {
            out.addresses.push((target, name));
        }
    }
    out.addresses.sort();
    Ok(())
}

/// A tiny PE32+ writer for tests: one section holding imports, delay imports and exports.
#[cfg(test)]
pub(crate) mod build {
    pub struct Spec<'a> {
        pub imports: &'a [(&'a str, &'a [&'a str])],
        pub delayed: &'a [(&'a str, &'a [&'a str])],
        pub exports: &'a [&'a str],
        pub forwards: &'a [(&'a str, &'a str)],
        pub wine: bool,
    }

    pub fn pe(spec: &Spec) -> Vec<u8> {
        const SEC_VA: u32 = 0x1000;
        const SEC_RAW: u32 = 0x400;
        let mut data: Vec<u8> = Vec::new();
        let rva = |data: &Vec<u8>| SEC_VA + data.len() as u32;
        fn put_str(data: &mut Vec<u8>, s: &str) -> u32 {
            let at = 0x1000 + data.len() as u32;
            data.extend_from_slice(s.as_bytes());
            data.push(0);
            if data.len() % 2 == 1 {
                data.push(0);
            }
            at
        }
        fn put_hint(data: &mut Vec<u8>, s: &str) -> u32 {
            let at = 0x1000 + data.len() as u32;
            data.extend_from_slice(&[0, 0]);
            data.extend_from_slice(s.as_bytes());
            data.push(0);
            if data.len() % 2 == 1 {
                data.push(0);
            }
            at
        }
        fn put_thunks(data: &mut Vec<u8>, names: &[&str]) -> u32 {
            let hints: Vec<u32> = names.iter().map(|n| put_hint(data, n)).collect();
            while data.len() % 8 != 0 {
                data.push(0);
            }
            let at = 0x1000 + data.len() as u32;
            for (h, n) in hints.iter().zip(names) {
                let value: u64 = match n.strip_prefix('#') {
                    Some(o) => (1u64 << 63) | o.parse::<u64>().unwrap(),
                    None => *h as u64,
                };
                data.extend_from_slice(&value.to_le_bytes());
            }
            data.extend_from_slice(&0u64.to_le_bytes());
            at
        }
        // Imports.
        let mut descriptors = Vec::new();
        for (dll, names) in spec.imports {
            let name = put_str(&mut data, dll);
            let thunks = put_thunks(&mut data, names);
            descriptors.push((name, thunks));
        }
        while data.len() % 4 != 0 {
            data.push(0);
        }
        let import_rva = if spec.imports.is_empty() { 0 } else { rva(&data) };
        for (name, thunks) in &descriptors {
            for v in [*thunks, 0, 0, *name, *thunks] {
                data.extend_from_slice(&v.to_le_bytes());
            }
        }
        data.extend_from_slice(&[0; 20]);
        // Delay imports.
        let mut delayed = Vec::new();
        for (dll, names) in spec.delayed {
            let name = put_str(&mut data, dll);
            let thunks = put_thunks(&mut data, names);
            delayed.push((name, thunks));
        }
        while data.len() % 4 != 0 {
            data.push(0);
        }
        let delay_rva = if spec.delayed.is_empty() { 0 } else { rva(&data) };
        for (name, thunks) in &delayed {
            for v in [1u32, *name, 0, *thunks, *thunks, 0, 0, 0] {
                data.extend_from_slice(&v.to_le_bytes());
            }
        }
        data.extend_from_slice(&[0; 32]);
        // Exports (names sorted; forwards appended as extra functions).
        let mut all: Vec<(String, Option<String>)> =
            spec.exports.iter().map(|n| (n.to_string(), None)).collect();
        all.extend(spec.forwards.iter().map(|(n, t)| (n.to_string(), Some(t.to_string()))));
        all.sort();
        let (export_rva, export_size);
        if all.is_empty() {
            export_rva = 0;
            export_size = 0;
        } else {
            let dllname = put_str(&mut data, "test.dll");
            let names: Vec<u32> = all.iter().map(|(n, _)| put_str(&mut data, n)).collect();
            while data.len() % 4 != 0 {
                data.push(0);
            }
            export_rva = rva(&data);
            let dir_len = 40u32;
            let funcs_at = export_rva + dir_len;
            let names_at = funcs_at + 4 * all.len() as u32;
            let ords_at = names_at + 4 * all.len() as u32;
            let strings_at = ords_at + 2 * all.len() as u32;
            let mut strings = Vec::new();
            let mut functions = Vec::new();
            for (i, (_, fwd)) in all.iter().enumerate() {
                match fwd {
                    Some(t) => {
                        functions.push(strings_at + strings.len() as u32);
                        strings.extend_from_slice(t.as_bytes());
                        strings.push(0);
                    }
                    None => functions.push(0x2000 + i as u32 * 16),
                }
            }
            for v in [0u32, 0, 0, dllname, 1, all.len() as u32, all.len() as u32, funcs_at, names_at, ords_at] {
                data.extend_from_slice(&v.to_le_bytes());
            }
            for f in &functions {
                data.extend_from_slice(&f.to_le_bytes());
            }
            for n in &names {
                data.extend_from_slice(&n.to_le_bytes());
            }
            for i in 0..all.len() as u16 {
                data.extend_from_slice(&i.to_le_bytes());
            }
            data.extend_from_slice(&strings);
            export_size = rva(&data) - export_rva;
        }
        while data.len() % 0x200 != 0 {
            data.push(0);
        }
        // Headers.
        let mut out = vec![0u8; SEC_RAW as usize];
        out[0] = b'M';
        out[1] = b'Z';
        if spec.wine {
            out[0x40..0x40 + 17].copy_from_slice(b"Wine builtin DLL\0");
        }
        let pe = 0x80usize;
        out[0x3c..0x40].copy_from_slice(&(pe as u32).to_le_bytes());
        out[pe..pe + 4].copy_from_slice(b"PE\0\0");
        let coff = pe + 4;
        out[coff..coff + 2].copy_from_slice(&0x8664u16.to_le_bytes());
        out[coff + 2..coff + 4].copy_from_slice(&1u16.to_le_bytes());
        out[coff + 16..coff + 18].copy_from_slice(&240u16.to_le_bytes());
        out[coff + 18..coff + 20].copy_from_slice(&0x2022u16.to_le_bytes());
        let opt = coff + 20;
        out[opt..opt + 2].copy_from_slice(&0x20bu16.to_le_bytes());
        out[opt + 24..opt + 32].copy_from_slice(&0x1_8000_0000u64.to_le_bytes());
        out[opt + 108..opt + 112].copy_from_slice(&16u32.to_le_bytes());
        let dirs = opt + 112;
        let mut set = |i: usize, a: u32, s: u32| {
            out[dirs + i * 8..dirs + i * 8 + 4].copy_from_slice(&a.to_le_bytes());
            out[dirs + i * 8 + 4..dirs + i * 8 + 8].copy_from_slice(&s.to_le_bytes());
        };
        set(0, export_rva, export_size);
        set(1, import_rva, 40);
        set(13, delay_rva, 64);
        let sec = opt + 240;
        out[sec..sec + 5].copy_from_slice(b".data");
        out[sec + 8..sec + 12].copy_from_slice(&(data.len() as u32).to_le_bytes());
        out[sec + 12..sec + 16].copy_from_slice(&SEC_VA.to_le_bytes());
        out[sec + 16..sec + 20].copy_from_slice(&(data.len() as u32).to_le_bytes());
        out[sec + 20..sec + 24].copy_from_slice(&SEC_RAW.to_le_bytes());
        out.extend_from_slice(&data);
        out
    }
}

#[cfg(test)]
mod tests {
    use super::build::{pe, Spec};
    use super::*;

    #[test]
    fn reads_imports_delay_imports_ordinals_and_exports() {
        let bytes = pe(&Spec {
            imports: &[("USER32.dll", &["GetWindowRect", "#42"]), ("gdi32.dll", &["BitBlt"])],
            delayed: &[("uxtheme.dll", &["BeginBufferedPaint"])],
            exports: &["Alpha", "Beta"],
            forwards: &[("Gamma", "kernelbase.Gamma")],
            wine: true,
        });
        let image = parse_bytes(&bytes).unwrap();
        assert!(image.pe32_plus && image.is_dll && image.wine_builtin);
        let got: Vec<(String, String, bool)> =
            image.imports.iter().map(|i| (i.dll.clone(), i.symbol.to_string(), i.delayed)).collect();
        assert_eq!(
            got,
            vec![
                ("user32.dll".into(), "GetWindowRect".into(), false),
                ("user32.dll".into(), "#42".into(), false),
                ("gdi32.dll".into(), "BitBlt".into(), false),
                ("uxtheme.dll".into(), "BeginBufferedPaint".into(), true),
            ]
        );
        assert!(image.exports.names.contains("Alpha") && image.exports.names.contains("Gamma"));
        assert!(image.exports.addresses.iter().any(|(rva, n)| n == "Alpha" && *rva != 0));
        assert_eq!(image.exports.ordinals.len(), 3);
        assert_eq!(
            image.exports.forwards,
            vec![("Gamma".into(), "kernelbase.dll".into(), Symbol::Name("Gamma".into()))]
        );
    }

    #[test]
    fn long_cpp_names_are_read() {
        let long = format!("?{}@@YAXXZ", "CATBaseUnknown".repeat(80));
        let bytes = pe(&Spec { imports: &[("js0group.dll", &[long.as_str()])], delayed: &[], exports: &[long.as_str(), "Short"], forwards: &[], wine: false });
        let image = parse_bytes(&bytes).unwrap();
        assert!(image.exports.names.contains(&long));
        assert_eq!(image.imports[0].symbol, Symbol::Name(long));
    }

    #[test]
    fn rejects_garbage_and_truncation_without_panicking() {
        assert!(parse_bytes(b"not a pe").is_err());
        let bytes = pe(&Spec { imports: &[("a.dll", &["F"])], delayed: &[], exports: &[], forwards: &[], wine: false });
        for cut in [0x40, 0x100, 0x3ff, 0x420, bytes.len() - 64] {
            let _ = parse_bytes(&bytes[..cut]);
        }
        let mut broken = bytes.clone();
        broken[0x80] = b'X';
        assert!(parse_bytes(&broken).is_err());
    }

    #[test]
    fn reads_the_coff_symbol_table_of_an_unstripped_dll() {
        let mut bytes = pe(&Spec { imports: &[("a.dll", &["F"])], delayed: &[], exports: &["Alpha"], forwards: &[], wine: false });
        let pe_at = u32::from_le_bytes(bytes[0x3c..0x40].try_into().unwrap()) as usize;
        let coff = pe_at + 4;
        let optional = u16::from_le_bytes(bytes[coff + 16..coff + 18].try_into().unwrap()) as usize;
        let section = coff + 20 + optional;
        let va = u32::from_le_bytes(bytes[section + 12..section + 16].try_into().unwrap());
        // Mark the one section executable, as .text is.
        let flags = u32::from_le_bytes(bytes[section + 36..section + 40].try_into().unwrap()) | 0x2000_0000;
        bytes[section + 36..section + 40].copy_from_slice(&flags.to_le_bytes());
        let table = bytes.len() as u32;
        let mut symbol = |name: [u8; 8], value: u32, class: u8, aux: u8| {
            let mut e = name.to_vec();
            e.extend(value.to_le_bytes());
            e.extend(1i16.to_le_bytes());
            e.extend(0x20u16.to_le_bytes());
            e.push(class);
            e.push(aux);
            e
        };
        let mut out = symbol(*b"short\0\0\0", 0x10, 2, 1);
        out.extend([0u8; 18]); // its aux record
        let mut long = [0u8; 8];
        long[4..8].copy_from_slice(&4u32.to_le_bytes());
        out.extend(symbol(long, 0x40, 3, 0));
        out.extend(symbol(*b".text\0\0\0", 0, 3, 0));
        let name = b"a_static_heap_helper\0";
        out.extend(((name.len() + 4) as u32).to_le_bytes());
        out.extend(name);
        bytes.extend(out);
        bytes[coff + 8..coff + 12].copy_from_slice(&table.to_le_bytes());
        bytes[coff + 12..coff + 16].copy_from_slice(&4u32.to_le_bytes());
        let image = parse_bytes(&bytes).unwrap();
        assert_eq!(image.symbols, vec![(va + 0x10, "short".to_string()), (va + 0x40, "a_static_heap_helper".to_string())]);
    }
}
