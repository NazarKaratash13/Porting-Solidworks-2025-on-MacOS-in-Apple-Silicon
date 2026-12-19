//! The walk itself: every allowed command of swCommands_e in each context, what it opens, and
//! the reference pictures SOLIDWORKS renders for the picture check.

use std::collections::{BTreeMap, BTreeSet};
use std::io::Write;
use std::sync::mpsc::{self, Receiver};
use std::time::{Duration, Instant};

use sweep_core::protocol::{CommandRecord, Event, Rect, ViewRecord, WindowRecord};
use windows::core::PWSTR;
use windows::Win32::Foundation::{CloseHandle, HANDLE, WAIT_OBJECT_0};
use windows::Win32::System::Com::{CoInitializeEx, COINIT_APARTMENTTHREADED};
use windows::Win32::System::Registry::{
    RegCloseKey, RegEnumKeyExW, RegEnumValueW, RegOpenKeyExW, HKEY, HKEY_CURRENT_USER, KEY_READ,
};
use windows::Win32::System::Threading::{
    OpenProcess, QueryFullProcessImageNameW, WaitForSingleObject, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
    PROCESS_SYNCHRONIZE,
};
use windows::Win32::UI::WindowsAndMessaging::IsHungAppWindow;

use crate::com::{self, Arg, Disp};
use crate::win;

pub use crate::policy::{allowed, Options};

pub fn emit(event: &Event) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{}", serde_json::to_string(event).unwrap_or_default());
    let _ = out.flush();
}

fn problem(kind: &str, severity: &str, subject: impl Into<String>, detail: impl Into<String>) {
    emit(&Event::Problem { kind: kind.into(), severity: severity.into(), subject: subject.into(), detail: detail.into() });
}

/// The macOS side of the conversation: Capture asks it for a picture, the answer comes on stdin.
pub struct Host {
    enabled: bool,
    lines: Option<Receiver<String>>,
    seq: u32,
}

impl Host {
    pub fn new(enabled: bool) -> Host {
        let lines = enabled.then(|| {
            let (tx, rx) = mpsc::channel();
            std::thread::spawn(move || {
                let mut line = String::new();
                while std::io::stdin().read_line(&mut line).map(|n| n > 0).unwrap_or(false) {
                    if tx.send(std::mem::take(&mut line)).is_err() {
                        break;
                    }
                }
            });
            rx
        });
        Host { enabled, lines, seq: 0 }
    }

    pub fn capture(&mut self, hwnd: u64, rect: Rect, title: &str) -> Option<u32> {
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

/// Values under HKCU\Software\SolidWorks, as hashes, to see which commands change settings.
fn settings() -> BTreeMap<String, u64> {
    fn walk(key: HKEY, path: String, out: &mut BTreeMap<String, u64>, depth: u32) {
        if depth > 12 || out.len() > 200_000 {
            return;
        }
        let mut index = 0;
        loop {
            let mut name = [0u16; 512];
            let mut name_len = name.len() as u32;
            let mut data = vec![0u8; 16384];
            let mut data_len = data.len() as u32;
            let mut kind = 0u32;
            let status = unsafe {
                RegEnumValueW(key, index, Some(PWSTR(name.as_mut_ptr())), &mut name_len, None, Some(&mut kind), Some(data.as_mut_ptr()), Some(&mut data_len))
            };
            if status.0 != 0 && status.0 != 234 {
                break; // 234 = ERROR_MORE_DATA: a long value, hashed by its first 16 KiB.
            }
            let value = String::from_utf16_lossy(&name[..name_len as usize]);
            let bytes = &data[..(data_len as usize).min(data.len())];
            out.insert(format!("{path}\\{value}"), fnv(bytes) ^ kind as u64);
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
                walk(child, format!("{path}\\{child_name}"), out, depth + 1);
                unsafe {
                    let _ = RegCloseKey(child);
                }
            }
            index += 1;
        }
    }
    let mut out = BTreeMap::new();
    let mut root = HKEY::default();
    if unsafe { RegOpenKeyExW(HKEY_CURRENT_USER, windows::core::w!("Software\\SolidWorks"), None, KEY_READ, &mut root) }.0 == 0 {
        walk(root, "HKCU\\Software\\SolidWorks".into(), &mut out, 0);
        unsafe {
            let _ = RegCloseKey(root);
        }
    }
    out
}

fn fnv(bytes: &[u8]) -> u64 {
    bytes.iter().fold(0xcbf29ce484222325u64, |h, &b| (h ^ b as u64).wrapping_mul(0x100000001b3))
}

fn changed(before: &BTreeMap<String, u64>, after: &BTreeMap<String, u64>) -> Vec<String> {
    let keys: BTreeSet<&String> = before.keys().chain(after.keys()).collect();
    keys.into_iter().filter(|k| before.get(*k) != after.get(*k)).cloned().collect()
}

/// The scratch part the walk works on. It is never saved.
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
    model.object("FeatureByPositionReverse", &[Arg::I(0)])?.call("Select2", &[Arg::B(false), Arg::I(0)])?;
    let features = model.object("FeatureManager", &[])?;
    // The call a recorded macro makes for a 10 mm blind boss.
    let angle = Arg::F(0.0174533);
    let result = features.call(
        "FeatureExtrusion2",
        &[
            Arg::B(true), Arg::B(false), Arg::B(false), Arg::I(0), Arg::I(0), Arg::F(0.01), Arg::F(0.01),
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
    commands: Vec<(String, i32)>,
    view_count: u32,
    stuck_in_a_row: u32,
    totals: BTreeMap<&'static str, usize>,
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

    fn settle(&self, before: &BTreeSet<u64>, worker: &Receiver<Result<bool, String>>) -> (Option<Result<bool, String>>, BTreeSet<u64>) {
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
        let _ = before;
        (answer, last)
    }

    fn dismiss(&self, groups: &[(u64, Vec<u64>)], frame: Option<u64>) -> bool {
        for step in 0..3 {
            let mut open = false;
            for (top, roots) in groups {
                let targets: Vec<u64> = if Some(*top) == frame || !roots.contains(top) { roots.clone() } else { vec![*top] };
                for target in targets.into_iter().filter(|t| win::alive(*t)) {
                    open = true;
                    win::dismiss(target, if Some(*top) == frame { 2 } else { step });
                }
            }
            if !open {
                return true;
            }
            std::thread::sleep(Duration::from_millis(500));
        }
        groups.iter().all(|(_, roots)| roots.iter().all(|w| !win::alive(*w)))
    }

    fn one(&mut self, context: &str, name: &str, id: i32, frame: Option<u64>, view: Option<Rect>) -> Next {
        let started = Instant::now();
        let before = win::visible(self.pid);
        let worker = run_command(id);
        let (mut answer, after) = self.settle(&before, &worker);
        let groups = win::new_groups(&before, &after);
        let mut windows: Vec<WindowRecord> = Vec::new();
        for (top, roots) in &groups {
            let mut record = win::describe(*top, roots, view);
            record.capture = self.host.capture(*top, record.frame, &record.title);
            windows.push(record);
        }
        let stuck = !groups.is_empty() && !self.dismiss(&groups, frame);
        // A command that opened a PropertyManager page keeps running until cancelled.
        if !groups.is_empty() && groups.iter().any(|(top, _)| Some(*top) == frame) {
            if let Ok(app) = com::active("SldWorks.Application") {
                if answer.is_some() {
                    let _ = app.call("RunCommand", &[Arg::I(-1), Arg::S("")]);
                }
            }
        }
        if answer.is_none() {
            answer = worker.recv_timeout(Duration::from_secs(10)).ok();
        }
        let lost = self.process.as_ref().is_some_and(|p| p.exited());
        let status = if lost {
            "LOST"
        } else if answer.is_none() {
            "TIMEOUT"
        } else if !windows.is_empty() {
            "OPENED_UI"
        } else if matches!(answer, Some(Ok(true))) {
            "NO_UI"
        } else {
            "UNAVAILABLE"
        };
        *self.totals.entry(status).or_default() += 1;
        emit(&Event::Command(CommandRecord {
            context: context.into(),
            name: name.into(),
            id,
            status: status.into(),
            seconds: started.elapsed().as_secs_f64(),
            windows,
            stuck,
        }));
        if lost {
            problem("CRASH", "critical", format!("{context} / {name}"), "SOLIDWORKS завершился во время команды");
            return Next::Stop;
        }
        if status == "TIMEOUT" {
            let hung = frame.is_some_and(|f| unsafe { IsHungAppWindow(win::hwnd(f)) }.as_bool());
            problem(
                "COMMAND_HUNG",
                "high",
                format!("{context} / {name}"),
                if hung { "команда не вернулась за 14 с, главное окно не отвечает" } else { "команда не вернулась за 14 с" },
            );
            return Next::Stop;
        }
        self.stuck_in_a_row = if stuck { self.stuck_in_a_row + 1 } else { 0 };
        if self.stuck_in_a_row >= 3 {
            problem("DIALOG_STUCK", "high", format!("{context} / {name}"), "три окна подряд не закрылись по Cancel, Close и Escape; обход остановлен");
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
        let (w, h) = (rect[2] - rect[0], rect[3] - rect[1]);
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
                    Ok(()) => scratch.solid = true,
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

    fn walk(&mut self, context: &str, frame: Option<u64>, view: Option<Rect>) -> Next {
        let list: Vec<(String, i32)> = self.commands.iter().filter(|(n, _)| allowed(n, &self.options)).cloned().collect();
        let limit = if self.options.limit == 0 { list.len() } else { self.options.limit };
        for (name, id) in list.into_iter().take(limit) {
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
    unsafe {
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
    }
    let app = match com::active("SldWorks.Application") {
        Ok(app) => app,
        Err(e) => {
            problem("SETUP", "critical", "SOLIDWORKS", format!("SOLIDWORKS не запущен в этом префиксе: {e}"));
            return 3;
        }
    };
    let pid = app.call("GetProcessID", &[]).ok().and_then(|v| v.i64()).unwrap_or(0) as u32;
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
    commands.sort_by_key(|(_, id)| *id);
    let mut seen = BTreeSet::new();
    commands.retain(|(_, id)| *id > 0 && seen.insert(*id));
    let planned = commands.iter().filter(|(n, _)| allowed(n, &options)).count();
    emit(&Event::Hello {
        version: env!("CARGO_PKG_VERSION").into(),
        pid,
        revision,
        executable,
        commands_total: commands.len(),
        planned,
    });
    if options.plan {
        for (name, id) in &commands {
            let status = if allowed(name, &options) { "PLANNED" } else { "SKIPPED" };
            emit(&Event::Command(CommandRecord { context: "plan".into(), name: name.clone(), id: *id, status: status.into(), seconds: 0.0, windows: vec![], stuck: false }));
        }
        return 0;
    }
    let documents = app.call("GetDocumentCount", &[]).ok().and_then(|v| v.i64()).unwrap_or(0);
    if documents > 0 {
        problem("SETUP", "critical", "открытые документы", format!("открыто документов: {documents}; закройте их, обход работает только на своей временной детали"));
        return 3;
    }
    let host = Host::new(options.host);
    let registry_before = settings();
    let mut sweep = Sweep {
        app: app.clone(),
        pid,
        process,
        options,
        host,
        commands,
        view_count: 0,
        stuck_in_a_row: 0,
        totals: BTreeMap::new(),
    };
    let frame = frame_of(pid);
    let contexts = sweep.options.contexts.clone();
    let mut go = true;
    if contexts.iter().any(|c| c == "none") {
        go = matches!(sweep.walk("none", frame, None), Next::Go);
    }
    let mut scratch = None;
    if go && (sweep.options.views || contexts.iter().any(|c| c == "part" || c == "sketch")) {
        scratch = sweep.scratch();
    }
    if let (true, Some(part)) = (go, scratch.as_ref()) {
        let model = part.model.clone();
        let view = sweep.view_rect(&model).map(|(_, r)| r);
        if contexts.iter().any(|c| c == "part") {
            go = matches!(sweep.walk("part", frame, view), Next::Go);
        }
        if go && contexts.iter().any(|c| c == "sketch") {
            match start_sketch(&model, false) {
                Ok(()) => {
                    go = matches!(sweep.walk("sketch", frame, view), Next::Go);
                    let _ = end_sketch(&model);
                }
                Err(e) => problem("SETUP", "medium", "эскиз", e),
            }
        }
    }
    if let Some(part) = scratch {
        if !(sweep.process.as_ref().is_some_and(|p| p.exited())) {
            let _ = app.call("QuitDoc", &[Arg::S(&part.title)]);
        }
    }
    let changed = changed(&registry_before, &settings());
    if !changed.is_empty() {
        let shown: Vec<_> = changed.iter().take(12).cloned().collect();
        problem(
            "SETTINGS_CHANGED",
            "medium",
            "реестр SOLIDWORKS",
            format!("изменилось значений: {}; первые: {}", changed.len(), shown.join("; ")),
        );
    }
    let total = |k| sweep.totals.get(k).copied().unwrap_or(0);
    let ran: usize = sweep.totals.values().sum();
    emit(&Event::Done {
        ran,
        skipped: sweep.commands.len().saturating_sub(planned),
        opened_ui: total("OPENED_UI"),
        unavailable: total("UNAVAILABLE"),
        seconds: started.elapsed().as_secs_f64(),
    });
    if go { 0 } else { 1 }
}

/// Inspect every visible window of one process, without COM: for tests and for a quick look.
pub fn inspect(pid: u32, host: bool) -> i32 {
    let mut host = Host::new(host);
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
    }));
    0
}

