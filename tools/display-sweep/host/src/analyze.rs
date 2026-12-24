//! Turn a run folder (events.jsonl, captures/, views/) into findings. Works offline, so a run
//! can be analysed again with new thresholds without SOLIDWORKS.

use std::fs;
use std::path::{Path, PathBuf};

use image::{imageops, RgbImage};
use serde::{Deserialize, Serialize};
use sweep_core::imagecmp::{self, Options, Verdict};
use sweep_core::protocol::{CommandRecord, Event, Rect, ViewRecord, WindowRecord};
use sweep_core::report::{Finding, Report, Severity};

/// What the host wrote beside each capture.
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct CaptureMeta {
    pub seq: u32,
    /// "ok", "no_cocoa_window" (WineMac shows no window for it), "failed".
    pub status: String,
    #[serde(default)]
    pub reason: String,
    #[serde(default)]
    pub cocoa_id: Option<u32>,
    /// Points of the Cocoa window, and how many Win32 pixels make one point.
    #[serde(default)]
    pub cocoa_bounds: Option<[f64; 4]>,
    #[serde(default)]
    pub scale: Option<f64>,
    /// No Cocoa window of its own: the picture is of the window that holds it (WineMac drew it
    /// inside its owner), and the Win32 window is a part of that picture.
    #[serde(default)]
    pub containing: bool,
    /// It has a Cocoa window of its own, but a sheet: macOS pictures it together with its owner.
    #[serde(default)]
    pub sheet: bool,
    /// The Cocoa window was found by its size alone (position did not fit): it may be another
    /// window of the same size, so findings on the picture are only heuristics.
    #[serde(default)]
    pub by_size: bool,
}

pub struct Run {
    pub dir: PathBuf,
    pub events: Vec<Event>,
}

impl Run {
    pub fn load(dir: &Path) -> std::io::Result<Run> {
        let text = fs::read_to_string(dir.join("events.jsonl"))?;
        let events = text.lines().filter_map(sweep_core::protocol::parse_line).collect();
        Ok(Run { dir: dir.to_path_buf(), events })
    }

    fn capture(&self, seq: u32) -> (Option<CaptureMeta>, Option<RgbImage>) {
        let meta = fs::read_to_string(self.dir.join(format!("captures/{seq:04}.json")))
            .ok()
            .and_then(|t| serde_json::from_str::<CaptureMeta>(&t).ok());
        let image = image::open(self.dir.join(format!("captures/{seq:04}.png"))).ok().map(|i| i.to_rgb8());
        (meta, image)
    }

    /// The second picture of the same window, taken a moment later (an unfinished frame first).
    fn later(&self, seq: u32) -> Option<RgbImage> {
        image::open(self.dir.join(format!("captures/{seq:04}-b.png"))).ok().map(|i| i.to_rgb8())
    }
}

fn short(text: &str) -> String {
    let flat: String = text.chars().map(|c| if c.is_control() { ' ' } else { c }).collect();
    let mut out: String = flat.trim().chars().take(40).collect();
    if flat.trim().chars().count() > 40 {
        out.push('…');
    }
    out
}

fn area(r: Rect) -> i64 {
    ((r[2] - r[0]).max(0) as i64) * ((r[3] - r[1]).max(0) as i64)
}

/// Maps Win32 screen rectangles into pixels of one capture.
///
/// The capture is the Cocoa window, which can be taller than the Win32 window (a native title
/// bar) or offset. With the Cocoa bounds recorded at capture time, Win32 pixels become Cocoa
/// points (÷ scale, Retina) and the edge that lines up (left or right, top or bottom) fixes the
/// offset. Without them the capture is assumed to be exactly the Win32 window.
pub struct Mapper {
    /// pixel = (win32 / scale + shift - origin) * density
    scale: f64,
    shift: (f64, f64),
    origin: (f64, f64),
    density: (f64, f64),
    size: (u32, u32),
    pub method: &'static str,
}

impl Mapper {
    pub fn new(frame: Rect, meta: Option<&CaptureMeta>, size: (u32, u32)) -> Option<Mapper> {
        let candidates = Self::candidates(frame, meta, size);
        let (iw, ih) = (size.0 as f64, size.1 as f64);
        // A picture of the owner window: the Win32 window is a part of it, at the Cocoa position.
        if meta.is_some_and(|m| m.containing) {
            return candidates.into_iter().find(|m| m.method == "cocoa-absolute" && m.map(frame).is_some());
        }
        // The first way under which the window itself lands in the picture, nearly whole.
        candidates.into_iter().find(|m| {
            m.map(frame).is_some_and(|px| {
                let covered = ((px[2] - px[0]) as f64 * (px[3] - px[1]) as f64) / (iw * ih);
                covered > 0.75
            })
        })
    }

    /// The first way that places `part` (a piece of `frame`) wholly inside the picture, even if
    /// the frame does not cover it.
    pub fn any_for(frame: Rect, part: Rect, meta: Option<&CaptureMeta>, size: (u32, u32)) -> Option<Mapper> {
        Self::candidates(frame, meta, size).into_iter().find(|m| m.map(part).is_some()).map(|mut m| {
            m.method = "part-inside";
            m
        })
    }

    fn candidates(frame: Rect, meta: Option<&CaptureMeta>, size: (u32, u32)) -> Vec<Mapper> {
        let f = frame.map(|v| v as f64);
        let mut candidates: Vec<Mapper> = Vec::new();
        if f[2] <= f[0] || f[3] <= f[1] || size.0 == 0 || size.1 == 0 {
            return candidates;
        }
        let (fw, fh) = (f[2] - f[0], f[3] - f[1]);
        let (iw, ih) = (size.0 as f64, size.1 as f64);
        if let (Some(b), Some(scale)) = (meta.and_then(|m| m.cocoa_bounds), meta.and_then(|m| m.scale)) {
            let (bw, bh) = (b[2] - b[0], b[3] - b[1]);
            if bw > 0.0 && bh > 0.0 && scale > 0.0 {
                let p = f.map(|v| v / scale);
                let density = (iw / bw, ih / bh);
                // 1. Same coordinates: the Win32 window lies in the Cocoa one, below its title bar.
                candidates.push(Mapper { scale, shift: (0.0, 0.0), origin: (b[0], b[1]), density, size, method: "cocoa-absolute" });
                // 2. Another display or origin: line up left and bottom edges.
                candidates.push(Mapper { scale, shift: (b[0] - p[0], b[3] - p[3]), origin: (b[0], b[1]), density, size, method: "cocoa-edges" });
            }
        }
        // 3. Width fits, anything extra in height is a title bar on top.
        let d = iw / fw;
        let extra = ih - fh * d;
        if extra >= -2.0 && extra <= 0.2 * ih {
            candidates.push(Mapper { scale: 1.0, shift: (0.0, extra / d), origin: (f[0], f[1]), density: (d, d), size, method: "width-fit-bottom" });
        }
        // 4. The picture is exactly the window.
        let (sx, sy) = (iw / fw, ih / fh);
        if (sx / sy - 1.0).abs() <= 0.04 {
            candidates.push(Mapper { scale: 1.0, shift: (0.0, 0.0), origin: (f[0], f[1]), density: (sx, sy), size, method: "exact" });
        }
        candidates
    }

    pub fn map(&self, rect: Rect) -> Option<[u32; 4]> {
        let x = |v: i32| ((v as f64 / self.scale + self.shift.0 - self.origin.0) * self.density.0).round();
        let y = |v: i32| ((v as f64 / self.scale + self.shift.1 - self.origin.1) * self.density.1).round();
        let raw = [x(rect[0]), y(rect[1]), x(rect[2]), y(rect[3])];
        let (w, h) = (self.size.0 as f64, self.size.1 as f64);
        // Mostly outside the picture: say nothing rather than judge a sliver.
        let inside = (raw[2].min(w) - raw[0].max(0.0)).max(0.0) * (raw[3].min(h) - raw[1].max(0.0)).max(0.0);
        let full = (raw[2] - raw[0]).max(0.0) * (raw[3] - raw[1]).max(0.0);
        if full <= 0.0 || inside < 0.8 * full {
            return None;
        }
        let c = |v: f64, max: f64| v.clamp(0.0, max) as u32;
        Some([c(raw[0], w), c(raw[1], h), c(raw[2], w), c(raw[3], h)])
    }
}

/// Map a Win32 screen rectangle into pixels of a capture of exactly `frame` (no Cocoa bounds).
#[cfg(test)]
pub fn to_pixels(rect: Rect, frame: Rect, image: (u32, u32)) -> Option<[u32; 4]> {
    Mapper::new(frame, None, image)?.map(rect)
}

/// One line per capture: how Win32 rectangles were placed on it, to check by eye.
fn log_mapping(run: &Run, seq: u32, frame: Rect, meta: Option<&CaptureMeta>, size: (u32, u32), mapper: Option<&Mapper>) {
    use std::io::Write;
    if let Ok(mut file) = fs::OpenOptions::new().create(true).append(true).open(run.dir.join("mapping.log")) {
        let _ = writeln!(
            file,
            "capture {seq:04}: win32 {frame:?}, picture {}x{}, cocoa {:?} scale {:?} -> {}",
            size.0,
            size.1,
            meta.and_then(|m| m.cocoa_bounds),
            meta.and_then(|m| m.scale),
            mapper.map(|m| m.method).unwrap_or("no fit")
        );
    }
}

fn shrink(r: [u32; 4], by: u32) -> [u32; 4] {
    if r[2] - r[0] > 2 * by + 2 && r[3] - r[1] > 2 * by + 2 {
        [r[0] + by, r[1] + by, r[2] - by, r[3] - by]
    } else {
        r
    }
}

/// Keep the piece of screen that was judged, enlarged three times, so a glance confirms it.
fn save_crop(run: &Run, image: &RgbImage, px: [u32; 4], name: &str) -> String {
    let crop_name = format!("crops/{name}.png");
    let pad = 6;
    let (w, h) = image.dimensions();
    let (l, t) = (px[0].saturating_sub(pad), px[1].saturating_sub(pad));
    let (r, b) = ((px[2] + pad).min(w), (px[3] + pad).min(h));
    if r > l && b > t {
        let piece = imageops::crop_imm(image, l, t, r - l, b - t).to_image();
        let big = imageops::resize(&piece, piece.width() * 3, piece.height() * 3, imageops::FilterType::Nearest);
        let _ = fs::create_dir_all(run.dir.join("crops"));
        let _ = big.save(run.dir.join(&crop_name));
    }
    crop_name
}

fn shows_something(image: &RgbImage, rect: [u32; 4]) -> bool {
    let (ink, total) = imagecmp::region_ink(image, shrink(rect, 1));
    total > 0 && ink >= 3.max(total / 500)
}

/// Why WineMac may not show a popup: the four candidates of risk W12, narrowed by what we saw.
fn popup_candidates(w: &WindowRecord) -> Vec<&'static str> {
    let mut out = Vec::new();
    if w.ex_style & 0x0008_0000 != 0 && w.layered_attributes == Some(false) {
        out.push("WS_EX_LAYERED без SetLayeredWindowAttributes/UpdateLayeredWindow: WineMac такие окна не показывает");
    }
    if w.over_view {
        out.push("окно лежит над OpenGL-видом: его может закрывать слой Metal");
    }
    if area(w.frame) == 0 {
        out.push("пустой прямоугольник в момент показа");
    }
    if out.is_empty() {
        out.push("показ через AnimateWindow (проверить журналом fixme+win: «AnimateWindow partial stub»)");
    }
    out
}

fn ui_findings(run: &Run, record: &CommandRecord, out: &mut Vec<Finding>) {
    let place = format!("{}/{}", record.context, record.name.trim_start_matches("swCommands_"));
    let (context, command) = (record.context.as_str(), record.name.as_str());
    if record.stuck {
        out.push(
            Finding::new("ui", "DIALOG_STUCK", Severity::Medium, place.clone(), "окно не закрылось по Cancel, Close и Escape (может быть ошибкой закрытия обходчика)".into(), "guest")
                .with_key(&[context, command]),
        );
    }
    if !record.lost.is_empty() {
        let shown: Vec<_> = record.lost.iter().take(6).cloned().collect();
        out.push(
            Finding::new(
                "ui",
                "FRAME_ELEMENT_LOST",
                Severity::Medium,
                place.clone(),
                format!(
                    "после команды и её закрытия в главном окне пропало ({}): {}. Может быть штатным (Task Pane сворачивается), не подтверждено",
                    record.lost.len(),
                    shown.join("; ")
                ),
                "guest",
            )
            .with_key(&[context, command]),
        );
    }
    // What the tester's provocation broke is said so: its windows carry "[после: …]".
    let mut since: Option<(usize, &str)> = None;
    for w in &record.windows {
        after_provocation(out, since.take(), context, command);
        since = w.title.split_once(" [после: ").map(|(_, what)| (out.len(), what.trim_end_matches(']')));
        let window = if w.title.is_empty() { format!("{place} → [{}]", w.class) } else { format!("{place} → «{}»", short(&w.title)) };
        let wclass = w.class.as_str();
        // A control's identity: its dialog id when it has one, else its class and position.
        // Labels share the id -1 (65535) or 0: for them the place in the window is the identity.
        let control_key = |c: &sweep_core::protocol::ControlRecord| -> String {
            if c.ctrl_id != 0 && c.ctrl_id != -1 && c.ctrl_id != 0xffff {
                format!("{}#{}", c.class, c.ctrl_id)
            } else {
                format!("{}@{}x{}", c.class, c.rect[0] - w.frame[0], c.rect[1] - w.frame[1])
            }
        };
        // Controls that should show text but have no area at all.
        for c in &w.controls {
            if c.has_content && area(c.rect) == 0 {
                out.push(Finding::new(
                    "ui",
                    "LAYOUT_EMPTY",
                    Severity::Medium,
                    format!("{window} → {} «{}»", c.class, short(&c.text)),
                    "видимый элемент с текстом имеет нулевой размер".into(),
                    "guest",
                )
                .with_key(&[context, command, wclass, &control_key(c)]));
            }
            if let Some(detail) = crate::checks::text_clipped(c) {
                out.push(
                    Finding::new("ui", "TEXT_CLIPPED", Severity::Low, format!("{window} → {} «{}»", c.class, short(&c.text)), format!("{detail}; эвристика по шрифту, проверить глазами"), "heuristic")
                        .with_key(&[context, command, wclass, &control_key(c)]),
                );
            }
        }
        let (meta, image) = match w.capture {
            Some(seq) => run.capture(seq),
            None => (None, None),
        };
        // A new top-level window that macOS shows no window of its own for is not on screen,
        // even when the owner window behind its place was pictured.
        if meta.as_ref().is_some_and(|m| m.status == "no_cocoa_window" || (m.containing && !m.sheet)) && w.top_level {
            let candidates = popup_candidates(w);
            out.push(Finding::new(
                "ui",
                "POPUP_NOT_SHOWN",
                Severity::High,
                window.clone(),
                format!("в Win32 окно видимо, в macOS окна нет. Вероятная причина: {}", candidates.join("; или ")),
                "screen",
            )
            .with_key(&[context, command, wclass])
            .with_evidence(format!("captures/{:04}.json", w.capture.unwrap_or(0))));
            continue;
        }
        let Some(image) = image else {
            // No picture: only what Wine itself painted can be judged.
            for c in w.controls.iter().filter(|c| c.has_content && c.guest_ink == Some(0) && area(c.rect) > 0) {
                out.push(Finding::new(
                    "ui",
                    "NO_GLYPHS",
                    Severity::Low,
                    format!("{window} → {} «{}»", c.class, short(&c.text)),
                    "Wine не нарисовал содержимое (PrintWindow); снимка экрана нет, не подтверждено".into(),
                    "guest",
                )
                .with_key(&[context, command, wclass, &control_key(c)]));
            }
            continue;
        };
        let evidence = format!("captures/{:04}.png", w.capture.unwrap_or(0));
        let size = image.dimensions();
        // Empty only if empty on both pictures: the first may be a frame not yet drawn.
        let later = w.capture.and_then(|seq| run.later(seq)).filter(|l| l.dimensions() == size);
        let shows = |px: [u32; 4]| shows_something(&image, px) || later.as_ref().is_some_and(|l| shows_something(l, px));
        // A window matched by size alone may be another one: its findings are only heuristics.
        let seen = if meta.as_ref().is_some_and(|m| m.by_size) { "heuristic" } else { "screen" };
        let mapper = Mapper::new(w.frame, meta.as_ref(), size);
        log_mapping(run, w.capture.unwrap_or(0), w.frame, meta.as_ref(), size, mapper.as_ref());
        let Some(mapper) = mapper else {
            out.push(Finding::new(
                "ui",
                "CAPTURE_MISMATCH",
                Severity::Info,
                window.clone(),
                "размер снимка не совпадает с окном Win32; элементы не проверены".into(),
                "screen",
            ));
            continue;
        };
        // A real dialog has borders and text: a few dozen ink pixels at least.
        if w.top_level
            && imagecmp::region_ink(&image, [0, 0, size.0, size.1]).0 < 20
            && later.as_ref().is_none_or(|l| imagecmp::region_ink(l, [0, 0, size.0, size.1]).0 < 20)
        {
            let detail = if w.over_view {
                "окно на экране пустое; оно над OpenGL-видом, его может закрывать слой Metal".to_string()
            } else {
                "окно на экране пустое".to_string()
            };
            out.push(
                Finding::new("ui", "BLANK_WINDOW", Severity::High, window.clone(), detail, seen)
                    .with_key(&[context, command, wclass])
                    .with_evidence(evidence.clone()),
            );
            continue;
        }
        // Heuristics on the picture: empty icons, black holes, faint text; layout of the dialog.
        let seq = w.capture.unwrap_or(0);
        for (idx, c) in w.controls.iter().enumerate() {
            let Some(px) = mapper.map(c.rect) else { continue };
            if c.has_content && !shows(px) {
                continue; // NO_GLYPHS or NOT_PRESENTED below
            }
            if let Some((kind, sev, detail)) = crate::checks::picture_problem(c, &image, shrink(px, 1)) {
                let crop = save_crop(run, &image, px, &format!("{seq:04}-{:x}-{}", c.hwnd & 0xffff_ffff, kind.to_ascii_lowercase()));
                out.push(
                    Finding::new("ui", kind, severity(sev), format!("{window} → {} «{}»", c.class, short(&c.text)), format!("{detail}; эвристика, проверить глазами"), "heuristic")
                        .with_key(&[context, command, wclass, &control_key(c)])
                        .with_evidence(crop),
                );
            }
            if w.top_level && c.parent == w.hwnd && crate::checks::off_window(c) {
                let crop = save_crop(run, &image, px, &format!("{seq:04}-{:x}-off", c.hwnd & 0xffff_ffff));
                out.push(
                    Finding::new("ui", "OFF_WINDOW", Severity::Low, format!("{window} → {} «{}»", c.class, short(&c.text)), format!("элемент выходит за окно на {} px; эвристика, проверить глазами", c.outside), "heuristic")
                        .with_key(&[context, command, wclass, &control_key(c)])
                        .with_evidence(crop),
                );
            }
            let nested = !(w.top_level && c.parent == w.hwnd);
            let clip = if nested && crate::checks::scrolled_away(&w.controls, idx) == 0 { crate::checks::ancestor_clip(&w.controls, w.frame, idx) } else { 0 };
            if clip >= 8 {
                let crop = save_crop(run, &image, px, &format!("{seq:04}-{:x}-clip", c.hwnd & 0xffff_ffff));
                out.push(
                    Finding::new("ui", "CLIPPED_BY_PANEL", Severity::Low, format!("{window} → {} «{}»", c.class, short(&c.text)), format!("элемент обрезан контейнером выше по дереву на {clip} px (панель, вкладка, группа); эвристика, проверить глазами"), "heuristic")
                        .with_key(&[context, command, wclass, &control_key(c)])
                        .with_evidence(crop),
                );
            }
        }
        if w.top_level {
            for (i, j, share) in crate::checks::overlaps(&w.controls) {
                let (a, b) = (&w.controls[i], &w.controls[j]);
                let union = [a.rect[0].min(b.rect[0]), a.rect[1].min(b.rect[1]), a.rect[2].max(b.rect[2]), a.rect[3].max(b.rect[3])];
                let evidence = mapper.map(union).map(|px| save_crop(run, &image, px, &format!("{seq:04}-{:x}-{:x}-overlap", a.hwnd & 0xffff_ffff, b.hwnd & 0xffff_ffff)));
                let mut finding = Finding::new(
                    "ui",
                    "OVERLAP",
                    Severity::Low,
                    format!("{window} → {} «{}» и {} «{}»", a.class, short(&a.text), b.class, short(&b.text)),
                    format!("элементы перекрывают друг друга на {share}% меньшего; эвристика, проверить глазами"),
                    "heuristic",
                )
                .with_key(&[context, command, wclass, &control_key(a), &control_key(b)]);
                if let Some(e) = evidence {
                    finding = finding.with_evidence(e);
                }
                out.push(finding);
            }
        }
        for (idx, c) in w.controls.iter().enumerate().filter(|(_, c)| c.has_content) {
            let Some(px) = mapper.map(c.rect) else { continue };
            if shows(px) || crate::checks::scrolled_away(&w.controls, idx) >= 30 {
                continue;
            }
            // Keep the piece of screen that was judged, enlarged, so a glance confirms it.
            let crop_name = format!("crops/{:04}-{:x}.png", w.capture.unwrap_or(0), c.hwnd & 0xffff_ffff);
            let pad = 6;
            let (l, t) = (px[0].saturating_sub(pad), px[1].saturating_sub(pad));
            let (r, b) = ((px[2] + pad).min(size.0), (px[3] + pad).min(size.1));
            let piece = imageops::crop_imm(&image, l, t, r - l, b - t).to_image();
            let big = imageops::resize(&piece, piece.width() * 3, piece.height() * 3, imageops::FilterType::Nearest);
            let _ = fs::create_dir_all(run.dir.join("crops"));
            let _ = big.save(run.dir.join(&crop_name));
            let subject = format!("{window} → {} «{}»", c.class, short(&c.text));
            // The button kind tells check box/radio painting (ReleaseDC, risk W03) from the rest.
            let kind = if c.class.eq_ignore_ascii_case("button") {
                format!(" [{}{}]", sweep_core::protocol::button_kind(c.style), if c.style & 0x1000 != 0 { ", BS_PUSHLIKE" } else { "" })
            } else {
                String::new()
            };
            let finding = match c.guest_ink {
                Some(n) if n > 0 => Finding::new(
                    "ui",
                    "NOT_PRESENTED",
                    Severity::High,
                    subject,
                    format!("Wine нарисовал элемент, а на экране macOS его нет (кадр не дошёл до окна Cocoa){kind}"),
                    seen,
                ),
                _ => Finding::new(
                    "ui",
                    "NO_GLYPHS",
                    Severity::High,
                    subject,
                    format!("элемент должен показывать текст или пункты, а на экране пусто{kind}"),
                    seen,
                ),
            };
            out.push(finding.with_key(&[context, command, wclass, &control_key(c)]).with_evidence(crop_name).with_evidence(evidence.clone()));
        }
    }
    after_provocation(out, since, context, command);
}

/// Findings from a picture taken after a provocation say which one, and how to see it again.
fn after_provocation(out: &mut [Finding], since: Option<(usize, &str)>, context: &str, command: &str) {
    let Some((from, what)) = since else { return };
    let only = if context == "inspect" { String::new() } else { format!(" --contexts {context} --only ={}", command.trim_start_matches("swCommands_")) };
    for finding in out.iter_mut().skip(from) {
        finding.detail.push_str(&format!("; после: {what}; повторить: display-sweep night --no-restart -- --stress{only}"));
    }
}

#[cfg(test)]
pub fn ui_findings_for_audit(run: &Run, record: &CommandRecord, out: &mut Vec<Finding>) {
    ui_findings(run, record, out)
}

fn view_finding(run: &Run, view: &ViewRecord, options: &Options, out: &mut Vec<Finding>, compared: &mut (u32, u32)) {
    let subject = view.scenario.clone();
    if !view.saved {
        out.push(Finding::new("view", "REFERENCE_FAILED", Severity::Low, subject, "SaveBMP не сохранил эталон".into(), "guest"));
        return;
    }
    let name = view.bmp.rsplit(['\\', '/']).next().unwrap_or("").to_string();
    let Ok(reference) = image::open(run.dir.join("views").join(&name)).map(|i| i.to_rgb8()) else {
        out.push(Finding::new("view", "REFERENCE_MISSING", Severity::Low, subject, format!("нет файла views/{name}"), "guest"));
        return;
    };
    let (meta, screen) = run.capture(view.seq);
    let Some(screen) = screen else {
        out.push(Finding::new("view", "NO_SCREEN_CAPTURE", Severity::Info, subject, "снимка экрана нет".into(), "guest"));
        return;
    };
    // The graphics view is a part of the frame: if the frame does not cover the picture (another
    // window was captured, or a title bar or panel of macOS around it), any way that puts the
    // whole view inside the picture will do.
    let mapper = Mapper::new(view.frame, meta.as_ref(), screen.dimensions())
        .or_else(|| Mapper::any_for(view.frame, view.view, meta.as_ref(), screen.dimensions()));
    log_mapping(run, view.seq, view.frame, meta.as_ref(), screen.dimensions(), mapper.as_ref());
    let Some(px) = mapper.as_ref().and_then(|m| m.map(view.view)) else {
        out.push(Finding::new(
            "view",
            "CAPTURE_MISMATCH",
            Severity::Info,
            subject,
            format!(
                "вид не удалось найти на снимке: окно {:?}, вид {:?}, снимок {:?}, Cocoa {:?} ×{:?} (подробно в mapping.log)",
                view.frame,
                view.view,
                screen.dimensions(),
                meta.as_ref().and_then(|m| m.cocoa_bounds),
                meta.as_ref().and_then(|m| m.scale)
            ),
            "screen",
        ));
        return;
    };
    let loose = mapper.as_ref().is_some_and(|m| m.method == "part-inside");
    let crop = imageops::crop_imm(&screen, px[0], px[1], px[2] - px[0], px[3] - px[1]).to_image();
    // The reference was rendered at screen resolution so that labels keep their size; both are
    // compared at the walker's size, which the thresholds were set for.
    let k = view.scale.max(1);
    let reference = if k > 1 { imageops::resize(&reference, (reference.width() / k).max(1), (reference.height() / k).max(1), imageops::FilterType::Triangle) } else { reference };
    let scaled = imageops::resize(&crop, reference.width(), reference.height(), imageops::FilterType::Triangle);
    panels_under_view(run, view, &reference, &scaled, &name, out);
    let mut options = options.clone();
    let (vw, vh) = ((view.view[2] - view.view[0]) as f32, (view.view[3] - view.view[1]) as f32);
    for c in &view.covered {
        options.ignore.push([(c[0] - view.view[0]) as f32 / vw, (c[1] - view.view[1]) as f32 / vh, (c[2] - view.view[0]) as f32 / vw, (c[3] - view.view[1]) as f32 / vh]);
    }
    if view.scale > 0 {
        // The top of the model tabs reaches a few pixels into the bottom of the view.
        options.ignore.push([0.0, 1.0 - 4.0 / vh, 1.0, 1.0]);
    }
    let result = imagecmp::compare(&reference, &scaled, &options);
    compared.0 += 1;
    let diff = format!("views/{}-diff.png", name.trim_end_matches(".bmp"));
    let _ = imagecmp::annotate(&scaled, &result).save(run.dir.join(&diff));
    let numbers = format!("совпало {:.0}% линий SOLIDWORKS, лишнего на экране {:.0}%", result.recall * 100.0, (1.0 - result.precision) * 100.0);
    let (kind, severity, text) = match result.verdict {
        Verdict::Match => {
            compared.1 += 1;
            return;
        }
        Verdict::Inconclusive => return,
        Verdict::Blank => ("VIEW_BLANK", Severity::Critical, "графическая область на экране пустая, а SOLIDWORKS её нарисовал"),
        Verdict::Missing => ("VIEW_MISSING", Severity::High, "на экране нет части того, что нарисовал SOLIDWORKS"),
        Verdict::Extra => ("VIEW_EXTRA", Severity::Medium, "на экране есть то, чего SOLIDWORKS не рисовал (мусор или старый кадр)"),
    };
    out.push(
        Finding::new(
            "view",
            kind,
            severity,
            subject,
            if loose { format!("{text}; {numbers}; вид найден на снимке только приблизительно, проверить глазами") } else { format!("{text}; {numbers}") },
            if loose { "heuristic" } else { "screen" },
        )
            .with_evidence(diff)
            .with_evidence(format!("captures/{:04}.png", view.seq)),
    );
}

/// Panels that lie over the graphics view (`view.covered`) are left out of the view comparison,
/// and nothing else looked at their place on screen. When the Metal layer of the view is drawn on
/// top of them, the screen shows the model where the panel should be and no check said a word.
/// A panel shown on screen has its own borders and text there, so its place differs from what
/// SOLIDWORKS drew into the view (SaveBMP draws the view alone, without panels):
/// - the screen in the panel's place matches the model lines of the reference: the view covers it;
/// - the reference has no lines there, the screen is just as empty, and its colour runs on from
///   the view beside it with no edge: the bare view background, a heuristic. A shown panel with
///   no text keeps its own fill and border, which the view beside it does not continue.
///
/// In runs that did not record the z-order (`covered_on_top` false), a window behind the view,
/// which is meant to be hidden, may be among the panels: what is found there is only a heuristic.
fn panels_under_view(run: &Run, view: &ViewRecord, reference: &RgbImage, scaled: &RgbImage, name: &str, out: &mut Vec<Finding>) {
    const MIN_SIDE: u32 = 24;
    const EMPTY_INK: u32 = 20;
    let (rw, rh) = reference.dimensions();
    let (vw, vh) = ((view.view[2] - view.view[0]) as f64, (view.view[3] - view.view[1]) as f64);
    if vw <= 0.0 || vh <= 0.0 {
        return;
    }
    let to_ref = |x: i32, span: f64, origin: i32, size: u32| (((x - origin) as f64 / span) * size as f64).round().clamp(0.0, size as f64) as u32;
    let places: Vec<[u32; 4]> = view
        .covered
        .iter()
        .map(|c| [to_ref(c[0], vw, view.view[0], rw), to_ref(c[1], vh, view.view[1], rh), to_ref(c[2], vw, view.view[0], rw), to_ref(c[3], vh, view.view[1], rh)])
        .collect();
    for (n, (c, &r)) in view.covered.iter().zip(&places).enumerate() {
        if r[2] < r[0] + MIN_SIDE || r[3] < r[1] + MIN_SIDE {
            continue; // Too thin to tell a panel from a border.
        }
        let piece = |img: &RgbImage| imageops::crop_imm(img, r[0], r[1], r[2] - r[0], r[3] - r[1]).to_image();
        let (want, seen) = (piece(reference), piece(scaled));
        let result = imagecmp::compare(&want, &seen, &Options { ignore: vec![], ..Options::default() });
        let unsure = if view.covered_on_top { "" } else { "; прогон не записал порядок окон, это может быть окно позади вида, проверить глазами" };
        let (severity, evidence, text) = match result.verdict {
            Verdict::Match => (
                if view.covered_on_top { Severity::High } else { Severity::Low },
                if view.covered_on_top { "screen" } else { "heuristic" },
                format!("на месте панели {c:?} экран показывает модель так, как её нарисовал SOLIDWORKS (совпало {:.0}% линий): панель под 3D-видом, её закрывает слой Metal{unsure}", result.recall * 100.0),
            ),
            Verdict::Inconclusive if result.screen_ink < EMPTY_INK && view_runs_on(scaled, r, &places) => (
                Severity::Low,
                "heuristic",
                format!("на месте панели {c:?} на экране пусто, и цвет без края продолжает фон вида рядом: панели не видно (лежит под 3D-видом или не нарисовалась); эвристика, проверить глазами{unsure}"),
            ),
            _ => continue,
        };
        let crop = format!("views/{}-panel-{n}.png", name.trim_end_matches(".bmp"));
        let _ = seen.save(run.dir.join(&crop));
        out.push(
            Finding::new("view", "PANEL_UNDER_VIEW", severity, format!("{} → панель {}×{}", view.scenario, c[2] - c[0], c[3] - c[1]), text, evidence)
                .with_evidence(crop)
                .with_evidence(format!("captures/{:04}.png", view.seq)),
        );
    }
}

/// Whether the screen in the place `r` (inside `image`, the view) carries on the view right beside
/// it: along every row (or column) the band of `r` next to a free strip of the view has the strip's
/// mean colour. The strip must lie in the view and outside every panel. A shown panel has a fill
/// and a border of its own at that edge; a view gradient keeps its colour across the edge.
/// A panel inside another panel (the tab column inside the Task Pane band) has no free view
/// beside it: it is held against the view beside the smallest panel around it that has some.
/// None of them has: not judged.
fn view_runs_on(image: &RgbImage, r: [u32; 4], panels: &[[u32; 4]]) -> bool {
    let area = |p: &[u32; 4]| u64::from(p[2] - p[0]) * u64::from(p[3] - p[1]);
    let mut around: Vec<[u32; 4]> = panels.iter().copied().filter(|p| *p != r && p[0] <= r[0] && p[1] <= r[1] && p[2] >= r[2] && p[3] >= r[3]).collect();
    around.sort_by_key(area);
    std::iter::once(r).chain(around).find_map(|outer| runs_on_beside(image, r, outer, panels)).unwrap_or(false)
}

/// `view_runs_on` against the free view beside `outer` (which holds `r`, or is `r`): None when no
/// side of `outer` has a free strip of view.
fn runs_on_beside(image: &RgbImage, r: [u32; 4], outer: [u32; 4], panels: &[[u32; 4]]) -> Option<bool> {
    const BAND: u32 = 8;
    const TOLERANCE: f64 = 6.0;
    let (w, h) = image.dimensions();
    let mean = |x0: u32, y0: u32, x1: u32, y1: u32| -> [f64; 3] {
        let mut sum = [0.0; 3];
        for y in y0..y1 {
            for x in x0..x1 {
                let p = image.get_pixel(x, y).0;
                for c in 0..3 {
                    sum[c] += p[c] as f64;
                }
            }
        }
        let n = ((x1 - x0) * (y1 - y0)).max(1) as f64;
        sum.map(|v| v / n)
    };
    let free = |s: [u32; 4]| panels.iter().all(|p| s[2] <= p[0] || s[0] >= p[2] || s[3] <= p[1] || s[1] >= p[3]);
    let close = |a: [f64; 3], b: [f64; 3]| (0..3).all(|c| (a[c] - b[c]).abs() <= TOLERANCE);
    let (bw, bh) = (BAND.min(r[2] - r[0]), BAND.min(r[3] - r[1]));
    // (strip beside `outer` over the rows or columns of `r`, band of `r` on that side, row by row)
    let mut sides = Vec::new();
    if outer[2] + BAND <= w {
        sides.push(([outer[2], r[1], outer[2] + BAND, r[3]], [r[2] - bw, r[1], r[2], r[3]], true));
    }
    if outer[0] >= BAND {
        sides.push(([outer[0] - BAND, r[1], outer[0], r[3]], [r[0], r[1], r[0] + bw, r[3]], true));
    }
    if outer[3] + BAND <= h {
        sides.push(([r[0], outer[3], r[2], outer[3] + BAND], [r[0], r[3] - bh, r[2], r[3]], false));
    }
    if outer[1] >= BAND {
        sides.push(([r[0], outer[1] - BAND, r[2], outer[1]], [r[0], r[1], r[2], r[1] + bh], false));
    }
    let mut checked = false;
    for (strip, band, rows) in sides.into_iter().filter(|(s, _, _)| free(*s)) {
        checked = true;
        let same = if rows {
            (strip[1]..strip[3]).all(|y| close(mean(strip[0], y, strip[2], y + 1), mean(band[0], y, band[2], y + 1)))
        } else {
            (strip[0]..strip[2]).all(|x| close(mean(x, strip[1], x + 1, strip[3]), mean(x, band[1], x + 1, band[3])))
        };
        if !same {
            return Some(false);
        }
    }
    checked.then_some(true)
}

fn severity(word: &str) -> Severity {
    match word {
        "critical" => Severity::Critical,
        "high" => Severity::High,
        "medium" => Severity::Medium,
        "low" => Severity::Low,
        _ => Severity::Info,
    }
}

/// Everything the guest and the host recorded, as findings and coverage.
pub fn analyze(run: &Run, report: &mut Report, options: &Options) {
    let (mut ran, mut opened, mut unavailable, mut skipped, mut planned, mut allowed) = (0, 0, 0, 0, 0, 0);
    let mut compared = (0u32, 0u32);
    let mut findings = Vec::new();
    let mut saw_commands = false;
    let mut saw_views = false;
    let mut restarts: Vec<String> = Vec::new();
    let (mut failed, mut com_errors) = (0usize, 0usize);
    // A command run again (--retry-no-ui, or after a restart) counts once: its last record.
    let mut last_of: std::collections::HashMap<(&str, &str), usize> = Default::default();
    for (i, event) in run.events.iter().enumerate() {
        if let Event::Command(c) = event {
            last_of.insert((c.context.as_str(), c.name.as_str()), i);
        }
    }
    // The app version each part of a continued run was made with (APP_VERSION marks).
    let mut version: Option<&str> = None;
    let mut unmarked = false;
    for (index, event) in run.events.iter().enumerate() {
        let from = findings.len();
        match event {
            Event::Problem { kind, subject, .. } if kind == "APP_VERSION" => version = Some(subject),
            Event::Hello { revision, planned: p, allowed: a, .. } => {
                report.revision = revision.clone();
                planned = *p;
                allowed = *a;
            }
            Event::Command(record) if last_of.get(&(record.context.as_str(), record.name.as_str())) != Some(&index) => {}
            // The tester's look at the main window: judged like any window, but not a command.
            Event::Command(record) if record.context == "inspect" && record.name.ends_with(": главное окно") => ui_findings(run, record, &mut findings),
            Event::Command(record) => {
                saw_commands = true;
                match record.status.as_str() {
                    // A crash or a hang is not a command done.
                    "LOST" | "TIMEOUT" | "NO_RETURN" => failed += 1,
                    "OPENED_UI" => {
                        ran += 1;
                        opened += 1
                    }
                    "UNAVAILABLE" => {
                        ran += 1;
                        unavailable += 1
                    }
                    "COM_ERROR" => {
                        ran += 1;
                        com_errors += 1
                    }
                    _ => ran += 1,
                }
                ui_findings(run, record, &mut findings);
            }
            Event::View(view) => {
                saw_views = true;
                view_finding(run, view, options, &mut findings, &mut compared);
            }
            Event::Problem { kind, severity: s, subject, detail } => {
                findings.push(Finding::new("ui", kind, severity(s), subject.clone(), detail.clone(), "guest"));
            }
            Event::Done { skipped: s, .. } => skipped = *s,
            Event::Restart { number, reason, command } => restarts.push(format!("{number}: {reason} на «{command}»")),
            Event::Capture { .. } | Event::Begin { .. } | Event::Alive { .. } => {}
        }
        match version {
            Some(version) => findings[from..].iter_mut().for_each(|f| f.detail = format!("{} [приложение {version}]", f.detail)),
            None => unmarked |= findings.len() > from,
        }
    }
    let mut versions: Vec<&str> = run.events.iter().filter_map(|e| match e {
        Event::Problem { kind, subject, .. } if kind == "APP_VERSION" => Some(subject.as_str()),
        _ => None,
    }).collect();
    versions.dedup();
    if !versions.is_empty() {
        let before = if unmarked { "; находки без пометки получены до первой отметки, на прежней версии" } else { "" };
        report.coverage.insert("app".into(), serde_json::json!({"версии приложения по порядку": format!("{}{before}", versions.join(", "))}));
    }
    if saw_commands {
        report.coverage.insert(
            "ui".into(),
            serde_json::json!({"выполнено команд": format!("{ran} (план последнего запуска {planned})"),
                               "упали или зависли": failed, "ошибка вызова COM": com_errors,
                               "разрешено политикой": allowed, "запрещено политикой": skipped,
                               "открыли окно": format!("{opened} ({}%)", if ran > 0 { opened * 100 / ran } else { 0 }), "недоступны в этом состоянии": unavailable}),
        );
    }
    // Commands left to earlier runs (quiet there, or known hangs with --budget-hours).
    if let Ok(text) = fs::read_to_string(run.dir.join("cached.tsv")) {
        let (quiet, trouble) = text.lines().fold((0, 0), |(q, t), l| match l.rsplit('\t').next() {
            Some("quiet") => (q + 1, t),
            Some("trouble") => (q, t + 1),
            _ => (q, t),
        });
        if quiet + trouble > 0 {
            report.coverage.insert(
                "cached".into(),
                serde_json::json!({"не прогонялись: без окна в прошлых прогонах (--all-commands, чтобы прогнать)": quiet,
                                   "не прогонялись: известные зависания (--budget-hours)": trouble}),
            );
        }
    }
    if !restarts.is_empty() {
        report.coverage.insert("restarts".into(), serde_json::json!({"перезапусков": restarts.len(), "последний": restarts.last().cloned().unwrap_or_default()}));
    }
    if saw_views {
        report.coverage.insert("view".into(), serde_json::json!({"сравнено видов": compared.0, "совпало": compared.1}));
    }
    report.findings.extend(findings);
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::Rgb;
    use sweep_core::protocol::ControlRecord;

    fn control(rect: Rect, text: &str, guest_ink: Option<u32>) -> ControlRecord {
        ControlRecord { hwnd: 1, class: "Button".into(), text: text.into(), rect, has_content: true, guest_ink, style: 9, ctrl_id: rect[0], text_size: None, parent: 0, outside: 0 }
    }

    fn window(frame: Rect, controls: Vec<ControlRecord>, capture: Option<u32>) -> WindowRecord {
        WindowRecord {
            hwnd: 9,
            class: "#32770".into(),
            title: "Options".into(),
            frame,
            rect: frame,
            top_level: true,
            capture,
            guest_ink: Some(100),
            style: 0,
            ex_style: 0,
            layered_attributes: None,
            over_view: false,
            controls,
        }
    }

    fn write_run(dir: &Path, events: &[Event]) {
        fs::create_dir_all(dir.join("captures")).unwrap();
        fs::create_dir_all(dir.join("views")).unwrap();
        let lines: Vec<String> = events.iter().map(|e| serde_json::to_string(e).unwrap()).collect();
        fs::write(dir.join("events.jsonl"), lines.join("\n")).unwrap();
    }

    fn temp(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("sweep-analyze-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        dir
    }

    #[test]
    fn a_dialog_inside_its_owner_picture_is_found() {
        // Main window 1440x900 points at 1x; a dialog 300x200 at (400,300) has no Cocoa window.
        let meta = CaptureMeta { seq: 1, status: "ok".into(), cocoa_bounds: Some([0.0, 0.0, 1440.0, 900.0]), scale: Some(1.0), containing: true, ..Default::default() };
        let mapper = Mapper::new([400, 300, 700, 500], Some(&meta), (1440, 900)).unwrap();
        assert_eq!(mapper.map([410, 320, 500, 340]), Some([410, 320, 500, 340]));
        // Without the mark the small window does not cover the picture: no mapping.
        let plain = CaptureMeta { containing: false, ..meta };
        assert!(Mapper::new([400, 300, 700, 500], Some(&plain), (1440, 900)).is_none());
    }

    #[test]
    fn a_cocoa_title_bar_and_retina_are_accounted_for() {
        // Win32 window 1000x700 px at (0,0) in Retina (2 px per point); the Cocoa window is
        // 500 points wide and 378 tall (28-point title bar on top), captured at 2x: 1000x756.
        // The Win32 window starts below the title bar: at y = 28 points = 56 px.
        let meta = CaptureMeta { seq: 1, status: "ok".into(), cocoa_bounds: Some([0.0, 0.0, 500.0, 378.0]), scale: Some(2.0), ..Default::default() };
        let mapper = Mapper::new([0, 56, 1000, 756], Some(&meta), (1000, 756)).unwrap();
        // A button at Win32 (100,600)-(200,640) is at the same pixels: title bar included.
        assert_eq!(mapper.map([100, 600, 200, 640]), Some([100, 600, 200, 640]));
        assert_eq!(mapper.method, "cocoa-absolute");
        // Without the bounds: width fits, the 56 extra pixels are a title bar on top.
        let fit = Mapper::new([0, 56, 1000, 756], None, (1000, 756)).unwrap();
        assert_eq!((fit.method, fit.map([100, 600, 200, 640])), ("width-fit-bottom", Some([100, 600, 200, 640])));
        // Bounds recorded in another scale than the window really has: fall through to a fit.
        let wrong = CaptureMeta { scale: Some(1.0), ..meta.clone() };
        let m = Mapper::new([0, 56, 1000, 756], Some(&wrong), (1000, 756)).unwrap();
        assert_eq!(m.map([100, 600, 200, 640]), Some([100, 600, 200, 640]));
        // Same window matched on another display: edges line up, bottom first.
        let meta = CaptureMeta { cocoa_bounds: Some([1000.0, 0.0, 1500.0, 378.0]), ..meta };
        let mapper = Mapper::new([0, 56, 1000, 756], Some(&meta), (1000, 756)).unwrap();
        assert_eq!(mapper.map([100, 600, 200, 640]), Some([100, 600, 200, 640]));
    }

    #[test]
    fn pixels_map_with_retina_scale_and_reject_other_shapes() {
        assert_eq!(to_pixels([110, 220, 150, 240], [100, 200, 500, 500], (800, 600)), Some([20, 40, 100, 80]));
        // A taller picture is read as a title bar on top.
        assert_eq!(to_pixels([110, 220, 150, 240], [100, 200, 500, 500], (800, 700)), Some([20, 140, 100, 180]));
        assert_eq!(to_pixels([110, 220, 150, 240], [100, 200, 500, 500], (800, 900)), None);
    }

    #[test]
    fn controls_are_judged_against_the_screen() {
        let dir = temp("ui");
        // Win32 frame 200x100 at (100,100); the capture is 2x (Retina).
        let frame = [100, 100, 300, 200];
        let mut screen = RgbImage::from_pixel(400, 200, Rgb([236, 236, 236]));
        for x in 30..90 {
            screen.put_pixel(x, 40, Rgb([0, 0, 0])); // text of the first button at Win32 (110..150, 110..130)
        }
        screen.save(dir.join("captures/0001.png")).ok();
        let shown = control([110, 110, 150, 130], "OK", Some(40));
        let lost = control([200, 110, 260, 130], "Cancel", Some(50));
        let never = control([200, 150, 260, 170], "Apply", Some(0));
        let flat = control([10, 10, 10, 30], "Zero", None);
        let record = CommandRecord {
            context: "none".into(),
            name: "swCommands_Options".into(),
            id: 1,
            status: "OPENED_UI".into(),
            seconds: 1.0,
            windows: vec![window(frame, vec![shown, lost, never, flat], Some(1))],
            stuck: true,
            lost: vec!["CommandManager [0, 60, 1400, 140]".into()],
            tried: vec![],
            late_ms: None,
        };
        write_run(&dir, &[]);
        screen.save(dir.join("captures/0001.png")).unwrap();
        fs::write(dir.join("captures/0001.json"), r#"{"seq":1,"status":"ok"}"#).unwrap();
        let run = Run { dir: dir.clone(), events: vec![] };
        let mut out = Vec::new();
        ui_findings(&run, &record, &mut out);
        let kinds: Vec<(&str, &str)> = out.iter().map(|f| (f.kind.as_str(), f.subject.rsplit('«').next().unwrap())).collect();
        assert_eq!(kinds, [("DIALOG_STUCK", "none/Options"), ("FRAME_ELEMENT_LOST", "none/Options"), ("LAYOUT_EMPTY", "Zero»"), ("NOT_PRESENTED", "Cancel»"), ("NO_GLYPHS", "Apply»")]);
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn findings_keep_their_id_across_interface_languages() {
        let dir = temp("lang");
        write_run(&dir, &[]);
        let run = Run { dir: dir.clone(), events: vec![] };
        let mut ids = Vec::new();
        for (title, text) in [("Фаска", "Реверс направления"), ("Chamfer", "Reverse Direction")] {
            let mut w = window([0, 0, 300, 200], vec![control([10, 10, 60, 30], text, Some(0))], None);
            w.title = title.into();
            let record = CommandRecord { context: "part".into(), name: "swCommands_Chamfer".into(), id: 7, status: "OPENED_UI".into(), seconds: 1.0, windows: vec![w], stuck: false, lost: vec![], tried: vec![], late_ms: None };
            let mut out = Vec::new();
            ui_findings(&run, &record, &mut out);
            ids.push(out[0].id.clone());
        }
        assert_eq!(ids[0], ids[1]);
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_popup_without_a_cocoa_window_names_the_likely_cause() {
        let dir = temp("popup");
        write_run(&dir, &[]);
        fs::write(dir.join("captures/0002.json"), r#"{"seq":2,"status":"no_cocoa_window"}"#).unwrap();
        let mut w = window([10, 10, 200, 60], vec![], Some(2));
        w.ex_style = 0x0008_0000;
        w.layered_attributes = Some(false);
        w.over_view = true;
        let record = CommandRecord { context: "part".into(), name: "swCommands_X".into(), id: 2, status: "OPENED_UI".into(), seconds: 0.5, windows: vec![w], stuck: false, lost: vec![], tried: vec![], late_ms: None };
        let run = Run { dir: dir.clone(), events: vec![] };
        let mut out = Vec::new();
        ui_findings(&run, &record, &mut out);
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].kind, "POPUP_NOT_SHOWN");
        assert!(out[0].detail.contains("WS_EX_LAYERED") && out[0].detail.contains("Metal"));
        fs::remove_dir_all(&dir).unwrap();
    }

    /// A model drawn into a 200x100 reference, and the same view on a 600x300 screen at 2x
    /// (view at [50, 25, 250, 125] of a [0, 0, 300, 150] frame). Lines are drawn from `from_x` on.
    fn model(from_x: u32) -> (RgbImage, RgbImage) {
        let mut reference = RgbImage::from_pixel(200, 100, Rgb([255, 255, 255]));
        let mut screen = RgbImage::from_pixel(600, 300, Rgb([200, 200, 210]));
        for (img, s, ox, oy) in [(&mut reference, 1u32, 0u32, 0u32), (&mut screen, 2, 100, 50)] {
            for x in from_x..196 {
                for y in [20u32, 50, 80] {
                    img.put_pixel(ox + x * s, oy + y * s, Rgb([0, 0, 200]));
                    img.put_pixel(ox + x * s + 1, oy + y * s, Rgb([0, 0, 200]));
                }
            }
            for x in (from_x + 10..196).step_by(30) {
                for y in 10..90u32 {
                    img.put_pixel(ox + x * s, oy + y * s, Rgb([0, 0, 0]));
                    img.put_pixel(ox + x * s, oy + y * s + 1, Rgb([0, 0, 0]));
                }
            }
        }
        (reference, screen)
    }

    /// What a FeatureManager panel looks like at screen [50, 25, 100, 125]: a light fill with rows
    /// of text, drawn over whatever the view showed there.
    fn draw_panel(screen: &mut RgbImage) {
        draw_blank_panel(screen);
        for row in (64..240u32).step_by(22) {
            for x in (110..180u32).filter(|x| x % 3 != 0) {
                for y in row..row + 8 {
                    if (x + y) % 4 != 0 {
                        screen.put_pixel(x, y, Rgb([20, 20, 20]));
                    }
                }
            }
        }
    }

    /// The same panel with no text and no border: only its own fill, so no ink at all.
    fn draw_blank_panel(screen: &mut RgbImage) {
        for x in 100..200u32 {
            for y in 50..250u32 {
                screen.put_pixel(x, y, Rgb([236, 236, 236]));
            }
        }
    }

    fn panel_findings(reference: &RgbImage, screen: &RgbImage, tag: &str) -> Vec<Finding> {
        panel_findings_in(reference, screen, tag, true)
    }

    fn panel_findings_in(reference: &RgbImage, screen: &RgbImage, tag: &str, on_top: bool) -> Vec<Finding> {
        let dir = temp(tag);
        write_run(&dir, &[]);
        reference.save(dir.join("views/view-02-part-iso.bmp")).unwrap();
        screen.save(dir.join("captures/0004.png")).unwrap();
        let view = ViewRecord {
            seq: 4,
            scenario: "part-iso".into(),
            bmp: "C:\\DisplaySweep\\x\\view-02-part-iso.bmp".into(),
            view: [50, 25, 250, 125],
            frame: [0, 0, 300, 150],
            saved: true,
            note: String::new(),
            scale: 0,
            covered: vec![[50, 25, 100, 125]],
            covered_on_top: on_top,
        };
        let run = Run { dir: dir.clone(), events: vec![] };
        let mut out = Vec::new();
        let mut compared = (0, 0);
        view_finding(&run, &view, &Options { ignore: vec![], ..Options::default() }, &mut out, &mut compared);
        assert_eq!(compared.0, 1);
        if out.iter().any(|f| f.kind == "PANEL_UNDER_VIEW") {
            assert!(dir.join("views/view-02-part-iso-panel-0.png").is_file());
        }
        fs::remove_dir_all(&dir).unwrap();
        out
    }

    #[test]
    fn a_panel_hidden_under_the_view_is_reported() {
        // The model runs under the panel. Shown, the panel hides those lines: no finding, and
        // the rest of the view matches.
        let (reference, mut screen) = model(4);
        let hidden = panel_findings(&reference, &screen, "panel-hidden");
        assert_eq!(hidden.iter().map(|f| (f.kind.as_str(), f.severity)).collect::<Vec<_>>(), [("PANEL_UNDER_VIEW", Severity::High)], "{hidden:?}");
        assert!(hidden[0].detail.contains("Metal"));
        draw_panel(&mut screen);
        let shown = panel_findings(&reference, &screen, "panel-shown");
        assert!(shown.is_empty(), "{shown:?}");
        // The model ends right of the panel: an empty place where the panel should be is still
        // told (as a heuristic), and a panel that shows its text is not.
        let (reference, screen) = model(60);
        let empty = panel_findings(&reference, &screen, "panel-empty");
        assert_eq!(empty.iter().map(|f| (f.kind.as_str(), f.severity, f.verified.as_str())).collect::<Vec<_>>(), [("PANEL_UNDER_VIEW", Severity::Low, "heuristic")], "{empty:?}");
        let mut text = screen.clone();
        draw_panel(&mut text);
        assert!(panel_findings(&reference, &text, "panel-text").is_empty());
        // A shown panel with no text and no model lines near it keeps its own fill and border:
        // the view beside it does not run on into it (review of PR #32).
        let mut blank = screen.clone();
        draw_blank_panel(&mut blank);
        let blank = panel_findings(&reference, &blank, "panel-blank");
        assert!(blank.is_empty(), "{blank:?}");
        // Same fill as the view but its own border: shown.
        let mut bordered = screen;
        for x in 100..200u32 {
            for y in [50u32, 51, 248, 249] {
                bordered.put_pixel(x, y, Rgb([160, 160, 160]));
            }
        }
        for y in 50..250u32 {
            for x in [100u32, 101, 198, 199] {
                bordered.put_pixel(x, y, Rgb([160, 160, 160]));
            }
        }
        assert!(panel_findings(&reference, &bordered, "panel-bordered").is_empty());
    }

    /// The Task Pane as SOLIDWORKS lays it out at the right of a 1620x964 view: the pane band
    /// [1498, 121, 1798, 1085] and, inside it at the right edge, its column of tabs
    /// [1768, 121, 1798, 1085]. The view background is a vertical gradient; the model lies left.
    fn task_pane_findings(pane: Option<[u8; 3]>, column: Option<([u8; 3], bool)>, tag: &str) -> Vec<Finding> {
        let (w, h) = (1620u32, 964u32);
        let mut reference = RgbImage::from_pixel(w, h, Rgb([255, 255, 255]));
        let mut screen = RgbImage::from_fn(w, h, |_, y| {
            let t = y as f32 / h as f32;
            Rgb([(180.0 + 70.0 * t) as u8, (200.0 + 50.0 * t) as u8, (230.0 + 22.0 * t) as u8])
        });
        for img in [&mut reference, &mut screen] {
            for x in 200..1000u32 {
                for y in [300u32, 600] {
                    img.put_pixel(x, y, Rgb([0, 0, 0]));
                }
            }
        }
        // A shown panel: its fill and rows of marks (text in the pane, icons in the tab column).
        let mut paint = |x0: u32, x1: u32, fill: [u8; 3], step: u32| {
            for x in x0..x1 {
                for y in 0..h {
                    let mark = step > 0 && (y % step.max(1)) < 6 && x > x0 + 4 && x + 4 < x1 && (x + y) % 3 != 0;
                    screen.put_pixel(x, y, if mark { Rgb([30, 30, 30]) } else { Rgb(fill) });
                }
            }
        };
        if let Some(fill) = pane {
            paint(1320, 1590, fill, 18);
        }
        if let Some((fill, icons)) = column {
            paint(1590, 1620, fill, if icons { 40 } else { 0 });
        }
        let dir = temp(tag);
        write_run(&dir, &[]);
        let view = ViewRecord {
            seq: 5,
            scenario: "part-iso".into(),
            bmp: "C:\\DisplaySweep\\x\\view-03-part-iso.bmp".into(),
            view: [178, 121, 1798, 1085],
            frame: [0, 0, 1800, 1120],
            saved: true,
            note: String::new(),
            scale: 1,
            covered: vec![[1498, 121, 1798, 1085], [1768, 121, 1798, 1085]],
            covered_on_top: true,
        };
        let run = Run { dir: dir.clone(), events: vec![] };
        let mut out = Vec::new();
        panels_under_view(&run, &view, &reference, &screen, "view-03-part-iso.bmp", &mut out);
        fs::remove_dir_all(&dir).unwrap();
        out
    }

    #[test]
    fn the_tab_column_inside_the_task_pane_band_is_judged_too() {
        let subjects = |out: &[Finding]| out.iter().map(|f| (f.kind.clone(), f.subject.clone(), f.severity)).collect::<Vec<_>>();
        let low = |what: &str| ("PANEL_UNDER_VIEW".to_string(), format!("part-iso → панель {what}"), Severity::Low);
        // The pane is shown, its tab column is not: the column has no free view beside it, and is
        // held against the view left of the pane (review of PR #32: it was missed after 296e785).
        let column_hidden = task_pane_findings(Some([245, 245, 245]), None, "taskpane-column");
        assert_eq!(subjects(&column_hidden), [low("30×964")], "{column_hidden:?}");
        // Neither shows: both are told.
        let both = task_pane_findings(None, None, "taskpane-both");
        assert_eq!(subjects(&both), [low("300×964"), low("30×964")], "{both:?}");
        // Both shown, with icons or blank in its own fill: nothing.
        assert!(task_pane_findings(Some([245, 245, 245]), Some(([225, 228, 232], true)), "taskpane-shown").is_empty());
        let blank = task_pane_findings(Some([245, 245, 245]), Some(([225, 228, 232], false)), "taskpane-blank");
        assert!(blank.is_empty(), "{blank:?}");
    }

    #[test]
    fn without_the_z_order_a_window_over_the_model_is_only_a_hint() {
        // Older runs may list a window behind the view (meant to be hidden by it) among the panels.
        let (reference, screen) = model(4);
        let found = panel_findings_in(&reference, &screen, "panel-old-run", false);
        assert_eq!(found.iter().map(|f| (f.kind.as_str(), f.severity, f.verified.as_str())).collect::<Vec<_>>(), [("PANEL_UNDER_VIEW", Severity::Low, "heuristic")], "{found:?}");
        assert!(found[0].detail.contains("порядок окон"));
    }

    #[test]
    fn a_view_missing_lines_is_reported_with_a_diff_picture() {
        let dir = temp("view");
        write_run(&dir, &[]);
        // Reference 200x100 with a box and a cross; the screen (2x, inside a frame) shows only the box.
        let mut reference = RgbImage::from_pixel(200, 100, Rgb([255, 255, 255]));
        let mut screen = RgbImage::from_pixel(600, 300, Rgb([200, 200, 210]));
        for x in 40..160 {
            for (img, s, ox, oy) in [(&mut reference, 1u32, 0u32, 0u32), (&mut screen, 2, 100, 50)] {
                for y in [30u32, 80] {
                    img.put_pixel(ox + x * s, oy + y * s, Rgb([0, 0, 200]));
                    img.put_pixel(ox + x * s + 1, oy + y * s, Rgb([0, 0, 200]));
                }
            }
        }
        for t in 0..50u32 {
            reference.put_pixel(60 + t, 30 + t, Rgb([0, 0, 0]));
            reference.put_pixel(110 - t, 30 + t, Rgb([0, 0, 0]));
        }
        reference.save(dir.join("views/view-01-sketch-front.bmp")).unwrap();
        screen.save(dir.join("captures/0003.png")).unwrap();
        let view = ViewRecord {
            seq: 3,
            scenario: "sketch-front".into(),
            bmp: "C:\\DisplaySweep\\x\\view-01-sketch-front.bmp".into(),
            view: [50, 25, 250, 125],
            frame: [0, 0, 300, 150],
            saved: true,
            note: String::new(),
            scale: 0,
            covered: vec![],
            covered_on_top: true,
        };
        let run = Run { dir: dir.clone(), events: vec![] };
        let mut out = Vec::new();
        let mut compared = (0, 0);
        let options = Options { ignore: vec![], ..Options::default() };
        view_finding(&run, &view, &options, &mut out, &mut compared);
        assert_eq!(compared.0, 1);
        assert_eq!(out.len(), 1, "{out:?}");
        assert_eq!(out[0].kind, "VIEW_MISSING");
        assert!(dir.join("views/view-01-sketch-front-diff.png").is_file());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_continued_run_says_which_findings_are_of_the_newer_app() {
        let problem = |kind: &str, subject: &str| Event::Problem { kind: kind.into(), severity: "high".into(), subject: subject.into(), detail: "d".into() };
        let run = Run { dir: std::env::temp_dir(), events: vec![problem("COMMAND_HUNG", "part / a"), problem("APP_VERSION", "0.9.1"), problem("COMMAND_HUNG", "part / b")] };
        let mut report = Report::new(String::new());
        analyze(&run, &mut report, &Options::default());
        let details: Vec<_> = report.findings.iter().map(|f| f.detail.as_str()).collect();
        assert_eq!(details, ["d", "d [приложение 0.9.1]"]);
        assert!(report.coverage["app"].to_string().contains("на прежней версии"));
    }
}
