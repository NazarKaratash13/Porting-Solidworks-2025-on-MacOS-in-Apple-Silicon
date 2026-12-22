//! The tester's judgement. Every provocation is undone before the window is read again (resize and
//! back, minimise and restore, move away and back), so the window must be exactly what it was.
//! Any difference is an element that was not shown, was lost or did not return to its place.

use std::collections::BTreeMap;

use crate::protocol::{ControlRecord, Rect, WindowRecord};

/// Pixels a control may differ by in place or size after a provocation was undone.
const TOLERANCE: i32 = 8;
/// From this many moved controls on, the window's layout moved: one defect, not one per control.
const TOGETHER: usize = 4;
/// Defects reported from one comparison: a window that redraws from scratch is one bug, not 400.
const MOST: usize = 12;

#[derive(Debug, Clone, PartialEq)]
pub struct Defect {
    pub kind: &'static str,
    pub severity: &'static str,
    /// The control, the same in every interface language when it has a dialog id.
    pub control: String,
    pub detail: String,
}

/// Class, dialog id, the text of an anonymous control, and which one of these it is.
type Key = (String, i32, String, usize);

fn keyed(window: &WindowRecord) -> BTreeMap<Key, &ControlRecord> {
    let mut seen: BTreeMap<(String, i32, String), usize> = BTreeMap::new();
    window
        .controls
        .iter()
        .map(|c| {
            // Labels share the id -1 (65535) or 0: only their text tells them apart.
            let text = if anonymous(c.ctrl_id) { c.text.clone() } else { String::new() };
            let base = (c.class.clone(), c.ctrl_id, text);
            let n = seen.entry(base.clone()).or_default();
            *n += 1;
            ((base.0, base.1, base.2, *n), c)
        })
        .collect()
}

/// No dialog id, or one that is really an address and differs from run to run.
fn anonymous(id: i32) -> bool {
    !(1..0xffff).contains(&id)
}

fn name(c: &ControlRecord, key: &Key) -> String {
    let mut out = c.class.clone();
    if !anonymous(c.ctrl_id) {
        out.push_str(&format!("#{}", c.ctrl_id));
    }
    if key.3 > 1 {
        out.push_str(&format!(" ({}-й)", key.3));
    }
    let text: String = c.text.chars().take(40).collect();
    if !text.is_empty() {
        out.push_str(&format!(" «{text}»"));
    }
    out
}

fn size(r: Rect) -> (i32, i32) {
    (r[2] - r[0], r[3] - r[1])
}

fn empty(r: Rect) -> bool {
    r[2] <= r[0] || r[3] <= r[1]
}

/// Position inside the window, so that a window that came back elsewhere is not a defect by itself.
fn inside(c: &ControlRecord, window: &WindowRecord) -> (i32, i32) {
    (c.rect[0] - window.frame[0], c.rect[1] - window.frame[1])
}

pub fn compare(before: &WindowRecord, after: &WindowRecord) -> Vec<Defect> {
    let defect = |kind, severity, control: String, detail: String| Defect { kind, severity, control, detail };
    if after.controls.is_empty() && !before.controls.is_empty() {
        return vec![defect("STRESS_WINDOW_GONE", "high", "окно".into(), format!("пропало всё окно ({} элементов)", before.controls.len()))];
    }
    let (old, new) = (keyed(before), keyed(after));
    let mut out = Vec::new();
    for (key, a) in &old {
        let shown = a.has_content && !empty(a.rect);
        let Some(b) = new.get(key) else {
            if shown {
                out.push(defect("STRESS_CONTROL_VANISHED", "high", name(a, key), "элемент был виден и пропал".into()));
            }
            continue;
        };
        if shown && empty(b.rect) {
            out.push(defect("STRESS_CONTROL_COLLAPSED", "high", name(a, key), "элемент сжался до нулевого размера".into()));
        } else if !a.text.is_empty() && b.text.is_empty() {
            out.push(defect("STRESS_TEXT_LOST", "high", name(a, key), "пропал текст элемента".into()));
        } else if a.guest_ink.is_some_and(|i| i > 0) && b.guest_ink == Some(0) {
            out.push(defect("STRESS_PAINT_LOST", "high", name(a, key), "элемент перестал рисоваться".into()));
        } else if !empty(a.rect) {
            let (p, q, s, t) = (inside(a, before), inside(b, after), size(a.rect), size(b.rect));
            let moved = (p.0 - q.0).abs().max((p.1 - q.1).abs());
            // Growing where it stands is a list or a fly-out tree fitting its content.
            let shrunk = (s.0 - t.0).max(s.1 - t.1);
            if moved > TOLERANCE || shrunk > TOLERANCE {
                out.push(defect(
                    "STRESS_LAYOUT_SHIFTED",
                    "medium",
                    name(a, key),
                    format!("не вернулся на место: {}×{} в ({}, {}) → {}×{} в ({}, {})", s.0, s.1, p.0, p.1, t.0, t.1, q.0, q.1),
                ));
            }
        }
    }
    for (key, b) in &new {
        if !old.contains_key(key) && b.has_content && !empty(b.rect) {
            out.push(defect("STRESS_CONTROL_APPEARED_LATE", "medium", name(b, key), "элемента не было при открытии, он появился только потом".into()));
        }
    }
    let moved: Vec<usize> = (0..out.len()).filter(|i| out[*i].kind == "STRESS_LAYOUT_SHIFTED").collect();
    if moved.len() >= TOGETHER {
        let first = &out[moved[0]];
        let detail = format!("не вернулись на место элементов: {}; например {}: {}", moved.len(), first.control, first.detail);
        out.retain(|d| d.kind != "STRESS_LAYOUT_SHIFTED");
        out.push(defect("STRESS_LAYOUT_SHIFTED", "medium", "раскладка окна".into(), detail));
    }
    // The worst first, so that what is cut off matters least.
    out.sort_by_key(|d| d.severity != "high");
    let more = out.len().saturating_sub(MOST);
    out.truncate(MOST);
    if more > 0 {
        out.push(defect("STRESS_MORE", "info", "окно".into(), format!("и ещё расхождений: {more}")));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn control(class: &str, id: i32, text: &str, rect: Rect) -> ControlRecord {
        ControlRecord { hwnd: 1, class: class.into(), text: text.into(), rect, has_content: true, guest_ink: Some(50), style: 0, ctrl_id: id, text_size: None, parent: 0, outside: 0 }
    }

    fn window(controls: Vec<ControlRecord>) -> WindowRecord {
        WindowRecord { hwnd: 1, class: "#32770".into(), title: "t".into(), frame: [0, 0, 400, 300], rect: [0, 0, 400, 300], top_level: true, capture: None, guest_ink: None, style: 0, ex_style: 0, layered_attributes: None, over_view: false, controls }
    }

    fn kinds(a: &WindowRecord, b: &WindowRecord) -> Vec<&'static str> {
        compare(a, b).into_iter().map(|d| d.kind).collect()
    }

    fn sample() -> WindowRecord {
        window(vec![control("Button", 1, "OK", [10, 10, 90, 30]), control("Edit", 100, "10.00mm", [10, 40, 200, 60]), control("Static", -1, "Depth", [10, 70, 100, 90])])
    }

    #[test]
    fn a_window_that_came_back_as_it_was_is_clean() {
        assert!(compare(&sample(), &sample()).is_empty());
        // Moved as a whole, and a jitter of a few pixels: still clean. New text in a field too.
        let mut moved = sample();
        moved.frame = [100, 50, 500, 350];
        for c in &mut moved.controls {
            c.rect = [c.rect[0] + 100, c.rect[1] + 50, c.rect[2] + 104, c.rect[3] + 50];
        }
        moved.controls[1].text = "12.00mm".into();
        assert!(compare(&sample(), &moved).is_empty());
    }

    #[test]
    fn each_way_of_not_showing_an_element_is_told_apart() {
        let base = sample();
        let change = |f: &dyn Fn(&mut Vec<ControlRecord>)| {
            let mut w = sample();
            f(&mut w.controls);
            w
        };
        assert_eq!(kinds(&base, &change(&|c| { c.remove(1); })), ["STRESS_CONTROL_VANISHED"]);
        assert_eq!(kinds(&base, &change(&|c| c[0].rect = [10, 10, 10, 30])), ["STRESS_CONTROL_COLLAPSED"]);
        assert_eq!(kinds(&base, &change(&|c| c[1].text.clear())), ["STRESS_TEXT_LOST"]);
        assert_eq!(kinds(&base, &change(&|c| c[2].guest_ink = Some(0))), ["STRESS_PAINT_LOST"]);
        assert_eq!(kinds(&base, &change(&|c| c[0].rect = [60, 10, 140, 30])), ["STRESS_LAYOUT_SHIFTED"]);
        assert_eq!(kinds(&change(&|c| { c.remove(0); }), &base), ["STRESS_CONTROL_APPEARED_LATE"]);
        assert_eq!(kinds(&base, &window(vec![])), ["STRESS_WINDOW_GONE"]);
        // PrintWindow could not tell: no verdict.
        assert!(compare(&base, &change(&|c| c[2].guest_ink = None)).is_empty());
    }

    #[test]
    fn a_layout_that_moved_as_a_whole_is_one_defect() {
        let row = |x: i32, n: i32| window((0..n).map(|i| control("Button", 200 + i, "x", [x, i * 30, x + 50, i * 30 + 20])).collect());
        let found = compare(&row(10, 9), &row(65, 9));
        assert_eq!(found.len(), 1);
        assert!(found[0].detail.contains("элементов: 9"), "{}", found[0].detail);
        // A few moved controls are still named one by one.
        assert_eq!(compare(&row(10, 3), &row(65, 3)).len(), 3);
    }

    #[test]
    fn labels_without_ids_are_told_by_their_text_and_a_flood_is_cut() {
        let two = window(vec![control("Static", -1, "Width", [0, 0, 50, 20]), control("Static", -1, "Height", [0, 30, 50, 50])]);
        let one = window(vec![control("Static", -1, "Height", [0, 30, 50, 50])]);
        let found = compare(&two, &one);
        assert_eq!(found.len(), 1);
        assert!(found[0].control.contains("Width"), "{}", found[0].control);
        let many = window((0..30).map(|i| control("Button", 200 + i, "x", [0, i * 10, 20, i * 10 + 9])).collect());
        let none = window(vec![control("Button", 1, "OK", [0, 0, 20, 9])]);
        let found = compare(&many, &none);
        assert_eq!(found.len(), MOST + 1);
        assert_eq!(found.last().map(|d| d.kind), Some("STRESS_MORE"));
    }
}
