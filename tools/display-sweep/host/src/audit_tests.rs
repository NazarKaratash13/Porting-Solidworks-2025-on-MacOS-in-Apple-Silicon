//! Audit 2026-12-19: tests that pin down weak spots found by an independent review.
//! Each test asserts the CURRENT behaviour; a passing test means the problem is still there.
//! When a problem is fixed, flip the assertion.

use std::fs;
use std::path::PathBuf;

use image::{Rgb, RgbImage};
use sweep_core::protocol::{CommandRecord, ControlRecord, WindowRecord};
use sweep_core::report::Report;

use crate::analyze::{CaptureMeta, Run};

fn temp(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("sweep-audit-{name}-{}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(dir.join("captures")).unwrap();
    fs::create_dir_all(dir.join("views")).unwrap();
    fs::write(dir.join("events.jsonl"), "").unwrap();
    dir
}

fn control(id: i32, rect: [i32; 4], class: &str, text: &str, guest_ink: Option<u32>) -> ControlRecord {
    ControlRecord { hwnd: (id as u64) & 0xffff | 0x10000, class: class.into(), text: text.into(), rect, has_content: true, guest_ink, style: 0, ctrl_id: id, text_size: None, parent: 9, outside: 0 }
}

fn window(frame: [i32; 4], controls: Vec<ControlRecord>, capture: Option<u32>) -> WindowRecord {
    WindowRecord { hwnd: 9, class: "#32770".into(), title: "Dialog".into(), frame, rect: frame, top_level: true, capture, guest_ink: Some(100), style: 0, ex_style: 0, layered_attributes: None, over_view: false, controls }
}

fn record(windows: Vec<WindowRecord>) -> CommandRecord {
    CommandRecord { context: "part".into(), name: "swCommands_X".into(), id: 1, status: "OPENED_UI".into(), seconds: 1.0, windows, stuck: false, lost: vec![], tried: vec![] }
}

/// A dialog that WineMac does not show at all (no Cocoa window of its own) is captured through
/// the owner (main) window. Wherever the main window has any ink under the dialog's controls,
/// the analysis reports nothing: the invisible popup passes as "fine".
#[test]
fn audit_invisible_popup_passes_when_owner_window_is_captured() {
    let dir = temp("containing");
    // Main window 1440x900 points, 1x: busy content everywhere (toolbars, model, tree).
    let mut main = RgbImage::from_pixel(1440, 900, Rgb([235, 235, 235]));
    for y in (0..900).step_by(6) {
        for x in 0..1440 {
            main.put_pixel(x, y, Rgb([20, 20, 20]));
        }
    }
    main.save(dir.join("captures/0001.png")).unwrap();
    let meta = CaptureMeta { seq: 1, status: "ok".into(), cocoa_bounds: Some([0.0, 0.0, 1440.0, 900.0]), scale: Some(1.0), containing: true, ..Default::default() };
    fs::write(dir.join("captures/0001.json"), serde_json::to_string(&meta).unwrap()).unwrap();
    // The dialog Win32 says is visible at (400,300)-(700,500); Wine itself painted its controls.
    let w = window([400, 300, 700, 500], vec![control(1001, [420, 320, 600, 340], "Button", "Reverse direction", Some(40)), control(1002, [420, 360, 600, 380], "Static", "Depth", Some(30))], Some(1));
    let run = Run { dir: dir.clone(), events: vec![] };
    let mut out = Vec::new();
    crate::analyze::ui_findings_for_audit(&run, &record(vec![w]), &mut out);
    let serious: Vec<_> = out.iter().filter(|f| ["POPUP_NOT_SHOWN", "BLANK_WINDOW", "NO_GLYPHS", "NOT_PRESENTED"].contains(&f.kind.as_str())).collect();
    assert!(serious.is_empty(), "now reported: {serious:?}");
    fs::remove_dir_all(&dir).unwrap();
}

/// All static labels of a dialog share the dialog id -1 (65535). Their findings get one id and
/// are merged: 3 broken labels become one finding, and a baseline cannot tell which one broke.
#[test]
fn audit_static_labels_collapse_into_one_finding_and_hide_regressions() {
    let dir = temp("statics");
    let run = Run { dir: dir.clone(), events: vec![] };
    let mk = |texts: &[&str]| {
        let controls = texts.iter().enumerate().map(|(i, t)| control(65535, [10, 10 + 30 * i as i32, 200, 30 + 30 * i as i32], "Static", t, Some(0))).collect();
        let mut out = Vec::new();
        crate::analyze::ui_findings_for_audit(&run, &record(vec![window([0, 0, 300, 200], controls, None)]), &mut out);
        let mut report = Report::new("t".into());
        report.findings = out;
        report.coverage.insert("ui".into(), serde_json::json!({}));
        report
    };
    let mut before = mk(&["Depth", "Angle", "Direction"]);
    before.finish(None);
    assert_eq!(before.findings.len(), 1, "three broken labels are one finding");
    assert_eq!(before.findings[0].weight, 3);
    // Next night: the three are fixed, a different label broke. Same id: KNOWN, nothing gone.
    let mut after = mk(&["Offset"]);
    after.finish(Some(&before));
    assert_eq!(after.findings[0].baseline.as_deref(), Some("KNOWN"));
    assert!(after.gone.is_empty());
    fs::remove_dir_all(&dir).unwrap();
}

/// The 64-bit difference hash used to store each distinct picture once does not tell a dialog
/// with its text from the same dialog with the text missing: the broken picture is never stored
/// and the contact sheets show the earlier, good one.
#[test]
fn audit_picture_dedup_glues_a_dialog_with_and_without_text() {
    // A PropertyManager-like page: title bar, three white fields, two buttons, a group frame.
    let mut base = RgbImage::from_pixel(600, 400, Rgb([236, 236, 236]));
    let fill = |img: &mut RgbImage, r: [u32; 4], c: [u8; 3]| {
        for y in r[1]..r[3] {
            for x in r[0]..r[2] {
                img.put_pixel(x, y, Rgb(c));
            }
        }
    };
    fill(&mut base, [0, 0, 600, 28], [200, 200, 205]);
    for i in 0..3 {
        fill(&mut base, [200, 60 + i * 60, 560, 84 + i * 60], [255, 255, 255]);
    }
    fill(&mut base, [380, 340, 470, 370], [225, 225, 225]);
    fill(&mut base, [490, 340, 580, 370], [225, 225, 225]);
    let mut good = base.clone();
    let mut broken = base;
    // Labels left of each field and captions on the buttons: thin dark glyph strokes.
    let text = |img: &mut RgbImage, x0: u32, y0: u32, len: u32| {
        for x in (x0..x0 + len).step_by(4) {
            for y in y0..y0 + 9 {
                img.put_pixel(x, y, Rgb([25, 25, 25]));
            }
        }
    };
    for img in [&mut good, &mut broken] {
        for i in 0..3 {
            text(img, 20, 67 + i * 60, 120);
        }
    }
    // Only the good picture has the captions on OK and Cancel (the NO_GLYPHS bug of 19.12).
    text(&mut good, 400, 350, 50);
    text(&mut good, 510, 350, 50);
    let empty = broken;
    let (a, b) = (crate::shots::dhash(&good), crate::shots::dhash(&empty));
    let differing = (a ^ b).count_ones();
    // The two keys are equal or nearly so; the store keeps one file per exact key.
    eprintln!("dhash good={a:016x} empty={b:016x} differing bits={differing}");
    assert_eq!(a, b, "same key: the broken picture is not stored, sheets show the good one");
}

/// A command's windows are matched to Cocoa windows by size alone when the position does not
/// fit: a leftover window of the same size from another command is taken instead.
#[test]
fn audit_size_only_match_takes_another_window() {
    use crate::night::{match_window, CocoaWindow};
    // The real dialog (300x200 at 400,300) is not on screen; an old one of the same size is.
    let leftover = CocoaWindow { id: 77, bounds: [900.0, 100.0, 1200.0, 300.0], on_screen: true };
    let main = CocoaWindow { id: 1, bounds: [0.0, 25.0, 1440.0, 900.0], on_screen: true };
    assert_eq!(match_window([400, 300, 700, 500], &[main, leftover]).map(|m| m.0), Some(77));
}
