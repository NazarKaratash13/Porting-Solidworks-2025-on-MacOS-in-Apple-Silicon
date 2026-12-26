//! What the launcher reads from Windows modules, without running them: the version, and whether a module is
//! a .NET assembly. Every offset comes from the file, so every read is checked.
use std::fs::File;
use std::io::{Error, ErrorKind, Result};
use std::os::unix::fs::FileExt;
use std::path::Path;

const VERSION_RESOURCE: u32 = 16;
/// IMAGE_DIRECTORY_ENTRY_COM_DESCRIPTOR
const CLR_HEADER: usize = 14;
const AMD64: u16 = 0x8664;
const I386: u16 = 0x14C;
const IL_ONLY: u32 = 1;
const NEEDS_32_BIT: u32 = 2;

fn u16_at(data: &[u8], at: usize) -> Option<u16> {
    Some(u16::from_le_bytes(
        data.get(at..at.checked_add(2)?)?.try_into().ok()?,
    ))
}

fn u32_at(data: &[u8], at: usize) -> Option<u32> {
    Some(u32::from_le_bytes(
        data.get(at..at.checked_add(4)?)?.try_into().ok()?,
    ))
}

fn read<const N: usize>(file: &File, at: u64) -> Result<[u8; N]> {
    let mut data = [0; N];
    file.read_exact_at(&mut data, at)?;
    Ok(data)
}

fn number(file: &File, at: u64) -> Result<u32> {
    Ok(u32::from_le_bytes(read(file, at)?))
}

fn short(file: &File, at: u64) -> Result<u16> {
    Ok(u16::from_le_bytes(read(file, at)?))
}

fn invalid(text: &str) -> Error {
    Error::new(ErrorKind::InvalidData, text)
}

struct Section {
    address: u32,
    length: u32,
    offset: u32,
}

fn place(sections: &[Section], address: u32) -> Option<u64> {
    let within = |s: &&Section| {
        address
            .checked_sub(s.address)
            .is_some_and(|into| into < s.length)
    };
    let section = sections.iter().find(within)?;
    Some(u64::from(address - section.address) + u64::from(section.offset))
}

/// (major, minor) of a 64-bit Windows module, from its version resource.
pub fn file_version(path: &Path) -> Result<Option<(u16, u16)>> {
    let file = File::open(path)?;
    let header = u64::from(number(&file, 0x3C)?);
    if &read::<4>(&file, header)? != b"PE\0\0" || short(&file, header + 24)? != 0x20B {
        return Err(invalid("not a 64-bit Windows module"));
    }
    let count = u64::from(short(&file, header + 6)?);
    let table = header + 24 + u64::from(short(&file, header + 20)?);
    let resources = number(&file, header + 24 + 112 + 16)?;
    let mut sections = Vec::new();
    for index in 0..count {
        let row = table + 40 * index;
        sections.push(Section {
            length: number(&file, row + 8)?.max(number(&file, row + 16)?),
            address: number(&file, row + 12)?,
            offset: number(&file, row + 20)?,
        });
    }
    let base = place(&sections, resources).ok_or_else(|| invalid("no resources"))?;
    let entries = |table: u64| -> Result<Vec<(u32, u64)>> {
        let total = u64::from(short(&file, table + 12)?) + u64::from(short(&file, table + 14)?);
        (0..total)
            .map(|index| {
                let row = table + 16 + 8 * index;
                Ok((
                    number(&file, row)?,
                    base + u64::from(number(&file, row + 4)? & 0x7FFF_FFFF),
                ))
            })
            .collect()
    };
    for (kind, names) in entries(base)? {
        if kind != VERSION_RESOURCE {
            continue;
        }
        for (_, languages) in entries(names)? {
            let row = base + u64::from(number(&file, languages + 16 + 4)? & 0x7FFF_FFFF);
            let at = place(&sections, number(&file, row)?)
                .ok_or_else(|| invalid("resource outside the file"))?;
            // A version resource is about a kilobyte.
            let mut block = vec![0; number(&file, row + 4)?.min(1 << 20) as usize];
            let mut have = 0;
            while have < block.len() {
                match file.read_at(&mut block[have..], at + have as u64)? {
                    0 => break,
                    n => have += n,
                }
            }
            block.truncate(have);
            let fixed = block
                .windows(4)
                .position(|four| four == 0xFEEF_04BDu32.to_le_bytes());
            if let Some(high) = fixed.and_then(|fixed| u32_at(&block, fixed + 8)) {
                return Ok(Some(((high >> 16) as u16, high as u16)));
            }
        }
    }
    Ok(None)
}

/// Whether a file is a .NET assembly that a 64-bit program can load.
pub fn compilable(path: &Path) -> Result<bool> {
    let file = File::open(path)?;
    let page = |at: u64| -> Result<Vec<u8>> {
        let mut data = vec![0; 4096];
        let mut have = 0;
        while have < data.len() {
            match file.read_at(&mut data[have..], at + have as u64)? {
                0 => break,
                n => have += n,
            }
        }
        data.truncate(have);
        Ok(data)
    };
    let start = page(0)?;
    if !start.starts_with(b"MZ") {
        return Ok(false);
    }
    let Some(header) = u32_at(&start, 60) else {
        return Ok(false);
    };
    let header = page(header.into())?;
    let flags = clr_flags_offset(&header)
        .and_then(|(machine, at)| Some((machine, number(&file, at).ok()?)));
    Ok(flags.is_some_and(|(machine, flags)| {
        machine == AMD64 || (machine == I386 && flags & IL_ONLY != 0 && flags & NEEDS_32_BIT == 0)
    }))
}

/// The machine of a module and where the flags of its CLR header lie in the file.
fn clr_flags_offset(header: &[u8]) -> Option<(u16, u64)> {
    if !header.starts_with(b"PE\0\0") {
        return None;
    }
    let (machine, count) = (u16_at(header, 4)?, u16_at(header, 6)?);
    let size = usize::from(u16_at(header, 20)?);
    let directories = match u16_at(header, 24)? {
        0x10B => 96,
        0x20B => 112,
        _ => return None,
    };
    let at = 24 + directories + 8 * CLR_HEADER;
    if at + 8 > 24 + size {
        return None;
    }
    let (address, length) = (u32_at(header, at)?, u32_at(header, at + 4)?);
    if address == 0 || length == 0 {
        return None;
    }
    let mut sections = Vec::new();
    for index in 0..usize::from(count) {
        let row = 24 + size + 40 * index;
        if header.len() < row + 40 {
            break;
        }
        sections.push(Section {
            length: u32_at(header, row + 8)?.max(u32_at(header, row + 16)?),
            address: u32_at(header, row + 12)?,
            offset: u32_at(header, row + 20)?,
        });
    }
    Some((machine, place(&sections, address)? + 16))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::files::TempFolder;

    #[test]
    fn damaged_modules_are_refused_not_followed() {
        let temp = TempFolder::new(&std::env::temp_dir(), "pe-").unwrap();
        let path = temp.0.join("x.dll");
        let mut data = vec![0u8; 700];
        data[..2].copy_from_slice(b"MZ");
        data[60..64].copy_from_slice(&64u32.to_le_bytes());
        data[64..68].copy_from_slice(b"PE\0\0");
        data[70..72].copy_from_slice(&u16::MAX.to_le_bytes());
        data[84..86].copy_from_slice(&240u16.to_le_bytes());
        data[88..90].copy_from_slice(&0x20Bu16.to_le_bytes());
        for cut in 0..data.len() {
            std::fs::write(&path, &data[..cut]).unwrap();
            assert!(!matches!(file_version(&path), Ok(Some(_))));
            assert!(!compilable(&path).unwrap());
        }
        for byte in 64..data.len() {
            let mut wild = data.clone();
            wild[byte] = 0xFF;
            std::fs::write(&path, &wild).unwrap();
            let _ = (file_version(&path), compilable(&path));
        }
    }
}
