//! What a sheet looks like: millimetres, origin at the bottom left, y up.

pub type P2 = [f64; 2];

#[derive(Debug, Default)]
pub struct Document {
    pub sheets: Vec<Sheet>,
    /// Things of the drawing that are missing from the sheets.
    pub skipped: u32,
}

#[derive(Debug)]
pub struct Sheet {
    pub name: String,
    pub width_mm: f64,
    pub height_mm: f64,
    pub items: Vec<Item>,
}

#[derive(Debug)]
pub enum Item {
    Path(Path),
    Text(Text),
    Image(Image),
    /// Draw until the matching `Restore` only inside this polygon.
    Clip(Vec<P2>),
    Restore,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Segment {
    Move(P2),
    Line(P2),
    Curve(P2, P2, P2),
}

#[derive(Debug, Clone, PartialEq)]
pub struct Stroke {
    pub width_mm: f64,
    /// Dash, gap, dash, gap…, empty for a solid line. A zero dash is a dot.
    pub dash_mm: Vec<f64>,
}

#[derive(Debug)]
pub struct Path {
    pub segments: Vec<Segment>,
    /// Filled with `color` when there is no stroke.
    pub stroke: Option<Stroke>,
    pub color: [u8; 3],
}

#[derive(Debug)]
pub struct Text {
    pub text: String,
    pub face: String,
    pub bold: bool,
    pub italic: bool,
    /// The bottom left corner of the line box; the baseline is above it by the descent of the font.
    pub at: P2,
    pub angle: f64,
    /// Size of the em square if the font of the drawing is not at hand.
    pub size_mm: f64,
    /// One per UTF-16 unit, may be empty.
    pub advances_mm: Vec<f64>,
    pub color: [u8; 3],
}

#[derive(Debug)]
pub struct Image {
    pub at: P2,
    pub width_mm: f64,
    pub height_mm: f64,
    pub width: u32,
    pub height: u32,
    /// Rows from the top, three bytes a pixel.
    pub rgb: Vec<u8>,
    /// One byte a pixel, when not all of it is opaque.
    pub alpha: Option<Vec<u8>>,
}
