//! A zip archive without compression (the pictures inside are compressed already): enough to
//! pack a reference run on a Windows computer without any tool installed there.

use std::fs;
use std::io::Write;
use std::path::Path;

struct Entry {
    name: String,
    crc: u32,
    size: u32,
    offset: u32,
}

/// Every file under `dir` (paths inside the archive relative to it, with "/"), into `out`.
pub fn pack(dir: &Path, out: &Path) -> std::io::Result<usize> {
    let mut files = Vec::new();
    collect(dir, dir, &mut files)?;
    files.sort();
    let mut zip = std::io::BufWriter::new(fs::File::create(out)?);
    let mut entries = Vec::new();
    let mut offset: u64 = 0;
    for (name, path) in &files {
        let data = fs::read(path)?;
        if data.len() as u64 >= u32::MAX as u64 || offset >= u32::MAX as u64 {
            return Err(std::io::Error::other("файл больше 4 ГБ: zip без ZIP64"));
        }
        let crc = crc32fast::hash(&data);
        let header = local_header(name, crc, data.len() as u32);
        zip.write_all(&header)?;
        zip.write_all(&data)?;
        entries.push(Entry { name: name.clone(), crc, size: data.len() as u32, offset: offset as u32 });
        offset += (header.len() + data.len()) as u64;
    }
    let start = offset as u32;
    let mut directory = Vec::new();
    for e in &entries {
        directory.extend_from_slice(&0x0201_4b50u32.to_le_bytes());
        directory.extend_from_slice(&20u16.to_le_bytes()); // made by
        directory.extend_from_slice(&20u16.to_le_bytes()); // needed
        directory.extend_from_slice(&0x0800u16.to_le_bytes()); // names in UTF-8
        directory.extend_from_slice(&0u16.to_le_bytes()); // stored
        directory.extend_from_slice(&0u32.to_le_bytes()); // time and date
        directory.extend_from_slice(&e.crc.to_le_bytes());
        directory.extend_from_slice(&e.size.to_le_bytes());
        directory.extend_from_slice(&e.size.to_le_bytes());
        directory.extend_from_slice(&(e.name.len() as u16).to_le_bytes());
        directory.extend_from_slice(&[0; 8]); // extra, comment, disk, internal attributes
        directory.extend_from_slice(&[0; 4]); // external attributes
        directory.extend_from_slice(&e.offset.to_le_bytes());
        directory.extend_from_slice(e.name.as_bytes());
    }
    zip.write_all(&directory)?;
    let mut end = Vec::new();
    end.extend_from_slice(&0x0605_4b50u32.to_le_bytes());
    end.extend_from_slice(&[0; 4]);
    end.extend_from_slice(&(entries.len() as u16).to_le_bytes());
    end.extend_from_slice(&(entries.len() as u16).to_le_bytes());
    end.extend_from_slice(&(directory.len() as u32).to_le_bytes());
    end.extend_from_slice(&start.to_le_bytes());
    end.extend_from_slice(&0u16.to_le_bytes());
    zip.write_all(&end)?;
    zip.flush()?;
    Ok(entries.len())
}

fn local_header(name: &str, crc: u32, size: u32) -> Vec<u8> {
    let mut h = Vec::new();
    h.extend_from_slice(&0x0403_4b50u32.to_le_bytes());
    h.extend_from_slice(&20u16.to_le_bytes());
    h.extend_from_slice(&0x0800u16.to_le_bytes());
    h.extend_from_slice(&0u16.to_le_bytes());
    h.extend_from_slice(&0u32.to_le_bytes());
    h.extend_from_slice(&crc.to_le_bytes());
    h.extend_from_slice(&size.to_le_bytes());
    h.extend_from_slice(&size.to_le_bytes());
    h.extend_from_slice(&(name.len() as u16).to_le_bytes());
    h.extend_from_slice(&0u16.to_le_bytes());
    h.extend_from_slice(name.as_bytes());
    h
}

fn collect(root: &Path, dir: &Path, out: &mut Vec<(String, std::path::PathBuf)>) -> std::io::Result<()> {
    for entry in fs::read_dir(dir)? {
        let path = entry?.path();
        if path.is_dir() {
            collect(root, &path, out)?;
        } else if let Ok(rel) = path.strip_prefix(root) {
            let name = rel.components().map(|c| c.as_os_str().to_string_lossy().into_owned()).collect::<Vec<_>>().join("/");
            out.push((name, path));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_folder_packs_into_a_zip_that_unzip_accepts() {
        let base = std::env::temp_dir().join(format!("zipstore-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(base.join("in/windows")).unwrap();
        std::fs::write(base.join("in/events.jsonl"), "{\"t\":\"done\"}\n").unwrap();
        std::fs::write(base.join("in/windows/0001 окно.png"), vec![7u8; 5000]).unwrap();
        assert_eq!(super::pack(&base.join("in"), &base.join("out.zip")).unwrap(), 2);
        if std::path::Path::new("/usr/bin/unzip").exists() {
            let test = std::process::Command::new("/usr/bin/unzip").arg("-t").arg(base.join("out.zip")).output().unwrap();
            assert!(test.status.success(), "{}", String::from_utf8_lossy(&test.stdout));
        }
        let _ = std::fs::remove_dir_all(&base);
    }
}
