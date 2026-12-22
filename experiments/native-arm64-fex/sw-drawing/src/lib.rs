//! Drawings without SOLIDWORKS.
//!
//! A `.slddrw` keeps, for every sheet, the display list SOLIDWORKS drew last: sheet format, tables, dimensions
//! and notes, plus the projected edges of every view. This crate reads that data (never the model) and writes
//! one PDF page per sheet, at the real paper size, as vectors.
//!
//! `container` finds the streams of the file, `lists` and `buckets` parse them, `build` turns them into the
//! `model`, `pdf` writes the result. All input is untrusted: every read is bounds-checked and every count limited.

pub mod buckets;
pub mod build;
pub mod container;
pub mod ffi;
pub mod fonts;
pub mod image;
pub mod lists;
pub mod model;
pub mod pdf;
pub mod reader;

use std::path::Path;

#[derive(Debug)]
pub enum Error {
    /// The file cannot be read.
    Io(std::io::Error),
    /// Not a drawing of a version that keeps its display data where this crate looks for it.
    NoData(&'static str),
    /// The display data does not follow the known layout; drawing it would lose parts of a sheet.
    Unknown(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Io(e) => write!(f, "cannot read the file: {e}"),
            Error::NoData(what) => write!(f, "no stored drawing data: {what}"),
            Error::Unknown(what) => write!(f, "unknown drawing data: {what}"),
        }
    }
}

impl std::error::Error for Error {}

/// Reads the sheets of a drawing. `max_sheets` 0 means all of them.
pub fn read(path: &Path, max_sheets: usize) -> Result<model::Document, Error> {
    let bytes = std::fs::read(path).map_err(Error::Io)?;
    from_bytes(&bytes, max_sheets)
}

pub fn from_bytes(bytes: &[u8], max_sheets: usize) -> Result<model::Document, Error> {
    let file = container::Container::new(bytes);
    let lists = file
        .stream("Contents/DisplayLists")
        .ok_or(Error::NoData("no display lists"))?;
    let lists = lists::parse(&lists).map_err(|e| Error::Unknown(format!("display lists, {e}")))?;
    let edges = match file.stream("Contents/VBLists") {
        Some(data) => {
            let placed = lists.views.iter().filter(|v| v.placed);
            let wanted = placed.map(|v| 1 + v.pieces).sum();
            buckets::parse(&data, wanted).map_err(|e| Error::Unknown(format!("view edges, {e}")))?
        }
        None => Vec::new(),
    };
    build::document(&lists, &edges, &file, max_sheets)
}

/// A drawing file as PDF bytes, and the number of things that could not be drawn.
pub fn to_pdf(path: &Path, max_sheets: usize) -> Result<(Vec<u8>, u32), Error> {
    let document = read(path, max_sheets)?;
    let title = path
        .file_stem()
        .map(|s| s.to_string_lossy().into_owned())
        .unwrap_or_default();
    let mut fonts = fonts::Fonts::new();
    let pdf = pdf::write(&document, &title, &mut fonts);
    Ok((pdf, document.skipped))
}
