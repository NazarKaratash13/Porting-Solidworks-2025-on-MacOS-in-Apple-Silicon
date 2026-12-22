//! `Contents/DisplayLists`: line fonts, layers, then the display list of every sheet and every view.
//!
//! Lengths are metres in sheet coordinates, y up. The layout is count-driven: a record that is not understood
//! stops the parser, because everything after it would be guesswork.

use crate::container::find;
use crate::reader::{Reader, Res, P3};
use std::collections::HashMap;

#[derive(Debug, Clone, PartialEq)]
pub struct Style {
    /// 0x00BBGGRR.
    pub color: u32,
    /// Index of the line weight list of SOLIDWORKS: 0 thin, 1 normal, 2 thick…
    pub weight: u16,
    /// Own thickness in metres, negative when the weight is used.
    pub width: f32,
    pub layer: i32,
    pub pattern: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Font {
    /// Metres; negative when `points` holds the size.
    pub height: f64,
    pub points: u32,
    pub flags: u32,
    pub face: String,
    pub width_factor: f64,
}

#[derive(Debug, Clone)]
pub struct Text {
    pub text: String,
    pub at: P3,
    /// Radians, counter-clockwise.
    pub angle: f64,
    /// One advance per UTF-16 unit, metres. Empty when the file has none.
    pub advances: Vec<f32>,
}

#[derive(Debug, Clone)]
pub enum Record {
    Style(Style),
    Font(Font),
    Text(Text),
    Line(P3, P3),
    /// Counter-clockwise around `normal`; equal ends make a full circle.
    Arc {
        start: P3,
        end: P3,
        center: P3,
        normal: P3,
    },
    /// Counter-clockwise around `normal`; equal ends make a full ellipse.
    Ellipse {
        start: P3,
        end: P3,
        center: P3,
        normal: P3,
        /// Direction of the first radius.
        axis: P3,
        radii: [f64; 2],
    },
    Polyline(Vec<P3>),
    Polygon(Vec<P3>),
    Symbol(Vec<Record>),
    /// What follows up to the next style is not printed when it only helps on the screen: the origin of a view.
    State {
        printed: bool,
    },
    /// Something visible that cannot be drawn.
    Unknown,
    Table {
        shown: bool,
    },
    TableEnd,
    /// A single point, or marks that draw nothing (annotation and table brackets).
    Other,
}

#[derive(Debug)]
pub struct Sheet {
    pub name: String,
    /// Metres.
    pub width: f64,
    pub height: f64,
    pub records: Vec<Record>,
}

#[derive(Debug)]
pub struct View {
    /// False for the view palette, which is not on any sheet.
    pub placed: bool,
    pub sheet: usize,
    /// 0 wireframe, 1 hidden lines visible, 2 hidden lines removed, 3 shaded.
    pub display: u32,
    /// Edges between smoothly joined faces are drawn.
    pub tangents: bool,
    /// …with a line font of their own.
    pub tangent_font: bool,
    pub rotation: [f64; 9],
    pub shift: P3,
    pub scale: f64,
    pub origin: [f64; 2],
    /// Sine and cosine of the rotation of the view on the sheet.
    pub turn: [f64; 2],
    /// x0, y0, x1, y1 of the geometry on the sheet.
    pub bounds: [f64; 4],
    pub crop: Vec<P3>,
    /// How many parts of the model a broken view keeps; their edges are stored cut and moved together.
    pub pieces: usize,
    /// For components with line fonts of their own.
    pub component_fonts: Vec<Option<LineFont>>,
    /// Dimensions and notes.
    pub notes: Vec<Record>,
    /// Hatching and other things that belong to the geometry.
    pub details: Vec<Record>,
}

/// Which line a kind of entity gets.
#[derive(Debug, Clone, PartialEq)]
pub struct LineFont {
    pub pattern: String,
    pub weight: u32,
    pub width: f32,
}

#[derive(Debug, Default)]
pub struct Lists {
    /// Pattern name → lengths, positive dash, negative gap, 0 dot; 1.0 is 0.2 inch.
    pub patterns: HashMap<String, Vec<f64>>,
    pub line_fonts: HashMap<String, LineFont>,
    pub hidden_layers: Vec<i32>,
    pub sheets: Vec<Sheet>,
    pub views: Vec<View>,
}

pub fn parse(data: &[u8]) -> Res<Lists> {
    let mut out = Lists::default();
    let Some(styles) = find(data, b"moLineStyle_c", 0).filter(|&i| i >= 10) else {
        return Reader::at(data, 0).bad("no line styles");
    };
    let mut r = Reader::at(data, styles - 10);
    line_styles(&mut r, &mut out)?;
    let layers = b"uiLayerMgr_c";
    if r.class_tag()? != Some(layers) {
        return r.bad("no layers");
    }
    out.hidden_layers = hidden_layers(&mut r)?;
    let count = r.u32()?;
    for _ in 0..r.count(count, 32, "too many sheets")? {
        out.sheets.push(sheet(&mut r)?);
    }
    let count = r.u32()?;
    let count = r.count(count, 64, "too many views")?;
    let views = |details| {
        let mut r = r.clone();
        (0..count).map(|_| view(&mut r, details)).collect()
    };
    // Files of SOLIDWORKS 2019 have only one list per view; it is not known which version added the second.
    let read: Res<Vec<View>> = views(true);
    out.views = match read {
        Ok(read) => read,
        Err(modern) => views(false).map_err(|_| modern)?,
    };
    Ok(out)
}

fn line_styles(r: &mut Reader, out: &mut Lists) -> Res<()> {
    let count = r.u32()?;
    for _ in 0..r.count(count, 8, "too many line styles")? {
        r.class_tag()?;
        let name = r.string()?;
        r.string()?;
        let n = r.u16()?;
        let mut lengths = Vec::new();
        for _ in 0..n {
            lengths.push(r.f64()?);
        }
        r.u8()?; // thick ends
        out.patterns.insert(name, lengths);
    }
    r.class_tag()?;
    for _ in 0..r.u16()? {
        let kind = r.string()?;
        r.class_tag()?;
        let font = LineFont {
            pattern: r.string()?,
            weight: r.u32()?,
            width: r.f32()?,
        };
        out.line_fonts.insert(kind, font);
    }
    Ok(())
}

fn hidden_layers(r: &mut Reader) -> Res<Vec<i32>> {
    let count = r.u32()?;
    for _ in 0..r.count(count, 8, "too many layers")? {
        r.u32()?;
        r.string()?;
    }
    let count = r.u32()?;
    let mut hidden = Vec::new();
    for _ in 0..r.count(count, 8, "too many layer states")? {
        let (id, state) = (r.i32()?, r.u32()?);
        if state == 0 {
            hidden.push(id);
        }
    }
    let count = r.u32()?;
    r.skip(r.count(count, 4, "too many layers")? * 4)?;
    Ok(hidden)
}

fn sheet(r: &mut Reader) -> Res<Sheet> {
    let records = records(r)?;
    let (height, width) = (r.f64()?, r.f64()?);
    let name = r.string()?;
    let name = name
        .strip_suffix("-Active")
        .map(str::to_owned)
        .unwrap_or(name);
    r.skip(42)?;
    Ok(Sheet {
        name,
        width,
        height,
        records,
    })
}

fn view(r: &mut Reader, details: bool) -> Res<View> {
    let placed = r.u32()? != 0;
    let notes = if placed { records(r)? } else { Vec::new() };
    let rotation = if r.u8()? != 0 {
        r.f64s()?
    } else {
        [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
    };
    let shift = r.point()?;
    let scale = r.f64()?;
    r.skip(2)?;
    let origin = r.f64s()?;
    let turn = r.f64s()?;
    r.skip(5)?;
    r.skip(32)?; // the frame around the view
    let bounds = r.f64s()?;
    let sheet = r.u32()? as usize;
    let display = r.u32()?;
    let tangents = r.u32()? != 1;
    let tangent_font = r.u32()? != 0;
    r.skip(8)?;
    let component_fonts = (0..r.u16()?)
        .map(|_| component_lines(r))
        .collect::<Res<_>>()?;
    r.skip(88)?;
    match r.u32()? {
        0 => {}
        1 => r.skip(24)?,
        _ => return r.bad("unknown crop"),
    }
    let count = r.u32()?;
    let crop = r.points(count)?;
    let count = r.u32()?;
    let pieces = r.count(count, 4, "too many pieces")?;
    for _ in 0..pieces {
        let count = r.u32()?;
        r.points(count)?; // what is kept
    }
    let count = r.u32()?;
    r.points(count)?; // how far each part is moved
    r.skip(32 + 1 + 16 + 72 + 8 + 32 + 20)?;
    r.string()?; // display state
    r.skip(12)?;
    let details = if placed && details {
        records(r)?
    } else {
        Vec::new()
    };
    Ok(View {
        placed,
        sheet,
        display,
        tangents,
        tangent_font,
        rotation,
        shift,
        scale,
        origin,
        turn,
        bounds,
        crop,
        pieces,
        component_fonts,
        notes,
        details,
    })
}

/// `moComponentPropertyHolder_c`: the line fonts of one component of a view. All kinds of lines share one font in
/// practice (alternate positions), so only the first is kept.
fn component_lines(r: &mut Reader) -> Res<Option<LineFont>> {
    r.class_tag()?;
    r.skip(2)?;
    r.string()?;
    r.class_tag()?;
    let mut first = None;
    while r.at_string() {
        let font = LineFont {
            pattern: r.string()?,
            weight: r.u32()?,
            width: r.f32()?,
        };
        first.get_or_insert(font);
    }
    r.skip(40)?;
    Ok(first)
}

fn records(r: &mut Reader) -> Res<Vec<Record>> {
    let count = r.u16()?;
    (0..count).map(|_| record(r, 0)).collect()
}

/// Whether the next bytes are the head of a record: its size in memory and its kind. No record is smaller than
/// 28 bytes and every kind but one is a smaller number than that, so a count in front of a record is no match.
fn at_record(r: &Reader) -> bool {
    let mut r = r.clone();
    let size = r.u32().unwrap_or(0);
    let kind = r.u32().unwrap_or(0);
    size >= 28 && matches!(kind, 1..=6 | 9 | 10 | 12 | 18 | 19 | 23..=26 | 29 | 30 | 0x65)
}

/// The character that looks like a symbol of the SOLIDWORKS library "MOD".
fn named_symbol(name: &str) -> Option<&'static str> {
    Some(match name {
        "DIAM" => "\u{d8}",
        "DEG" => "\u{b0}",
        "PM" => "\u{b1}",
        _ => return None,
    })
}

fn record(r: &mut Reader, depth: u32) -> Res<Record> {
    let size = r.u32()?;
    let kind = r.u32()?;
    Ok(match kind {
        1 => {
            r.skip(32)?;
            Record::Other
        }
        2 | 0x65 => {
            let (start, end, center, normal) = (r.point()?, r.point()?, r.point()?, r.point()?);
            r.skip(4)?;
            Record::Arc {
                start,
                end,
                center,
                normal,
            }
        }
        3 => Record::Ellipse {
            start: r.point()?,
            end: r.point()?,
            center: r.point()?,
            normal: r.point()?,
            axis: r.point()?,
            radii: r.f64s()?,
        },
        4 => {
            let line = Record::Line(r.point()?, r.point()?);
            r.skip(1)?;
            line
        }
        5 | 6 => {
            if kind == 6 {
                r.skip(4)?;
            }
            let n = r.u32()?;
            if u64::from(size) != 48 + 24 * u64::from(n) {
                return r.bad("wrong point count");
            }
            let points = r.points(n)?;
            if kind == 5 {
                r.skip(4)?;
                Record::Polyline(points)
            } else {
                Record::Polygon(points)
            }
        }
        9 => {
            let purpose = r.u32()?;
            r.skip(30)?;
            Record::State {
                printed: purpose != 0xf,
            }
        }
        10 => {
            let height = r.f64()?;
            let points = r.u32()?;
            r.skip(16)?;
            let flags = r.u32()?;
            let face = r.string()?;
            let width_factor = r.f64()?;
            r.skip(8)?;
            Record::Font(Font {
                height,
                points,
                flags,
                face,
                width_factor,
            })
        }
        12 => {
            let color = r.u32()?;
            let weight = r.u16()?;
            let width = r.f32()?;
            let layer = r.i32()?;
            r.skip(4)?;
            Record::Style(Style {
                color,
                weight,
                width,
                layer,
                pattern: r.string()?,
            })
        }
        18 => {
            let at = r.point()?;
            r.skip(4)?;
            let angle = r.f64()?;
            r.skip(4)?;
            let text = r.string()?;
            let mut advances = Vec::new();
            if r.u16()? != 0 {
                let count = r.u32()?;
                for _ in 0..r.count(count, 4, "too many advances")? {
                    advances.push(r.f32()?);
                }
            }
            r.skip(12)?;
            Record::Text(Text {
                text,
                at,
                angle,
                advances,
            })
        }
        19 => {
            if depth > 4 {
                return r.bad("nested symbols");
            }
            let at = r.point()?;
            r.skip(4)?;
            let angle = r.f64()?;
            r.skip(8)?; // width
            r.string()?; // library
            let name = r.string()?;
            // Files of SOLIDWORKS 2019 only name the symbol and have no count of parts.
            if at_record(r) {
                return Ok(match named_symbol(&name) {
                    Some(text) => Record::Text(Text {
                        text: text.into(),
                        at,
                        angle,
                        advances: Vec::new(),
                    }),
                    None => Record::Unknown,
                });
            }
            let count = r.u32()?;
            let count = r.count(count, 8, "too many symbol parts")?;
            Record::Symbol(
                (0..count)
                    .map(|_| record(r, depth + 1))
                    .collect::<Res<_>>()?,
            )
        }
        23 => {
            r.skip(4)?;
            let shown = r.u32()? != 0;
            r.skip(4)?;
            r.string()?;
            r.skip(8)?;
            if r.at_string() {
                r.string()?; // not in older files
            }
            Record::Table { shown }
        }
        24 => {
            r.skip(36)?;
            Record::Other
        }
        25 => {
            r.skip(4)?;
            Record::Other
        }
        26 => {
            r.skip(4)?;
            Record::TableEnd
        }
        29 => {
            annotation(r)?;
            Record::Other
        }
        30 => {
            r.skip(28)?;
            Record::Other
        }
        _ => {
            r.pos -= 8;
            return r.bad("unknown record");
        }
    })
}

/// The head of an annotation: what it is attached to. Nothing in it is drawn.
fn annotation(r: &mut Reader) -> Res<()> {
    r.skip(8)?;
    let count = r.u32()?;
    for _ in 1..r.count(count, 1, "too many annotation parts")? {
        r.skip(4)?;
        let ids = r.u32()?;
        r.skip(r.count(ids, 4, "too many ids")? * 4)?;
        let points = r.u32()?;
        r.skip(r.count(points, 24, "too many points")? * 24)?;
        r.skip(4)?;
        r.string()?;
        r.skip(8)?;
        for _ in 0..4 {
            r.string()?;
        }
    }
    r.skip(24)?;
    for _ in 0..4 {
        r.string()?;
    }
    Ok(())
}
