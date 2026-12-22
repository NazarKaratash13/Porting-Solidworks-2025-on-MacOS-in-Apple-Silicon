//! The documents here are built by the tests: SOLIDWORKS files cannot be in the repository. Set
//! `SW_DOCUMENTS` to a folder with copies of real ones to run `real_documents` over them.

use super::*;
use std::collections::BTreeMap;

const XML_OLD: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties><propertySection xmlns="" name="DocumentSummaryInformation"><property name="" pid="22" TypeID="0"><vt:bool>No</vt:bool></property></propertySection><propertySection xmlns="" name="UserDefinedProperties"><property name="" pid="1" TypeID="0"><vt:i2>65001</vt:i2></property><property name="Разработал" pid="3" IsEquation="False" TypeID="0"><vt:lpstr>Иванов &amp; Ко</vt:lpstr><FPVals><vt:lpstr>Иванов &amp; Ко</vt:lpstr></FPVals></property><property name="Масса" pid="4" IsEquation="False" TypeID="0"><vt:lpstr>0.118</vt:lpstr></property><property name="" pid="16777220" TypeID="0"><vt:lpstr>"SW-Mass@Деталь1.SLDPRT"</vt:lpstr></property><property name="Обозначение" pid="5" TypeID="0"><vt:lpstr>$PRPSHEET:"Обозначение"</vt:lpstr></property><property name="Готово" pid="6" TypeID="0"><vt:bool>No</vt:bool></property><propertyNameDictionaryElement name="" pid="0"></propertyNameDictionaryElement></propertySection></Properties>"#;

/// A document as SOLIDWORKS lays it out, with made-up records before, between and after the real ones.
fn document(streams: &[(&str, &[u8])]) -> Vec<u8> {
    let decoy = |out: &mut Vec<u8>, n: u8| {
        out.extend([n, 7, n, 9, 0x14, 0, 6, 0, 8, 0, 1, 2, 3, 4, 88, 9, 0, 0, 40, 0, 0, 0, 80, 0, 0, 0, 4, 0, 0, 0]);
        out.extend("Junk".bytes().map(|c| c.rotate_left(4)));
        out.extend([n; 40]);
    };
    let mut out = vec![1, 2, 3, 4, 0, 0, 0, 4];
    let mut directory = Vec::new();
    for (i, (name, data)) in streams.iter().enumerate() {
        decoy(&mut out, i as u8);
        let packed = miniz_oxide::deflate::compress_to_vec(data, 9);
        let name: Vec<u8> = name.bytes().map(|c| c.rotate_left(4)).collect();
        let mut common = vec![0x14, 0, 6, 0, 8, 0, 5, 5, 5, 5];
        for v in [container::crc32(data), packed.len() as u32, data.len() as u32] {
            common.extend(v.to_le_bytes());
        }
        common.extend((name.len() as u16).to_le_bytes());
        common.extend([0, 0]);
        directory.extend([0xaa, 0xbb, 0xcc, 0xdd, 0, 0]);
        directory.extend(&common);
        directory.extend([0; 10]);
        directory.extend((out.len() as u32 - 8).to_le_bytes());
        directory.extend(&name);
        if i == 0 {
            decoy(&mut directory, 0x77);
        }
        out.extend([0x11, 0x22, 0x33, 0x44]);
        out.extend(&common);
        out.extend(&name);
        out.extend(&packed);
    }
    let start = out.len() as u32 - 8;
    let n = (streams.len() as u16).to_le_bytes();
    out.extend(&directory);
    out.extend([9, 8, 7, 6, 0, 0, 0, 0, n[0], n[1], n[0], n[1]]);
    out.extend((directory.len() as u32).to_le_bytes());
    out.extend(start.to_le_bytes());
    out.extend([0, 0, 0xde, 0xad, 0xbe, 0xef, 0, 0, 0, 0, 1, 0, 1, 0, 9, 9, 0, 0, 5, 5, 0, 0, 0, 0]);
    out
}

fn mark(on: u8) -> Vec<u8> {
    format!(r#"<property name="IsCPReArchEnabled" pid="60"><vt:i4>{on}</vt:i4></property>"#).into_bytes()
}

fn old_document() -> Vec<u8> {
    document(&[("Contents/Definition", &[7; 5000]), (CUSTOM, XML_OLD.as_bytes()), (INFORMATION, &mark(0)), ("PreviewPNG", b"picture")])
}

/// The stream as SOLIDWORKS 2025 writes it for a part with one configuration and no properties.
fn empty_store() -> Vec<u8> {
    let mut b = Vec::new();
    let class = |b: &mut Vec<u8>, n: &str| {
        b.extend([0xff, 0xff, 1, 0, n.len() as u8, 0]);
        b.extend(n.bytes());
    };
    class(&mut b, "moCusPropMgr_c");
    b.extend([0xff, 0xff, 0xff, 0xff, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0]);
    class(&mut b, "moCusPropContainer_c");
    class(&mut b, "moFilePropContainer_c");
    b.extend([0; 4]);
    class(&mut b, "moCutListPropContainer_c");
    b.extend([0; 15]);
    b
}

fn new_document() -> Vec<u8> {
    let xml = r#"<Properties><propertySection xmlns="" name="UserDefinedProperties"><property name="" pid="1" TypeID="0"><vt:i2>65001</vt:i2></property><propertyNameDictionaryElement name="" pid="0"></propertyNameDictionaryElement></propertySection></Properties>"#;
    document(&[(BINARY, &empty_store()), (CUSTOM, xml.as_bytes()), (INFORMATION, &mark(1))])
}

fn change(name: &str, value: &str) -> Change {
    Change { name: name.into(), value: value.into() }
}

struct Folder(PathBuf);

impl Folder {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("port-swprops-{name}-{}", std::process::id()));
        fs::remove_dir_all(&dir).ok();
        fs::create_dir_all(&dir).unwrap();
        Self(dir)
    }
    fn file(&self, name: &str, bytes: &[u8]) -> PathBuf {
        let p = self.0.join(name);
        fs::write(&p, bytes).unwrap();
        p
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).ok();
    }
}

fn values(r: &Report) -> BTreeMap<&str, &str> {
    r.properties.iter().map(|p| (p.name.as_str(), p.value.as_str())).collect()
}

#[test]
fn reads_and_changes_the_xml_store() {
    let dir = Folder::new("old");
    let path = dir.file("Деталь.SLDPRT", &old_document());
    let r = read(&path).unwrap();
    assert_eq!(r.read_only, None);
    let editable: Vec<_> = r.properties.iter().filter(|p| p.editable).map(|p| p.name.as_str()).collect();
    assert_eq!(editable, ["Разработал"]);
    assert_eq!(r.properties[1].formula.as_deref(), Some("\"SW-Mass@Деталь1.SLDPRT\""));

    let r = write(&path, &[change("Разработал", "Петров <2>"), change("Номер \"А\"", "КП.01.001")], None).unwrap();
    assert_eq!(values(&r)["Разработал"], "Петров <2>");
    assert_eq!(values(&r)["Номер \"А\""], "КП.01.001");
    assert_eq!(values(&r)["Масса"], "0.118");
    let c = load(&path).unwrap();
    assert_eq!(c.read("Contents/Definition").unwrap(), [7; 5000]);
    assert_eq!(c.read("PreviewPNG").unwrap(), b"picture");
    let text = String::from_utf8(c.read(CUSTOM).unwrap()).unwrap();
    assert!(text.contains("<vt:lpstr>Петров &lt;2&gt;</vt:lpstr><FPVals><vt:lpstr>Петров &lt;2&gt;</vt:lpstr></FPVals>"));
    assert!(text.contains(r#"pid="7" IsEquation="False" TypeID="30""#));
}

#[test]
fn keeps_both_stores_of_new_documents_equal() {
    let dir = Folder::new("new");
    let path = dir.file("a.SLDPRT", &new_document());
    write(&path, &[change("Разработал", "Иванов"), change("Проверил", "")], None).unwrap();
    let long = "ж".repeat(300);
    let r = write(&path, &[change("Разработал", &long)], None).unwrap();
    assert_eq!(values(&r), BTreeMap::from([("Разработал", long.as_str()), ("Проверил", "")]));
    let (_, store) = inspect(&load(&path).unwrap()).unwrap();
    let store = store.unwrap();
    assert_eq!(store.iter().map(|p| p.value.as_str()).collect::<Vec<_>>(), [long.as_str(), ""]);
    assert!(store.iter().all(|p| p.is_text()));
}

#[test]
fn a_store_that_differs_or_is_not_understood_blocks_writing() {
    let dir = Folder::new("differs");
    let xml = XML_OLD.as_bytes();
    let differs = dir.file("a.SLDPRT", &document(&[(BINARY, &empty_store()), (CUSTOM, xml), (INFORMATION, &mark(1))]));
    let mut store = empty_store();
    let at = store.len() - 9;
    store[at] = 1;
    let strange = dir.file("b.SLDPRT", &document(&[(BINARY, &store), (CUSTOM, xml), (INFORMATION, &mark(1))]));
    for path in [differs, strange] {
        let before = fs::read(&path).unwrap();
        let r = read(&path).unwrap();
        assert_eq!(r.read_only.as_deref(), Some("document_structure"));
        assert!(r.properties.iter().all(|p| !p.editable));
        assert_eq!(write(&path, &[change("Разработал", "x")], None).unwrap_err().code, "document_structure");
        assert_eq!(fs::read(&path).unwrap(), before);
    }
}

#[test]
fn refuses_what_it_cannot_do() {
    let dir = Folder::new("refuses");
    let path = dir.file("a.SLDPRT", &old_document());
    let code = |c: Change| write(&path, &[change("Разработал", "x"), c], None).unwrap_err().code;
    assert_eq!(code(change("Масса", "1")), "property_linked");
    assert_eq!(code(change("Обозначение", "1")), "property_linked");
    assert_eq!(code(change("Готово", "1")), "property_not_text");
    assert_eq!(code(change("Разработал", "\"SW-Mass\"")), "property_formula");
    assert_eq!(code(change("Разработал", "$PRP:\"SW-File Name\"")), "property_formula");
    assert_eq!(code(change(" ", "1")), "bad_arguments");
    assert_eq!(code(change("a", "1\n2")), "bad_arguments");
    let lock = dir.file("~$a.SLDPRT", b"user");
    assert_eq!(code(change("Разработал", "y")), "document_open");
    assert_eq!(read(&path).unwrap().read_only.as_deref(), Some("document_open"));
    fs::remove_file(lock).unwrap();
    assert_eq!(fs::read(&path).unwrap(), old_document());
    assert_eq!(fs::read_dir(&dir.0).unwrap().count(), 1);

    let old = dir.file("old.SLDPRT", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest");
    assert_eq!(read(&old).unwrap_err().code, "document_old_format");
    assert_eq!(read(&dir.file("x.SLDPRT", b"text")).unwrap_err().code, "document_unknown");
}

#[test]
fn damaged_documents_are_errors() {
    let good = old_document();
    // Everything up to the end record is needed; the made-up bytes after it are not.
    let end = good.len() - 24;
    for cut in (0..end).step_by(7) {
        if let Ok(c) = Container::parse(good[..cut].to_vec()) {
            panic!("{} streams in the first {cut} bytes", c.streams.len());
        }
    }
    // One changed byte: refused, or read as the same thing. Never a panic.
    for at in (0..good.len()).step_by(11) {
        let mut bytes = good.clone();
        bytes[at] ^= 0x41;
        if let Ok(c) = Container::parse(bytes) {
            changed(&c, &[change("Разработал", "x")]).ok();
        }
    }
    let store = empty_store();
    for cut in 0..store.len() {
        assert!(binary::Properties::parse(&store[..cut]).is_err());
    }
}

#[test]
fn backups_are_limited() {
    let dir = Folder::new("backups");
    let path = dir.file("a.SLDPRT", &old_document());
    let kept = dir.0.join("kept");
    fs::create_dir_all(&kept).unwrap();
    fs::write(kept.join("mine.txt"), "x").unwrap();
    for i in 0..BACKUPS + 3 {
        write(&path, &[change("Разработал", &i.to_string())], Some(&kept)).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(2));
    }
    assert!(kept.join("mine.txt").exists());
    let mut names: Vec<_> = fs::read_dir(&kept).unwrap().flatten().map(|e| e.path()).filter(|p| !p.ends_with("mine.txt")).collect();
    names.sort();
    assert_eq!(names.len(), BACKUPS);
    assert_eq!(values(&read(names.last().unwrap()).unwrap())["Разработал"], (BACKUPS + 1).to_string());
}

/// Every document in `SW_DOCUMENTS`: change and add a property in memory, put the old value back.
#[test]
fn real_documents() {
    let Ok(dir) = std::env::var("SW_DOCUMENTS") else { return };
    let (mut written, mut refused) = (0, Vec::new());
    for entry in fs::read_dir(dir).unwrap().flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let c = load(&entry.path()).unwrap_or_else(|e| panic!("{name}: {e}"));
        for s in &c.streams {
            c.read(&s.name).unwrap_or_else(|e| panic!("{name}: {e}"));
        }
        let (xml, store) = match inspect(&c) {
            Ok(v) => v,
            Err(e) => {
                refused.push(format!("{name}: {e}"));
                continue;
            }
        };
        if let Some(p) = xml.properties().unwrap().iter().find(|p| p.text && p.formula.is_none()) {
            let new = changed(&c, &[change(&p.name, "Проверка — длинное значение")]).unwrap_or_else(|e| panic!("{name}: {e}"));
            let back = changed(&new, &[change(&p.name, &p.value)]).unwrap();
            if c.has(BINARY) {
                assert_eq!(c.read(BINARY).unwrap(), back.read(BINARY).unwrap(), "{name}");
            }
            written += 1;
        }
        if let Err(e) = changed(&c, &[change("Новое свойство", "Иванов")]) {
            refused.push(format!("{name}: {e} (store: {})", store.is_some()));
        }
    }
    println!("{written} changed and restored; refused: {refused:#?}");
}
