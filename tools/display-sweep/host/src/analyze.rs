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

/// Map a Win32 screen rectangle into pixels of a capture of `frame`.
pub fn to_pixels(rect: Rect, frame: Rect, image: (u32, u32)) -> Option<[u32; 4]> {
    let (fw, fh) = ((frame[2] - frame[0]) as f64, (frame[3] - frame[1]) as f64);
    if fw <= 0.0 || fh <= 0.0 {
        return None;
    }
    let (sx, sy) = (image.0 as f64 / fw, image.1 as f64 / fh);
    // The capture must have the window's shape; otherwise it is some other window or has a title bar.
    if (sx / sy - 1.0).abs() > 0.04 {
        return None;
    }
    let clamp = |v: f64, max: u32| v.round().clamp(0.0, max as f64) as u32;
    let px = [
        clamp((rect[0] - frame[0]) as f64 * sx, image.0),
        clamp((rect[1] - frame[1]) as f64 * sy, image.1),
        clamp((rect[2] - frame[0]) as f64 * sx, image.0),
        clamp((rect[3] - frame[1]) as f64 * sy, image.1),
    ];
    (px[2] > px[0] && px[3] > px[1]).then_some(px)
}

fn shrink(r: [u32; 4], by: u32) -> [u32; 4] {
    if r[2] - r[0] > 2 * by + 2 && r[3] - r[1] > 2 * by + 2 {
        [r[0] + by, r[1] + by, r[2] - by, r[3] - by]
    } else {
        r
    }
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
    if record.stuck {
        out.push(Finding::new("ui", "DIALOG_STUCK", Severity::Medium, place.clone(), "окно не закрылось по Cancel, Close и Escape".into(), "guest"));
    }
    if !record.lost.is_empty() {
        let shown: Vec<_> = record.lost.iter().take(6).cloned().collect();
        out.push(Finding::new(
            "ui",
            "FRAME_ELEMENT_LOST",
            Severity::High,
            place.clone(),
            format!("после команды и её закрытия в главном окне пропало ({}): {}", record.lost.len(), shown.join("; ")),
            "guest",
        ));
    }
    for w in &record.windows {
        let window = if w.title.is_empty() { format!("{place} → [{}]", w.class) } else { format!("{place} → «{}»", short(&w.title)) };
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
                ));
            }
        }
        let (meta, image) = match w.capture {
            Some(seq) => run.capture(seq),
            None => (None, None),
        };
        if meta.as_ref().is_some_and(|m| m.status == "no_cocoa_window") && w.top_level {
            let candidates = popup_candidates(w);
            out.push(Finding::new(
                "ui",
                "POPUP_NOT_SHOWN",
                Severity::High,
                window.clone(),
                format!("в Win32 окно видимо, в macOS окна нет. Вероятная причина: {}", candidates.join("; или ")),
                "screen",
            )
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
                ));
            }
            continue;
        };
        let evidence = format!("captures/{:04}.png", w.capture.unwrap_or(0));
        let size = image.dimensions();
        if to_pixels(w.frame, w.frame, size).is_none() {
            out.push(Finding::new(
                "ui",
                "CAPTURE_MISMATCH",
                Severity::Info,
                window.clone(),
                "размер снимка не совпадает с окном Win32; элементы не проверены".into(),
                "screen",
            ));
            continue;
        }
        // A real dialog has borders and text: a few dozen ink pixels at least.
        if w.top_level && imagecmp::region_ink(&image, [0, 0, size.0, size.1]).0 < 20 {
            let detail = if w.over_view {
                "окно на экране пустое; оно над OpenGL-видом, его может закрывать слой Metal".to_string()
            } else {
                "окно на экране пустое".to_string()
            };
            out.push(Finding::new("ui", "BLANK_WINDOW", Severity::High, window.clone(), detail, "screen").with_evidence(evidence.clone()));
            continue;
        }
        for c in w.controls.iter().filter(|c| c.has_content) {
            let Some(px) = to_pixels(c.rect, w.frame, size) else { continue };
            if shows_something(&image, px) {
                continue;
            }
            let subject = format!("{window} → {} «{}»", c.class, short(&c.text));
            let finding = match c.guest_ink {
                Some(n) if n > 0 => Finding::new(
                    "ui",
                    "NOT_PRESENTED",
                    Severity::High,
                    subject,
                    "Wine нарисовал элемент, а на экране macOS его нет (кадр не дошёл до окна Cocoa)".into(),
                    "screen",
                ),
                _ => Finding::new(
                    "ui",
                    "NO_GLYPHS",
                    Severity::High,
                    subject,
                    "элемент должен показывать текст или пункты, а на экране пусто".into(),
                    "screen",
                ),
            };
            out.push(finding.with_evidence(evidence.clone()));
        }
    }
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
    let (_, screen) = run.capture(view.seq);
    let Some(screen) = screen else {
        out.push(Finding::new("view", "NO_SCREEN_CAPTURE", Severity::Info, subject, "снимка экрана нет".into(), "guest"));
        return;
    };
    let Some(px) = to_pixels(view.view, view.frame, screen.dimensions()) else {
        out.push(Finding::new("view", "CAPTURE_MISMATCH", Severity::Info, subject, "снимок не совпадает с окном по форме".into(), "screen"));
        return;
    };
    let crop = imageops::crop_imm(&screen, px[0], px[1], px[2] - px[0], px[3] - px[1]).to_image();
    let scaled = imageops::resize(&crop, reference.width(), reference.height(), imageops::FilterType::Triangle);
    let result = imagecmp::compare(&reference, &scaled, options);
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
        Finding::new("view", kind, severity, subject, format!("{text}; {numbers}"), "screen")
            .with_evidence(diff)
            .with_evidence(format!("captures/{:04}.png", view.seq)),
    );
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
    for event in &run.events {
        match event {
            Event::Hello { revision, planned: p, allowed: a, .. } => {
                report.revision = revision.clone();
                planned = *p;
                allowed = *a;
            }
            Event::Command(record) => {
                saw_commands = true;
                ran += 1;
                match record.status.as_str() {
                    "OPENED_UI" => opened += 1,
                    "UNAVAILABLE" => unavailable += 1,
                    _ => {}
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
            Event::Capture { .. } => {}
        }
    }
    if saw_commands {
        report.coverage.insert(
            "ui".into(),
            serde_json::json!({"выполнено команд": format!("{ran} из {planned} запланированных"),
                               "разрешено политикой": allowed, "запрещено политикой": skipped,
                               "открыли окно": opened, "недоступны в этом состоянии": unavailable}),
        );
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
        ControlRecord { hwnd: 1, class: "Button".into(), text: text.into(), rect, has_content: true, guest_ink }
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
    fn pixels_map_with_retina_scale_and_reject_other_shapes() {
        assert_eq!(to_pixels([110, 220, 150, 240], [100, 200, 500, 500], (800, 600)), Some([20, 40, 100, 80]));
        assert_eq!(to_pixels([110, 220, 150, 240], [100, 200, 500, 500], (800, 700)), None);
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
    fn a_popup_without_a_cocoa_window_names_the_likely_cause() {
        let dir = temp("popup");
        write_run(&dir, &[]);
        fs::write(dir.join("captures/0002.json"), r#"{"seq":2,"status":"no_cocoa_window"}"#).unwrap();
        let mut w = window([10, 10, 200, 60], vec![], Some(2));
        w.ex_style = 0x0008_0000;
        w.layered_attributes = Some(false);
        w.over_view = true;
        let record = CommandRecord { context: "part".into(), name: "swCommands_X".into(), id: 2, status: "OPENED_UI".into(), seconds: 0.5, windows: vec![w], stuck: false, lost: vec![] };
        let run = Run { dir: dir.clone(), events: vec![] };
        let mut out = Vec::new();
        ui_findings(&run, &record, &mut out);
        assert_eq!(out.len(), 1);
        assert_eq!(out[0].kind, "POPUP_NOT_SHOWN");
        assert!(out[0].detail.contains("WS_EX_LAYERED") && out[0].detail.contains("Metal"));
        fs::remove_dir_all(&dir).unwrap();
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
}
