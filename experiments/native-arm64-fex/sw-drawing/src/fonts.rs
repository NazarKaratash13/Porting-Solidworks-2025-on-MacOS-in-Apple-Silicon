//! Finds the TrueType fonts a drawing names, or the closest ones, and cuts them down to the used glyphs.

use std::collections::{BTreeSet, HashMap};
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use ttf_parser::{Face, GlyphId};

static FOLDERS: Mutex<Vec<PathBuf>> = Mutex::new(Vec::new());
static INDEX: Mutex<Option<Vec<Entry>>> = Mutex::new(None);

/// Fonts used when the one of the drawing is missing, the first with the needed letters wins. Arial has Cyrillic
/// and comes with macOS; the others cover Linux and rare signs.
const FALLBACK: [&str; 7] = [
    "arial",
    "helvetica neue",
    "liberation sans",
    "dejavu sans",
    "arial unicode ms",
    "apple symbols",
    "noto sans",
];

#[derive(Debug, Clone)]
struct Entry {
    family: String,
    bold: bool,
    italic: bool,
    path: PathBuf,
    index: u32,
}

/// Adds a folder with fonts for drawings converted from now on.
pub fn add_folder(path: &Path) {
    let mut folders = FOLDERS.lock().unwrap_or_else(|e| e.into_inner());
    if !folders.iter().any(|f| f == path) {
        folders.push(path.to_owned());
        *INDEX.lock().unwrap_or_else(|e| e.into_inner()) = None;
    }
}

fn folders() -> Vec<PathBuf> {
    let mut all = FOLDERS.lock().unwrap_or_else(|e| e.into_inner()).clone();
    if let Some(home) = std::env::var_os("HOME") {
        all.push(Path::new(&home).join("Library/Fonts"));
    }
    let system = [
        "/Library/Fonts",
        "/System/Library/Fonts/Supplemental",
        "/System/Library/Fonts",
        "/usr/share/fonts/truetype",
    ];
    all.extend(system.iter().map(PathBuf::from));
    all
}

fn index() -> Vec<Entry> {
    let folders = folders();
    let mut index = INDEX.lock().unwrap_or_else(|e| e.into_inner());
    index
        .get_or_insert_with(|| {
            let mut out = Vec::new();
            for folder in folders {
                scan(&folder, 0, &mut out);
            }
            out
        })
        .clone()
}

fn scan(folder: &Path, depth: u32, out: &mut Vec<Entry>) {
    let Ok(entries) = std::fs::read_dir(folder) else {
        return;
    };
    let mut paths: Vec<PathBuf> = entries.flatten().map(|e| e.path()).collect();
    paths.sort();
    for path in paths {
        let ext = path
            .extension()
            .map(|e| e.to_string_lossy().to_lowercase())
            .unwrap_or_default();
        if ext == "ttf" || ext == "ttc" {
            let _ = names(&path, out);
        } else if ext.is_empty() && depth < 2 && path.is_dir() {
            scan(&path, depth + 1, out);
        }
    }
}

fn be16(b: &[u8], at: usize) -> Option<usize> {
    Some(u16::from_be_bytes(b.get(at..at + 2)?.try_into().ok()?) as usize)
}
fn be32(b: &[u8], at: usize) -> Option<usize> {
    Some(u32::from_be_bytes(b.get(at..at + 4)?.try_into().ok()?) as usize)
}

/// Reads only the name table and the style bits: a font folder has hundreds of megabytes.
fn names(path: &Path, out: &mut Vec<Entry>) -> Option<()> {
    let mut file = File::open(path).ok()?;
    let mut part = |at: usize, len: usize| -> Option<Vec<u8>> {
        let mut buf = vec![0; len.min(1 << 20)];
        file.seek(SeekFrom::Start(at as u64)).ok()?;
        file.read_exact(&mut buf).ok()?;
        Some(buf)
    };
    let head = part(0, 12)?;
    let starts: Vec<usize> = if head.starts_with(b"ttcf") {
        let n = be32(&head, 8)?.min(64);
        let list = part(12, 4 * n)?;
        (0..n).filter_map(|i| be32(&list, 4 * i)).collect()
    } else {
        vec![0]
    };
    for (index, start) in starts.into_iter().enumerate() {
        let count = be16(&part(start, 12)?, 4)?;
        let tables = part(start + 12, 16 * count)?;
        let table = |tag: &[u8; 4]| {
            tables
                .as_chunks::<16>()
                .0
                .iter()
                .find(|t| &t[..4] == tag)
                .and_then(|t| Some((be32(t, 8)?, be32(t, 12)?)))
        };
        // Only outlines in TrueType form can be embedded by this crate.
        if table(b"glyf").is_none() {
            continue;
        }
        let (Some(name), Some(head)) = (table(b"name"), table(b"head")) else {
            continue;
        };
        let style = be16(&part(head.0, 54)?, 44)?;
        let name = part(name.0, name.1)?;
        let mut families = BTreeSet::new();
        let strings = be16(&name, 4)?;
        for i in 0..be16(&name, 2)? {
            let at = 6 + 12 * i;
            let (Some(platform), Some(id), Some(len), Some(offset)) = (
                be16(&name, at),
                be16(&name, at + 6),
                be16(&name, at + 8),
                be16(&name, at + 10),
            ) else {
                break;
            };
            if id != 1 && id != 16 {
                continue;
            }
            let Some(raw) = name.get(strings + offset..strings + offset + len) else {
                continue;
            };
            let text = if platform == 1 {
                raw.iter().map(|&b| b as char).collect()
            } else {
                String::from_utf16_lossy(
                    &raw.as_chunks::<2>()
                        .0
                        .iter()
                        .map(|c| u16::from_be_bytes(*c))
                        .collect::<Vec<_>>(),
                )
            };
            families.insert(text.trim().to_lowercase());
        }
        for family in families {
            out.push(Entry {
                family,
                bold: style & 1 != 0,
                italic: style & 2 != 0,
                path: path.to_owned(),
                index: index as u32,
            });
        }
    }
    Some(())
}

pub struct Font {
    data: Vec<u8>,
    index: u32,
    pub units: f64,
    /// From the baseline down to the bottom of a line, in ems.
    pub descent: f64,
    symbol: bool,
    /// Glyphs in use, with a character each stands for.
    pub used: HashMap<u16, char>,
}

impl Font {
    fn load(path: &Path, index: u32) -> Option<Font> {
        let data = std::fs::read(path).ok()?;
        let face = Face::parse(&data, index).ok()?;
        // Fonts whose licence forbids embedding are not used.
        if face.permissions() == Some(ttf_parser::Permissions::Restricted) {
            return None;
        }
        let units = f64::from(face.units_per_em());
        let bottom = face
            .tables()
            .os2
            .map_or(face.descender(), |t| t.windows_descender());
        let descent = f64::from(bottom).abs() / units;
        let symbol = face.tables().cmap.is_some_and(|c| {
            c.subtables
                .into_iter()
                .all(|t| t.platform_id != ttf_parser::PlatformId::Windows || t.encoding_id == 0)
        });
        Some(Font {
            data,
            index,
            units,
            descent,
            symbol,
            used: HashMap::new(),
        })
    }

    pub fn face(&self) -> Option<Face<'_>> {
        Face::parse(&self.data, self.index).ok()
    }

    pub fn glyph(face: &Face, symbol: bool, c: char) -> Option<GlyphId> {
        let found = face.glyph_index(c);
        // Symbol fonts keep their signs at U+F000.
        found.or_else(|| {
            (symbol && (c as u32) < 0x100)
                .then(|| face.glyph_index(char::from_u32(0xf000 + c as u32)?))?
        })
    }

    /// The font with only the used glyphs, in the same order, so glyph numbers stay valid.
    pub fn subset(&self) -> Option<Vec<u8>> {
        let data = &self.data;
        let start = if data.starts_with(b"ttcf") {
            be32(data, 12 + 4 * self.index as usize)?
        } else {
            0
        };
        let count = be16(data, start + 4)?;
        let table = |tag: &[u8]| -> Option<&[u8]> {
            let entry = (0..count)
                .filter_map(|i| data.get(start + 12 + 16 * i..start + 28 + 16 * i))
                .find(|t| &t[..4] == tag)?;
            let at = be32(entry, 8)?;
            data.get(at..at.checked_add(be32(entry, 12)?)?)
        };
        let mut head = table(b"head")?.to_vec();
        let (glyf, loca) = (table(b"glyf")?, table(b"loca")?);
        let long = be16(&head, 50)? != 0;
        let glyphs = be16(table(b"maxp")?, 4)?;
        let place = |g: usize| {
            if long {
                be32(loca, 4 * g)
            } else {
                be16(loca, 2 * g).map(|v| 2 * v)
            }
        };
        let body = |g: usize| -> Option<&[u8]> { glyf.get(place(g)?..place(g + 1)?) };

        let mut keep: BTreeSet<usize> = self.used.keys().map(|&g| g as usize).collect();
        keep.insert(0);
        let mut todo: Vec<usize> = keep.iter().copied().collect();
        while let Some(g) = todo.pop() {
            for part in parts(body(g).unwrap_or(&[])) {
                if part < glyphs && keep.insert(part) {
                    todo.push(part);
                }
            }
        }
        let mut new_glyf = Vec::new();
        let mut new_loca = Vec::with_capacity(4 * glyphs + 4);
        for g in 0..glyphs {
            new_loca.extend_from_slice(&(new_glyf.len() as u32).to_be_bytes());
            if keep.contains(&g) {
                new_glyf.extend_from_slice(body(g).unwrap_or(&[]));
                new_glyf.resize(new_glyf.len().next_multiple_of(4), 0);
            }
        }
        new_loca.extend_from_slice(&(new_glyf.len() as u32).to_be_bytes());
        head[8..12].fill(0);
        head[50..52].copy_from_slice(&1u16.to_be_bytes());

        let mut tables: Vec<(&[u8], &[u8])> =
            vec![(b"glyf", &new_glyf), (b"head", &head), (b"loca", &new_loca)];
        for tag in [&b"cvt "[..], b"fpgm", b"hhea", b"hmtx", b"maxp", b"prep"] {
            if let Some(t) = table(tag) {
                tables.push((tag, t));
            }
        }
        tables.sort_by(|a, b| a.0.cmp(b.0));
        Some(assemble(&tables))
    }
}

/// The glyphs a composite glyph is made of.
fn parts(glyph: &[u8]) -> Vec<usize> {
    let mut out = Vec::new();
    if be16(glyph, 0).is_none_or(|n| n < 0x8000) {
        return out;
    }
    let mut at = 10;
    while let (Some(flags), Some(part)) = (be16(glyph, at), be16(glyph, at + 2)) {
        out.push(part);
        at += if flags & 1 != 0 { 8 } else { 6 };
        at += match flags {
            f if f & 0x08 != 0 => 2,
            f if f & 0x40 != 0 => 4,
            f if f & 0x80 != 0 => 8,
            _ => 0,
        };
        if flags & 0x20 == 0 {
            break;
        }
    }
    out
}

fn assemble(tables: &[(&[u8], &[u8])]) -> Vec<u8> {
    let n = tables.len() as u16;
    let power = n.ilog2() as u16;
    let mut out = vec![0, 1, 0, 0];
    for v in [n, 16 << power, power, n * 16 - (16 << power)] {
        out.extend_from_slice(&v.to_be_bytes());
    }
    let mut at = 12 + 16 * tables.len();
    for (tag, body) in tables {
        let sum = body.chunks(4).fold(0u32, |sum, c| {
            let mut word = [0; 4];
            word[..c.len()].copy_from_slice(c);
            sum.wrapping_add(u32::from_be_bytes(word))
        });
        out.extend_from_slice(tag);
        for v in [sum, at as u32, body.len() as u32] {
            out.extend_from_slice(&v.to_be_bytes());
        }
        at += body.len().next_multiple_of(4);
    }
    for (_, body) in tables {
        out.extend_from_slice(body);
        out.resize(out.len().next_multiple_of(4), 0);
    }
    out
}

/// A run of glyphs of one font.
pub struct Glyph {
    pub font: usize,
    pub id: u16,
    /// Advance in ems.
    pub advance: f64,
}

/// The fonts of one document.
#[derive(Default)]
pub struct Fonts {
    pub loaded: Vec<Font>,
    by_file: HashMap<(PathBuf, u32), Option<usize>>,
    index: Option<Vec<Entry>>,
}

impl Fonts {
    pub fn new() -> Self {
        Self::default()
    }

    /// The font for a name and style: number, and whether it is the named one.
    fn find(&mut self, family: &str, bold: bool, italic: bool) -> Option<usize> {
        let family = family.to_lowercase();
        let index = self.index.get_or_insert_with(index);
        let best = index
            .iter()
            .filter(|e| e.family == family)
            .min_by_key(|e| u8::from(e.bold != bold) * 2 + u8::from(e.italic != italic))?;
        let key = (best.path.clone(), best.index);
        if let Some(known) = self.by_file.get(&key) {
            return *known;
        }
        let loaded = Font::load(&key.0, key.1).map(|font| {
            self.loaded.push(font);
            self.loaded.len() - 1
        });
        self.by_file.insert(key, loaded);
        loaded
    }

    /// The glyphs of a text, one per character, and whether all are in the font the drawing names.
    pub fn shape(
        &mut self,
        text: &str,
        family: &str,
        bold: bool,
        italic: bool,
    ) -> (Vec<Option<Glyph>>, bool) {
        let named = self.find(family, bold, italic);
        let mut exact = named.is_some();
        let mut chain: Vec<usize> = named.into_iter().collect();
        let mut fallback = FALLBACK.iter();
        let mut out = Vec::new();
        for c in text.chars() {
            let mut i = 0;
            let glyph = loop {
                if i == chain.len() {
                    let Some(family) = fallback.next() else {
                        break None;
                    };
                    chain.extend(self.find(family, bold, italic));
                    continue;
                }
                let font = &mut self.loaded[chain[i]];
                let found = font.face().and_then(|face| {
                    let id = Font::glyph(&face, font.symbol, c)?;
                    Some((
                        id.0,
                        f64::from(face.glyph_hor_advance(id).unwrap_or(0)) / font.units,
                    ))
                });
                if let Some((id, advance)) = found {
                    font.used.entry(id).or_insert(c);
                    exact &= named == Some(chain[i]);
                    break Some(Glyph {
                        font: chain[i],
                        id,
                        advance,
                    });
                }
                i += 1;
            };
            exact &= glyph.is_some();
            out.push(glyph);
        }
        (out, exact)
    }
}
