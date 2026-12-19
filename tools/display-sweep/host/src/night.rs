//! The night run on macOS: start sw-sweep.exe in the SOLIDWORKS prefix, answer its requests for
//! screen pictures, collect the reference pictures, then run the static part and the analysis.

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

use serde::Deserialize;
use sweep_core::protocol::{self, Event, Rect};

use crate::analyze::CaptureMeta;

#[derive(Debug, Clone, Deserialize)]
pub struct CocoaWindow {
    pub id: u32,
    pub bounds: [f64; 4],
    #[serde(default)]
    pub on_screen: bool,
}

#[derive(Deserialize)]
struct Inventory {
    #[serde(default)]
    windows: Vec<CocoaWindow>,
}

/// The Cocoa window WineMac made for a Win32 window. Win32 pixels are Cocoa points, or twice
/// that in Retina mode; displays other than the main one may shift the origin, so a unique
/// window of the right size is accepted too.
pub fn match_window(rect: Rect, windows: &[CocoaWindow]) -> Option<(u32, [f64; 4], f64)> {
    let mut best: Option<(f64, u32, [f64; 4], f64)> = None;
    let target = rect.map(|v| v as f64);
    let (tw, th) = (target[2] - target[0], target[3] - target[1]);
    if tw <= 0.0 || th <= 0.0 {
        return None;
    }
    for window in windows.iter().filter(|w| w.on_screen) {
        for scale in [1.0, 2.0] {
            let b = window.bounds.map(|v| v * scale);
            let error = (0..4).map(|i| (b[i] - target[i]).abs()).fold(0.0, f64::max);
            let tolerance = 4.0 * scale + 0.01 * tw.max(th);
            if error <= tolerance && best.as_ref().is_none_or(|(e, ..)| error < *e) {
                best = Some((error, window.id, window.bounds, scale));
            }
        }
    }
    if let Some((_, id, bounds, scale)) = best {
        return Some((id, bounds, scale));
    }
    let sized: Vec<(u32, [f64; 4], f64)> = windows
        .iter()
        .filter(|w| w.on_screen)
        .flat_map(|w| [1.0, 2.0].map(|s| (w, s)))
        .filter(|(w, s)| {
            let (bw, bh) = ((w.bounds[2] - w.bounds[0]) * s, (w.bounds[3] - w.bounds[1]) * s);
            (bw - tw).abs() <= 2.0 * s && (bh - th).abs() <= 2.0 * s
        })
        .map(|(w, s)| (w.id, w.bounds, s))
        .collect();
    if sized.len() == 1 {
        return Some(sized[0]);
    }
    None
}

#[derive(Debug, Deserialize)]
struct LauncherConfig {
    runtime_app: PathBuf,
    prefix: PathBuf,
}

pub struct Options {
    pub config: PathBuf,
    pub out: PathBuf,
    pub guest: PathBuf,
    pub replay_host: Option<PathBuf>,
    pub host_pid: Option<u32>,
    pub guest_args: Vec<std::ffi::OsString>,
    pub stubs: bool,
    pub wine_source: Option<PathBuf>,
    pub register: Option<PathBuf>,
    pub baseline: Option<PathBuf>,
    pub max_hours: f64,
}

fn now() -> String {
    Command::new("date")
        .arg("+%Y-%m-%d-%H%M%S")
        .output()
        .ok()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "run".into())
}

/// C:\a\b → <prefix>/drive_c/a/b, other letters through dosdevices.
pub fn unix_path(prefix: &Path, windows: &str) -> Option<PathBuf> {
    let (drive, rest) = windows.split_once(':')?;
    if drive.len() != 1 {
        return None;
    }
    let letter = drive.to_ascii_lowercase();
    let root = if letter == "c" { prefix.join("drive_c") } else { prefix.join(format!("dosdevices/{letter}:")) };
    Some(rest.split('\\').filter(|p| !p.is_empty()).fold(root, |acc, part| acc.join(part)))
}

struct Screens {
    replay_host: PathBuf,
    pid: Option<u32>,
    dir: PathBuf,
    /// Whether macOS lets this process take pictures of windows: checked once, before the first.
    permission: Option<Result<(), String>>,
    taken: u32,
    failed: Vec<String>,
}

impl Screens {
    fn inventory(&self, pid: u32) -> Vec<CocoaWindow> {
        Command::new(&self.replay_host)
            .args(["inspect", &pid.to_string()])
            .output()
            .ok()
            .filter(|o| o.status.success())
            .and_then(|o| serde_json::from_slice::<Inventory>(&o.stdout).ok())
            .map(|i| i.windows)
            .unwrap_or_default()
    }

    /// The macOS process that owns the SOLIDWORKS windows.
    fn pid(&mut self) -> Option<u32> {
        if self.pid.is_none() {
            let out = Command::new("/usr/bin/pgrep").args(["-i", "-f", "sldworks\\.exe"]).output().ok()?;
            let candidates: Vec<u32> = String::from_utf8_lossy(&out.stdout).lines().filter_map(|l| l.trim().parse().ok()).collect();
            self.pid = candidates.into_iter().max_by_key(|pid| self.inventory(*pid).iter().filter(|w| w.on_screen).count());
        }
        self.pid
    }

    fn capture(&mut self, seq: u32, rect: Rect) -> CaptureMeta {
        let mut meta = CaptureMeta { seq, status: "failed".into(), ..Default::default() };
        let Some(pid) = self.pid() else {
            meta.reason = "не найден процесс macOS с окнами SOLIDWORKS".into();
            return meta;
        };
        if self.permission.is_none() {
            self.permission = Some(self.preflight(pid));
        }
        if let Some(Err(reason)) = &self.permission {
            meta.reason = reason.clone();
            self.failed.push(reason.clone());
            return meta;
        }
        // Give WineMac a moment to publish the frame of a window that just opened.
        std::thread::sleep(Duration::from_millis(350));
        let windows = self.inventory(pid);
        let Some((id, bounds, scale)) = match_window(rect, &windows) else {
            meta.status = "no_cocoa_window".into();
            meta.reason = format!("окон Cocoa на экране: {}", windows.iter().filter(|w| w.on_screen).count());
            return meta;
        };
        let file = self.dir.join(format!("captures/{seq:04}.png"));
        let output = Command::new("/usr/sbin/screencapture").args(["-x", "-o", "-l", &id.to_string()]).arg(&file).output();
        meta.cocoa_id = Some(id);
        meta.cocoa_bounds = Some(bounds);
        meta.scale = Some(scale);
        match output {
            Ok(o) if o.status.success() && file.is_file() => {
                meta.status = "ok".into();
                self.taken += 1;
            }
            Ok(o) => {
                let said = String::from_utf8_lossy(&o.stderr).trim().to_string();
                meta.reason = format!("screencapture окна {id}: {}", if said.is_empty() { "снимок не сохранён".into() } else { said });
                self.failed.push(meta.reason.clone());
            }
            Err(e) => {
                meta.reason = format!("screencapture не запустился: {e}");
                self.failed.push(meta.reason.clone());
            }
        }
        meta
    }

    /// ReplayHost asks macOS (CGPreflightScreenCaptureAccess) whether this process may record
    /// the screen; without that permission every window picture fails the same way.
    fn preflight(&self, pid: u32) -> Result<(), String> {
        let probe = self.dir.join("captures/preflight.png");
        let output = Command::new(&self.replay_host).args(["capture", &pid.to_string()]).arg(&probe).output();
        let _ = fs::remove_file(&probe);
        match output {
            Ok(o) if o.status.code() == Some(4) => Err(
                "нет разрешения «Запись экрана»: Системные настройки → Конфиденциальность и безопасность → \
                 Запись экрана и системного звука → включить Терминал (или приложение, из которого запущен \
                 display-sweep), затем закрыть и снова открыть Терминал"
                    .into(),
            ),
            // Other answers (main window hidden, minimised) do not tell about the permission.
            _ => Ok(()),
        }
    }
}

fn previous_report(out: &Path, current: &Path) -> Option<PathBuf> {
    let mut runs: Vec<PathBuf> = fs::read_dir(out).ok()?.filter_map(|e| e.ok().map(|e| e.path())).filter(|p| p.join("report.json").is_file() && p != current).collect();
    runs.sort();
    runs.pop().map(|p| p.join("report.json"))
}

pub fn run(options: Options) -> Result<(PathBuf, bool), String> {
    let config: LauncherConfig = serde_json::from_str(
        &fs::read_to_string(&options.config).map_err(|e| format!("{}: {e}", options.config.display()))?,
    )
    .map_err(|e| format!("{}: {e}", options.config.display()))?;
    let contents = config.runtime_app.join("Contents");
    let (wine, server) = (contents.join("MacOS/wine"), contents.join("MacOS/wineserver"));
    if !wine.is_file() {
        return Err(format!("нет {}", wine.display()));
    }
    let stamp = now();
    let dir = options.out.join(&stamp);
    fs::create_dir_all(dir.join("captures")).map_err(|e| e.to_string())?;
    fs::create_dir_all(dir.join("views")).map_err(|e| e.to_string())?;
    // The guest and its pictures live in a folder of their own inside the prefix, removed afterwards.
    let windows_dir = format!("C:\\DisplaySweep\\{stamp}");
    let guest_dir = unix_path(&config.prefix, &windows_dir).ok_or("bad prefix path")?;
    fs::create_dir_all(&guest_dir).map_err(|e| e.to_string())?;
    fs::copy(&options.guest, guest_dir.join("sw-sweep.exe")).map_err(|e| format!("{}: {e}", options.guest.display()))?;
    // Runtime DLLs the toolchain may have left beside the exe (libunwind.dll of LLVM-MinGW).
    if let Some(Ok(entries)) = options.guest.parent().map(fs::read_dir) {
        for path in entries.filter_map(|e| e.ok().map(|e| e.path())) {
            if path.extension().is_some_and(|x| x.eq_ignore_ascii_case("dll")) {
                let _ = fs::copy(&path, guest_dir.join(path.file_name().unwrap()));
            }
        }
    }

    let replay_host = match &options.replay_host {
        Some(path) => path.clone(),
        None => return Err("нужен --replay-host (собранный ReplayHost.swift)".into()),
    };
    let mut screens = Screens { replay_host, pid: options.host_pid, dir: dir.clone(), permission: None, taken: 0, failed: Vec::new() };

    let mut command = Command::new(&wine);
    command
        .arg(format!("{windows_dir}\\sw-sweep.exe"))
        .args(["--host", "--out-dir", &windows_dir])
        .args(&options.guest_args)
        .env_clear()
        .envs(std::env::vars_os().filter(|(k, _)| {
            let k = k.to_string_lossy();
            !["WINE", "FEX", "DYLD_", "METALSHARP", "CX_"].iter().any(|p| k.starts_with(p))
        }))
        .env("WINEPREFIX", &config.prefix)
        .env("WINESERVER", &server)
        .env("WINEDEBUG", "-all")
        .current_dir(config.prefix.join("drive_c"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(fs::File::create(dir.join("guest-stderr.log")).map_err(|e| e.to_string())?));
    let mut child = command.spawn().map_err(|e| format!("{}: {e}", wine.display()))?;
    let finished = Arc::new(AtomicBool::new(false));
    {
        let finished = finished.clone();
        let pid = child.id();
        let limit = Duration::from_secs_f64(options.max_hours.max(0.05) * 3600.0);
        std::thread::spawn(move || {
            std::thread::sleep(limit);
            if !finished.load(Ordering::SeqCst) {
                let _ = Command::new("/bin/kill").arg(pid.to_string()).status();
            }
        });
    }
    let mut stdin = child.stdin.take().unwrap();
    let stdout = BufReader::new(child.stdout.take().unwrap());
    let mut events = fs::File::create(dir.join("events.jsonl")).map_err(|e| e.to_string())?;
    let mut executable = None;
    for line in stdout.lines() {
        let Ok(line) = line else { break };
        let _ = writeln!(events, "{line}");
        match protocol::parse_line(&line) {
            Some(Event::Capture { seq, rect, .. }) => {
                let meta = screens.capture(seq, rect);
                let ok = meta.status == "ok";
                let _ = fs::write(dir.join(format!("captures/{seq:04}.json")), serde_json::to_string_pretty(&meta).unwrap());
                let _ = stdin.write_all(protocol::ack(seq, ok).as_bytes());
                let _ = stdin.flush();
            }
            Some(Event::Hello { executable: exe, .. }) => executable = Some(exe),
            Some(Event::View(view)) => {
                if let (Some(source), Some(name)) = (unix_path(&config.prefix, &view.bmp), view.bmp.rsplit('\\').next()) {
                    let _ = fs::copy(source, dir.join("views").join(name));
                }
            }
            _ => {}
        }
    }
    drop(stdin);
    let status = child.wait().map_err(|e| e.to_string())?;
    finished.store(true, Ordering::SeqCst);
    let _ = fs::remove_dir_all(&guest_dir);

    let created = stamp.clone();
    let mut report = sweep_core::report::Report::new(created);
    if !status.success() && status.code() != Some(1) {
        report.not_checked.push(format!("sw-sweep.exe завершился с кодом {:?}; см. guest-stderr.log и events.jsonl", status.code()));
    }
    if !screens.failed.is_empty() {
        let mut reasons = screens.failed.clone();
        reasons.sort();
        reasons.dedup();
        report.warnings.push(format!(
            "Снимков экрана получено {} из {}; без них окна и виды не сверены с экраном. Причина: {}",
            screens.taken,
            screens.taken as usize + screens.failed.len(),
            reasons.into_iter().take(3).collect::<Vec<_>>().join(" | ")
        ));
    }
    let run = crate::analyze::Run::load(&dir).map_err(|e| e.to_string())?;
    crate::analyze::analyze(&run, &mut report, &sweep_core::imagecmp::Options::default());
    if options.stubs {
        let program = executable
            .as_deref()
            .and_then(|exe| unix_path(&config.prefix, exe))
            .and_then(|p| p.parent().map(Path::to_path_buf));
        match program {
            Some(program) => {
                let wine_dirs = ["aarch64-windows", "x86_64-windows"]
                    .iter()
                    .map(|d| contents.join("lib/wine").join(d))
                    .filter(|p| p.is_dir())
                    .collect();
                let inputs = crate::stubs::Inputs {
                    solidworks: program,
                    native: Some(config.prefix.join("drive_c/windows/system32")),
                    wine: wine_dirs,
                    wine_source: options.wine_source.clone(),
                    register: options.register.clone(),
                };
                if let Err(e) = crate::stubs::run(&inputs, &mut report) {
                    report.not_checked.push(format!("сверка с заглушками Wine: {e}"));
                }
            }
            None => report.not_checked.push("сверка с заглушками Wine: путь к SLDWORKS.exe неизвестен (обход не начался)".into()),
        }
    }
    report.not_checked.push("цвет, сдвиг на пару пикселей и вид элементов: это видно только глазами".into());
    report.not_checked.push("пороги сравнения картинок подобраны на синтетических картинках, не на SOLIDWORKS".into());
    let baseline_path = options.baseline.clone().or_else(|| previous_report(&options.out, &dir));
    let baseline = baseline_path
        .as_ref()
        .and_then(|p| fs::read_to_string(p).ok())
        .and_then(|t| serde_json::from_str(&t).ok());
    report.finish(baseline.as_ref());
    crate::write_outputs(&dir, &report)?;
    Ok((dir, report.gate_failed))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn w(id: u32, bounds: [f64; 4]) -> CocoaWindow {
        CocoaWindow { id, bounds, on_screen: true }
    }

    #[test]
    fn win32_rectangles_find_their_cocoa_windows() {
        let windows = [w(1, [0.0, 25.0, 1440.0, 900.0]), w(2, [400.0, 300.0, 700.0, 500.0]), w(3, [10.0, 10.0, 60.0, 30.0])];
        assert_eq!(match_window([400, 300, 700, 500], &windows).map(|m| (m.0, m.2)), Some((2, 1.0)));
        assert_eq!(match_window([800, 600, 1400, 1000], &windows).map(|m| (m.0, m.2)), Some((2, 2.0)));
        // Another display: same size somewhere else.
        assert_eq!(match_window([2400, 300, 2700, 500], &windows).map(|m| m.0), Some(2));
        assert_eq!(match_window([5, 5, 9, 9], &windows), None);
    }

    #[test]
    fn windows_paths_map_into_the_prefix() {
        let prefix = Path::new("/p");
        assert_eq!(unix_path(prefix, "C:\\DisplaySweep\\x\\a.bmp"), Some(PathBuf::from("/p/drive_c/DisplaySweep/x/a.bmp")));
        assert_eq!(unix_path(prefix, "Z:\\Users\\a"), Some(PathBuf::from("/p/dosdevices/z:/Users/a")));
        assert_eq!(unix_path(prefix, "relative"), None);
    }
}
