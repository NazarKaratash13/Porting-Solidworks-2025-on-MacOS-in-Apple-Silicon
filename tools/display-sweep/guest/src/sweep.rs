//! The walk itself: every allowed command of swCommands_e in each context, what it opens, and
//! the reference pictures SOLIDWORKS renders for the picture check.

use std::collections::{BTreeMap, BTreeSet};
use std::io::Write;
use std::sync::mpsc::{self, Receiver};
use std::time::{Duration, Instant};

use sweep_core::protocol::{CommandRecord, Event, Rect, ViewRecord, WindowRecord};
use windows::core::{w, PWSTR};
use windows::Win32::Foundation::{CloseHandle, HANDLE, WAIT_OBJECT_0};
use windows::Win32::System::Com::{CoInitializeEx, COINIT_APARTMENTTHREADED};
use windows::Win32::System::Registry::{
    RegCloseKey, RegDeleteValueW, RegEnumKeyExW, RegEnumValueW, RegGetValueW, RegOpenKeyExW, RegSetValueExW, HKEY,
    HKEY_CURRENT_USER, KEY_READ, KEY_WRITE, REG_VALUE_TYPE, RRF_RT_REG_DWORD,
};
use windows::Win32::System::Threading::{
    OpenProcess, QueryFullProcessImageNameW, WaitForSingleObject, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
    PROCESS_SYNCHRONIZE,
};
use windows::Win32::UI::WindowsAndMessaging::IsHungAppWindow;

use crate::com::{self, Arg, Disp};
use crate::win;

#[path = "functions.rs"]
mod functions;

pub use crate::policy::{allowed, fits, Options};
use crate::policy::{changed, rewritten};

/// Ctrl+C in reference mode: finish the current command, restore the settings, pack what is there.
pub static STOP: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// True while the guest waits for SOLIDWORKS to start or settle: the heartbeat tells the host
/// so, and the host does not count that time as a hang.
pub static STARTING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(true);

pub fn heartbeat() {
    std::thread::spawn(|| loop {
        std::thread::sleep(Duration::from_secs(10));
        if STARTING.load(std::sync::atomic::Ordering::SeqCst) {
            emit(&Event::Alive { starting: true });
        }
    });
}

/// Reference mode writes the events into its folder instead of standard output.
pub static EVENTS: std::sync::OnceLock<std::sync::Mutex<std::fs::File>> = std::sync::OnceLock::new();

pub fn emit(event: &Event) {
    let line = serde_json::to_string(event).unwrap_or_default();
    if let Some(file) = EVENTS.get() {
        if let Ok(mut file) = file.lock() {
            let _ = writeln!(file, "{line}");
        }
        // Nobody reads the events on that computer: say on the console what stopped the walk.
        if let Event::Problem { kind, severity, subject, detail } = event {
            if severity == "critical" || severity == "high" || kind == "SETUP" {
                eprintln!("{kind}: {subject}: {detail}");
            }
        }
        return;
    }
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{line}");
    let _ = out.flush();
}

/// One record per broken element, with how to see it again.
fn report_defects(place: &str, window: &str, defects: &[(&str, sweep_core::stress::Defect)]) {
    let command = place.split_once(" / ").map_or(place, |(_, c)| c);
    let context = place.split_once(" / ").map_or("part", |(c, _)| c);
    // The pages of one window share its frame: a defect of the window is told once, not per page.
    static TOLD: std::sync::Mutex<BTreeSet<String>> = std::sync::Mutex::new(BTreeSet::new());
    for (what, d) in defects {
        // "Document Properties - Balloons [страница 3]": the part before " - " is the window itself.
        let shifted = d.kind == "STRESS_LAYOUT_SHIFTED";
        let same = if shifted { window.split(" - ").next().unwrap_or(window) } else { window };
        let key = format!("{place}\n{same}\n{}\n{}", d.kind, d.control);
        if !TOLD.lock().unwrap_or_else(|e| e.into_inner()).insert(key) {
            continue;
        }
        let again = if command == "главное окно" { String::new() } else { format!(" --only ={command}") };
        problem(
            d.kind,
            d.severity,
            format!("{place} → «{window}» → {}", d.control),
            format!("{}; после: {what}; повторить: display-sweep night --no-restart -- --stress --contexts {context}{again}", d.detail),
        );
    }
}

fn problem(kind: &str, severity: &str, subject: impl Into<String>, detail: impl Into<String>) {
    emit(&Event::Problem { kind: kind.into(), severity: severity.into(), subject: subject.into(), detail: detail.into() });
}

/// The macOS side of the conversation: Capture asks it for a picture, the answer comes on stdin.
pub struct Host {
    enabled: bool,
    /// Reference mode: pictures are taken here, of the window itself (PrintWindow), into this folder.
    local: Option<String>,
    lines: Option<Receiver<String>>,
    seq: u32,
}

impl Host {
    pub fn local(dir: &str) -> Host {
        Host { enabled: false, local: Some(dir.to_string()), lines: None, seq: 0 }
    }

    pub fn new(enabled: bool, seq_start: u32) -> Host {
        let lines = enabled.then(|| {
            let (tx, rx) = mpsc::channel();
            std::thread::spawn(move || {
                let mut line = String::new();
                while std::io::stdin().read_line(&mut line).map(|n| n > 0).unwrap_or(false) {
                    if tx.send(std::mem::take(&mut line)).is_err() {
                        break;
                    }
                }
                // display-sweep went away (Ctrl+C, killed): finish the command, restore, stop.
                STOP.store(true, std::sync::atomic::Ordering::SeqCst);
            });
            rx
        });
        Host { enabled, local: None, lines, seq: seq_start }
    }

    pub fn capture(&mut self, hwnd: u64, rect: Rect, title: &str) -> Option<u32> {
        if let Some(dir) = &self.local {
            self.seq += 1;
            let seq = self.seq;
            emit(&Event::Capture { seq, hwnd, rect, title: title.into() });
            let (w, h, rgb) = win::print_window_rgb(win::hwnd(hwnd))?;
            let image = image::RgbImage::from_raw(w, h, rgb)?;
            image.save(format!("{dir}\\windows\\{seq:04}.png")).ok()?;
            return Some(seq);
        }
        if !self.enabled {
            return None;
        }
        self.seq += 1;
        let seq = self.seq;
        emit(&Event::Capture { seq, hwnd, rect, title: title.into() });
        let deadline = Instant::now() + Duration::from_secs(25);
        let lines = self.lines.as_ref()?;
        while let Some(left) = deadline.checked_duration_since(Instant::now()) {
            match lines.recv_timeout(left) {
                Ok(line) => {
                    let parts: Vec<&str> = line.split_whitespace().collect();
                    if parts.len() == 3 && parts[0] == "ack" && parts[1] == seq.to_string() {
                        return (parts[2] == "ok").then_some(seq);
                    }
                }
                Err(_) => break,
            }
        }
        None
    }
}

struct Process(HANDLE);

impl Process {
    fn open(pid: u32) -> Option<Process> {
        unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SYNCHRONIZE, false, pid) }.ok().map(Process)
    }
    fn exited(&self) -> bool {
        unsafe { WaitForSingleObject(self.0, 0) == WAIT_OBJECT_0 }
    }
    fn image(&self) -> String {
        let mut buffer = [0u16; 1024];
        let mut size = buffer.len() as u32;
        match unsafe { QueryFullProcessImageNameW(self.0, PROCESS_NAME_WIN32, PWSTR(buffer.as_mut_ptr()), &mut size) } {
            Ok(()) => String::from_utf16_lossy(&buffer[..size as usize]),
            Err(_) => String::new(),
        }
    }
}

impl Drop for Process {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseHandle(self.0);
        }
    }
}

/// Run one command on its own thread, so a modal dialog that blocks the call does not block us.
fn run_command(id: i32) -> Receiver<Result<bool, String>> {
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        }
        let result = com::active("SldWorks.Application")
            .and_then(|app| app.call("RunCommand", &[Arg::I(id), Arg::S("")]))
            .map(|v| v.bool().unwrap_or(false));
        let _ = tx.send(result);
    });
    rx
}

/// One registry value: its type and bytes.
type Value = (u32, Vec<u8>);

const SETTINGS_ROOT: &str = "Software\\SolidWorks";

/// In the careful mode: how long a SOLIDWORKS that stopped answering is given to come back by
/// itself before the walk ends (on the Mac it did within a minute or two, 24.12).
const SLOW_SECONDS: u64 = 180;

/// Values under HKCU\Software\SolidWorks, keyed by "subkey\\name" relative to that root.
/// Whether SOLIDWORKS answers a simple COM call within `limit` (from a thread of its own, so a
/// blocked call does not block the walk).
fn probe(limit: Duration) -> bool {
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        }
        let ok = com::active("SldWorks.Application").and_then(|app| app.call("GetProcessID", &[])).is_ok();
        let _ = tx.send(ok);
    });
    rx.recv_timeout(limit).unwrap_or(false)
}

fn settings() -> BTreeMap<(String, String), Value> {
    fn walk(key: HKEY, path: String, out: &mut BTreeMap<(String, String), Value>, depth: u32) {
        if depth > 12 || out.len() > 200_000 {
            return;
        }
        let mut index = 0;
        loop {
            let mut size = 65536usize;
            let mut status;
            loop {
                let mut name = [0u16; 512];
                let mut name_len = name.len() as u32;
                let mut data = vec![0u8; size];
                let mut data_len = data.len() as u32;
                let mut kind = 0u32;
                status = unsafe {
                    RegEnumValueW(key, index, Some(PWSTR(name.as_mut_ptr())), &mut name_len, None, Some(&mut kind), Some(data.as_mut_ptr()), Some(&mut data_len))
                };
                // 234 = ERROR_MORE_DATA: a large value (panel layouts are) is read again whole.
                if status.0 == 234 && (data_len as usize) > size && size < (64 << 20) {
                    size = data_len as usize + 16;
                    continue;
                }
                if status.0 == 0 {
                    data.truncate(data_len as usize);
                    let value = String::from_utf16_lossy(&name[..name_len as usize]);
                    out.insert((path.clone(), value), (kind, data));
                }
                break;
            }
            if status.0 == 259 {
                break; // ERROR_NO_MORE_ITEMS
            }
            if status.0 != 0 && status.0 != 234 {
                break;
            }
            index += 1;
        }
        let mut index = 0;
        loop {
            let mut name = [0u16; 512];
            let mut name_len = name.len() as u32;
            let status = unsafe { RegEnumKeyExW(key, index, Some(PWSTR(name.as_mut_ptr())), &mut name_len, None, None, None, None) };
            if status.0 != 0 {
                break;
            }
            let child_name = String::from_utf16_lossy(&name[..name_len as usize]);
            let mut child = HKEY::default();
            let wide: Vec<u16> = child_name.encode_utf16().chain(std::iter::once(0)).collect();
            if unsafe { RegOpenKeyExW(key, windows::core::PCWSTR(wide.as_ptr()), None, KEY_READ, &mut child) }.0 == 0 {
                let child_path = if path.is_empty() { child_name.clone() } else { format!("{path}\\{child_name}") };
                walk(child, child_path, out, depth + 1);
                unsafe {
                    let _ = RegCloseKey(child);
                }
            }
            index += 1;
        }
    }
    let mut out = BTreeMap::new();
    let mut root = HKEY::default();
    if unsafe { RegOpenKeyExW(HKEY_CURRENT_USER, &windows::core::HSTRING::from(SETTINGS_ROOT), None, KEY_READ, &mut root) }.0 == 0 {
        walk(root, String::new(), &mut out, 0);
        unsafe {
            let _ = RegCloseKey(root);
        }
    }
    out
}

/// Pixels per unit of the walker's coordinates: the prefix's LogPixels over 96 (2 in Retina mode).
fn pixel_scale() -> i32 {
    let mut value = 0u32;
    let mut size = std::mem::size_of::<u32>() as u32;
    let status = unsafe {
        RegGetValueW(HKEY_CURRENT_USER, w!("Control Panel\\Desktop"), w!("LogPixels"), RRF_RT_REG_DWORD, None, Some((&mut value as *mut u32).cast()), Some(&mut size))
    };
    if status.0 == 0 { (value as i32 / 96).clamp(1, 3) } else { 1 }
}

fn sweep_parent(out_dir: &str) -> String {
    match out_dir.trim_end_matches('\\').rfind('\\') {
        Some(cut) => out_dir[..cut].to_string(),
        None => out_dir.to_string(),
    }
}

/// A copy of the SOLIDWORKS settings before the first walk (reg export), kept beside the run
/// folder and never overwritten, so they can be put back by hand whatever happens later.
fn backup_settings(dir: &str, tag: &str) -> Option<String> {
    let path = format!("{}\\SOLIDWORKS-settings-before{tag}.reg", dir.trim_end_matches('\\'));
    if std::path::Path::new(&path).exists() {
        return Some(path);
    }
    let ok = std::process::Command::new("reg")
        .args(["export", &format!("HKCU\\{SETTINGS_ROOT}"), &path, "/y"])
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .status()
        .is_ok_and(|s| s.success());
    ok.then_some(path)
}

/// Put back the values the run changed: old values rewritten, new ones deleted. Returns the
/// ones that could not be restored. SOLIDWORKS keeps some settings in memory and writes them
/// when it quits, so a later write by SOLIDWORKS itself cannot be undone from here.
fn restore(before: &BTreeMap<(String, String), Value>, keys: &[(String, String)], quit: bool) -> Vec<String> {
    let mut failed = Vec::new();
    for (path, name) in keys {
        let full = if path.is_empty() { SETTINGS_ROOT.to_string() } else { format!("{SETTINGS_ROOT}\\{path}") };
        let mut key = HKEY::default();
        let opened = unsafe {
            RegOpenKeyExW(HKEY_CURRENT_USER, &windows::core::HSTRING::from(full.as_str()), None, KEY_WRITE, &mut key)
        };
        if opened.0 != 0 {
            // The key is not there: nothing to delete. And after SOLIDWORKS has quit, keys it
            // had made for the session alone are gone with it.
            if quit || !before.contains_key(&(path.clone(), name.clone())) {
                continue;
            }
            failed.push(format!("{path}\\{name}"));
            continue;
        }
        let value_name = windows::core::HSTRING::from(name.as_str());
        let status = match before.get(&(path.clone(), name.clone())) {
            Some((kind, data)) => unsafe { RegSetValueExW(key, &value_name, None, REG_VALUE_TYPE(*kind), Some(data)) },
            None => unsafe { RegDeleteValueW(key, &value_name) },
        };
        // 2 = ERROR_FILE_NOT_FOUND: the value to delete is gone already.
        if status.0 != 0 && !(status.0 == 2 && !before.contains_key(&(path.clone(), name.clone()))) {
            failed.push(format!("{path}\\{name}"));
        }
        unsafe {
            let _ = RegCloseKey(key);
        }
    }
    failed
}

/// The scratch part the walk works on. It is never saved.
struct Attempt {
    status: &'static str,
    windows: Vec<WindowRecord>,
    stuck: bool,
    modal: String,
    lost: bool,
}

struct Scratch {
    model: Disp,
    title: String,
    solid: bool,
}

fn first_plane(model: &Disp) -> com::Result<Disp> {
    let mut feature = model.object("FirstFeature", &[])?;
    for _ in 0..80 {
        if feature.call("GetTypeName2", &[])?.string().as_deref() == Some("RefPlane") {
            return Ok(feature);
        }
        feature = feature.object("GetNextFeature", &[])?;
    }
    Err("no reference plane in the template".into())
}

fn start_sketch(model: &Disp, entities: bool) -> com::Result<()> {
    first_plane(model)?.call("Select2", &[Arg::B(false), Arg::I(0)])?;
    let sketches = model.object("SketchManager", &[])?;
    sketches.call("InsertSketch", &[Arg::B(true)])?;
    if entities {
        sketches.call("CreateCornerRectangle", &[Arg::F(-0.03), Arg::F(-0.02), Arg::F(0.0), Arg::F(0.03), Arg::F(0.02), Arg::F(0.0)])?;
        sketches.call("CreateCircleByRadius", &[Arg::F(0.0), Arg::F(0.0), Arg::F(0.0), Arg::F(0.01)])?;
    } else {
        sketches.call("CreateLine", &[Arg::F(-0.02), Arg::F(0.0), Arg::F(0.0), Arg::F(0.02), Arg::F(0.01), Arg::F(0.0)])?;
    }
    Ok(())
}

fn end_sketch(model: &Disp) -> com::Result<()> {
    model.object("SketchManager", &[])?.call("InsertSketch", &[Arg::B(true)]).map(|_| ())
}

fn extrude(model: &Disp) -> com::Result<()> {
    extrude_by(model, 0.01)
}

/// A blind boss of `depth` metres from the last sketch.
fn extrude_by(model: &Disp, depth: f64) -> com::Result<()> {
    model.object("FeatureByPositionReverse", &[Arg::I(0)])?.call("Select2", &[Arg::B(false), Arg::I(0)])?;
    let features = model.object("FeatureManager", &[])?;
    // The call a recorded macro makes for a 10 mm blind boss.
    let angle = Arg::F(0.0174533);
    let result = features.call(
        "FeatureExtrusion2",
        &[
            Arg::B(true), Arg::B(false), Arg::B(false), Arg::I(0), Arg::I(0), Arg::F(depth), Arg::F(depth),
            Arg::B(false), Arg::B(false), Arg::B(false), Arg::B(false), angle, Arg::F(0.0174533),
            Arg::B(false), Arg::B(false), Arg::B(false), Arg::B(false), Arg::B(true), Arg::B(true), Arg::B(true),
            Arg::I(0), Arg::F(0.0), Arg::B(false),
        ],
    )?;
    let _ = model.call("ClearSelection2", &[Arg::B(true)]);
    result.dispatch().map(|_| ()).ok_or_else(|| "FeatureExtrusion2 made no feature".into())
}

pub struct Sweep {
    app: Disp,
    pid: u32,
    process: Option<Process>,
    options: Options,
    host: Host,
    /// When to stop walking the pages of the window now recorded.
    pages_until: Option<std::time::Instant>,
    /// SOLIDWORKS settings as they were before the walk, put back at its end.
    registry_before: BTreeMap<(String, String), Value>,
    /// Titles of the unsaved documents the walk made, and of the one of the assembly or drawing context.
    own: BTreeSet<String>,
    context_title: String,
    commands: Vec<(String, i32)>,
    view_count: u32,
    stuck_in_a_row: u32,
    no_return_in_a_row: u32,
    totals: BTreeMap<&'static str, usize>,
    /// SOLIDWORKS died, hangs or holds a dialog that will not close: no more COM calls into it.
    fatal: bool,
    /// The scratch part the "part" and "sketch" contexts work in, and how it should look.
    part: Option<Disp>,
    part_title: String,
    baseline: Option<(i64, i64, i64)>,
    /// The cheap half of the baseline (features, bodies), checked after every command; the full
    /// one (with suppressed features walked) only every few commands or when it may have changed.
    quick_baseline: Option<(i64, i64)>,
    since_full: u32,
    /// Current wait for a window after a command returned (ms); grows when one comes later still.
    late_ms: u64,
    /// The late window of the command now running, if any (ms after the late wait began).
    last_late: Option<u32>,
    /// Visible windows when the previous command was over, and its name: a window that appears
    /// between two commands came late from the previous one.
    after_last: BTreeSet<u64>,
    last_place: String,
    /// The command now running, as the tester names it in what it records.
    place: String,
}

enum Next {
    Go,
    Stop,
}

impl Sweep {
    fn view_rect(&self, model: &Disp) -> Option<(u64, Rect)> {
        let view = model.object("ActiveView", &[]).ok()?;
        let handle = view.call("GetViewHWndx64", &[]).ok().and_then(|v| v.i64()).or_else(|| view.call("GetViewHWnd", &[]).ok().and_then(|v| v.i64()))?;
        let handle = handle as u64;
        Some((handle, win::client_on_screen(win::hwnd(handle))))
    }

    fn settle(&mut self, before: &BTreeSet<u64>, worker: &Receiver<Result<bool, String>>) -> (Option<Result<bool, String>>, BTreeSet<u64>) {
        let start = Instant::now();
        let mut answer = None;
        // Give the command up to 1.2 s to return or to open something.
        while start.elapsed() < Duration::from_millis(1200) {
            if let Ok(result) = worker.try_recv() {
                answer = Some(result);
                break;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        if matches!(answer, Some(Ok(false)) | Some(Err(_))) {
            return (answer, win::visible(self.pid));
        }
        // Wait until the set of visible windows stops changing, at most 3 s more.
        let mut last = win::visible(self.pid);
        let mut stable = 0;
        let until = Instant::now() + Duration::from_millis(3000);
        while Instant::now() < until && stable < 2 {
            std::thread::sleep(Duration::from_millis(250));
            if answer.is_none() {
                answer = worker.try_recv().ok();
            }
            let now = win::visible(self.pid);
            stable = if now == last { stable + 1 } else { 0 };
            last = now;
        }
        // Returned true and opened nothing yet: under FEX a dialog can come a second later, and
        // would otherwise be put down to the next command.
        if matches!(answer, Some(Ok(true))) && win::new_groups(before, &last).is_empty() {
            let began = Instant::now();
            let until = began + Duration::from_millis(self.late_ms);
            while Instant::now() < until {
                std::thread::sleep(Duration::from_millis(150));
                let now = win::visible(self.pid);
                if !win::new_groups(before, &now).is_empty() {
                    self.last_late = Some(began.elapsed().as_millis() as u32);
                    std::thread::sleep(Duration::from_millis(500));
                    last = win::visible(self.pid);
                    break;
                }
            }
        }
        (answer, last)
    }

    fn dismiss(&self, groups: &[(u64, Vec<u64>)], frame: Option<u64>) -> bool {
        for step in 0..3 {
            let mut open = false;
            for (top, roots) in groups {
                let in_frame = Some(*top) == frame;
                let targets: Vec<u64> = if in_frame || !roots.contains(top) { roots.clone() } else { vec![*top] };
                let targets: Vec<u64> = targets.into_iter().filter(|t| win::alive(*t)).collect();
                if targets.is_empty() {
                    continue;
                }
                open = true;
                if in_frame {
                    // A PropertyManager page: Escape at the focus, then on the page itself.
                    match step {
                        0 => win::escape_at_focus(*top),
                        _ => targets.iter().for_each(|t| win::dismiss(*t, 2)),
                    }
                } else {
                    targets.iter().for_each(|t| win::dismiss(*t, step));
                }
            }
            if !open {
                return true;
            }
            std::thread::sleep(Duration::from_millis(500));
        }
        groups.iter().all(|(top, roots)| roots.iter().all(|w| !win::alive(*w) || (Some(*top) == frame && win::only_canvas(*w))))
    }

    /// Run the command once: what it opened (closed again), whether it returned, how.
    fn attempt(&mut self, id: i32, frame: Option<u64>, view: Option<Rect>, interactive: bool) -> Attempt {
        let before = win::visible(self.pid);
        let worker = run_command(id);
        let (mut answer, after) = self.settle(&before, &worker);
        let groups = win::new_groups(&before, &after);
        let mut windows: Vec<WindowRecord> = Vec::new();
        for (top, roots) in &groups {
            let mut record = win::describe(*top, roots, view);
            if self.private(&mut record) {
                record.capture = self.host.capture(*top, record.frame, &record.title);
            }
            windows.push(record);
        }
        if self.options.deep {
            self.walk_tabs(&groups, view, &mut windows);
        }
        if self.options.stress {
            self.stress_windows(&groups, frame, view, &mut windows);
        }
        // A PropertyManager page (new windows inside the main frame) keeps its command running
        // until cancelled: ask SOLIDWORKS first, then press Escape where the keyboard focus is.
        if groups.iter().any(|(top, _)| Some(*top) == frame) {
            if answer.is_some() {
                if let Ok(app) = com::active("SldWorks.Application") {
                    let _ = app.call("RunCommand", &[Arg::I(-1), Arg::S("")]);
                }
            }
            std::thread::sleep(Duration::from_millis(400));
        }
        let mut unclosed: Vec<(u64, Vec<u64>)> = Vec::new();
        let mut stuck = !groups.is_empty() && !self.dismiss(&groups, frame);
        if stuck {
            unclosed.extend(groups.iter().cloned());
        }
        // Under FEX a dialog can take several seconds to appear, after the first look above.
        // Until the command returns: close windows that open late, cancel a modal loop with no
        // visible window, and give up after --command-seconds.
        let mut known: BTreeSet<u64> = before.union(&after).copied().collect();
        let mut modal = String::new();
        if answer.is_none() {
            // A tool that waits for clicks in the graphics area (dimensions, sketch entities,
            // Measure) is cancelled at once and given a few seconds, not the full time.
            let limit = if interactive { 8 } else { self.options.command_seconds };
            let until = Instant::now() + Duration::from_secs(limit);
            let mut next_cancel = Instant::now() + Duration::from_secs(if interactive { 1 } else { 8 });
            // Seen on the Mac: the call never comes back while the main thread of SOLIDWORKS sits
            // waiting for messages. An empty one wakes it, if a wake-up is all that was lost.
            let mut next_nudge = Instant::now() + Duration::from_secs(10);
            let mut nudged = None;
            while answer.is_none() && Instant::now() < until {
                if let Ok(result) = worker.recv_timeout(Duration::from_millis(700)) {
                    answer = Some(result);
                    if nudged.is_some_and(|t: Instant| t.elapsed() < Duration::from_secs(2)) {
                        problem("RETURNED_AFTER_NUDGE", "medium", self.place.clone(), "команда долго не возвращалась и вернулась сразу после пустого сообщения главному окну");
                    }
                    break;
                }
                if let (Some(f), false) = (frame, interactive) {
                    if Instant::now() >= next_nudge {
                        win::nudge(f);
                        nudged = Some(Instant::now());
                        next_nudge = Instant::now() + Duration::from_secs(10);
                    }
                }
                if self.process.as_ref().is_some_and(|p| p.exited()) {
                    break;
                }
                let now = win::visible(self.pid);
                let late = win::new_groups(&known, &now);
                known.extend(now.iter().copied());
                if !late.is_empty() {
                    for (top, roots) in &late {
                        let mut record = win::describe(*top, roots, view);
                        if self.private(&mut record) {
                            record.capture = self.host.capture(*top, record.frame, &record.title);
                        }
                        windows.push(record);
                    }
                    if !self.dismiss(&late, frame) {
                        stuck = true;
                        unclosed.extend(late);
                    }
                    next_cancel = Instant::now() + Duration::from_secs(5);
                } else if Instant::now() >= next_cancel {
                    if let Some(f) = frame {
                        modal = win::cancel_modal(f);
                    }
                    next_cancel = Instant::now() + Duration::from_secs(if interactive { 2 } else { 8 });
                }
            }
        }
        // No answer: is SOLIDWORKS itself stuck, or only this call? Ask it something on a fresh thread.
        let answers = |limit: u64| {
            let hung = frame.is_some_and(|f| unsafe { IsHungAppWindow(win::hwnd(f)) }.as_bool());
            !hung && probe(Duration::from_secs(limit))
        };
        let exited = || self.process.as_ref().is_some_and(|p| p.exited());
        let mut responsive = !exited() && answer.is_none() && answers(10);
        // Careful mode: nothing is restarted, so a silence that ends by itself must not end the
        // walk. Wait for it; the host hears from us meanwhile and does not take us for stalled.
        if self.options.careful && answer.is_none() && !responsive && !exited() {
            let began = Instant::now();
            let mut beat = None::<Instant>;
            while began.elapsed() < Duration::from_secs(SLOW_SECONDS) && !exited() && !crate::control::stopping() {
                if beat.is_none_or(|b| b.elapsed() >= Duration::from_secs(30)) {
                    emit(&Event::Alive { starting: false });
                    beat = Some(Instant::now());
                }
                std::thread::sleep(Duration::from_secs(5));
                answer = worker.try_recv().ok();
                responsive = answer.is_none() && answers(5);
                if answer.is_some() || responsive {
                    let waited = began.elapsed().as_secs();
                    problem("COMMAND_SLOW_RETURN", "medium", self.place.clone(), format!("SOLIDWORKS не отвечал дольше обычного и ответил сам ещё через {waited} с; обход продолжен"));
                    // What it opened in the meantime, or a modal loop it sits in.
                    let late = win::new_groups(&known, &win::visible(self.pid));
                    if !late.is_empty() {
                        for (top, roots) in &late {
                            let mut record = win::describe(*top, roots, view);
                            self.private(&mut record);
                            windows.push(record);
                        }
                        if !self.dismiss(&late, frame) {
                            stuck = true;
                            unclosed.extend(late);
                        }
                    } else if let Some(f) = frame.filter(|_| responsive) {
                        modal = win::cancel_modal(f);
                    }
                    break;
                }
            }
        }
        let lost = exited();
        // The careful mode ends on one window that will not close: give it a little longer.
        if self.options.careful && !lost {
            let until = Instant::now() + Duration::from_secs(15);
            while stuck && !unclosed.is_empty() && Instant::now() < until {
                std::thread::sleep(Duration::from_secs(1));
                stuck = !self.dismiss(&unclosed, frame);
            }
        }
        let status = if lost {
            "LOST"
        } else if answer.is_none() && responsive {
            "NO_RETURN"
        } else if answer.is_none() {
            "TIMEOUT"
        } else if !windows.is_empty() {
            "OPENED_UI"
        } else if matches!(answer, Some(Ok(true))) {
            "NO_UI"
        } else if matches!(answer, Some(Err(_))) {
            "COM_ERROR" // the call itself failed (busy, rejected), not "not available here"
        } else {
            "UNAVAILABLE"
        };
        Attempt { status, windows, stuck, modal, lost }
    }

    /// On someone else's computer (reference mode) a window may show their files, paths or the
    /// licence: file dialogs and "About" are not pictured, paths in texts are hidden. Answers
    /// whether the window may be pictured.
    fn private(&self, record: &mut WindowRecord) -> bool {
        if self.options.reference.is_none() {
            return true;
        }
        for c in &mut record.controls {
            if c.text.contains(":\\") || c.text.contains("\\\\") || c.text.contains('@') || c.text.contains("/Users/") {
                c.text = "<скрыто>".into();
            }
        }
        let file_dialog = record.controls.iter().any(|c| ["DirectUIHWND", "SHELLDLL_DefView", "DUIViewWndClassName"].iter().any(|k| c.class.eq_ignore_ascii_case(k)));
        let title = record.title.to_lowercase();
        let about = ["about", "о программе", "лиценз", "licen", "serial", "серийн"].iter().any(|k| title.contains(k));
        !(file_dialog || about)
    }

    /// Features and bodies: two COM calls, cheap enough for every command.
    fn quick_fingerprint(&self) -> Option<(i64, i64)> {
        let model = self.part.as_ref()?;
        let features = model.call("GetFeatureCount", &[]).ok()?.i64()?;
        let bodies = model.call("GetBodies2", &[Arg::I(0), Arg::B(true)]).ok().map(|v| v.dispatch_count() as i64).unwrap_or(-1);
        Some((features, bodies))
    }

    /// Set both baselines from the part as it is now.
    fn take_baseline(&mut self) {
        self.baseline = self.fingerprint();
        self.quick_baseline = self.quick_fingerprint();
        self.since_full = 0;
    }

    /// Whether the part is as it should be: the quick check always, the full one every 20 checks
    /// or when asked (a feature was selected, so a command may have suppressed or hidden it).
    fn part_intact(&mut self, baseline: (i64, i64, i64), full: bool) -> bool {
        if self.quick_baseline.is_some() && self.quick_fingerprint() != self.quick_baseline {
            return false;
        }
        self.since_full += 1;
        if !full && self.quick_baseline.is_some() && self.since_full < 20 {
            return true;
        }
        self.since_full = 0;
        self.fingerprint() == Some(baseline)
    }

    /// The scratch part as it should stay: features, suppressed ones, visible bodies.
    fn fingerprint(&self) -> Option<(i64, i64, i64)> {
        let model = self.part.as_ref()?;
        let features = model.call("GetFeatureCount", &[]).ok()?.i64()?;
        let mut suppressed = 0;
        if let Ok(mut feature) = model.object("FirstFeature", &[]) {
            for _ in 0..200 {
                if feature.call("IsSuppressed", &[]).ok().and_then(|v| v.bool()) == Some(true) {
                    suppressed += 1;
                }
                match feature.object("GetNextFeature", &[]) {
                    Ok(next) => feature = next,
                    Err(_) => break,
                }
            }
        }
        let bodies = model.call("GetBodies2", &[Arg::I(0), Arg::B(true)]).ok().map(|v| v.dispatch_count() as i64).unwrap_or(-1);
        Some((features, suppressed, bodies))
    }

    /// Select something a command may need: a face, an edge, the extrusion in the tree, a plane.
    fn select(&self, what: &str) -> bool {
        let Some(model) = self.part.as_ref() else { return false };
        let _ = model.call("ClearSelection2", &[Arg::B(true)]);
        let by_point = |kind: &str, x: f64, y: f64, z: f64| -> bool {
            model
                .object("Extension", &[])
                .and_then(|ext| ext.call("SelectByID2", &[Arg::S(""), Arg::S(kind), Arg::F(x), Arg::F(y), Arg::F(z), Arg::B(false), Arg::I(0), Arg::Nothing, Arg::I(0)]))
                .ok()
                .and_then(|v| v.bool())
                .unwrap_or(false)
        };
        match what {
            // The block lies on the Front plane (z = 0), 60×40 mm with a 10 mm hole in the middle.
            "face" => by_point("FACE", 0.02, 0.0, 0.0),
            "edge" => by_point("EDGE", 0.03, 0.0, 0.0),
            "feature" => {
                let mut found = false;
                if let Ok(mut feature) = model.object("FirstFeature", &[]) {
                    for _ in 0..200 {
                        if feature.call("GetTypeName2", &[]).ok().and_then(|v| v.string()).as_deref() == Some("Extrusion") {
                            found = feature.call("Select2", &[Arg::B(false), Arg::I(0)]).ok().and_then(|v| v.bool()).unwrap_or(false);
                            break;
                        }
                        match feature.object("GetNextFeature", &[]) {
                            Ok(next) => feature = next,
                            Err(_) => break,
                        }
                    }
                }
                found
            }
            "plane" => first_plane(model).and_then(|p| p.call("Select2", &[Arg::B(false), Arg::I(0)])).ok().and_then(|v| v.bool()).unwrap_or(false),
            _ => false,
        }
    }

    /// Put the part back as it was after a command changed it: undo, else a new scratch part.
    fn restore_part(&mut self, baseline: (i64, i64, i64), place: &str, full: bool) {
        if self.part_intact(baseline, full) {
            return;
        }
        if let Some(model) = self.part.as_ref() {
            let _ = model.call("EditUndo2", &[Arg::I(1)]);
            let _ = model.call("ForceRebuild3", &[Arg::B(false)]);
        }
        if self.fingerprint() == Some(baseline) {
            return;
        }
        problem("PART_CHANGED", "info", place, "команда изменила временную деталь, отмена не помогла: построена новая (старая открыта без сохранения)");
        self.new_part();
    }

    fn new_part(&mut self) {
        // Closing a part has made SOLIDWORKS quit under Wine, so the old one stays open.
        let views = self.options.views;
        self.options.views = false;
        if let Some(fresh) = self.scratch() {
            self.part = Some(fresh.model);
            self.own.insert(fresh.title.clone());
            self.part_title = fresh.title;
            self.take_baseline();
        }
        self.options.views = views;
    }

    /// A command can leave the part in a sketch (Intersection Curve opens a 3D one), and those
    /// after it would run inside: leave it, then put the part back.
    fn leave_sketch(&mut self, place: &str) {
        let Some(model) = self.part.as_ref() else { return };
        let Ok(sketches) = model.object("SketchManager", &[]) else { return };
        let open = |sketches: &Disp| sketches.object("ActiveSketch", &[]).is_ok();
        if !open(&sketches) {
            return;
        }
        let flat = !sketches.object("ActiveSketch", &[]).ok().and_then(|s| s.call("Is3D", &[]).ok()).and_then(|v| v.bool()).unwrap_or(false);
        let _ = sketches.call(if flat { "InsertSketch" } else { "Insert3DSketch" }, &[Arg::B(true)]);
        let left = !open(&sketches);
        problem("SKETCH_LEFT_OPEN", "info", place, if left { "команда оставила открытым эскиз; обходчик вышел из него" } else { "команда оставила открытым эскиз, выйти не удалось: построена новая деталь" });
        match self.baseline {
            Some(baseline) if left => self.restore_part(baseline, place, true),
            _ => self.new_part(),
        }
    }

    /// A window that appeared after the previous command was over came late from it: closed here,
    /// reported against it, and the wait for late windows grows so the next one is caught in time.
    fn late_leftovers(&mut self, frame: Option<u64>, view: Option<Rect>) {
        if self.after_last.is_empty() {
            return;
        }
        let now = win::visible(self.pid);
        let late: Vec<(u64, Vec<u64>)> = win::new_groups(&self.after_last, &now).into_iter().filter(|(top, _)| Some(*top) != frame).collect();
        if late.is_empty() {
            return;
        }
        let titles: Vec<String> = late.iter().map(|(top, roots)| win::describe(*top, roots, view).title).map(|t| if t.is_empty() { "без заголовка".into() } else { t }).collect();
        let closed = self.dismiss(&late, frame);
        problem(
            "LATE_WINDOW",
            "low",
            self.last_place.clone(),
            format!(
                "окно «{}» появилось позже {} мс после возврата команды{}; ожидание увеличено",
                titles.join("», «"),
                self.late_ms,
                if closed { ", закрыто" } else { ", закрыть не удалось" }
            ),
        );
        self.late_ms = (self.late_ms + 500).min(3000);
    }

    /// Every other tab and page of the windows just opened, described and pictured like a window
    /// of its own; what was selected is selected again, and the window is still closed by Cancel.
    fn walk_tabs(&mut self, groups: &[(u64, Vec<u64>)], view: Option<Rect>, windows: &mut Vec<WindowRecord>) {
        for (top, roots) in groups {
            self.pages_until = Some(std::time::Instant::now() + Duration::from_secs(360));
            self.walk_pages(*top, roots, view, "", windows);
            for (control, count, selected) in win::tab_controls(roots) {
                for index in (0..count).filter(|i| *i != selected) {
                    if !win::alive(control) {
                        break;
                    }
                    if crate::control::cut() {
                        break;
                    }
                    win::select_tab(control, index);
                    let label = format!("вкладка {}", index + 1);
                    self.record_page(*top, roots, view, &label, windows);
                    self.walk_pages(*top, roots, view, &format!("{label}, "), windows);
                }
                if win::alive(control) {
                    win::select_tab(control, selected);
                }
            }
        }
    }

    /// The pages a dialog lists in a tree (Options). Only windows of their own: the trees inside
    /// the main window hold features, and selecting those would change what a command works on.
    fn walk_pages(&mut self, top: u64, roots: &[u64], view: Option<Rect>, label: &str, windows: &mut Vec<WindowRecord>) {
        if roots != [top] {
            return;
        }
        for (control, selected, items) in win::page_trees(top) {
            let mut seen = vec![win::page_layout(top, control)];
            let mut stale = 0;
            for (number, item) in items.into_iter().enumerate() {
                if !win::alive(control) {
                    return;
                }
                // Three rows in a row with nothing new beside the tree: a list of data (materials),
                // not of pages. The time limit is for a window that keeps changing.
                if crate::control::cut() || stale == 3 || self.pages_until.is_some_and(|t| std::time::Instant::now() > t) {
                    break;
                }
                win::select_page(control, item);
                self.record_page(top, roots, view, &format!("{label}страница {}", number + 2), windows);
                let now = win::page_layout(top, control);
                if seen.contains(&now) {
                    stale += 1;
                } else {
                    stale = 0;
                    seen.push(now);
                }
            }
            if win::alive(control) {
                win::select_page(control, selected);
            }
        }
    }

    fn record_page(&mut self, top: u64, roots: &[u64], view: Option<Rect>, label: &str, windows: &mut Vec<WindowRecord>) {
        std::thread::sleep(Duration::from_millis(600));
        let mut record = win::describe(top, roots, view);
        if self.private(&mut record) {
            record.capture = self.host.capture(top, record.frame, &record.title);
        }
        record.title = format!("{} [{label}]", record.title);
        windows.push(record);
    }

    /// The tester on the windows just opened (they are still open).
    fn stress_windows(&mut self, groups: &[(u64, Vec<u64>)], frame: Option<u64>, view: Option<Rect>, windows: &mut Vec<WindowRecord>) {
        let place = self.place.clone();
        for (top, roots) in groups {
            if !win::alive(*top) {
                continue;
            }
            let baseline = win::describe(*top, roots, view);
            let outcome = crate::stress::torture(&baseline, *top, roots, frame, view, |record| {
                if self.private(record) {
                    record.capture = self.host.capture(*top, record.frame, &record.title);
                }
            });
            report_defects(&place, &baseline.title, &outcome.defects);
            windows.extend(outcome.windows);
        }
    }

    /// Open the command a second time: what was there the first time must be there again.
    fn reopen(&mut self, context: &str, id: i32, frame: Option<u64>, view: Option<Rect>, tried: &[String], first: &mut Attempt) {
        if let Some(what) = tried.last() {
            if !self.select(what) {
                return;
            }
        }
        // The provocations have had their turn: the second opening is only read.
        self.options.stress = false;
        let again = self.attempt(id, frame, view, false);
        self.options.stress = true;
        if context == "part" {
            if let Some(model) = self.part.as_ref() {
                let _ = model.call("ClearSelection2", &[Arg::B(true)]);
            }
        }
        first.stuck |= again.stuck;
        first.lost |= again.lost;
        if again.lost || matches!(again.status, "TIMEOUT" | "NO_RETURN") {
            first.status = again.status;
            return;
        }
        // The same window of the first opening, by class and title (the handle is a new one).
        for a in first.windows.iter().filter(|w| !w.title.contains(" [после: ")) {
            let defects: Vec<_> = match again.windows.iter().find(|b| b.class == a.class && b.title == a.title) {
                Some(b) => sweep_core::stress::compare(a, b).into_iter().map(|d| ("reopen", d)).collect(),
                None => vec![(
                    "reopen",
                    sweep_core::stress::Defect { kind: "STRESS_WINDOW_GONE", severity: "high", control: "окно".into(), detail: "при втором открытии окно не появилось".into() },
                )],
            };
            report_defects(&self.place, &a.title, &defects);
        }
    }

    /// The main window itself (ribbon, trees, panels, Task Pane) under the same provocations.
    fn stress_frame(&mut self, context: &str, frame: Option<u64>, view: Option<Rect>) {
        let Some(f) = frame.filter(|_| self.options.stress) else { return };
        self.place = format!("{context} / главное окно");
        let mut windows = Vec::new();
        self.stress_windows(&[(f, vec![f])], frame, view, &mut windows);
        emit(&Event::Command(CommandRecord {
            context: "inspect".into(),
            name: format!("{context}: главное окно"),
            id: 0,
            status: "OPENED_UI".into(),
            seconds: 0.0,
            windows,
            stuck: false,
            lost: Vec::new(),
            tried: Vec::new(),
            late_ms: None,
        }));
    }

    /// An empty assembly or drawing from the default template, for the commands that need one.
    fn scratch_document(&mut self, context: &str) -> Option<String> {
        // swUserPreferenceStringValue_e: default template of an assembly (9) and of a drawing (10).
        let preference = if context == "assembly" { 9 } else { 10 };
        let template = self.app.call("GetUserPreferenceStringValue", &[Arg::I(preference)]).ok().and_then(|v| v.string()).unwrap_or_default();
        if template.is_empty() {
            problem("SETUP", "medium", format!("шаблон ({context})"), "в настройках SOLIDWORKS не задан шаблон по умолчанию: контекст пропущен");
            return None;
        }
        match self.app.object("NewDocument", &[Arg::S(&template), Arg::I(0), Arg::F(0.0), Arg::F(0.0)]) {
            Ok(model) => Some(model.call("GetTitle", &[]).ok().and_then(|v| v.string()).unwrap_or_default()),
            Err(e) => {
                problem("SETUP", "medium", format!("новый документ ({context})"), e);
                None
            }
        }
    }

    fn one(&mut self, context: &str, name: &str, id: i32, frame: Option<u64>, view: Option<Rect>) -> Next {
        self.late_leftovers(frame, view);
        self.last_late = None;
        let started = Instant::now();
        self.place = format!("{context} / {}", name.trim_start_matches("swCommands_"));
        emit(&Event::Begin { context: context.into(), name: name.into(), id });
        let chrome_before = frame.map(win::frame_parts);
        let interactive = crate::policy::interactive(name);
        let mut result = self.attempt(id, frame, view, interactive);
        // Nothing opened on the bare part: many commands want something selected first. Try the
        // usual kinds and keep the first try that opens a window; put the part back after each.
        let mut tried = Vec::new();
        // Before the retries and the second opening, which would otherwise run inside that sketch.
        if context == "part" && !result.lost && result.status != "TIMEOUT" {
            self.leave_sketch(&format!("{context} / {name}"));
        }
        if context == "part" && self.options.select && !interactive && matches!(result.status, "NO_UI" | "UNAVAILABLE") {
            if let Some(baseline) = self.baseline {
                self.restore_part(baseline, &format!("{context} / {name}"), false);
                for what in crate::policy::selections(name) {
                    if crate::control::cut() || !self.select(what) {
                        continue;
                    }
                    tried.push(what.to_string());
                    let again = self.attempt(id, frame, view, interactive);
                    if let Some(model) = self.part.as_ref() {
                        let _ = model.call("ClearSelection2", &[Arg::B(true)]);
                    }
                    if !again.lost && again.status != "TIMEOUT" {
                        self.leave_sketch(&format!("{context} / {name}"));
                    }
                    let settled = matches!(again.status, "NO_UI" | "UNAVAILABLE");
                    if !settled || again.status == "OPENED_UI" || again.lost {
                        result = again;
                        break;
                    }
                    self.restore_part(baseline, &format!("{context} / {name}"), what == "feature");
                }
                if !result.lost && !matches!(result.status, "TIMEOUT" | "NO_RETURN") {
                    let feature = tried.iter().any(|t| t == "feature");
                    self.restore_part(baseline, &format!("{context} / {name}"), feature);
                }
            }
        }
        if self.options.stress && !interactive && result.status == "OPENED_UI" && !result.stuck && !result.lost && !crate::control::cut() {
            self.reopen(context, id, frame, view, &tried, &mut result);
        }
        let Attempt { status, windows, stuck, modal, lost } = result;
        if context == "part" && !lost && status != "TIMEOUT" {
            self.leave_sketch(&format!("{context} / {name}"));
        }
        // The command is closed: the main window should look as it did before it.
        let mut gone = Vec::new();
        if let (Some(f), Some(old), false) = (frame, chrome_before.as_ref(), lost) {
            std::thread::sleep(Duration::from_millis(if windows.is_empty() { 150 } else { 400 }));
            gone = win::lost_parts(old, &win::frame_parts(f));
            if !gone.is_empty() {
                // A toolbar may be rebuilt a moment later; look once more before calling it lost.
                std::thread::sleep(Duration::from_millis(1200));
                gone = win::lost_parts(old, &win::frame_parts(f));
            }
        }
        *self.totals.entry(status).or_default() += 1;
        emit(&Event::Command(CommandRecord {
            context: context.into(),
            name: name.into(),
            id,
            status: status.into(),
            seconds: started.elapsed().as_secs_f64(),
            windows,
            stuck,
            lost: gone,
            tried,
            late_ms: self.last_late,
        }));
        if !lost {
            self.after_last = win::visible(self.pid);
            self.last_place = format!("{context} / {name}");
        }
        if lost {
            self.fatal = true;
            problem("CRASH", "critical", format!("{context} / {name}"), "SOLIDWORKS завершился во время команды");
            return Next::Stop;
        }
        let seconds = self.options.command_seconds;
        let seen = if modal.is_empty() { String::new() } else { format!("; {modal}") };
        if status == "NO_RETURN" {
            // A cancelled click tool that does not return is expected; it does not count.
            if !interactive {
                self.no_return_in_a_row += 1;
            }
            // SOLIDWORKS answers, so this is no hang: the careful mode too goes on until three in a row.
            if self.no_return_in_a_row < 3 {
                problem(
                    "COMMAND_NO_RETURN",
                    "medium",
                    format!("{context} / {name}"),
                    format!("команда не вернулась за {seconds} с, но SOLIDWORKS отвечает; обход продолжен{seen}"),
                );
                return Next::Go;
            }
        } else {
            self.no_return_in_a_row = 0;
        }
        if status == "TIMEOUT" || status == "NO_RETURN" {
            self.fatal = true;
            let hung = frame.is_some_and(|f| unsafe { IsHungAppWindow(win::hwnd(f)) }.as_bool());
            let what = if status == "NO_RETURN" {
                format!("команд подряд не вернулось за {seconds} с: {}{seen}", self.no_return_in_a_row)
            } else if hung {
                format!("команда не вернулась за {seconds} с, главное окно не отвечает{seen}")
            } else {
                format!("команда не вернулась за {seconds} с, SOLIDWORKS не отвечает через COM{seen}")
            };
            problem("COMMAND_HUNG", "high", format!("{context} / {name}"), what);
            return Next::Stop;
        }
        self.stuck_in_a_row = if stuck { self.stuck_in_a_row + 1 } else { 0 };
        if self.stuck_in_a_row >= self.patience() {
            self.fatal = true;
            problem("DIALOG_STUCK", "high", format!("{context} / {name}"), format!("окон подряд не закрылось по Cancel, Close и Escape: {}; обход остановлен", self.stuck_in_a_row));
            return Next::Stop;
        }
        Next::Go
    }

    fn shot(&mut self, model: &Disp, scenario: &str) {
        std::thread::sleep(Duration::from_millis(900));
        let Some((view, rect)) = self.view_rect(model) else {
            problem("SETUP", "medium", scenario, "не удалось найти окно графической области");
            return;
        };
        self.view_count += 1;
        let path = format!("{}\\view-{:02}-{scenario}.bmp", self.options.out_dir.trim_end_matches('\\'), self.view_count);
        // SOLIDWORKS draws labels, relation marks and the origin at a fixed size in pixels. On a
        // Retina screen the view has twice the pixels the walker sees: render the reference so too,
        // or they look twice as large on it and count as missing on screen (22.12, four views).
        let scale = pixel_scale();
        let (w, h) = ((rect[2] - rect[0]) * scale, (rect[3] - rect[1]) * scale);
        let saved = model.call("SaveBMP", &[Arg::S(&path), Arg::I(w), Arg::I(h)]).ok().and_then(|v| v.bool()).unwrap_or(false);
        std::thread::sleep(Duration::from_millis(400));
        let top = win::root(view);
        let frame = win::rect_of(win::hwnd(top));
        let seq = self.host.capture(top, frame, scenario).unwrap_or(0);
        emit(&Event::View(ViewRecord {
            seq,
            scenario: scenario.into(),
            bmp: path,
            view: rect,
            frame,
            saved,
            note: if saved { String::new() } else { "SaveBMP вернул false".into() },
            scale: scale as u32,
            covered: sweep_core::protocol::covering(rect, &win::panels_beside(top, view)),
            covered_on_top: true,
        }));
    }

    fn display(&self, name: &str) {
        if let Some((_, id)) = self.commands.iter().find(|(n, _)| n == name) {
            let _ = run_command(*id).recv_timeout(Duration::from_secs(6));
        }
    }

    fn views(&mut self, scratch: &Scratch, sketch_open: bool) {
        let model = scratch.model.clone();
        if sketch_open {
            let _ = model.call("ShowNamedView2", &[Arg::S("*Front"), Arg::I(1)]);
            let _ = model.call("ViewZoomtofit2", &[]);
            self.shot(&model, "sketch-front");
            return;
        }
        if !scratch.solid {
            return;
        }
        for (scenario, view, number, mode) in [
            ("iso-shaded-edges", "*Isometric", 7, "swCommands_ShadedWithEdges"),
            ("iso-wireframe", "*Isometric", 7, "swCommands_Wireframe"),
            ("front-hidden-removed", "*Front", 1, "swCommands_HiddenLinesRemoved"),
        ] {
            let _ = model.call("ShowNamedView2", &[Arg::S(view), Arg::I(number)]);
            let _ = model.call("ViewZoomtofit2", &[]);
            self.display(mode);
            self.shot(&model, scenario);
        }
        self.display("swCommands_ShadedWithEdges");
    }

    fn scratch(&mut self) -> Option<Scratch> {
        let template = self.app.call("GetUserPreferenceStringValue", &[Arg::I(8)]).ok().and_then(|v| v.string()).unwrap_or_default();
        if template.is_empty() {
            problem("SETUP", "medium", "шаблон детали", "в настройках SOLIDWORKS не задан шаблон детали по умолчанию");
            return None;
        }
        let model = match self.app.object("NewDocument", &[Arg::S(&template), Arg::I(0), Arg::F(0.0), Arg::F(0.0)]) {
            Ok(model) => model,
            Err(e) => {
                problem("SETUP", "medium", "новая деталь", e);
                return None;
            }
        };
        let title = model.call("GetTitle", &[]).ok().and_then(|v| v.string()).unwrap_or_default();
        let mut scratch = Scratch { model: model.clone(), title, solid: false };
        match start_sketch(&model, true) {
            Ok(()) => {
                if self.options.views {
                    self.views(&scratch, true);
                }
                let _ = end_sketch(&model);
                match extrude(&model) {
                    Ok(()) => {
                        scratch.solid = true;
                        // A reference plane 20 mm off the Front plane: something more in the tree.
                        if first_plane(&model).and_then(|p| p.call("Select2", &[Arg::B(false), Arg::I(0)])).is_ok() {
                            if let Ok(features) = model.object("FeatureManager", &[]) {
                                let _ = features.call("InsertRefPlane", &[Arg::I(8), Arg::F(0.02), Arg::I(0), Arg::F(0.0), Arg::I(0), Arg::F(0.0)]);
                            }
                            let _ = model.call("ClearSelection2", &[Arg::B(true)]);
                        }
                    }
                    Err(e) => problem("SETUP", "low", "вытягивание", e),
                }
            }
            Err(e) => problem("SETUP", "medium", "эскиз", e),
        }
        if self.options.views {
            self.views(&scratch, false);
        }
        Some(scratch)
    }

    /// How many hangs or stuck dialogs in a row end the walk: on the user's own installation, one.
    fn patience(&self) -> u32 {
        if self.options.careful { 1 } else { 3 }
    }

    /// Visible documents that are not the walk's own: not saved in the run folder and not one of
    /// its unsaved scratch documents. None: SOLIDWORKS did not answer.
    fn foreign_documents(&self) -> Option<usize> {
        let count = self.app.call("GetDocumentCount", &[]).ok()?.i64()?;
        if count == 0 {
            return Some(0);
        }
        let root = format!("{}\\", sweep_parent(&self.options.out_dir).to_lowercase());
        let ours = self
            .app
            .call("GetDocuments", &[])
            .ok()?
            .disp_array()
            .iter()
            .filter(|model| {
                let hidden = model.get("Visible").ok().and_then(|v| v.bool()) == Some(false);
                let path = model.call("GetPathName", &[]).ok().and_then(|v| v.string()).unwrap_or_default();
                let title = model.call("GetTitle", &[]).ok().and_then(|v| v.string()).unwrap_or_default();
                hidden || path.to_lowercase().starts_with(&root) || (path.is_empty() && self.own.contains(&title))
            })
            .count();
        Some((count as usize).saturating_sub(ours))
    }

    /// Before each command: stand still while a pause is asked for, and in the careful mode also
    /// while somebody else's document is open. False: the walk ends here.
    fn gate(&mut self, context: &str) -> bool {
        let stop = |why: &str| {
            crate::control::standing(false);
            problem("STOPPED", "info", "обход", why);
            false
        };
        let mut paused: Option<BTreeMap<(String, String), Value>> = None;
        let mut silent = 0u32;
        loop {
            if crate::control::stopping() {
                return stop("остановлен по просьбе (stop, Ctrl+C или display-sweep закрыт)");
            }
            if self.process.as_ref().is_some_and(|p| p.exited()) {
                return stop("SOLIDWORKS закрыт, пока обход стоял");
            }
            let foreign = if self.options.careful { self.foreign_documents() } else { Some(0) };
            silent = if foreign.is_some() { 0 } else { silent + 1 };
            if silent > 120 {
                return stop("SOLIDWORKS не отвечает на вопрос об открытых документах");
            }
            if !crate::control::pause_requested() && foreign == Some(0) {
                break;
            }
            if paused.is_none() {
                paused = Some(settings());
                crate::control::standing(true);
                let why = if crate::control::pause_requested() { "пауза по просьбе" } else { "открыт не тестовый документ: обход ждёт, пока его закроют" };
                problem("PAUSED", "info", "обход", why);
            }
            emit(&Event::Alive { starting: true });
            std::thread::sleep(Duration::from_secs(1));
        }
        let resumed = paused.is_some();
        if let Some(at_pause) = paused {
            // What changed while the walk stood still is the user's own: not to be put back.
            let now = settings();
            for key in changed(&at_pause, &now) {
                match now.get(&key) {
                    Some(value) => self.registry_before.insert(key, value.clone()),
                    None => self.registry_before.remove(&key),
                };
            }
            crate::control::standing(false);
            problem("RESUMED", "info", "обход", "продолжен после паузы");
        }
        // Commands work on the active document: make it the walk's own one again.
        let wanted = match context {
            "part" | "sketch" => self.part_title.clone(),
            "assembly" | "drawing" => self.context_title.clone(),
            _ => String::new(),
        };
        if (self.options.careful || resumed) && !wanted.is_empty() {
            let active = |app: &Disp| app.object("ActiveDoc", &[]).ok().and_then(|m| m.call("GetTitle", &[]).ok()).and_then(|v| v.string()).unwrap_or_default();
            if active(&self.app) != wanted {
                let _ = self.app.call("ActivateDoc", &[Arg::S(&wanted)]);
                std::thread::sleep(Duration::from_millis(1000));
                if active(&self.app) != wanted {
                    return stop(&format!("тестовый документ «{wanted}» закрыт или не становится активным"));
                }
            }
        }
        if resumed {
            // Windows the user opened meanwhile are not late ones of the last command.
            self.after_last.clear();
        }
        true
    }

    fn walk(&mut self, context: &str, frame: Option<u64>, view: Option<Rect>) -> Next {
        if !self.gate(context) {
            return Next::Stop;
        }
        self.stress_frame(context, frame, view);
        let mut list: Vec<(String, i32)> = self.commands.iter().filter(|(n, _)| allowed(n, &self.options) && fits(n, context)).cloned().collect();
        let limit = if self.options.limit == 0 { list.len() } else { self.options.limit };
        // --limit keeps the first N by id, as before; the order file only reorders what is left.
        list.truncate(limit);
        let rank = |n: &str| self.options.order.get(&(context.to_string(), n.to_string())).copied().unwrap_or(crate::policy::UNKNOWN_RANK);
        list.sort_by_key(|(n, _)| rank(n)); // stable: by id within a rank
        // Windows that came with setting up this context (the part, the sketch) are not late ones.
        self.after_last.clear();
        for (name, id) in list {
            if self.options.skip.contains(&(context.to_string(), name.clone())) {
                continue;
            }
            if !self.gate(context) {
                return Next::Stop;
            }
            if self.options.reference.is_some() {
                let n: usize = self.totals.values().sum::<usize>() + 1;
                eprintln!("[{n}] {context} / {}", name.trim_start_matches("swCommands_"));
            }
            if let Next::Stop = self.one(context, &name, id, frame, view) {
                return Next::Stop;
            }
        }
        Next::Go
    }
}

fn frame_of(pid: u32) -> Option<u64> {
    // The main frame: the largest visible top level of the process.
    win::top_levels(pid)
        .into_iter()
        .filter(|h| win::alive(win::handle(*h)))
        .map(|h| {
            let r = win::rect_of(h);
            (((r[2] - r[0]) as i64) * ((r[3] - r[1]) as i64), win::handle(h))
        })
        .max()
        .map(|(_, h)| h)
}

pub fn run(options: Options) -> i32 {
    let started = Instant::now();
    if options.host {
        heartbeat();
    }
    unsafe {
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
    }
    crate::control::init(&sweep_parent(&options.out_dir));
    let deadline = Instant::now() + Duration::from_secs(options.wait_com);
    let found = loop {
        match com::active("SldWorks.Application") {
            Err(_) if Instant::now() < deadline => std::thread::sleep(Duration::from_secs(5)),
            other => break other,
        }
    };
    let app = match found {
        Ok(app) => app,
        Err(e) => {
            problem("SETUP", "critical", "SOLIDWORKS", format!("SOLIDWORKS не запущен в этом префиксе: {e}"));
            return 3;
        }
    };
    let pid = app.call("GetProcessID", &[]).ok().and_then(|v| v.i64()).unwrap_or(0) as u32;
    if options.wait_com > 30 {
        // Just restarted: SOLIDWORKS answers COM before it has finished loading. Wait until its
        // main window has been there and responsive for 12 s in a row (at most 3 minutes).
        let give_up = Instant::now() + Duration::from_secs(180);
        let mut calm_since: Option<Instant> = None;
        while Instant::now() < give_up {
            let calm = frame_of(pid).is_some_and(|f| !unsafe { IsHungAppWindow(win::hwnd(f)) }.as_bool()) && probe(Duration::from_secs(5));
            calm_since = if calm { calm_since.or(Some(Instant::now())) } else { None };
            if calm_since.is_some_and(|t| t.elapsed() >= Duration::from_secs(12)) {
                break;
            }
            std::thread::sleep(Duration::from_secs(2));
        }
    }
    let revision = app.call("RevisionNumber", &[]).ok().and_then(|v| v.string()).unwrap_or_default();
    let process = Process::open(pid);
    let executable = process.as_ref().map(|p| p.image()).unwrap_or_default();
    let tlb = options.tlb.clone().unwrap_or_else(|| match executable.rfind('\\') {
        Some(cut) => format!("{}\\swcommands.tlb", &executable[..cut]),
        None => "swcommands.tlb".into(),
    });
    let mut commands = match com::enum_constants(&tlb, "swCommands_e") {
        Ok(list) => list,
        Err(e) => {
            problem("SETUP", "critical", "swcommands.tlb", e);
            return 3;
        }
    };
    // One id can have several names: a forbidden one wins, so a forbidden command cannot slip
    // through under a harmless alias.
    let forbidden: BTreeMap<i32, String> = commands.iter().filter(|(n, _)| crate::policy::forbidden(n, &options)).map(|(n, id)| (*id, n.clone())).collect();
    commands.sort_by_key(|(_, id)| *id);
    let mut seen = BTreeSet::new();
    commands.retain(|(_, id)| *id > 0 && seen.insert(*id));
    for (name, id) in commands.iter_mut() {
        if let Some(alias) = forbidden.get(id) {
            *name = alias.clone();
        }
    }
    let allowed_count = commands.iter().filter(|(n, _)| allowed(n, &options)).count();
    let planned: usize = options
        .contexts
        .iter()
        .filter(|c| ["none", "part", "sketch", "assembly", "drawing"].contains(&c.as_str()))
        .map(|c| {
            let n = commands.iter().filter(|(name, _)| allowed(name, &options) && fits(name, c)).count();
            if options.limit == 0 { n } else { options.limit.min(n) }
        })
        .sum();
    let tests: Vec<String> = if options.contexts.iter().any(|c| c == "functions") { functions::wanted(&options) } else { Vec::new() };
    let planned = planned + tests.len();
    let done_before: usize = options
        .contexts
        .iter()
        .map(|c| {
            let list: Vec<&(String, i32)> = commands.iter().filter(|(name, _)| allowed(name, &options) && fits(name, c)).collect();
            let limit = if options.limit == 0 { list.len() } else { options.limit };
            let commands = if c == "functions" { 0 } else { limit };
            list.into_iter().take(commands).filter(|(name, _)| options.skip.contains(&(c.clone(), name.clone()))).count()
        })
        .sum::<usize>()
        + tests.iter().filter(|name| options.skip.contains(&("functions".to_string(), (*name).clone()))).count();
    emit(&Event::Hello {
        version: env!("CARGO_PKG_VERSION").into(),
        pid,
        revision,
        executable,
        commands_total: commands.len(),
        planned,
        allowed: allowed_count,
        done_before,
    });
    if options.plan {
        for (name, id) in &commands {
            let status = if allowed(name, &options) { "PLANNED" } else { "SKIPPED" };
            emit(&Event::Command(CommandRecord { context: "plan".into(), name: name.clone(), id: *id, status: status.into(), seconds: 0.0, windows: vec![], stuck: false, lost: vec![], tried: vec![], late_ms: None }));
        }
        return 0;
    }
    let documents = app.call("GetDocumentCount", &[]).ok().and_then(|v| v.i64()).unwrap_or(0);
    if documents > 0 {
        problem("SETUP", "critical", "открытые документы", format!("открыто документов: {documents}; закройте их, обход работает только на своей временной детали"));
        return 3;
    }
    let host = match &options.reference {
        Some(dir) => Host::local(dir),
        None => Host::new(options.host, options.seq_start),
    };
    let tag = if options.careful { format!("-{}", options.out_dir.rsplit('\\').next().unwrap_or_default()) } else { String::new() };
    let backup = backup_settings(&sweep_parent(&options.out_dir), &tag);
    let registry_before = settings();
    let mut sweep = Sweep {
        app: app.clone(),
        pid,
        process,
        options,
        host,
        pages_until: None,
        registry_before,
        own: BTreeSet::new(),
        context_title: String::new(),
        commands,
        view_count: 0,
        stuck_in_a_row: 0,
        no_return_in_a_row: 0,
        totals: BTreeMap::new(),
        fatal: false,
        part: None,
        part_title: String::new(),
        baseline: None,
        quick_baseline: None,
        since_full: 0,
        late_ms: 0,
        last_late: None,
        after_last: BTreeSet::new(),
        last_place: String::new(),
        place: String::new(),
    };
    sweep.late_ms = sweep.options.late_ms;
    let frame = frame_of(pid);
    let chrome_at_start = frame.map(win::frame_parts);
    let contexts = sweep.options.contexts.clone();
    STARTING.store(false, std::sync::atomic::Ordering::SeqCst);
    let mut go = true;
    // In the careful mode, where the first hang ends the walk, the short model tests go first.
    let functions_first = sweep.options.careful && contexts.iter().any(|c| c == "functions");
    if functions_first {
        go = matches!(sweep.functions(frame), Next::Go);
    }
    if go && contexts.iter().any(|c| c == "none") && !sweep.options.use_open_document {
        go = matches!(sweep.walk("none", frame, None), Next::Go);
    }
    let mut scratch = None;
    let mut opened_by_us = false;
    if sweep.options.use_open_document {
        if contexts.iter().any(|c| c == "none") {
            problem("SETUP", "info", "контекст none", "с --use-open-document контекст без документа пропущен");
        }
        match app.object("ActiveDoc", &[]) {
            Ok(model) => {
                let title = model.call("GetTitle", &[]).ok().and_then(|v| v.string()).unwrap_or_default();
                let part = Scratch { model, title, solid: true };
                if sweep.options.views {
                    sweep.views(&part, false);
                }
                scratch = Some(part);
            }
            Err(e) => problem("SETUP", "critical", "открытый документ", format!("нет активного документа: {e}")),
        }
    } else if go && (sweep.options.views || contexts.iter().any(|c| c == "part" || c == "sketch")) {
        scratch = sweep.scratch();
        opened_by_us = scratch.is_some();
    }
    if let Some(part) = scratch.as_ref() {
        sweep.part = Some(part.model.clone());
        sweep.part_title = part.title.clone();
        sweep.own.insert(part.title.clone());
        sweep.take_baseline();
    }
    if let (true, Some(part)) = (go, scratch.as_ref()) {
        let view = sweep.view_rect(&part.model).map(|(_, r)| r);
        if contexts.iter().any(|c| c == "part") {
            go = matches!(sweep.walk("part", frame, view), Next::Go);
        }
        // The part may have been replaced by a fresh one during the walk.
        let model = sweep.part.clone().unwrap_or_else(|| part.model.clone());
        if go && contexts.iter().any(|c| c == "sketch") {
            match start_sketch(&model, false) {
                Ok(()) => {
                    go = matches!(sweep.walk("sketch", frame, view), Next::Go);
                    if !sweep.fatal {
                        let _ = end_sketch(&model);
                    }
                }
                Err(e) => problem("SETUP", "medium", "эскиз", e),
            }
        }
    }
    // Assembly and drawing: empty documents, never saved, closed with the part at the end.
    let mut others: Vec<String> = Vec::new();
    if !sweep.options.use_open_document {
        for context in ["assembly", "drawing"] {
            if !go || !contexts.iter().any(|c| c == context) {
                continue;
            }
            if let Some(title) = sweep.scratch_document(context) {
                sweep.own.insert(title.clone());
                sweep.context_title = title.clone();
                others.push(title);
                // A new assembly or drawing opens its own insert page: close it first.
                std::thread::sleep(Duration::from_millis(2000));
                if let Some(f) = frame {
                    win::escape_at_focus(f);
                    std::thread::sleep(Duration::from_millis(1000));
                }
                go = matches!(sweep.walk(context, frame, None), Next::Go);
            }
        }
    }
    if go && !functions_first && !sweep.options.use_open_document && contexts.iter().any(|c| c == "functions") {
        go = matches!(sweep.functions(frame), Next::Go);
    }
    if !sweep.fatal && !sweep.process.as_ref().is_some_and(|p| p.exited()) {
        for title in others.iter().rev() {
            let _ = app.call("QuitDoc", &[Arg::S(title)]);
            std::thread::sleep(Duration::from_millis(1500));
        }
    }
    // After a crash, a hang or a stuck dialog a COM call can block for ever: leave the rest to
    // the host, which restarts SOLIDWORKS. The settings below are read from the registry, not COM.
    if let (Some(_), true, false) = (scratch, opened_by_us, sweep.fatal) {
        if !(sweep.process.as_ref().is_some_and(|p| p.exited())) {
            let _ = app.call("QuitDoc", &[Arg::S(&sweep.part_title)]);
            // SOLIDWORKS has been seen to quit (exit code 253) right after a document closes.
            std::thread::sleep(Duration::from_millis(2500));
            if sweep.process.as_ref().is_some_and(|p| p.exited()) {
                problem("CRASH_ON_CLOSE", "high", "закрытие документа", "SOLIDWORKS завершился сразу после закрытия временной детали (QuitDoc)");
            }
        }
    }
    if let (Some(f), Some(start), false) = (frame, chrome_at_start.as_ref(), sweep.fatal) {
        if !sweep.process.as_ref().is_some_and(|p| p.exited()) {
            std::thread::sleep(Duration::from_millis(1500));
            let gone = win::lost_parts(start, &win::frame_parts(f));
            if !gone.is_empty() {
                let shown: Vec<_> = gone.iter().take(8).cloned().collect();
                problem(
                    "FRAME_ELEMENT_LOST",
                    "high",
                    "главное окно после обхода",
                    format!("после обхода нет того, что было видно до него ({}): {}", gone.len(), shown.join("; ")),
                );
            }
        }
    }
    // What the walk changed goes back while SOLIDWORKS still runs, compared with the snapshot
    // taken while it ran.
    let walk_changed = changed(&sweep.registry_before, &settings());
    let mut failed = restore(&sweep.registry_before, &walk_changed, false);
    // It writes some settings again when it quits: on the user's own installation a walk that
    // reached its end closes it the ordinary way and puts those values back once more. Nothing
    // else it writes on the way out is touched.
    if go && !sweep.fatal && sweep.options.careful && !crate::control::cut() && sweep.foreign_documents() == Some(0) && !sweep.process.as_ref().is_some_and(|p| p.exited()) {
        let _ = app.call("ExitApp", &[]);
        let until = Instant::now() + Duration::from_secs(150);
        while Instant::now() < until && !sweep.process.as_ref().is_some_and(|p| p.exited()) {
            emit(&Event::Alive { starting: true });
            std::thread::sleep(Duration::from_secs(1));
        }
        if sweep.process.as_ref().is_some_and(|p| p.exited()) {
            problem("CLOSED", "info", "SOLIDWORKS", "после обхода SOLIDWORKS закрыт обычным выходом");
            // The process is gone; the last writes of the registry may follow a moment later.
            std::thread::sleep(Duration::from_secs(3));
            let again = rewritten(&walk_changed, &sweep.registry_before, &settings());
            failed = restore(&sweep.registry_before, &again, true);
        } else {
            problem("EXIT_HUNG", "high", "выход из SOLIDWORKS", "SOLIDWORKS не закрылся за 150 с после команды выхода");
        }
    }
    if !walk_changed.is_empty() {
        let shown: Vec<String> = walk_changed.iter().take(8).map(|(p, n)| format!("{p}\\{n}")).collect();
        if failed.is_empty() {
            problem(
                "SETTINGS_RESTORED",
                "info",
                "реестр SOLIDWORKS",
                format!("обход изменил значений: {}; возвращены (копия до обхода: {}): {}", walk_changed.len(), backup.as_deref().unwrap_or("не сделана"), shown.join("; ")),
            );
        } else {
            problem(
                "SETTINGS_CHANGED",
                "medium",
                "реестр SOLIDWORKS",
                format!("обход изменил значений: {}; не удалось вернуть {}: {}", walk_changed.len(), failed.len(), failed.iter().take(8).cloned().collect::<Vec<_>>().join("; ")),
            );
        }
    }
    let total = |k| sweep.totals.get(k).copied().unwrap_or(0);
    let ran: usize = sweep.totals.values().sum();
    emit(&Event::Done {
        ran,
        skipped: sweep.commands.len().saturating_sub(allowed_count),
        opened_ui: total("OPENED_UI"),
        unavailable: total("UNAVAILABLE"),
        seconds: started.elapsed().as_secs_f64(),
    });
    if go { 0 } else { 1 }
}

/// Inspect every visible window of one process, without COM: for tests and for a quick look.
pub fn inspect(pid: u32, host: bool) -> i32 {
    let mut host = Host::new(host, 0);
    let after = win::visible(pid);
    let groups = win::new_groups(&BTreeSet::new(), &after);
    let mut windows = Vec::new();
    for (top, roots) in &groups {
        let mut record = win::describe(*top, roots, None);
        record.capture = host.capture(*top, record.frame, &record.title);
        windows.push(record);
    }
    emit(&Event::Command(CommandRecord {
        context: "inspect".into(),
        name: format!("pid {pid}"),
        id: 0,
        status: if windows.is_empty() { "NO_UI" } else { "OPENED_UI" }.into(),
        seconds: 0.0,
        windows,
        stuck: false,
        lost: vec![],
        tried: vec![],
        late_ms: None,
    }));
    0
}

