//! `Contents/CusProps`: the properties as SOLIDWORKS 2025 keeps them, an MFC archive.
//!
//! Files with `IsCPReArchEnabled` = 1 hold every property twice, here and in `docProps/custom.xml`, and both
//! must say the same. Everything read is written back byte for byte; anything unexpected is an error, so a
//! file this code does not fully understand is never changed.

use crate::{CoreError, CoreResult};

const MANAGER: &str = "moCusPropMgr_c";
const CONTAINER: &str = "moCusPropContainer_c";
const FILE: &str = "moFilePropContainer_c";
const ASSEMBLY_FILE: &str = "moAssyFilePropContainer_c";
const LISTS: &str = "suObList";
const LIST: &str = "moAdvCusPropList_c";
const PROPERTY: &str = "moAdvCusProp_c";
const TEXT: &str = "moCusPropStringElem_c";
const MASS: &str = "moCusPropMassPropEle_c";
const CUT_LIST: &str = "moCutListPropContainer_c";

#[derive(Debug, Clone, PartialEq)]
enum Element {
    Text(String),
    Mass { expression: String, value: String, rest: [u8; 12] },
}

#[derive(Debug, Clone, PartialEq)]
pub struct Property {
    pub name: String,
    pub expression: String,
    pub value: String,
    elements: Vec<Element>,
    id: i32,
    kind: u32,
}

#[derive(Debug, Clone, PartialEq)]
struct Entry {
    configuration: u32,
    class: String,
    list: Option<Vec<Property>>,
    cut_list: bool,
    flag: u32,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Properties {
    entries: Vec<Entry>,
}

fn unknown(what: &str) -> CoreError {
    CoreError::new("document_structure", format!("CusProps: {what}"))
}

struct Reader<'a> {
    bytes: &'a [u8],
    at: usize,
    /// Classes and objects share one numbering, from 1.
    names: Vec<Option<String>>,
}

impl<'a> Reader<'a> {
    fn take(&mut self, n: usize) -> CoreResult<&'a [u8]> {
        let part = self.bytes.get(self.at..self.at + n).ok_or_else(|| unknown("ends early"))?;
        self.at += n;
        Ok(part)
    }
    fn u16(&mut self) -> CoreResult<u16> {
        Ok(u16::from_le_bytes(self.take(2)?.try_into().unwrap()))
    }
    fn u32(&mut self) -> CoreResult<u32> {
        Ok(u32::from_le_bytes(self.take(4)?.try_into().unwrap()))
    }
    fn expect(&mut self, wanted: &[u8]) -> CoreResult<()> {
        let at = self.at;
        if self.take(wanted.len())? == wanted {
            Ok(())
        } else {
            Err(unknown(&format!("unexpected bytes at {at}")))
        }
    }
    fn string(&mut self) -> CoreResult<String> {
        self.expect(&[0xff, 0xfe, 0xff])?;
        let mut length = self.take(1)?[0] as usize;
        if length == 0xff {
            length = self.u16()? as usize;
            if length >= 0xfffe {
                return Err(unknown("a very long string"));
            }
        }
        let units: Vec<u16> = self.take(length * 2)?.chunks(2).map(|c| u16::from_le_bytes([c[0], c[1]])).collect();
        String::from_utf16(&units).map_err(|_| unknown("broken text"))
    }
    /// The class of the next object, None for a null pointer.
    fn object(&mut self) -> CoreResult<Option<String>> {
        let tag = self.u16()?;
        let name = match tag {
            0 => return Ok(None),
            0xffff => {
                if self.u16()? != 1 {
                    return Err(unknown("another class version"));
                }
                let length = self.u16()? as usize;
                let name = String::from_utf8(self.take(length)?.to_vec()).map_err(|_| unknown("class name"))?;
                self.names.push(Some(name.clone()));
                name
            }
            t if t & 0x8000 != 0 => {
                let index = (t & 0x7fff) as usize;
                self.names.get(index.wrapping_sub(1)).cloned().flatten().ok_or_else(|| unknown("class reference"))?
            }
            _ => return Err(unknown("object reference")),
        };
        self.names.push(None);
        Ok(Some(name))
    }
    fn is(&mut self, class: &str) -> CoreResult<()> {
        match self.object()? {
            Some(c) if c == class => Ok(()),
            other => Err(unknown(&format!("{other:?} instead of {class}"))),
        }
    }
}

#[derive(Default)]
struct Writer {
    bytes: Vec<u8>,
    names: Vec<Option<String>>,
}

impl Writer {
    fn u16(&mut self, v: u16) {
        self.bytes.extend_from_slice(&v.to_le_bytes());
    }
    fn u32(&mut self, v: u32) {
        self.bytes.extend_from_slice(&v.to_le_bytes());
    }
    fn string(&mut self, s: &str) -> CoreResult<()> {
        let units: Vec<u16> = s.encode_utf16().collect();
        self.bytes.extend_from_slice(&[0xff, 0xfe, 0xff]);
        match units.len() {
            n if n < 0xff => self.bytes.push(n as u8),
            n if n < 0xfffe => {
                self.bytes.push(0xff);
                self.u16(n as u16);
            }
            _ => return Err(CoreError::bad_args("the value is too long")),
        }
        units.iter().for_each(|u| self.u16(*u));
        Ok(())
    }
    fn object(&mut self, class: &str) -> CoreResult<()> {
        match self.names.iter().position(|n| n.as_deref() == Some(class)) {
            Some(i) if i + 1 < 0x7fff => self.u16(0x8000 | (i as u16 + 1)),
            Some(_) => return Err(unknown("too many objects")),
            None => {
                self.u16(0xffff);
                self.u16(1);
                self.u16(class.len() as u16);
                self.bytes.extend_from_slice(class.as_bytes());
                self.names.push(Some(class.to_string()));
            }
        }
        self.names.push(None);
        Ok(())
    }
}

impl Property {
    fn read(r: &mut Reader) -> CoreResult<Self> {
        r.is(PROPERTY)?;
        let mut elements = Vec::new();
        for _ in 0..r.u16()? {
            elements.push(match r.object()?.as_deref() {
                Some(TEXT) => Element::Text(r.string()?),
                Some(MASS) => Element::Mass { expression: r.string()?, value: r.string()?, rest: r.take(12)?.try_into().unwrap() },
                other => return Err(unknown(&format!("a value of kind {other:?}"))),
            });
        }
        let (id, kind, name) = (r.u32()? as i32, r.u32()?, r.string()?);
        r.expect(&[0; 4])?;
        let (expression, value) = (r.string()?, r.string()?);
        r.expect(&[0xff, 0xff, 0xff, 0xff, 1, 0, 0, 0, 0, 0, 0, 0])?;
        Ok(Self { name, expression, value, elements, id, kind })
    }

    fn write(&self, w: &mut Writer) -> CoreResult<()> {
        w.object(PROPERTY)?;
        w.u16(self.elements.len() as u16);
        for e in &self.elements {
            match e {
                Element::Text(s) => {
                    w.object(TEXT)?;
                    w.string(s)?;
                }
                Element::Mass { expression, value, rest } => {
                    w.object(MASS)?;
                    w.string(expression)?;
                    w.string(value)?;
                    w.bytes.extend_from_slice(rest);
                }
            }
        }
        w.u32(self.id as u32);
        w.u32(self.kind);
        w.string(&self.name)?;
        w.u32(0);
        w.string(&self.expression)?;
        w.string(&self.value)?;
        w.bytes.extend_from_slice(&[0xff, 0xff, 0xff, 0xff, 1, 0, 0, 0, 0, 0, 0, 0]);
        Ok(())
    }

    /// Typed text, not something SOLIDWORKS calculates.
    pub fn is_text(&self) -> bool {
        self.expression == self.value
            && match &self.elements[..] {
                [] => self.value.is_empty(),
                [Element::Text(s)] => *s == self.value,
                _ => false,
            }
    }
}

impl Properties {
    pub fn parse(bytes: &[u8]) -> CoreResult<Self> {
        let mut r = Reader { bytes, at: 0, names: Vec::new() };
        r.is(MANAGER)?;
        let last = r.u32()? as i32;
        r.expect(&[1, 0, 0, 0])?;
        let mut entries = Vec::new();
        for _ in 0..r.u32()? {
            let configuration = r.u32()?;
            r.is(CONTAINER)?;
            let class = r.object()?.filter(|c| c == FILE || c == ASSEMBLY_FILE).ok_or_else(|| unknown("container"))?;
            let list = match r.object()?.as_deref() {
                None => None,
                Some(LISTS) => {
                    r.expect(&[1, 0])?;
                    r.is(LIST)?;
                    let count = r.u16()?;
                    Some((0..count).map(|_| Property::read(&mut r)).collect::<CoreResult<Vec<_>>>()?)
                }
                _ => return Err(unknown("list")),
            };
            r.expect(&[0; 2])?;
            let cut_list = match r.object()?.as_deref() {
                None => false,
                Some(CUT_LIST) => {
                    r.expect(&[0; 8])?;
                    true
                }
                _ => return Err(unknown("cut list")),
            };
            r.expect(&[0; 2])?;
            entries.push(Entry { configuration, class, list, cut_list, flag: r.u32()? });
        }
        r.expect(&[0])?;
        let result = Self { entries };
        if r.at != bytes.len() || result.last_id() != last || result.serialize()? != bytes {
            return Err(unknown("does not read back"));
        }
        Ok(result)
    }

    fn last_id(&self) -> i32 {
        self.iter().map(|p| p.id).max().unwrap_or(-1)
    }

    pub fn serialize(&self) -> CoreResult<Vec<u8>> {
        let mut w = Writer::default();
        w.object(MANAGER)?;
        w.u32(self.last_id() as u32);
        w.u32(1);
        w.u32(self.entries.len() as u32);
        for e in &self.entries {
            w.u32(e.configuration);
            w.object(CONTAINER)?;
            w.object(&e.class)?;
            match &e.list {
                None => w.u16(0),
                Some(list) => {
                    w.object(LISTS)?;
                    w.u16(1);
                    w.object(LIST)?;
                    w.u16(list.len() as u16);
                    list.iter().try_for_each(|p| p.write(&mut w))?;
                }
            }
            w.u16(0);
            if e.cut_list {
                w.object(CUT_LIST)?;
                w.bytes.extend_from_slice(&[0; 8]);
            } else {
                w.u16(0);
            }
            w.u16(0);
            w.u32(e.flag);
        }
        w.bytes.push(0);
        Ok(w.bytes)
    }

    pub fn iter(&self) -> impl Iterator<Item = &Property> {
        self.entries.iter().flat_map(|e| e.list.iter().flatten())
    }

    pub fn set(&mut self, name: &str, value: &str) -> CoreResult<()> {
        let mut found: Vec<&mut Property> =
            self.entries.iter_mut().flat_map(|e| e.list.iter_mut().flatten()).filter(|p| p.name == name).collect();
        if found.len() > 1 {
            return Err(unknown("the property is there twice"));
        }
        if let Some(p) = found.pop() {
            if !p.is_text() {
                return Err(CoreError::new("property_linked", name.to_string()));
            }
            p.expression = value.to_string();
            p.value = value.to_string();
            p.elements = vec![Element::Text(value.to_string())];
            return Ok(());
        }
        // Which configuration's container takes a new property is only known for documents with one.
        let id = self.last_id() + 1;
        let [entry] = &mut self.entries[..] else {
            return Err(CoreError::new("property_add_configurations", name.to_string()));
        };
        entry.list.get_or_insert_with(Vec::new).push(Property {
            name: name.to_string(),
            expression: value.to_string(),
            value: value.to_string(),
            elements: vec![Element::Text(value.to_string())],
            id,
            kind: 0x0b,
        });
        Ok(())
    }
}
