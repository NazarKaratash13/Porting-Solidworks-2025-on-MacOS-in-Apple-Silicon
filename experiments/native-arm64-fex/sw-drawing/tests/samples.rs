//! Real drawings, when there are some: `SW_DRAWING_SAMPLES=dir cargo test --test samples -- --nocapture`.
//! They belong to their authors and are not in the repository, so without the variable nothing is checked.

use std::path::Path;

#[test]
fn every_sample_is_drawn_in_full() {
    let Some(dir) = std::env::var_os("SW_DRAWING_SAMPLES") else {
        eprintln!("SKIP: SW_DRAWING_SAMPLES is not set");
        return;
    };
    let mut seen = 0;
    for entry in std::fs::read_dir(Path::new(&dir)).unwrap().flatten() {
        let path = entry.path();
        if !path
            .extension()
            .is_some_and(|e| e.eq_ignore_ascii_case("slddrw"))
        {
            continue;
        }
        let (pdf, skipped) =
            sw_drawing::to_pdf(&path, 0).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
        // An empty template makes an empty page, so the size says nothing.
        assert!(pdf.starts_with(b"%PDF"));
        eprintln!(
            "{}: {} bytes, {skipped} things missing",
            path.display(),
            pdf.len()
        );
        seen += 1;
    }
    assert!(seen > 0, "no drawings in the folder");
}
