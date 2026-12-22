//! Writes the model as PDF 1.7: vectors stay vectors, text stays text (it can be searched and copied).

use crate::fonts::Fonts;
use crate::model::{Document, Image, Item, Path, Segment, Sheet, Text, P2};
use miniz_oxide::deflate::compress_to_vec_zlib;
use std::fmt::Write;

const PT: f64 = 72.0 / 25.4;

/// How far the letters of a usual font reach below the baseline, in ems.
const DESCENT: f64 = 0.22;

struct Writer {
    out: Vec<u8>,
    offsets: Vec<usize>,
}

impl Writer {
    fn reserve(&mut self) -> usize {
        self.offsets.push(0);
        self.offsets.len()
    }

    fn object(&mut self, id: usize, body: &str) {
        self.offsets[id - 1] = self.out.len();
        self.out
            .extend_from_slice(format!("{id} 0 obj\n{body}\nendobj\n").as_bytes());
    }

    fn stream(&mut self, id: usize, dict: &str, data: &[u8]) {
        let packed = compress_to_vec_zlib(data, 6);
        self.offsets[id - 1] = self.out.len();
        let head = format!(
            "{id} 0 obj\n<<{dict}/Filter/FlateDecode/Length {}>>\nstream\n",
            packed.len()
        );
        self.out.extend_from_slice(head.as_bytes());
        self.out.extend_from_slice(&packed);
        self.out.extend_from_slice(b"\nendstream\nendobj\n");
    }
}

/// A number without needless digits: four decimals of a point are far below what a printer resolves.
fn num(v: f64) -> String {
    let s = format!("{v:.4}");
    let s = s.trim_end_matches('0').trim_end_matches('.');
    if s.is_empty() || s == "-0" {
        "0".into()
    } else {
        s.into()
    }
}

fn unicode(text: &str) -> String {
    text.encode_utf16().fold("<FEFF".to_owned(), |mut s, u| {
        let _ = write!(s, "{u:04X}");
        s
    }) + ">"
}

pub fn write(document: &Document, title: &str, fonts: &mut Fonts) -> Vec<u8> {
    let mut w = Writer {
        out: b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n".to_vec(),
        offsets: Vec::new(),
    };
    let (catalog, pages, info, resources) = (w.reserve(), w.reserve(), w.reserve(), w.reserve());
    let outlines = w.reserve();
    let mut page_ids = Vec::new();
    let mut images = Vec::new();
    for sheet in &document.sheets {
        let (page, content) = (w.reserve(), w.reserve());
        let body = content_of(sheet, fonts, &mut images, &mut w);
        w.stream(content, "", body.as_bytes());
        let (width, height) = (num(sheet.width_mm * PT), num(sheet.height_mm * PT));
        w.object(
            page,
            &format!(
                "<</Type/Page/Parent {pages} 0 R/MediaBox[0 0 {width} {height}]/Contents {content} 0 R/Resources {resources} 0 R>>"
            ),
        );
        page_ids.push(page);
    }
    let kids: String = page_ids.iter().map(|p| format!("{p} 0 R ")).collect();
    w.object(
        pages,
        &format!("<</Type/Pages/Count {}/Kids[{kids}]>>", page_ids.len()),
    );

    let mut font_list = String::new();
    for (i, font) in fonts.loaded.iter().enumerate() {
        if !font.used.is_empty() {
            if let Some(id) = embed(font, i, &mut w) {
                let _ = write!(font_list, "/F{i} {id} 0 R");
            }
        }
    }
    let image_list: String = images
        .iter()
        .enumerate()
        .map(|(i, id)| format!("/I{i} {id} 0 R"))
        .collect();
    w.object(
        resources,
        &format!("<</Font<<{font_list}>>/XObject<<{image_list}>>>>"),
    );

    // The sheet names as bookmarks.
    let marks: Vec<usize> = page_ids.iter().map(|_| w.reserve()).collect();
    for (i, (sheet, page)) in document.sheets.iter().zip(&page_ids).enumerate() {
        let mut body = format!(
            "<</Title {}/Parent {outlines} 0 R/Dest[{page} 0 R/Fit]",
            unicode(&sheet.name)
        );
        if i > 0 {
            let _ = write!(body, "/Prev {} 0 R", marks[i - 1]);
        }
        if let Some(next) = marks.get(i + 1) {
            let _ = write!(body, "/Next {next} 0 R");
        }
        w.object(marks[i], &(body + ">>"));
    }
    match (marks.first(), marks.last()) {
        (Some(a), Some(b)) => w.object(
            outlines,
            &format!(
                "<</Type/Outlines/First {a} 0 R/Last {b} 0 R/Count {}>>",
                marks.len()
            ),
        ),
        _ => w.object(outlines, "<</Type/Outlines>>"),
    }
    w.object(
        info,
        &format!("<</Title {}/Producer(sw-drawing)>>", unicode(title)),
    );
    w.object(
        catalog,
        &format!("<</Type/Catalog/Pages {pages} 0 R/Outlines {outlines} 0 R/ViewerPreferences<</DisplayDocTitle true/PrintScaling/None>>>>"),
    );

    let start = w.out.len();
    let mut tail = format!("xref\n0 {}\n0000000000 65535 f \n", w.offsets.len() + 1);
    for offset in &w.offsets {
        let _ = writeln!(tail, "{offset:010} 00000 n ");
    }
    let _ = write!(
        tail,
        "trailer\n<</Size {}/Root {catalog} 0 R/Info {info} 0 R>>\nstartxref\n{start}\n%%EOF\n",
        w.offsets.len() + 1
    );
    w.out.extend_from_slice(tail.as_bytes());
    w.out
}

/// The graphics state already in the stream, so that it is written only when it changes.
#[derive(Default, PartialEq, Clone)]
struct State {
    stroke: Option<[u8; 3]>,
    fill: Option<[u8; 3]>,
    width: String,
    dash: String,
}

fn color(c: [u8; 3], op: &str) -> String {
    let part = |v: u8| num(f64::from(v) / 255.0);
    format!("{} {} {} {op}\n", part(c[0]), part(c[1]), part(c[2]))
}

fn content_of(sheet: &Sheet, fonts: &mut Fonts, images: &mut Vec<usize>, w: &mut Writer) -> String {
    // Millimetres from here on.
    let mut out = format!("{PT:.8} 0 0 {PT:.8} 0 0 cm 1 J 1 j\n");
    let mut state = State::default();
    let mut saved = Vec::new();
    for item in &sheet.items {
        match item {
            Item::Path(p) => path(p, &mut state, &mut out),
            Item::Text(t) => text(t, fonts, &mut state, &mut out),
            Item::Image(i) => {
                let id = image(i, w);
                let _ = writeln!(
                    out,
                    "q {} 0 0 {} {} {} cm /I{} Do Q",
                    num(i.width_mm),
                    num(i.height_mm),
                    num(i.at[0]),
                    num(i.at[1]),
                    images.len()
                );
                images.push(id);
            }
            Item::Clip(points) => {
                saved.push(state.clone());
                out.push_str("q\n");
                for (i, p) in points.iter().enumerate() {
                    let _ = writeln!(
                        out,
                        "{} {} {}",
                        num(p[0]),
                        num(p[1]),
                        if i == 0 { "m" } else { "l" }
                    );
                }
                out.push_str("h W n\n");
            }
            Item::Restore => {
                if let Some(old) = saved.pop() {
                    out.push_str("Q\n");
                    state = old;
                }
            }
        }
    }
    out
}

fn path(p: &Path, state: &mut State, out: &mut String) {
    let xy = |p: P2| format!("{} {}", num(p[0]), num(p[1]));
    if let Some(stroke) = &p.stroke {
        let width = num(stroke.width_mm);
        if state.width != width {
            let _ = writeln!(out, "{width} w");
            state.width = width;
        }
        // Round caps make every dash longer by the line width: take it from the dash, give it to the gap.
        let cap = stroke.width_mm;
        let lengths = stroke.dash_mm.iter().enumerate().map(|(i, v)| {
            if i % 2 == 0 {
                (v - cap).max(0.0)
            } else {
                v + cap
            }
        });
        let dash = lengths.map(num).collect::<Vec<_>>().join(" ");
        if state.dash != dash {
            let _ = writeln!(out, "[{dash}] 0 d");
            state.dash = dash;
        }
        if state.stroke != Some(p.color) {
            out.push_str(&color(p.color, "RG"));
            state.stroke = Some(p.color);
        }
    } else if state.fill != Some(p.color) {
        out.push_str(&color(p.color, "rg"));
        state.fill = Some(p.color);
    }
    for segment in &p.segments {
        let _ = match segment {
            Segment::Move(a) => writeln!(out, "{} m", xy(*a)),
            Segment::Line(a) => writeln!(out, "{} l", xy(*a)),
            Segment::Curve(a, b, c) => writeln!(out, "{} {} {} c", xy(*a), xy(*b), xy(*c)),
        };
    }
    out.push_str(if p.stroke.is_some() { "S\n" } else { "f\n" });
}

fn text(t: &Text, fonts: &mut Fonts, state: &mut State, out: &mut String) {
    let (glyphs, exact) = fonts.shape(&t.text, &t.face, t.bold, t.italic);
    // Where each character starts. The advances of the file are per UTF-16 unit.
    let units: Vec<usize> = t.text.chars().map(char::len_utf16).collect();
    let stored = t.advances_mm.len() == units.iter().sum::<usize>();
    let mut advances = Vec::with_capacity(glyphs.len());
    if stored {
        let mut at = 0;
        for n in units {
            advances.push(t.advances_mm[at..at + n].iter().sum::<f64>());
            at += n;
        }
    } else {
        advances.extend(
            glyphs
                .iter()
                .map(|g| g.as_ref().map_or(0.5, |g| g.advance) * t.size_mm),
        );
    }
    // The drawing's own font tells the exact size by its advances; another font is stretched to the same width.
    let natural: f64 = glyphs.iter().flatten().map(|g| g.advance).sum();
    let width: f64 = glyphs
        .iter()
        .zip(&advances)
        .filter(|(g, _)| g.is_some())
        .map(|(_, a)| a)
        .sum();
    let ratio = if stored && natural > 0.0 && width > 0.0 {
        width / natural
    } else {
        t.size_mm
    };
    let (size, stretch) = if exact {
        (ratio, 1.0)
    } else {
        (t.size_mm, (ratio / t.size_mm).clamp(0.3, 3.0))
    };
    if !(size > 0.0 && size.is_finite() && stretch.is_finite()) {
        return;
    }
    if !exact {
        // The steps of the drawing's own font do not fit the letters of another one: they would run into each
        // other. The stretched letters keep their own steps, and the text as a whole keeps its stored width.
        for (glyph, advance) in glyphs.iter().zip(&mut advances) {
            if let Some(glyph) = glyph {
                *advance = glyph.advance * size * stretch;
            }
        }
    }
    if state.fill != Some(t.color) {
        out.push_str(&color(t.color, "rg"));
        state.fill = Some(t.color);
    }
    let (sin, cos) = t.angle.sin_cos();
    let _ = writeln!(out, "BT {} Tz", num(stretch * 100.0));
    let up = size
        * if exact {
            glyphs
                .iter()
                .flatten()
                .next()
                .map_or(DESCENT, |g| fonts.loaded[g.font].descent)
        } else {
            DESCENT
        };
    let (x, y) = (t.at[0] - sin * up, t.at[1] + cos * up);
    let _ = writeln!(
        out,
        "{} {} {} {} {} {} Tm",
        num(cos),
        num(sin),
        num(-sin),
        num(cos),
        num(x),
        num(y)
    );
    let mut font = usize::MAX;
    let mut run = String::new();
    // Thousandths of an em between where the pen is and where the next character belongs.
    let mut gap = 0.0;
    for (glyph, advance) in glyphs.iter().zip(&advances) {
        let ems = advance / (size * stretch);
        let Some(glyph) = glyph else {
            gap += ems;
            continue;
        };
        if glyph.font != font {
            if !run.is_empty() {
                let _ = writeln!(out, "[{run}] TJ");
                run.clear();
            }
            font = glyph.font;
            let _ = writeln!(out, "/F{font} {} Tf", num(size));
        }
        if gap.abs() > 0.0005 {
            let _ = write!(run, "{} ", num(-gap * 1000.0));
            gap = 0.0;
        }
        let _ = write!(run, "<{:04X}>", glyph.id);
        gap += ems - glyph.advance;
    }
    if !run.is_empty() {
        let _ = writeln!(out, "[{run}] TJ");
    }
    out.push_str("ET\n");
}

fn image(i: &Image, w: &mut Writer) -> usize {
    let (width, height) = (i.width, i.height);
    let head =
        format!("/Type/XObject/Subtype/Image/Width {width}/Height {height}/BitsPerComponent 8");
    let mut mask = String::new();
    if let Some(alpha) = &i.alpha {
        let id = w.reserve();
        w.stream(id, &format!("{head}/ColorSpace/DeviceGray"), alpha);
        mask = format!("/SMask {id} 0 R");
    }
    let id = w.reserve();
    w.stream(id, &format!("{head}/ColorSpace/DeviceRGB{mask}"), &i.rgb);
    id
}

fn embed(font: &crate::fonts::Font, number: usize, w: &mut Writer) -> Option<usize> {
    let data = font.subset()?;
    let face = font.face()?;
    let mut used: Vec<(u16, char)> = font.used.iter().map(|(g, c)| (*g, *c)).collect();
    used.sort_unstable();
    let scale = 1000.0 / font.units;
    let mut widths = String::new();
    let mut map = String::new();
    for chunk in used.chunks(100) {
        let _ = writeln!(map, "{} beginbfchar", chunk.len());
        for (glyph, c) in chunk {
            let advance = face
                .glyph_hor_advance(ttf_parser::GlyphId(*glyph))
                .unwrap_or(0);
            let _ = write!(widths, "{glyph}[{}]", num(f64::from(advance) * scale));
            let code: String = c
                .encode_utf16(&mut [0; 2])
                .iter()
                .map(|u| format!("{u:04X}"))
                .collect();
            let _ = writeln!(map, "<{glyph:04X}><{code}>");
        }
        map.push_str("endbfchar\n");
    }
    let (file, descriptor, descendant, to_unicode, id) = (
        w.reserve(),
        w.reserve(),
        w.reserve(),
        w.reserve(),
        w.reserve(),
    );
    w.stream(file, &format!("/Length1 {}", data.len()), &data);
    // Six letters and a plus mark a subset; the name itself is only a label.
    let tag: String = (0..6)
        .map(|i| (b'A' + ((number / 26usize.pow(i)) % 26) as u8) as char)
        .collect();
    let name = format!("{tag}+Drawing{number}");
    let b = face.global_bounding_box();
    let s = |v: i16| num(f64::from(v) * scale);
    w.object(
        descriptor,
        &format!(
            "<</Type/FontDescriptor/FontName/{name}/Flags 4/FontBBox[{} {} {} {}]/ItalicAngle 0/Ascent {}/Descent {}/CapHeight {}/StemV 80/FontFile2 {file} 0 R>>",
            s(b.x_min), s(b.y_min), s(b.x_max), s(b.y_max), s(face.ascender()), s(face.descender()),
            s(face.capital_height().unwrap_or(face.ascender()))
        ),
    );
    w.object(
        descendant,
        &format!(
            "<</Type/Font/Subtype/CIDFontType2/BaseFont/{name}/CIDSystemInfo<</Registry(Adobe)/Ordering(Identity)/Supplement 0>>/FontDescriptor {descriptor} 0 R/CIDToGIDMap/Identity/DW 0/W[{widths}]>>"
        ),
    );
    let cmap = format!(
        "/CIDInit/ProcSet findresource begin\n12 dict begin\nbegincmap\n/CMapName/U def\n/CMapType 2 def\n1 begincodespacerange\n<0000><FFFF>\nendcodespacerange\n{map}endcmap\nend\nend\n"
    );
    w.stream(to_unicode, "", cmap.as_bytes());
    w.object(
        id,
        &format!("<</Type/Font/Subtype/Type0/BaseFont/{name}/Encoding/Identity-H/DescendantFonts[{descendant} 0 R]/ToUnicode {to_unicode} 0 R>>"),
    );
    Some(id)
}
