//! Heuristic checks of how controls look: clipped text, empty icons, black holes, faint text,
//! controls on top of each other or past their window. Thresholds are kept conservative; every
//! finding is marked "heuristic" and comes with an enlarged crop for a person to look at.

use image::RgbImage;
use sweep_core::protocol::{ControlRecord, Rect};

const WS_DISABLED: u32 = 0x0800_0000;

fn is(c: &ControlRecord, class: &str) -> bool {
    c.class.eq_ignore_ascii_case(class)
}

fn width(r: Rect) -> i32 {
    r[2] - r[0]
}

fn height(r: Rect) -> i32 {
    r[3] - r[1]
}

/// A Static or a Button that draws a picture rather than text.
pub fn draws_image(c: &ControlRecord) -> bool {
    (is(c, "static") && matches!(c.style & 0x1f, 0x3 | 0xe | 0xf)) || (is(c, "button") && c.style & 0xc0 != 0)
}

/// A Static or a Button that draws its own text in one place (not a frame, group box or owner-drawn).
fn draws_text(c: &ControlRecord) -> bool {
    if is(c, "button") {
        let kind = c.style & 0xf;
        kind != 0x7 && kind != 0xb && c.style & 0xc0 == 0
    } else if is(c, "static") {
        matches!(c.style & 0x1f, 0x0 | 0x1 | 0x2 | 0xb | 0xc)
    } else {
        false
    }
}

/// Standard leaf controls, where overlapping or sticking out of the window is not a design choice.
fn leaf(c: &ControlRecord) -> bool {
    let class = c.class.to_ascii_lowercase();
    (["button", "edit", "combobox", "listbox", "systreeview32", "syslistview32", "msctls_trackbar32", "msctls_progress32"].contains(&class.as_str())
        && !(class == "button" && c.style & 0xf == 0x7))
        || (class == "static" && draws_text(c))
}

/// The text needs more room than the control has: by the width of one line, or, for a Static
/// that wraps, by the lines it would need. None when it fits.
pub fn text_clipped(c: &ControlRecord) -> Option<String> {
    let [tw, th] = c.text_size?;
    if !draws_text(c) || tw <= 0 || th <= 0 || width(c.rect) <= 0 || height(c.rect) <= 0 {
        return None;
    }
    let (w, h) = (width(c.rect), height(c.rect));
    if is(c, "button") {
        if c.style & 0x2000 != 0 {
            return None; // BS_MULTILINE wraps
        }
        let kind = c.style & 0xf;
        let check = matches!(kind, 0x2 | 0x3 | 0x4 | 0x5 | 0x6 | 0x9) && c.style & 0x1000 == 0;
        // The box of a check box or radio is about one text line square, with a small gap.
        let room = if check { w - th - 4 } else { w - 6 };
        let over = tw - room;
        return (over >= 4 && over * 100 >= 3 * tw).then(|| format!("текст шириной {tw} px, места {room} px: обрезано {over} px"));
    }
    // Static
    if c.style & 0xc000 != 0 {
        return None; // ends with an ellipsis on purpose
    }
    let wraps = matches!(c.style & 0x1f, 0x0 | 0x1 | 0x2);
    if !wraps || h < 2 * th {
        let over = tw - w;
        return (over >= 4 && over * 100 >= 3 * tw).then(|| format!("текст шириной {tw} px в поле {w} px: обрезано {over} px"));
    }
    // Even breaking anywhere, the lines need this much height.
    let lines = (tw + w - 1) / w;
    let need = lines * th;
    (need > h + th / 2).then(|| format!("текст на {lines} строки по {th} px, а высота поля {h} px"))
}

fn luminance(p: [u8; 3]) -> f64 {
    let lin = |v: u8| {
        let c = v as f64 / 255.0;
        if c <= 0.04045 { c / 12.92 } else { ((c + 0.055) / 1.055).powf(2.4) }
    };
    0.2126 * lin(p[0]) + 0.7152 * lin(p[1]) + 0.0722 * lin(p[2])
}

/// WCAG contrast ratio of two colours, 1 to 21.
pub fn contrast(a: [u8; 3], b: [u8; 3]) -> f64 {
    let (x, y) = (luminance(a), luminance(b));
    (x.max(y) + 0.05) / (x.min(y) + 0.05)
}

fn pixels(image: &RgbImage, px: [u32; 4]) -> Vec<[u8; 3]> {
    let mut out = Vec::new();
    for y in px[1]..px[3].min(image.height()) {
        for x in px[0]..px[2].min(image.width()) {
            out.push(image.get_pixel(x, y).0);
        }
    }
    out
}

/// The most common colour (to 1/16 of each channel): the background.
fn background(list: &[[u8; 3]]) -> [u8; 3] {
    let mut counts: std::collections::HashMap<[u8; 3], (u64, [u64; 3])> = std::collections::HashMap::new();
    for p in list {
        let entry = counts.entry([p[0] >> 4, p[1] >> 4, p[2] >> 4]).or_insert((0, [0; 3]));
        entry.0 += 1;
        for i in 0..3 {
            entry.1[i] += p[i] as u64;
        }
    }
    let (n, sum) = counts.into_values().max_by_key(|(n, _)| *n).unwrap_or((1, [0; 3]));
    [(sum[0] / n) as u8, (sum[1] / n) as u8, (sum[2] / n) as u8]
}

fn distance(a: [u8; 3], b: [u8; 3]) -> u32 {
    (0..3).map(|i| (a[i] as i32 - b[i] as i32).unsigned_abs()).sum()
}

/// What the picture of one control looks like, for the checks below.
pub enum Look {
    /// One colour all over (all channels within a few levels).
    Flat { colour: [u8; 3] },
    /// Text or lines on a background: the contrast of the strongest marks against it.
    Marks { contrast: f64, marks: usize },
}

pub fn look(image: &RgbImage, px: [u32; 4]) -> Option<Look> {
    let list = pixels(image, px);
    if list.len() < 36 {
        return None;
    }
    let (mut lo, mut hi) = ([255u8; 3], [0u8; 3]);
    for p in &list {
        for i in 0..3 {
            lo[i] = lo[i].min(p[i]);
            hi[i] = hi[i].max(p[i]);
        }
    }
    if (0..3).all(|i| hi[i] - lo[i] <= 6) {
        return Some(Look::Flat { colour: list[0] });
    }
    let bg = background(&list);
    let mut marks: Vec<[u8; 3]> = list.iter().copied().filter(|p| distance(*p, bg) > 24).collect();
    if marks.is_empty() {
        return Some(Look::Marks { contrast: 1.0, marks: 0 });
    }
    // The strongest quarter of the marks: the core of the glyph strokes, not their antialiasing.
    marks.sort_by_key(|p| std::cmp::Reverse(distance(*p, bg)));
    let core = &marks[..marks.len().div_ceil(4)];
    let mean = |i: usize| (core.iter().map(|p| p[i] as u32).sum::<u32>() / core.len() as u32) as u8;
    Some(Look::Marks { contrast: contrast([mean(0), mean(1), mean(2)], bg), marks: marks.len() })
}

/// (kind, severity word, detail) of what the picture of this control shows wrong, if anything.
pub fn picture_problem(c: &ControlRecord, image: &RgbImage, px: [u32; 4]) -> Option<(&'static str, &'static str, String)> {
    let area = width(c.rect) * height(c.rect);
    let look = look(image, px)?;
    match look {
        Look::Flat { colour } if colour.iter().all(|v| *v < 12) && area >= 400 && (leaf(c) || draws_image(c)) => {
            Some(("BLACK_HOLE", "medium", "на месте элемента сплошной чёрный прямоугольник".into()))
        }
        Look::Flat { .. } if draws_image(c) && area >= 64 => Some(("EMPTY_ICON", "low", "картинка элемента пустая: один цвет".into())),
        Look::Marks { contrast, marks } if draws_text(c) && c.style & WS_DISABLED == 0 && !c.text.trim().is_empty() && marks >= 8 && contrast < 1.8 => {
            Some(("LOW_CONTRAST", "low", format!("контраст текста к фону {contrast:.2}:1 (читаемо от 3:1)")))
        }
        _ => None,
    }
}

/// Pairs of sibling leaf controls that cover a large part of each other.
pub fn overlaps(controls: &[ControlRecord]) -> Vec<(usize, usize, i32)> {
    let mut out = Vec::new();
    let leaves: Vec<usize> = (0..controls.len()).filter(|i| leaf(&controls[*i]) && width(controls[*i].rect) * height(controls[*i].rect) >= 200).collect();
    for (n, &i) in leaves.iter().enumerate() {
        for &j in &leaves[n + 1..] {
            let (a, b) = (&controls[i], &controls[j]);
            if a.parent == 0 || a.parent != b.parent {
                continue;
            }
            let w = a.rect[2].min(b.rect[2]) - a.rect[0].max(b.rect[0]);
            let h = a.rect[3].min(b.rect[3]) - a.rect[1].max(b.rect[1]);
            if w <= 0 || h <= 0 {
                continue;
            }
            let smaller = (width(a.rect) * height(a.rect)).min(width(b.rect) * height(b.rect));
            let share = w * h * 100 / smaller.max(1);
            if share >= 25 {
                out.push((i, j, share));
            }
        }
    }
    out
}

/// How many pixels of a leaf control lie outside every container above it (its panels, group
/// boxes, tab pages, up to the top-level frame). The guest measures only against the direct parent,
/// so a button inside a panel that is itself pushed past the window edge was not caught before.
/// Ancestor rectangles include their borders, so this underestimates the clipping: it never
/// reports a control that is fully visible.
pub fn ancestor_clip(controls: &[ControlRecord], frame: Rect, index: usize) -> i32 {
    let c = &controls[index];
    if !leaf(c) {
        return 0;
    }
    let mut visible = frame;
    let mut parent = c.parent;
    for _ in 0..32 {
        let Some(p) = controls.iter().find(|p| p.hwnd == parent && p.hwnd != c.hwnd) else { break };
        // Not yet at the top: the parent's own rectangle clips too.
        visible = [visible[0].max(p.rect[0]), visible[1].max(p.rect[1]), visible[2].min(p.rect[2]), visible[3].min(p.rect[3])];
        parent = p.parent;
    }
    let r = c.rect;
    [visible[0] - r[0], visible[1] - r[1], r[2] - visible[2], r[3] - visible[3]].into_iter().max().unwrap_or(0).max(0)
}

/// The part of a control (percent) that a scrolling page above it hides: that far down the page is
/// not a defect, the user scrolls to it (the pages of System Options). 0 without such a page.
pub fn scrolled_away(controls: &[ControlRecord], index: usize) -> i64 {
    const WS_VSCROLL: u32 = 0x0020_0000;
    const WS_HSCROLL: u32 = 0x0010_0000;
    const BAR: i32 = 17; // the bar lies inside the rectangle of the page
    let c = &controls[index];
    let r = c.rect;
    let mut visible = r;
    let mut parent = c.parent;
    for _ in 0..32 {
        let Some(p) = controls.iter().find(|p| p.hwnd == parent && p.hwnd != c.hwnd) else { break };
        if p.style & (WS_VSCROLL | WS_HSCROLL) != 0 {
            let right = p.rect[2] - if p.style & WS_VSCROLL != 0 { BAR } else { 0 };
            let bottom = p.rect[3] - if p.style & WS_HSCROLL != 0 { BAR } else { 0 };
            visible = [visible[0].max(p.rect[0]), visible[1].max(p.rect[1]), visible[2].min(right), visible[3].min(bottom)];
        }
        parent = p.parent;
    }
    let area = |r: Rect| i64::from((r[2] - r[0]).max(0)) * i64::from((r[3] - r[1]).max(0));
    100 - area(visible) * 100 / area(r).max(1)
}

/// Leaf controls that stick out of their window's client area by 8 px or more.
pub fn off_window(c: &ControlRecord) -> bool {
    leaf(c) && c.outside >= 8
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::Rgb;

    fn control(class: &str, style: u32, rect: Rect, text_size: Option<[i32; 2]>) -> ControlRecord {
        ControlRecord { hwnd: 1, class: class.into(), text: "Reverse direction".into(), rect, has_content: true, guest_ink: None, style, ctrl_id: 1, text_size, parent: 7, outside: 0 }
    }

    #[test]
    fn clipped_text_is_told_from_text_that_fits() {
        // Check box 100 px wide, text 120 px at 16 px lines: cut.
        assert!(text_clipped(&control("Button", 0x3, [0, 0, 100, 20], Some([120, 16]))).is_some());
        assert!(text_clipped(&control("Button", 0x3, [0, 0, 160, 20], Some([120, 16]))).is_none());
        // Multi-line buttons and statics that wrap into enough height fit.
        assert!(text_clipped(&control("Button", 0x2003, [0, 0, 100, 40], Some([120, 16]))).is_none());
        assert!(text_clipped(&control("Static", 0x0, [0, 0, 100, 40], Some([180, 16]))).is_none());
        assert!(text_clipped(&control("Static", 0x0, [0, 0, 100, 20], Some([180, 16]))).is_some());
        // A static that ends with an ellipsis on purpose, and group boxes, are left alone.
        assert!(text_clipped(&control("Static", 0x4000, [0, 0, 50, 16], Some([180, 16]))).is_none());
        assert!(text_clipped(&control("Button", 0x7, [0, 0, 50, 16], Some([180, 16]))).is_none());
    }

    #[test]
    fn pictures_tell_flat_black_and_faint() {
        let white = RgbImage::from_pixel(40, 20, Rgb([240, 240, 240]));
        let icon = control("Static", 0x3, [0, 0, 40, 20], None);
        assert_eq!(picture_problem(&icon, &white, [0, 0, 40, 20]).map(|p| p.0), Some("EMPTY_ICON"));
        let black = RgbImage::from_pixel(40, 20, Rgb([0, 0, 0]));
        let edit = control("Edit", 0, [0, 0, 40, 20], None);
        assert_eq!(picture_problem(&edit, &black, [0, 0, 40, 20]).map(|p| p.0), Some("BLACK_HOLE"));
        // Grey text on white: faint. Black text on white: fine.
        let mut faint = RgbImage::from_pixel(60, 20, Rgb([255, 255, 255]));
        let mut sharp = faint.clone();
        for x in 5..50 {
            for y in 6..14 {
                if x % 3 == 0 {
                    faint.put_pixel(x, y, Rgb([215, 215, 215]));
                    sharp.put_pixel(x, y, Rgb([0, 0, 0]));
                }
            }
        }
        let label = control("Static", 0x0, [0, 0, 60, 20], None);
        assert_eq!(picture_problem(&label, &faint, [0, 0, 60, 20]).map(|p| p.0), Some("LOW_CONTRAST"));
        assert!(picture_problem(&label, &sharp, [0, 0, 60, 20]).is_none());
        // Disabled text is grey by design.
        let disabled = control("Static", WS_DISABLED, [0, 0, 60, 20], None);
        assert!(picture_problem(&disabled, &faint, [0, 0, 60, 20]).is_none());
        assert!((contrast([0, 0, 0], [255, 255, 255]) - 21.0).abs() < 0.01);
    }

    #[test]
    fn a_control_clipped_by_a_panel_above_its_parent_is_found() {
        let frame = [0, 0, 400, 300];
        let mut panel = control("Static", 0x7, [0, 0, 200, 300], None);
        panel.hwnd = 7;
        panel.parent = 0;
        // Its own parent (the tab page, hwnd 5) ends at x=200, but the page sits inside the panel.
        let mut page = control("Static", 0x7, [0, 0, 300, 200], None);
        page.hwnd = 5;
        page.parent = 7;
        // Button at x 150..230: inside the page's frame, past the panel's right edge at x=200.
        let mut button = control("Button", 0x0, [150, 40, 230, 60], Some([40, 16]));
        button.hwnd = 9;
        button.parent = 5;
        button.outside = 0;
        let list = vec![panel, page, button];
        assert_eq!(ancestor_clip(&list, frame, 2), 30);
        // Fully inside every container: nothing.
        let mut inside = list[2].clone();
        inside.rect = [20, 40, 120, 60];
        assert_eq!(ancestor_clip(&[list[0].clone(), list[1].clone(), inside], frame, 2), 0);
        // Panels are not leaves: they are not judged on their own.
        assert_eq!(ancestor_clip(&list, frame, 0), 0);
    }

    #[test]
    fn what_a_page_scrolls_away_is_no_defect() {
        let mut page = control("#32770", 0x5020_0444, [877, 594, 1212, 902], None);
        page.hwnd = 5;
        page.parent = 1;
        let mut below = control("Button", 0x3, [886, 969, 1138, 984], None);
        below.hwnd = 9;
        below.parent = 5;
        let mut half = below.clone();
        half.rect = [886, 892, 1138, 912];
        let mut list = vec![page, below, half];
        assert_eq!([scrolled_away(&list, 1), scrolled_away(&list, 2)], [100, 50]);
        // A bar along the bottom covers the last line of the page.
        list[0].style = 0x5030_0444;
        assert_eq!(scrolled_away(&list, 2), 100);
        // The same panel without a scroll bar really cuts the control off.
        list[0].style = 0x5000_0444;
        assert_eq!([scrolled_away(&list, 1), scrolled_away(&list, 2)], [0, 0]);
    }

    #[test]
    fn overlapping_siblings_and_controls_past_the_window() {
        let a = control("Button", 0x3, [0, 0, 100, 20], None);
        let b = control("Edit", 0, [10, 5, 90, 25], None);
        let group = control("Button", 0x7, [0, 0, 200, 100], None);
        let far = control("Edit", 0, [300, 0, 400, 20], None);
        assert_eq!(overlaps(&[a.clone(), b, group, far.clone()]).len(), 1);
        let mut out = far;
        out.outside = 12;
        assert!(off_window(&out) && !off_window(&a));
    }
}
