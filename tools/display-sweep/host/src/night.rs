//! The night run on macOS: start sw-sweep.exe in the SOLIDWORKS prefix, answer its requests for
//! screen pictures, collect the reference pictures, then run the static part and the analysis.

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::time::{Duration, Instant};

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
pub fn match_window(rect: Rect, windows: &[CocoaWindow]) -> Option<(u32, [f64; 4], f64, bool)> {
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
            // WineMac keeps a window of the same size behind the main one for every document (the
            // Dock menu): of equals take the oldest, which is the window itself.
            if error <= tolerance && best.as_ref().is_none_or(|(e, id, ..)| error < *e || (error == *e && window.id < *id)) {
                best = Some((error, window.id, window.bounds, scale));
            }
        }
    }
    if let Some((_, id, bounds, scale)) = best {
        return Some((id, bounds, scale, false));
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
        let (id, bounds, scale) = sized[0];
        return Some((id, bounds, scale, true));
    }
    None
}

/// `screencapture -l` of a sheet gives the picture of the window it hangs from. The bounds of that
/// window, when the picture is not the size of the window asked for.
fn sheet_owner(picture: (u32, u32), bounds: [f64; 4], windows: &[CocoaWindow]) -> Option<[f64; 4]> {
    let fits = |b: [f64; 4]| {
        [1.0, 2.0].iter().any(|d| {
            let (w, h) = ((b[2] - b[0]) * d, (b[3] - b[1]) * d);
            (f64::from(picture.0) - w).abs() <= 0.03 * w && (f64::from(picture.1) - h).abs() <= 0.03 * h
        })
    };
    if fits(bounds) {
        return None;
    }
    windows.iter().filter(|w| w.on_screen && fits(w.bounds)).min_by_key(|w| w.id).map(|w| w.bounds)
}

/// When WineMac shows no window of its own for a Win32 window: the smallest on-screen Cocoa
/// window that holds its rectangle (its owner, usually the SOLIDWORKS main window).
pub fn containing_window(rect: Rect, windows: &[CocoaWindow]) -> Option<(u32, [f64; 4], f64)> {
    let t = rect.map(|v| v as f64);
    windows
        .iter()
        .filter(|w| w.on_screen)
        .flat_map(|w| [1.0, 2.0].map(|s| (w, s)))
        .filter(|(w, s)| {
            let b = w.bounds.map(|v| v * s);
            let slack = 4.0 * s;
            b[0] - slack <= t[0] && b[1] - slack <= t[1] && b[2] + slack >= t[2] && b[3] + slack >= t[3]
        })
        .min_by(|(a, sa), (b, sb)| {
            let area = |w: &CocoaWindow, s: f64| (w.bounds[2] - w.bounds[0]) * (w.bounds[3] - w.bounds[1]) * s * s;
            area(a, *sa).total_cmp(&area(b, *sb)).then(a.id.cmp(&b.id))
        })
        .map(|(w, s)| (w.id, w.bounds, s))
}

#[derive(Debug, Deserialize)]
struct LauncherConfig {
    runtime_app: PathBuf,
    prefix: PathBuf,
}

pub struct Options {
    /// On an installation the user works in: SOLIDWORKS is started at most once, never restarted,
    /// nothing of Wine is stopped, and the walk ends at the first crash, hang or licence window.
    pub careful: bool,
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
    /// `--` guest arguments, --quick or --use-open-document were given (else --resume reuses the saved ones).
    pub guest_args_given: bool,
    pub resume: Option<PathBuf>,
    pub max_restarts: u32,
    /// Seconds without a word from the guest before SOLIDWORKS counts as hung.
    pub hang_seconds: u64,
    pub launcher_app: Option<PathBuf>,
    pub restart_command: Option<std::ffi::OsString>,
    /// Keep a compact picture of every distinct window and make contact sheets (shots/, sheets/).
    pub shots: bool,
    pub shots_mb: u64,
    pub keep_captures: bool,
    /// Run again the part commands that opened nothing in an earlier version without selections.
    pub retry_no_ui: bool,
    /// --redo: part commands of an earlier part of the run to run again (their result was spoiled).
    pub redo: Vec<String>,
    /// Run again the commands earlier runs found quiet (no window even with a selection).
    pub all_commands: bool,
    /// --budget-hours: the time limit, with known hangs left out as well (unless --all-commands).
    pub budget_hours: Option<f64>,
    /// The whole run folder (pictures, crops, logs) may take this much.
    pub max_gb: u64,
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

pub fn prefix_of(config: &Path) -> Result<PathBuf, String> {
    let text = fs::read_to_string(config).map_err(|e| format!("{}: {e}", config.display()))?;
    let config: LauncherConfig = serde_json::from_str(&text).map_err(|e| format!("{}: {e}", config.display()))?;
    Ok(config.prefix)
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
            self.pid = sldworks_pids().into_iter().max_by_key(|pid| self.inventory(*pid).iter().filter(|w| w.on_screen).count());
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
        // Always one window by its id (screencapture -l), never the whole screen.
        let (id, bounds, scale) = match match_window(rect, &windows) {
            Some((id, bounds, scale, by_size)) => {
                meta.by_size = by_size;
                (id, bounds, scale)
            }
            None => match containing_window(rect, &windows) {
                Some(found) => {
                    meta.containing = true;
                    found
                }
                None => {
                    meta.status = "no_cocoa_window".into();
                    meta.reason = format!("окон Cocoa на экране: {}", windows.iter().filter(|w| w.on_screen).count());
                    return meta;
                }
            },
        };
        let file = self.dir.join(format!("captures/{seq:04}.png"));
        let output = Command::new("/usr/sbin/screencapture").args(["-x", "-o", "-l", &id.to_string()]).arg(&file).output();
        meta.cocoa_id = Some(id);
        meta.cocoa_bounds = Some(bounds);
        meta.scale = Some(scale);
        match output {
            Ok(o) if o.status.success() && file.is_file() => {
                meta.status = "ok".into();
                if let Some(owner) = image::image_dimensions(&file).ok().and_then(|size| sheet_owner(size, bounds, &windows)) {
                    meta.cocoa_bounds = Some(owner);
                    meta.containing = true;
                    meta.sheet = true;
                }
                // A second picture a moment later: a control empty on the first may only not
                // have been drawn yet. Only the window that holds it (not the owner) is retaken.
                if !meta.containing || meta.sheet {
                    std::thread::sleep(Duration::from_millis(1200));
                    let _ = Command::new("/usr/sbin/screencapture").args(["-x", "-o", "-l", &id.to_string()]).arg(self.dir.join(format!("captures/{seq:04}-b.png"))).output();
                }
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

    /// A picture of the largest on-screen window of SOLIDWORKS (its main window), by its id.
    fn main_window(&mut self, file: &Path) -> bool {
        if matches!(self.permission, Some(Err(_))) {
            return false;
        }
        let Some(pid) = self.pid() else { return false };
        let windows = self.inventory(pid);
        let Some(main) = windows
            .iter()
            .filter(|w| w.on_screen)
            .max_by(|a, b| ((a.bounds[2] - a.bounds[0]) * (a.bounds[3] - a.bounds[1])).total_cmp(&((b.bounds[2] - b.bounds[0]) * (b.bounds[3] - b.bounds[1]))))
        else {
            return false;
        };
        Command::new("/usr/sbin/screencapture")
            .args(["-x", "-o", "-l", &main.id.to_string()])
            .arg(file)
            .status()
            .is_ok_and(|s| s.success())
            && file.is_file()
    }

    /// Every on-screen window of SOLIDWORKS, one picture each (a message box over a hang).
    fn all_windows(&mut self, into: &Path) {
        if matches!(self.permission, Some(Err(_))) {
            return;
        }
        let Some(pid) = self.pid() else { return };
        for window in self.inventory(pid).iter().filter(|w| w.on_screen).take(12) {
            let _ = Command::new("/usr/sbin/screencapture")
                .args(["-x", "-o", "-l", &window.id.to_string()])
                .arg(into.join(format!("window-{}.png", window.id)))
                .status();
        }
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

/// The last earlier run with the same walk (same guest arguments): a quick run is no baseline
/// for a full one.
fn previous_report(out: &Path, current: &Path) -> Option<PathBuf> {
    let args = |dir: &Path| fs::read_to_string(dir.join("night.json")).ok().and_then(|t| serde_json::from_str::<Saved>(&t).ok()).map(|s| s.guest_args);
    let mine = args(current);
    let mut runs: Vec<PathBuf> = fs::read_dir(out)
        .ok()?
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| p.join("report.json").is_file() && p != current && args(p) == mine)
        .collect();
    runs.sort();
    runs.pop().map(|p| p.join("report.json"))
}

/// Every process of this Mac: pid and the full command line (`ps -axww`).
fn processes() -> Vec<(u32, String)> {
    Command::new("/bin/ps")
        .args(["-axww", "-o", "pid=,command="])
        .output()
        .ok()
        .map(|o| {
            String::from_utf8_lossy(&o.stdout)
                .lines()
                .filter_map(|l| {
                    let l = l.trim_start();
                    let (pid, rest) = l.split_once(' ')?;
                    Some((pid.parse().ok()?, rest.trim().to_string()))
                })
                .collect()
        })
        .unwrap_or_default()
}

const ENGINE: &str = "/Contents/Resources/engine/launch.py";

/// The launcher app that started the running session: launch.py runs from inside its bundle as
/// `python -E -s -B <app>/Contents/Resources/engine/launch.py --config …` (Engine.swift).
pub fn launcher_from_command(line: &str) -> Option<PathBuf> {
    let end = line.find(ENGINE)?;
    let head = &line[..end];
    let start = head.rfind(" -B ").map(|i| i + 4).or_else(|| head.find('/'))?;
    let app = &head[start..];
    app.ends_with(".app").then(|| PathBuf::from(app))
}

/// A part of Wine or a Windows service, which Wine stops itself once the last program is gone.
fn is_service(command: &str) -> bool {
    let lower = command.to_ascii_lowercase();
    ["services", "winedevice", "plugplay", "svchost", "rpcss", "explorer", "lsass", "fnplicensingservice", "fnplicensingservice64"]
        .iter()
        .any(|n| lower.contains(&format!("\\{n}.exe")))
}

/// Pids whose folder in `lsof -Fpn` output lies inside `root`. lsof writes bytes outside ASCII
/// as \xNN unless the locale is UTF-8.
fn folders_inside(listing: &[u8], root: &Path) -> std::collections::BTreeSet<u32> {
    use std::os::unix::ffi::OsStringExt;
    let mut found = std::collections::BTreeSet::new();
    let mut pid = None;
    for line in listing.split(|b| *b == b'\n') {
        match line.split_first() {
            Some((b'p', rest)) => pid = std::str::from_utf8(rest).ok().and_then(|t| t.parse::<u32>().ok()),
            Some((b'n', rest)) => {
                let mut path = Vec::with_capacity(rest.len());
                let mut i = 0;
                while i < rest.len() {
                    let code = (rest[i..].starts_with(b"\\x")).then(|| rest.get(i + 2..i + 4)).flatten();
                    match code.and_then(|h| std::str::from_utf8(h).ok()).and_then(|h| u8::from_str_radix(h, 16).ok()) {
                        Some(byte) => {
                            path.push(byte);
                            i += 4;
                        }
                        None => {
                            path.push(rest[i]);
                            i += 1;
                        }
                    }
                }
                if PathBuf::from(std::ffi::OsString::from_vec(path)).starts_with(root) {
                    found.extend(pid);
                }
            }
            _ => {}
        }
    }
    found
}

fn signal(pids: &[u32], name: &str) {
    if !pids.is_empty() {
        let _ = Command::new("/bin/kill").arg(format!("-{name}")).args(pids.iter().map(u32::to_string)).status();
    }
}

/// How SOLIDWORKS is started again after a crash or a hang: the way the launcher starts it
/// (`open -a "<app>" --args --launch`, main.swift), or a command of the user's.
struct Restarter {
    app: Option<PathBuf>,
    command: Option<std::ffi::OsString>,
    wine_server: PathBuf,
    prefix: PathBuf,
}

impl Restarter {
    fn able(&self) -> bool {
        self.app.is_some() || self.command.is_some()
    }

    fn describe(&self) -> String {
        match (&self.command, &self.app) {
            (Some(c), _) => format!("команда {}", c.to_string_lossy()),
            (None, Some(app)) => format!("open -a \"{}\" --args --launch", app.display()),
            (None, None) => "нечем".into(),
        }
    }

    /// launch.py of this launcher only (another installed copy is left alone).
    fn engine_pids(&self) -> Vec<u32> {
        let mine = self.app.as_ref().map(|a| format!("{}{ENGINE}", a.display()));
        processes()
            .into_iter()
            .filter(|(_, c)| c.contains(ENGINE) && mine.as_ref().is_none_or(|m| c.contains(m.as_str())))
            .map(|(p, _)| p)
            .collect()
    }

    /// Wine processes that run inside this prefix, by their current folder: pid and command.
    fn inside_prefix(&self) -> Vec<(u32, String)> {
        let all: Vec<(u32, String)> = processes().into_iter().filter(|(_, c)| c.to_ascii_lowercase().contains(".exe")).collect();
        if all.is_empty() {
            return all;
        }
        let list = all.iter().map(|(p, _)| p.to_string()).collect::<Vec<_>>().join(",");
        let Ok(out) = Command::new("/usr/sbin/lsof").args(["-a", "-d", "cwd", "-Fpn", "-p", &list]).output() else { return Vec::new() };
        let root = fs::canonicalize(&self.prefix).unwrap_or_else(|_| self.prefix.clone());
        let mine = folders_inside(&out.stdout, &root);
        all.into_iter().filter(|(p, _)| mine.contains(p)).collect()
    }

    /// Stop SOLIDWORKS and everything else in the prefix. Programs go first; Wine then ends its
    /// services itself, among them the FlexNet one that writes the licence storage. Killing them
    /// all at once (`wineserver -k`) is only for what is left after that.
    fn stop_wine(&self) {
        let programs: Vec<u32> = self.inside_prefix().into_iter().filter(|(_, c)| !is_service(c)).map(|(p, _)| p).collect();
        signal(&programs, "KILL");
        for _ in 0..40 {
            if self.inside_prefix().is_empty() {
                break;
            }
            std::thread::sleep(Duration::from_secs(1));
        }
        let _ = Command::new(&self.wine_server).arg("-k").env("WINEPREFIX", &self.prefix).env_remove("WINESERVER").status();
        for _ in 0..30 {
            if !sldworks_running() {
                break;
            }
            std::thread::sleep(Duration::from_secs(1));
        }
        // launch.py ends with SOLIDWORKS; one that hangs on would keep the launcher "busy".
        for _ in 0..20 {
            if self.engine_pids().is_empty() {
                break;
            }
            std::thread::sleep(Duration::from_secs(1));
        }
        signal(&self.engine_pids(), "TERM");
        // Processes whose wineserver is gone are not reached by it (eight were found on 22.12).
        let orphans: Vec<u32> = self.inside_prefix().into_iter().map(|(p, _)| p).collect();
        signal(&orphans, "TERM");
        std::thread::sleep(Duration::from_secs(if orphans.is_empty() { 0 } else { 3 }));
    }

    fn start(&self) -> Result<(), String> {
        if let Some(command) = &self.command {
            let status = Command::new("/bin/sh").arg("-c").arg(command).status().map_err(|e| e.to_string())?;
            return if status.success() { Ok(()) } else { Err(format!("команда перезапуска завершилась с кодом {:?}", status.code())) };
        }
        let app = self.app.as_ref().ok_or("неизвестно, как запускать SOLIDWORKS")?;
        // A running launcher ignores new arguments, so it is closed first. It holds no unsaved
        // work: SOLIDWORKS itself is already stopped.
        let inside = format!("{}/Contents/MacOS/", app.display());
        let launcher = || processes().into_iter().filter(|(_, c)| c.starts_with(&inside)).map(|(p, _)| p).collect::<Vec<_>>();
        signal(&launcher(), "TERM");
        for _ in 0..10 {
            if launcher().is_empty() {
                break;
            }
            std::thread::sleep(Duration::from_secs(1));
        }
        signal(&launcher(), "KILL");
        let status = Command::new("/usr/bin/open").arg("-a").arg(app).args(["--args", "--launch"]).status().map_err(|e| e.to_string())?;
        if status.success() { Ok(()) } else { Err(format!("open -a завершился с кодом {:?}", status.code())) }
    }
}

/// Everything there is to see of a crash or a hang, taken before Wine is stopped. Answers the
/// folder, relative to the run.
fn diagnose(dir: &Path, number: usize, kind: &str, screens: &mut Screens, prefix: &Path, since: std::time::SystemTime) -> Option<String> {
    let name = format!("diag/{number:02}-{kind}");
    let into = dir.join(&name);
    fs::create_dir_all(&into).ok()?;
    let listed: String = processes()
        .iter()
        .filter(|(_, c)| [".exe", "wine", ENGINE].iter().any(|p| c.to_ascii_lowercase().contains(p)))
        .map(|(pid, c)| format!("{pid} {c}\n"))
        .collect();
    let _ = fs::write(into.join("processes.txt"), listed);
    if sldworks_running() {
        screens.pid = None;
        screens.all_windows(&into);
        if let Some(pid) = screens.pid() {
            // Where each thread stands: three seconds of the macOS sampler.
            let _ = Command::new("/usr/bin/sample").args([&pid.to_string(), "3", "-file"]).arg(into.join("sample.txt")).stdout(Stdio::null()).stderr(Stdio::null()).status();
        }
    }
    let logs = crate::home().join("Library/Logs/SOLIDWORKS-ARM64");
    crate::diag::collect_files(&into, prefix, &logs, dir, since);
    Some(name)
}

/// The SOLIDWORKS activation wizards are programs of their own: SOLIDWORKS starts swactwiz.exe
/// itself when its licence check asks for it, and a click there can move the licence.
const LICENSE_PROGRAMS: [&str; 3] = ["swactwiz", "swactwiz_s", "copyoptwiz"];

fn is_license_program(command: &str) -> bool {
    // Only the program itself, not its arguments or a text that mentions it.
    let lower = command.to_ascii_lowercase();
    let Some(end) = lower.find(".exe") else { return false };
    let path = lower[..end].split(" /").next().unwrap_or("");
    let name = path.rsplit(['\\', '/']).next().unwrap_or("");
    path.len() == end && LICENSE_PROGRAMS.contains(&name)
}

/// The version of the launcher app, which the port's changes come with: a run continued after an
/// update says from where its results are of the newer one.
fn app_version(app: &Path) -> Option<String> {
    let out = Command::new("/usr/bin/plutil")
        .args(["-extract", "CFBundleShortVersionString", "raw", "-o", "-"])
        .arg(app.join("Contents/Info.plist"))
        .output()
        .ok()
        .filter(|o| o.status.success())?;
    Some(String::from_utf8_lossy(&out.stdout).trim().to_string()).filter(|v| !v.is_empty())
}

fn license_window() -> bool {
    processes().iter().any(|(_, c)| is_license_program(c))
}

const LICENSE_NOTE: &str = "SOLIDWORKS открыл мастер активации лицензии; обход остановлен, в окне ничего не нажато, SOLIDWORKS не перезапускается. Закройте окно кнопкой «Отмена»";

fn sldworks_running() -> bool {
    !sldworks_pids().is_empty()
}

fn sldworks_pids() -> Vec<u32> {
    processes().into_iter().filter(|(_, line)| is_sldworks(line)).map(|(pid, _)| pid).collect()
}

/// Whether this command line is SOLIDWORKS itself: a Windows path to it, alone or after a Wine
/// loader. A shell or script that only mentions the name is not (a start failed on that, 24.12).
fn is_sldworks(line: &str) -> bool {
    let line = line.to_ascii_lowercase();
    let windows_path = line.get(1..3) == Some(":\\");
    let loader = line.split_whitespace().next().and_then(|p| p.rsplit('/').next()).is_some_and(|p| p.starts_with("wine"));
    (windows_path || loader) && line.contains("\\sldworks.exe")
}

/// Wait until SOLIDWORKS shows its main window, then a little longer for it to finish starting.
fn wait_for_solidworks(screens: &mut Screens, deadline: Instant) -> bool {
    let give_up = (Instant::now() + Duration::from_secs(600)).min(deadline);
    let mut big_since: Option<Instant> = None;
    while Instant::now() < give_up {
        if license_window() {
            return false;
        }
        // The licence check starts its wizard some seconds after the splash screen is up.
        if let Some(since) = big_since {
            if since.elapsed() >= Duration::from_secs(25) {
                return true;
            }
            std::thread::sleep(Duration::from_secs(1));
            continue;
        }
        screens.pid = None;
        if let Some(pid) = screens.pid() {
            let big = screens.inventory(pid).iter().any(|w| w.on_screen && w.bounds[2] - w.bounds[0] >= 600.0 && w.bounds[3] - w.bounds[1] >= 400.0);
            if big {
                // The guest itself waits until SOLIDWORKS has been calm for a while.
                big_since = Some(Instant::now());
            }
        }
        std::thread::sleep(Duration::from_secs(2));
    }
    false
}

fn read_events(dir: &Path) -> Vec<Event> {
    fs::read_to_string(dir.join("events.jsonl")).map(|t| t.lines().filter_map(protocol::parse_line).collect()).unwrap_or_default()
}

/// The run reached the end of its plan (the last guest run ended with Done and no crash).
pub fn completed(dir: &Path) -> bool {
    protocol::progress(&read_events(dir)).finished
}

fn append(dir: &Path, event: &Event) {
    if let Ok(mut file) = fs::OpenOptions::new().create(true).append(true).open(dir.join("events.jsonl")) {
        let _ = file.write_all(format!("{}\n", serde_json::to_string(event).unwrap_or_default()).as_bytes());
    }
}

#[derive(serde::Serialize, Deserialize)]
struct Saved {
    guest_args: Vec<String>,
}

/// The progress line in the terminal: done, left, speed, time left, restarts and problems.
/// Redrawn in place on a terminal; on a pipe or a log file one line every 25 commands.
pub struct Meter {
    tty: bool,
    started: Instant,
    /// Commands done before this start of display-sweep (a continued run).
    done_before: usize,
    done_now: usize,
    planned: usize,
    restarts: u32,
    problems: usize,
    opened: usize,
    current: String,
    drawn: Option<Instant>,
    last: String,
    width: usize,
    width_read: Option<Instant>,
}

/// Columns of the terminal: `stty size` reads it from /dev/tty (COLUMNS is usually not exported).
fn terminal_width() -> Option<usize> {
    let tty = fs::File::open("/dev/tty").ok()?;
    let out = Command::new("stty").arg("size").stdin(tty).stderr(Stdio::null()).output().ok()?;
    String::from_utf8_lossy(&out.stdout).split_whitespace().nth(1)?.parse().ok()
}

impl Meter {
    pub fn new(done_before: usize, restarts: u32, problems: usize) -> Meter {
        use std::io::IsTerminal;
        Meter { tty: std::io::stderr().is_terminal(), started: Instant::now(), done_before, done_now: 0, planned: 0, restarts, problems, opened: 0, current: String::new(), drawn: None, last: String::new(), width: 80, width_read: None }
    }

    pub fn line(&self) -> String {
        let done = self.done_before + self.done_now;
        let total = self.planned.max(done);
        let mut parts = vec![if total > 0 { format!("{done}/{total} {}%", done * 100 / total) } else { format!("{done}") }];
        let seconds = self.started.elapsed().as_secs_f64();
        if self.done_now > 0 && seconds >= 1.0 {
            let rate = self.done_now as f64 / seconds;
            parts.push(if rate >= 1.0 { format!("{rate:.1}/с") } else { format!("{:.0}/мин", rate * 60.0) });
            if total > done {
                let left = ((total - done) as f64 / rate) as u64;
                parts.push(format!("≈{}ч{:02}м", left / 3600, left % 3600 / 60));
            }
        }
        if self.done_now > 0 {
            parts.push(format!("окна {}%", self.opened * 100 / self.done_now));
        }
        parts.push(format!("рест {}", self.restarts));
        parts.push(format!("пробл {}", self.problems));
        if !self.current.is_empty() {
            parts.push(self.current.clone());
        }
        parts.join(" · ")
    }

    fn draw(&mut self, force: bool) {
        if self.tty {
            if !force && self.drawn.is_some_and(|t| t.elapsed() < Duration::from_secs(1)) {
                return;
            }
            if self.width_read.is_none_or(|t| t.elapsed() > Duration::from_secs(10)) {
                self.width = terminal_width().unwrap_or(80).max(20);
                self.width_read = Some(Instant::now());
            }
            // Longer than the terminal, the line would wrap and \r would only go back to its
            // last row: cut it to the width.
            let text: String = self.line().chars().take(self.width - 1).collect();
            if !force && text == self.last {
                return;
            }
            eprint!("\r\x1b[K{text}");
            let _ = std::io::stderr().flush();
            self.last = text;
            self.drawn = Some(Instant::now());
        } else if force {
            eprintln!("{}", self.line());
        }
    }

    /// A message of its own above the progress line.
    pub fn note(&mut self, text: &str) {
        if self.tty {
            eprint!("\r\x1b[K");
        }
        println!("{text}");
        let _ = std::io::stdout().flush();
        self.draw(true);
    }

    pub fn event(&mut self, event: &Event) {
        match event {
            Event::Hello { planned, done_before, .. } => {
                // Count against this plan: what it already holds plus what runs now.
                self.planned = *planned;
                self.done_before = done_before.saturating_sub(self.done_now);
                self.draw(true);
            }
            Event::Begin { context, name, .. } => {
                self.current = format!("{context} / {}", name.trim_start_matches("swCommands_"));
                self.draw(false);
            }
            Event::Command(c) if c.context != "plan" && c.context != "inspect" => {
                self.done_now += 1;
                if c.status == "OPENED_UI" {
                    self.opened += 1;
                }
                self.current.clear();
                let periodic = !self.tty && (self.done_before + self.done_now) % 25 == 0;
                self.draw(periodic);
            }
            Event::Problem { severity, .. } if severity != "info" => {
                self.problems += 1;
                self.draw(false);
            }
            Event::Restart { number, .. } => self.restarts = *number,
            _ => {}
        }
    }

    pub fn finish(&mut self) {
        if self.tty {
            eprintln!();
        } else {
            eprintln!("{}", self.line());
        }
    }
}

enum Ended {
    /// The guest ended by itself, with this exit code.
    Exited(Option<i32>),
    /// Nothing came from the guest for --hang-seconds: SOLIDWORKS or a COM call hangs.
    Silent,
    /// --max-hours ran out.
    OutOfTime,
    /// The run folder reached --max-gb.
    Full,
    /// The activation wizard of SOLIDWORKS is open: hands off.
    License,
}

fn folder_size(dir: &Path) -> u64 {
    let mut total = 0;
    if let Ok(entries) = fs::read_dir(dir) {
        for entry in entries.flatten() {
            let path = entry.path();
            total += if path.is_dir() { folder_size(&path) } else { entry.metadata().map(|m| m.len()).unwrap_or(0) };
        }
    }
    total
}

struct Env<'a> {
    wine: &'a Path,
    server: &'a Path,
    prefix: &'a Path,
    dir: &'a Path,
}

/// One start of sw-sweep.exe: from SOLIDWORKS start (or the run's start) to the end of the walk,
/// a crash or a hang.
/// What earlier runs and this one know, as the guest's skip list, order and waits.
struct Plan {
    skip: String,
    order: String,
    cached: String,
    late_ms: u64,
    command_seconds: Option<u64>,
}

fn plan(options: &Options, past: &crate::knowledge::Learner, history: &[Event], guest_args: &[std::ffi::OsString]) -> Plan {
    let done = protocol::progress(history);
    // --retry-no-ui: part commands that opened nothing before selections were tried run again.
    let mut again = std::collections::HashSet::new();
    if options.retry_no_ui {
        let mut last: std::collections::HashMap<(String, String), bool> = Default::default();
        for e in history {
            if let Event::Command(c) = e {
                let bare = matches!(c.status.as_str(), "NO_UI" | "UNAVAILABLE") && c.tried.is_empty();
                last.insert((c.context.clone(), c.name.clone()), bare);
            }
        }
        again = last.into_iter().filter(|((c, _), bare)| c == "part" && *bare).map(|(k, _)| k).collect();
    }
    let redo = |name: &str| options.redo.iter().any(|r| r.trim_start_matches("swCommands_") == name.trim_start_matches("swCommands_"));
    again.extend(done.done.iter().filter(|(c, n)| c == "part" && redo(n)).cloned());
    let mut learner = past.clone();
    learner.add_run(history);
    let known = learner.knowledge();
    let mut cached: Vec<(&(String, String), &str)> = Vec::new();
    // A walk limited by --limit or --only asks for those commands: leaving out the quiet ones would
    // silently shrink it (a --quick check ran 7 of 15 on 22.12). The tester (--stress) takes all.
    let limited = guest_args.iter().any(|a| a == "--limit" || a == "--only" || a == "--stress");
    if !options.all_commands && !limited {
        cached.extend(known.quiet.iter().filter(|k| !done.done.contains(*k)).map(|k| (k, "quiet")));
        if options.budget_hours.is_some() {
            cached.extend(known.trouble.iter().filter(|k| !done.done.contains(*k)).map(|k| (k, "trouble")));
        }
    }
    // In the careful mode one hang or crash ends the walk, so the known ones are left out.
    if !options.all_commands && guest_args.iter().any(|a| a == "--careful") {
        cached.extend(known.trouble.iter().filter(|k| !done.done.contains(*k)).map(|k| (k, "trouble")));
    }
    let mut skip: String = done.done.iter().filter(|k| !again.contains(*k)).map(|(c, n)| format!("{c}\t{n}\n")).collect();
    skip.extend(cached.iter().filter(|(k, _)| !again.contains(*k)).map(|((c, n), _)| format!("{c}\t{n}\n")));
    Plan {
        skip,
        order: crate::knowledge::order_file(&known.ranks),
        cached: cached.iter().map(|((c, n), why)| format!("{c}\t{n}\t{why}\n")).collect(),
        late_ms: known.late_ms,
        command_seconds: known.command_seconds,
    }
}

#[allow(clippy::too_many_arguments)]
fn segment(env: &Env, options: &Options, past: &crate::knowledge::Learner, guest_args: &[std::ffi::OsString], screens: &mut Screens, deadline: &Instant, executable: &mut Option<String>, meter: &mut Meter, shots: &mut Option<crate::shots::Shots>) -> Result<Ended, String> {
    let stamp = now();
    let windows_dir = format!("C:\\DisplaySweep\\{stamp}");
    let guest_dir = unix_path(env.prefix, &windows_dir).ok_or("bad prefix path")?;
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
    let history = read_events(env.dir);
    let done = protocol::progress(&history);
    let plan = plan(options, past, &history, guest_args);
    fs::write(guest_dir.join("skip.txt"), &plan.skip).map_err(|e| e.to_string())?;
    fs::write(guest_dir.join("order.txt"), &plan.order).map_err(|e| e.to_string())?;
    // Which commands this run leaves to earlier ones, for the report.
    let _ = fs::write(env.dir.join("cached.tsv"), &plan.cached);
    let mut extra: Vec<String> = vec![
        "--skip".into(),
        format!("{windows_dir}\\skip.txt"),
        "--order".into(),
        format!("{windows_dir}\\order.txt"),
        "--late-ms".into(),
        plan.late_ms.to_string(),
        "--seq-start".into(),
        done.last_seq.to_string(),
    ];
    if let (Some(seconds), false) = (plan.command_seconds, guest_args.iter().any(|a| a == "--command-seconds")) {
        extra.extend(["--command-seconds".into(), seconds.to_string()]);
    }
    if done.views {
        extra.push("--no-views".into());
    }
    // After a restart SOLIDWORKS may need a while before it answers through COM.
    extra.extend(["--wait-com".into(), if done.restarts > 0 { "300".into() } else { "30".into() }]);
    let stderr = fs::OpenOptions::new().create(true).append(true).open(env.dir.join("guest-stderr.log")).map_err(|e| e.to_string())?;
    let mut child = Command::new(env.wine)
        .arg(format!("{windows_dir}\\sw-sweep.exe"))
        .args(["--host", "--out-dir", &windows_dir])
        .args(guest_args)
        .args(&extra)
        .env_clear()
        .envs(std::env::vars_os().filter(|(k, _)| {
            let k = k.to_string_lossy();
            !["WINE", "FEX", "DYLD_", "METALSHARP", "CX_"].iter().any(|p| k.starts_with(p))
        }))
        .env("WINEPREFIX", env.prefix)
        .env("WINESERVER", env.server)
        .env("WINEDEBUG", "-all")
        .current_dir(env.prefix.join("drive_c"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::from(stderr))
        .spawn()
        .map_err(|e| format!("{}: {e}", env.wine.display()))?;
    let careful = guest_args.iter().any(|a| a == "--careful");
    let mut left_running = false;
    let mut stdin = child.stdin.take().unwrap();
    let stdout = BufReader::new(child.stdout.take().unwrap());
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        for line in stdout.lines() {
            let Ok(line) = line else { break };
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    let mut events = fs::OpenOptions::new().create(true).append(true).open(env.dir.join("events.jsonl")).map_err(|e| e.to_string())?;
    let silence = Duration::from_secs(options.hang_seconds.max(30));
    // Time the walk stands paused does not count against --max-hours.
    let marker = crate::control::root(env.prefix).join(crate::control::PAUSED);
    let mut deadline = *deadline;
    let mut ticked = Instant::now();
    let mut standing = false;
    let mut heard = Instant::now();
    let mut commands_seen = 0u32;
    let mut license_checked = Instant::now() - Duration::from_secs(2);
    let mut current = ("view".to_string(), "setup".to_string());
    let ended = loop {
        let paused = marker.exists();
        if paused != standing {
            standing = paused;
            meter.note(if paused { "Пауза" } else { "Прогон продолжается" });
        }
        if paused {
            deadline += ticked.elapsed();
        }
        ticked = Instant::now();
        if Instant::now() >= deadline {
            break Ended::OutOfTime;
        }
        if license_checked.elapsed() >= Duration::from_secs(1) {
            license_checked = Instant::now();
            if license_window() {
                break Ended::License;
            }
        }
        let line = match rx.recv_timeout(Duration::from_secs(1)) {
            Ok(line) => line,
            Err(mpsc::RecvTimeoutError::Timeout) if heard.elapsed() >= silence => break Ended::Silent,
            Err(mpsc::RecvTimeoutError::Timeout) => {
                meter.draw(false);
                continue;
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => break Ended::Exited(None),
        };
        heard = Instant::now();
        let _ = events.write_all(format!("{line}\n").as_bytes());
        let parsed = protocol::parse_line(&line);
        if let Some(event) = &parsed {
            meter.event(event);
        }
        match parsed {
            Some(Event::Capture { seq, rect, title, .. }) => {
                let meta = screens.capture(seq, rect);
                let ok = meta.status == "ok";
                let _ = fs::write(env.dir.join(format!("captures/{seq:04}.json")), serde_json::to_string_pretty(&meta).unwrap());
                let _ = stdin.write_all(protocol::ack(seq, ok).as_bytes());
                let _ = stdin.flush();
                // After the answer, so the window is not held open for it.
                if let (true, Some(shots)) = (ok, shots.as_mut()) {
                    shots.add(&env.dir.join(format!("captures/{seq:04}.png")), seq, &current.0, &current.1, &title, "window");
                }
            }
            Some(Event::Begin { context, name, .. }) => current = (context, name),
            Some(Event::Command(record)) if { commands_seen += 1; commands_seen % 50 == 0 && folder_size(env.dir) > options.max_gb * 1024 * 1024 * 1024 } => {
                let _ = record;
                break Ended::Full;
            }
            Some(Event::Command(record)) => {
                // A command that showed no window of its own: keep the main window as it looked
                // after it, so every command has a picture (stored once when nothing changed).
                if let Some(shots) = shots.as_mut() {
                    let pictured = record.windows.iter().any(|w| w.capture.is_some());
                    if !pictured && record.status != "LOST" && record.context != "plan" {
                        let file = env.dir.join("captures/main-after.png");
                        if screens.main_window(&file) {
                            shots.add(&file, 0, &record.context, &record.name, "", "main");
                        }
                        let _ = fs::remove_file(&file);
                    }
                }
                current = ("view".into(), "after".into());
            }
            Some(Event::Hello { executable: exe, .. }) => *executable = Some(exe),
            Some(Event::View(view)) => {
                if let (Some(source), Some(name)) = (unix_path(env.prefix, &view.bmp), view.bmp.rsplit('\\').next()) {
                    let _ = fs::copy(source, env.dir.join("views").join(name));
                }
            }
            _ => {}
        }
    };
    // Closing its stdin asks the guest to finish the command and put the registry settings back.
    // Not with the activation wizard open: nothing more may be done in SOLIDWORKS then.
    drop(stdin);
    let patience = match ended {
        Ended::OutOfTime | Ended::Full => 180,
        Ended::Silent if careful => 120,
        Ended::Silent => 20,
        Ended::License | Ended::Exited(_) => 0,
    };
    let until = Instant::now() + Duration::from_secs(patience);
    while patience > 0 && Instant::now() < until && !license_window() {
        match rx.recv_timeout(Duration::from_secs(1)) {
            Ok(line) => {
                let _ = events.write_all(format!("{line}\n").as_bytes());
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
    }
    drop(events);
    let ended = match ended {
        Ended::Exited(_) => {
            let code = child.wait().ok().and_then(|s| s.code());
            Ended::Exited(code)
        }
        other => {
            // In the careful mode the walker is not ended by force while it may still be putting
            // things back: it stops by itself once SOLIDWORKS answers. With the activation wizard
            // open it must do nothing more, so then it is ended.
            if careful && !matches!(other, Ended::License) && matches!(child.try_wait(), Ok(None)) {
                meter.note("sw-sweep.exe ещё ждёт ответа SOLIDWORKS; принудительно не завершаю, он остановится сам");
                left_running = true;
            } else {
                let _ = child.kill();
                let _ = child.wait();
            }
            other
        }
    };
    if !left_running {
        let _ = fs::remove_dir_all(&guest_dir);
    }
    Ok(ended)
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
    let started = Instant::now();
    let wall_start = std::time::SystemTime::now();
    let deadline = started + Duration::from_secs_f64(options.max_hours.max(0.05) * 3600.0);
    let (dir, created) = match &options.resume {
        Some(dir) => {
            if !dir.join("events.jsonl").is_file() {
                return Err(format!("{}: нет events.jsonl, это не папка прогона", dir.display()));
            }
            let created = dir.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
            (dir.clone(), created)
        }
        None => {
            let stamp = now();
            (options.out.join(&stamp), stamp)
        }
    };
    fs::create_dir_all(dir.join("captures")).map_err(|e| e.to_string())?;
    fs::create_dir_all(dir.join("views")).map_err(|e| e.to_string())?;
    // A continued run keeps the guest arguments it started with, unless new ones are given.
    let saved_path = dir.join("night.json");
    let guest_args: Vec<std::ffi::OsString> = match (&options.resume, options.guest_args_given) {
        (Some(_), false) => fs::read_to_string(&saved_path)
            .ok()
            .and_then(|t| serde_json::from_str::<Saved>(&t).ok())
            .map(|s| s.guest_args.into_iter().map(Into::into).collect())
            .unwrap_or_default(),
        _ => options.guest_args.clone(),
    };
    // A continued careful run stays careful.
    let careful = options.careful || guest_args.iter().any(|a| a == "--careful");
    let mut guest_args = guest_args;
    if careful && !guest_args.iter().any(|a| a == "--careful") {
        guest_args.push("--careful".into());
    }
    let saved = Saved { guest_args: guest_args.iter().map(|a| a.to_string_lossy().into_owned()).collect() };
    let _ = fs::write(&saved_path, serde_json::to_string_pretty(&saved).unwrap());

    let replay_host = match &options.replay_host {
        Some(path) => path.clone(),
        None => return Err("нужен --replay-host (собранный ReplayHost.swift)".into()),
    };
    let mut screens = Screens { replay_host, pid: options.host_pid, dir: dir.clone(), permission: None, taken: 0, failed: Vec::new() };
    let app = options.launcher_app.clone().or_else(|| processes().iter().find_map(|(_, c)| launcher_from_command(c))).or_else(|| {
        [PathBuf::from("/Applications/SOLIDWORKS 2025.app"), crate::home().join("Applications/SOLIDWORKS 2025.app")]
            .into_iter()
            .find(|p| p.join("Contents/MacOS").is_dir())
    });
    if let Some(version) = app.as_deref().and_then(app_version) {
        println!("Приложение: {version}");
        append(&dir, &Event::Problem { kind: "APP_VERSION".into(), severity: "info".into(), subject: version, detail: "всё, что записано дальше, получено на этой версии приложения".into() });
    }
    let mut restarter = Restarter { app, command: options.restart_command.clone(), wine_server: server.clone(), prefix: config.prefix.clone() };
    let mut notes: Vec<String> = Vec::new();
    let root = crate::control::root(&config.prefix);
    crate::control::clear(&root);
    if let Ok(program) = std::env::current_exe() {
        crate::control::write_buttons(&dir, &program, &options.config);
    }
    println!("Пауза, продолжение и остановка: файлы «Пауза», «Продолжить», «Стоп» в {}", dir.display());
    if careful {
        // Sleep would stop the walk in the middle of a command.
        let _ = Command::new("/usr/bin/caffeinate").args(["-dims", "-w", &std::process::id().to_string()]).stdout(Stdio::null()).stderr(Stdio::null()).spawn();
        if license_window() {
            return Err(LICENSE_NOTE.into());
        }
        if !sldworks_running() {
            // Started once, the way the user starts it; a running launcher is not closed for that.
            if let Some(app) = &restarter.app {
                let inside = format!("{}/Contents/MacOS/", app.display());
                if processes().iter().any(|(_, c)| c.starts_with(&inside)) {
                    return Err("лаунчер открыт, а SOLIDWORKS нет: запустите SOLIDWORKS из лаунчера или закройте лаунчер и повторите".into());
                }
            }
            println!("SOLIDWORKS не запущен, запускаю: {}", restarter.describe());
            let _ = std::io::stdout().flush();
            restarter.start()?;
            if !wait_for_solidworks(&mut screens, deadline) {
                return Err(if license_window() { LICENSE_NOTE.into() } else { "SOLIDWORKS не показал главное окно за 10 минут".into() });
            }
        }
        // Nothing is restarted or stopped from here on.
        restarter.app = None;
        restarter.command = None;
    } else if !sldworks_running() && restarter.able() && options.max_restarts > 0 {
        println!("SOLIDWORKS не запущен, запускаю: {}", restarter.describe());
        let _ = std::io::stdout().flush();
        restarter.start()?;
        if !wait_for_solidworks(&mut screens, deadline) {
            return Err(if license_window() { LICENSE_NOTE.into() } else { "SOLIDWORKS не показал главное окно за 10 минут".into() });
        }
    }

    let env = Env { wine: &wine, server: &server, prefix: &config.prefix, dir: &dir };
    // Earlier runs next to this one: the order of the walk, quiet commands, waits.
    let past = crate::knowledge::earlier_runs(dir.parent().unwrap_or(&options.out), &dir);
    {
        let mut all = past.clone();
        all.add_run(&read_events(&dir));
        let known = all.knowledge();
        let opened = known.ranks.values().filter(|r| **r == crate::knowledge::OPENED).count();
        let mut line = format!(
            "Из прошлых прогонов ({}): сначала {opened} команд, открывавших окна; без окна даже с выделением, не повторяются: {}{}; известные зависания: {} ({}).",
            all.runs,
            known.quiet.len(),
            if options.all_commands { " (--all-commands: повторяются)" } else { "" },
            known.trouble.len(),
            if options.budget_hours.is_some() && !options.all_commands { "пропускаются" } else { "в конце" },
        );
        if let (Some(hours), Some(per)) = (options.budget_hours, known.per_command) {
            line.push_str(&format!(" За {hours} ч успеет примерно {} команд (по {per:.1} с на команду с перезапусками).", (hours * 3600.0 / per) as u64));
        }
        println!("{line}");
    }
    let mut executable = None;
    let mut exit_note = None;
    let history = read_events(&dir);
    let begun = protocol::progress(&history);
    let problems = history.iter().filter(|e| matches!(e, Event::Problem { severity, .. } if severity != "info")).count();
    let mut meter = Meter::new(begun.done.len(), begun.restarts, problems);
    let mut restart_times: Vec<Instant> = Vec::new();
    let mut shots = options.shots.then(|| crate::shots::Shots::open(&dir, options.shots_mb));
    let mut setup_restarted = false;
    let mut stalled = 0u32;
    // The cap counts restarts of this invocation only: a continued run starts with a full allowance
    // (on 20.12 a resumed run began at 37 of 60 and stopped after 24).
    let mut restarts_here = 0u32;
    loop {
        let history_len = read_events(&dir).len();
        let records_before = read_events(&dir).iter().filter(|e| matches!(e, Event::Command(_))).count();
        let before = protocol::progress(&read_events(&dir));
        let ended = segment(&env, &options, &past, &guest_args, &mut screens, &deadline, &mut executable, &mut meter, &mut shots)?;
        let mut after = protocol::progress(&read_events(&dir));
        if after.stopped {
            let why = read_events(&dir).iter().rev().find_map(|e| match e {
                Event::Problem { kind, detail, .. } if kind == "STOPPED" => Some(detail.clone()),
                _ => None,
            });
            notes.push(why.unwrap_or_else(|| "обход остановлен".into()));
            break;
        }
        if after.finished {
            if let Ended::Exited(Some(code)) = ended {
                if code != 0 && code != 1 {
                    exit_note = Some(code);
                }
            }
            break;
        }
        // What stopped the walk, and on which command.
        let reason = match ended {
            Ended::OutOfTime => {
                notes.push(format!("прогон остановлен по --max-hours ({} ч)", options.max_hours));
                break;
            }
            Ended::License => {
                notes.push(LICENSE_NOTE.into());
                append(&dir, &Event::Problem { kind: "LICENSE_WINDOW".into(), severity: "critical".into(), subject: "мастер активации".into(), detail: LICENSE_NOTE.into() });
                break;
            }
            Ended::Full => {
                notes.push(format!("папка прогона заняла больше {} ГБ (--max-gb); место на диске бережётся", options.max_gb));
                break;
            }
            Ended::Silent => {
                let seconds = options.hang_seconds;
                // Only the guest fell silent: whether SOLIDWORKS itself hung is not known here, so
                // this is not a confirmed hang. A SOLIDWORKS that is gone is a crash.
                let alive = sldworks_running();
                let (kind, severity) = if alive { ("GUEST_STALLED", "medium") } else { ("CRASH", "critical") };
                let why = if alive {
                    let after = if careful { "ничего не перезапускалось и не закрывалось" } else { "перезапущен" };
                    format!("обходчик не получал ответа {seconds} с; SOLIDWORKS запущен, завис ли он сам, не проверено; {after}")
                } else {
                    format!("обходчик молчал {seconds} с, процесса SOLIDWORKS больше нет")
                };
                match after.in_flight.clone() {
                    Some((context, name, id)) => {
                        let status = if alive { "TIMEOUT" } else { "LOST" };
                        append(&dir, &Event::Command(protocol::CommandRecord { context: context.clone(), name: name.clone(), id, status: status.into(), seconds: seconds as f64, windows: vec![], stuck: false, lost: vec![], tried: vec![], late_ms: None }));
                        append(&dir, &Event::Problem { kind: kind.into(), severity: severity.into(), subject: format!("{context} / {name}"), detail: why });
                    }
                    None => append(&dir, &Event::Problem { kind: kind.into(), severity: severity.into(), subject: "вне команды".into(), detail: format!("{why} (между командами: создание детали, виды или закрытие)") }),
                }
                kind
            }
            Ended::Exited(code) => {
                // A continued run finds its own scratch part still open (the walk was stopped
                // with Ctrl+C), or SOLIDWORKS not answering: start SOLIDWORKS afresh, once.
                let setup = read_events(&dir).into_iter().skip(history_len).find_map(|e| match e {
                    Event::Problem { kind, severity, subject, detail } if kind == "SETUP" && severity == "critical" => Some((subject, detail)),
                    _ => None,
                });
                if let (Some(3), Some((subject, detail)), false, false, true) =
                    (code, setup.as_ref(), before.done.is_empty(), setup_restarted, restarter.able() && options.max_restarts > 0)
                {
                    if subject == "открытые документы" || subject == "SOLIDWORKS" {
                        setup_restarted = true;
                        meter.note(&format!("Обход не начался ({detail}); перезапускаю SOLIDWORKS ({})", restarter.describe()));
                        restarter.stop_wine();
                        if let Err(e) = restarter.start() {
                            notes.push(format!("перезапуск SOLIDWORKS не удался: {e}"));
                            break;
                        }
                        if !wait_for_solidworks(&mut screens, deadline) {
                            notes.push(if license_window() { LICENSE_NOTE.into() } else { "после перезапуска SOLIDWORKS не показал главное окно за 10 минут".into() });
                            break;
                        }
                        continue;
                    }
                }
                if code == Some(3) && after.done.len() == before.done.len() {
                    let why = setup.map(|(s, d)| format!("{s}: {d}")).unwrap_or_else(|| "см. guest-stderr.log".into());
                    notes.push(format!("sw-sweep.exe не начал обход: {why}"));
                    break;
                }
                match after.in_flight.clone() {
                    // The guest itself went away in the middle of a command: Wine or SOLIDWORKS died.
                    Some((context, name, id)) => {
                        let exit = code.map_or("нет".into(), |c| c.to_string());
                        if sldworks_running() {
                            // SOLIDWORKS still runs: the guest itself failed, not the command.
                            append(&dir, &Event::Command(protocol::CommandRecord { context: context.clone(), name: name.clone(), id, status: "TIMEOUT".into(), seconds: 0.0, windows: vec![], stuck: false, lost: vec![], tried: vec![], late_ms: None }));
                            append(&dir, &Event::Problem { kind: "GUEST_FAILED".into(), severity: "medium".into(), subject: format!("{context} / {name}"), detail: format!("sw-sweep.exe завершился во время команды (код {exit}), SOLIDWORKS при этом запущен") });
                            "GUEST_FAILED"
                        } else {
                            append(&dir, &Event::Command(protocol::CommandRecord { context: context.clone(), name: name.clone(), id, status: "LOST".into(), seconds: 0.0, windows: vec![], stuck: false, lost: vec![], tried: vec![], late_ms: None }));
                            append(&dir, &Event::Problem { kind: "CRASH".into(), severity: "critical".into(), subject: format!("{context} / {name}"), detail: format!("обходчик и SOLIDWORKS пропали во время команды (код выхода {exit})") });
                            "CRASH"
                        }
                    }
                    None if after.fatal => "CRASH",
                    None => {
                        notes.push(format!("sw-sweep.exe завершился без Done (код {}); см. guest-stderr.log", code.map_or("нет".into(), |c| c.to_string())));
                        break;
                    }
                }
            }
        };
        after = protocol::progress(&read_events(&dir));
        let last = read_events(&dir)
            .iter()
            .rev()
            .find_map(|e| match e {
                Event::Problem { kind, subject, .. } if protocol::FATAL.contains(&kind.as_str()) => Some((kind.clone(), subject.clone())),
                _ => None,
            })
            .unwrap_or((reason.into(), String::new()));
        let number = read_events(&dir).iter().filter(|e| matches!(e, Event::Problem { kind, .. } if kind == "DIAGNOSTICS")).count() + 1;
        if let Some(folder) = diagnose(&dir, number, &last.0, &mut screens, &config.prefix, wall_start) {
            let note = Event::Problem { kind: "DIAGNOSTICS".into(), severity: "info".into(), subject: last.1.clone(), detail: format!("{}: журнал, стеки и снимки окон в {folder}/", last.0) };
            append(&dir, &note);
        }
        // Progress is any new command record (a retried command counts too); the command that
        // hung is recorded and never run again. Stop only after three restarts in a row with none.
        let records = read_events(&dir).iter().filter(|e| matches!(e, Event::Command(_))).count();
        stalled = if records > records_before { 0 } else { stalled + 1 };
        if stalled >= 3 {
            notes.push(format!("три перезапуска подряд обход не продвинулся ни на одну команду ({} {}); дальше не перезапускаю", last.0, last.1));
            break;
        }
        if careful {
            notes.push(format!("{} на «{}»: осторожный режим остановил обход, ничего не перезапуская", last.0, last.1));
            break;
        }
        if options.max_restarts == 0 {
            notes.push("перезапуск выключен (--no-restart)".into());
            break;
        }
        if !restarter.able() {
            notes.push("не найдено, как перезапустить SOLIDWORKS (нет лаунчера); передайте --launcher-app или --restart-command".into());
            break;
        }
        if restarts_here >= options.max_restarts {
            notes.push(format!("достигнут предел перезапусков за этот запуск ({})", options.max_restarts));
            break;
        }
        // At most 12 restarts in any hour: more means something is broken for good, not one command.
        restart_times.retain(|t: &Instant| t.elapsed() < Duration::from_secs(3600));
        if restart_times.len() >= 12 {
            notes.push("12 перезапусков за последний час; остановлено, чтобы не крутиться впустую".into());
            break;
        }
        restart_times.push(Instant::now());
        restarts_here += 1;
        let number = after.restarts + 1;
        let restart = Event::Restart { number, reason: last.0.clone(), command: last.1.clone() };
        append(&dir, &restart);
        meter.event(&restart);
        meter.note(&format!("[{number}, в этом запуске {restarts_here}/{}] {} на «{}»: перезапускаю SOLIDWORKS ({})", options.max_restarts, last.0, last.1, restarter.describe()));
        restarter.stop_wine();
        if let Err(e) = restarter.start() {
            notes.push(format!("перезапуск SOLIDWORKS не удался: {e}"));
            break;
        }
        if !wait_for_solidworks(&mut screens, deadline) {
            notes.push(if license_window() { LICENSE_NOTE.into() } else { "после перезапуска SOLIDWORKS не показал главное окно за 10 минут".into() });
            break;
        }
        screens.permission = None;
    }

    meter.finish();
    if !notes.is_empty() {
        println!("Остановлено: {}", notes.join("; "));
    }
    let mut report = sweep_core::report::Report::new(created);
    if let Some(code) = exit_note {
        report.not_checked.push(format!("sw-sweep.exe завершился с кодом {code}; см. guest-stderr.log и events.jsonl"));
    }
    if !completed(&dir) {
        let mut why = notes.clone();
        if why.is_empty() {
            why.push("прогон прерван".into());
        }
        report.warnings.push(format!(
            "Прогон не дошёл до конца: {}. Продолжить с того же места: display-sweep night --resume \"{}\"",
            why.join("; "),
            dir.display()
        ));
    } else if !notes.is_empty() {
        report.not_checked.extend(notes.clone());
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
    if executable.is_none() {
        executable = run.events.iter().rev().find_map(|e| match e {
            Event::Hello { executable, .. } => Some(executable.clone()),
            _ => None,
        });
    }
    crate::analyze::analyze(&run, &mut report, &sweep_core::imagecmp::Options::default());
    if let Some(kept) = &shots {
        match crate::shots::sheets(&dir) {
            Ok(sheets) => {
                let list = crate::shots::load(&dir);
                let megabytes = list.iter().map(|s| s.bytes).sum::<u64>() as f64 / 1048576.0;
                report.coverage.insert(
                    "shots".into(),
                    serde_json::json!({"команд со снимком": list.len(), "разных картинок (shots/)": list.iter().filter(|s| s.new).count(),
                                       "листов по 4 (sheets/)": sheets, "МБ": format!("{megabytes:.0}"),
                                       "не сохранено из-за предела места": kept.skipped_for_space}),
                );
            }
            Err(e) => report.not_checked.push(format!("листы снимков: {e}")),
        }
    }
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
    // Full-size window pictures take most of the space: keep those a finding cites (and only
    // when the run is over), the rest lives on as compact copies in shots/.
    if options.shots && !options.keep_captures && completed(&dir) {
        let cited: std::collections::HashSet<&str> = report.findings.iter().flat_map(|f| f.evidence.iter().map(String::as_str)).collect();
        let mut freed = 0u64;
        if let Ok(entries) = fs::read_dir(dir.join("captures")) {
            for path in entries.filter_map(|e| e.ok().map(|e| e.path())) {
                let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
                if name.ends_with(".png") && !cited.contains(format!("captures/{name}").as_str()) {
                    freed += fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
                    let _ = fs::remove_file(&path);
                }
            }
        }
        if freed > 0 {
            report.not_checked.push(format!(
                "полноразмерные снимки окон без находок удалены ({:.0} МБ), их сжатые копии в shots/; оставить: --keep-captures",
                freed as f64 / 1048576.0
            ));
        }
    }
    crate::write_outputs(&dir, &report)?;
    Ok((dir, report.gate_failed))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_solidworks_itself_counts_as_running() {
        assert!(is_sldworks(r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SLDWORKS.exe"));
        assert!(is_sldworks(r"/opt/wine/bin/wine64-preloader C:\SW\sldworks.exe /r"));
        assert!(!is_sldworks(r"/bin/zsh -c ps ax | grep -i 'sldworks\.exe'"));
        assert!(!is_sldworks(r"/bin/zsh -c ls C:\SW\SLDWORKS.exe"));
        assert!(!is_sldworks(r"C:\windows\system32\services.exe"));
    }

    fn options(budget: Option<f64>, all: bool) -> Options {
        Options {
            careful: false,
            config: PathBuf::new(),
            out: PathBuf::new(),
            guest: PathBuf::new(),
            replay_host: None,
            host_pid: None,
            guest_args: vec![],
            stubs: false,
            wine_source: None,
            register: None,
            baseline: None,
            max_hours: 1.0,
            guest_args_given: false,
            resume: None,
            max_restarts: 60,
            hang_seconds: 180,
            launcher_app: None,
            restart_command: None,
            shots: false,
            shots_mb: 0,
            keep_captures: false,
            retry_no_ui: true,
            redo: Vec::new(),
            all_commands: all,
            budget_hours: budget,
            max_gb: 4,
        }
    }

    #[test]
    fn only_processes_of_this_prefix_are_stopped_and_services_last() {
        let listing = b"p10\nfcwd\nn/a/\\xd0\\xa0/copy/drive_c/windows\np11\nfcwd\nn/a/\\xd0\\xa0/copy-2/drive_c\np12\nfcwd\nn/a/other\n";
        assert_eq!(folders_inside(listing, Path::new("/a/Р/copy")).into_iter().collect::<Vec<_>>(), [10]);
        assert!(is_service("C:\\windows\\system32\\services.exe"));
        assert!(is_service("C:\\Program Files\\Common Files\\Macrovision Shared\\FlexNet Publisher\\FNPLicensingService64.exe"));
        assert!(!is_service("C:\\Program Files\\SOLIDWORKS\\SLDWORKS.exe"));
    }

    #[test]
    fn the_activation_wizard_is_recognised_by_its_program() {
        assert!(is_license_program(r"C:\Program Files\SOLIDWORKS\setup\i386\swactwiz.exe /primprod:solidworks /auto /expirycheck"));
        assert!(!is_license_program(r"C:\Program Files\SOLIDWORKS\SLDWORKS.exe"));
        assert!(!is_license_program("/usr/bin/grep swactwiz.exe"));
        assert!(!is_license_program("grep /swactwiz.exe"));
    }

    #[test]
    fn a_run_of_the_older_version_continues_with_what_earlier_runs_know() {
        // Lines as the 19.12 version (71e640c) wrote them: no late_ms.
        let old = [
            r#"{"t":"command","context":"part","name":"swCommands_Fillet","id":1,"status":"OPENED_UI","seconds":3.0,"windows":[],"stuck":false}"#,
            r#"{"t":"command","context":"part","name":"swCommands_Rebuild","id":2,"status":"NO_UI","seconds":1.0,"windows":[],"stuck":false}"#,
            r#"{"t":"problem","kind":"COMMAND_HUNG","severity":"high","subject":"part / swCommands_Measure","detail":""}"#,
        ];
        let history: Vec<Event> = old.iter().filter_map(|l| protocol::parse_line(l)).collect();
        assert_eq!(history.len(), 3);
        let mut past = crate::knowledge::Learner::default();
        let earlier: Vec<Event> = [
            r#"{"t":"command","context":"part","name":"swCommands_ZoomIn","id":3,"status":"NO_UI","seconds":1.0,"windows":[],"stuck":false,"tried":["face","edge"]}"#,
            r#"{"t":"command","context":"part","name":"swCommands_Shell","id":4,"status":"OPENED_UI","seconds":2.0,"windows":[],"stuck":false}"#,
            r#"{"t":"problem","kind":"COMMAND_HUNG","severity":"high","subject":"part / swCommands_Loft","detail":""}"#,
        ]
        .iter()
        .filter_map(|l| protocol::parse_line(l))
        .collect();
        past.add_run(&earlier);
        let plan = plan(&options(None, false), &past, &history, &[]);
        // Done in this run: skipped; Rebuild opened nothing without a selection: run again.
        assert!(plan.skip.contains("part\tswCommands_Fillet\n") && !plan.skip.contains("swCommands_Rebuild"));
        // Quiet in an earlier run, even with selections: not run again, and listed for the report.
        assert!(plan.skip.contains("part\tswCommands_ZoomIn\n") && plan.cached.contains("swCommands_ZoomIn\tquiet"));
        // Opened a window before: first; a known hang: last, but still run.
        assert!(plan.order.contains("part\tswCommands_Shell\t0\n") && plan.order.contains("part\tswCommands_Loft\t4\n"));
        assert!(!plan.skip.contains("swCommands_Loft"));
        assert_eq!(plan.late_ms, 1000);
        // --budget-hours leaves known hangs out; --all-commands runs everything again.
        // A limited walk runs what it asks for: only what this run already did is skipped.
        let quick = super::plan(&options(None, false), &past, &history, &["--limit".into(), "15".into()]);
        assert!(quick.skip.contains("part\tswCommands_Fillet\n") && !quick.skip.contains("swCommands_ZoomIn") && quick.cached.is_empty());
        assert!(plan_skips(&options(Some(4.0), false), &past, &history, "swCommands_Loft"));
        assert!(!plan_skips(&options(None, true), &past, &history, "swCommands_ZoomIn"));
        // --redo: a command this run did is run again.
        let again = Options { redo: vec!["Fillet".into()], ..options(None, false) };
        assert!(!plan_skips(&again, &past, &history, "swCommands_Fillet"));
    }

    fn plan_skips(o: &Options, past: &crate::knowledge::Learner, history: &[Event], name: &str) -> bool {
        plan(o, past, history, &[]).skip.contains(name)
    }

    fn w(id: u32, bounds: [f64; 4]) -> CocoaWindow {
        CocoaWindow { id, bounds, on_screen: true }
    }

    #[test]
    fn document_stand_ins_and_sheets_are_not_mistaken() {
        // The Mac run of 22.12: two stand-in windows with the main window's bounds, listed first.
        let main = [0.0, 39.0, 1800.0, 1120.0];
        let windows = [w(64867, main), w(64895, main), w(64753, main), w(64900, [721.0, 524.0, 1078.0, 632.0])];
        assert_eq!(match_window([0, 39, 1800, 1120], &windows).map(|m| m.0), Some(64753));
        // A sheet's picture is the whole main window.
        assert_eq!(super::sheet_owner((3600, 2162), windows[3].bounds, &windows), Some(main));
        assert_eq!(super::sheet_owner((714, 216), windows[3].bounds, &windows), None);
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
    fn the_launcher_is_found_from_the_session_command_line() {
        let line = "/Applications/SOLIDWORKS 2025.app/Contents/Resources/python/bin/python3.11 -E -s -B /Applications/SOLIDWORKS 2025.app/Contents/Resources/engine/launch.py --config /Users/n/Library/Application Support/SOLIDWORKS ARM64/session.json --graphics fast";
        assert_eq!(launcher_from_command(line), Some(PathBuf::from("/Applications/SOLIDWORKS 2025.app")));
        let homebrew = "/opt/homebrew/bin/python3 -E -s -B /Users/n/Проекты/SOLIDWORKS 2025.app/Contents/Resources/engine/launch.py --config x";
        assert_eq!(launcher_from_command(homebrew), Some(PathBuf::from("/Users/n/Проекты/SOLIDWORKS 2025.app")));
        assert_eq!(launcher_from_command("/usr/bin/python3 other.py"), None);
    }

    #[test]
    fn the_progress_line_counts_done_left_and_speed() {
        let mut meter = Meter::new(100, 2, 5);
        meter.tty = false;
        meter.planned = 400;
        meter.started = Instant::now() - Duration::from_secs(60);
        meter.done_now = 30;
        let line = meter.line();
        assert_eq!(line, "130/400 32% · 30/мин · ≈0ч09м · окна 0% · рест 2 · пробл 5");
    }

    #[test]
    fn a_window_without_its_own_cocoa_window_is_taken_from_its_owner() {
        let windows = [w(1, [0.0, 25.0, 1440.0, 900.0]), w(2, [400.0, 300.0, 700.0, 500.0])];
        assert_eq!(containing_window([450, 320, 650, 480], &windows).map(|m| m.0), Some(2));
        assert_eq!(containing_window([100, 100, 300, 200], &windows).map(|m| m.0), Some(1));
        assert_eq!(containing_window([3000, 100, 3300, 200], &windows), None);
    }

    #[test]
    fn windows_paths_map_into_the_prefix() {
        let prefix = Path::new("/p");
        assert_eq!(unix_path(prefix, "C:\\DisplaySweep\\x\\a.bmp"), Some(PathBuf::from("/p/drive_c/DisplaySweep/x/a.bmp")));
        assert_eq!(unix_path(prefix, "Z:\\Users\\a"), Some(PathBuf::from("/p/dosdevices/z:/Users/a")));
        assert_eq!(unix_path(prefix, "relative"), None);
    }
}
