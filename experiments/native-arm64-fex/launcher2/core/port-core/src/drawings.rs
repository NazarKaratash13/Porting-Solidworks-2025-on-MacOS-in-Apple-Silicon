//! Drawings as PDF files, without SOLIDWORKS (the `sw-drawing` crate reads what the drawing stores).

use crate::{CoreError, CoreResult};
use serde::Serialize;
use std::fs::OpenOptions;
use std::io::{ErrorKind, Write};
use std::path::{Path, PathBuf};

#[derive(Debug, Serialize)]
pub struct Saved {
    pub path: String,
    pub sheets: usize,
    /// Things of the drawing that are missing from the PDF.
    pub skipped: u32,
}

/// Saves all sheets of `input`. `output` replaces a file there; without it the PDF goes beside the drawing under
/// its name, and never over another file. `fonts`: folders with the fonts of the program.
pub fn save_pdf(input: &Path, output: Option<&Path>, fonts: &[PathBuf]) -> CoreResult<Saved> {
    for folder in fonts {
        sw_drawing::fonts::add_folder(folder);
    }
    let document = sw_drawing::read(input, 0).map_err(|e| match e {
        sw_drawing::Error::Io(e) => CoreError::io("drawing", e),
        other => CoreError::new("drawing_no_data", other.to_string()),
    })?;
    let title = input.file_stem().unwrap_or_default().to_string_lossy().into_owned();
    let pdf = sw_drawing::pdf::write(&document, &title, &mut sw_drawing::fonts::Fonts::new());
    let path = match output {
        Some(path) => {
            crate::state::write_atomic(path, &pdf)?;
            path.to_path_buf()
        }
        None => write_beside(input, &title, &pdf)?,
    };
    Ok(Saved { path: path.to_string_lossy().into_owned(), sheets: document.sheets.len(), skipped: document.skipped })
}

/// "Shaft.pdf", or "Shaft 2.pdf" when that is taken.
fn write_beside(input: &Path, title: &str, pdf: &[u8]) -> CoreResult<PathBuf> {
    for n in 1..1000 {
        let name = if n == 1 { format!("{title}.pdf") } else { format!("{title} {n}.pdf") };
        let path = input.with_file_name(name);
        match OpenOptions::new().write(true).create_new(true).open(&path) {
            Ok(mut file) => {
                if let Err(e) = file.write_all(pdf) {
                    // An unfinished PDF must not look like a result.
                    std::fs::remove_file(&path).ok();
                    return Err(CoreError::io("pdf", e));
                }
                return Ok(path);
            }
            Err(e) if e.kind() == ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(CoreError::io("pdf", e)),
        }
    }
    Err(CoreError::new("io", "no free name for the PDF"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_and_errors() {
        let dir = std::env::temp_dir().join(format!("port-drawings-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let drawing = dir.join("Вал 1.SLDDRW");
        std::fs::write(&drawing, b"not a drawing").unwrap();
        assert_eq!(write_beside(&drawing, "Вал 1", b"a").unwrap(), dir.join("Вал 1.pdf"));
        assert_eq!(write_beside(&drawing, "Вал 1", b"b").unwrap(), dir.join("Вал 1 2.pdf"));
        assert_eq!(std::fs::read(dir.join("Вал 1.pdf")).unwrap(), b"a");

        let out = dir.join("out.pdf");
        assert_eq!(save_pdf(&drawing, Some(&out), &[]).unwrap_err().code, "drawing_no_data");
        assert_eq!(save_pdf(&dir.join("none.slddrw"), Some(&out), &[]).unwrap_err().code, "not_found");
        assert!(!out.exists());
        std::fs::remove_dir_all(dir).ok();
    }
}
