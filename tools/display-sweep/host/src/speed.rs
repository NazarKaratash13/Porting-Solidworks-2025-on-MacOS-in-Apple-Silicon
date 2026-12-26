//! `display-sweep speed`: how long SOLIDWORKS takes to start and to open parts, assemblies and
//! drawings in the port, and where that time goes.
//!
//! Each launch starts SOLIDWORKS the way the launcher button does (`open -a APP --args --launch`),
//! times it to the COM answer and to StartupProcessCompleted, opens every file read-only twice
//! (first time in the session, then again), and closes SOLIDWORKS. A process watcher (`ps` every
//! 0.1 s) shows what ran before SOLIDWORKS itself: the launcher, launch.py, `wine reg`, Wine
//! services. A last, separate launch is sampled (`sample`, `vmmap`) and sorted by profile.rs;
//! sampling slows the process, so its times are not used.
//!
//! Output: SUMMARY.md (one page to send) and speed.json beside the sample files.

use std::collections::HashMap;
use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::Value;

use crate::night::{self, LauncherConfig};
use crate::profile::{self, Memory, Profile};

pub struct Options {
    pub config: PathBuf,
    pub app: Option<PathBuf>,
    pub files: Vec<PathBuf>,
    pub launches: u32,
    pub opens: u32,
    pub profile: bool,
    pub out: PathBuf,
    pub guest: PathBuf,
    /// Start SOLIDWORKS with this shell command instead of the launcher button (a laboratory
    /// script such as try-speed-fixes.sh); it may run until SOLIDWORKS ends.
    pub launch_command: Option<std::ffi::OsString>,
}

#[derive(Debug, Clone, Serialize)]
struct Seen {
    pid: u32,
    kind: &'static str,
    first: f64,
    last: f64,
    command: String,
}

/// What a process of this Mac is, for the timeline of one launch; None for everything else.
fn kind_of(command: &str, app_inside: &str) -> Option<&'static str> {
    let lower = command.to_ascii_lowercase();
    if lower.contains("sw-sweep.exe") {
        None
    } else if lower.contains("sldworks.exe") {
        Some("solidworks")
    } else if command.contains(night::ENGINE) || command.contains("launch.py --config") {
        Some("launch.py")
    } else if command.starts_with(app_inside) {
        Some("launcher")
    } else if lower.ends_with("/wineserver") || lower.contains("/wineserver ") {
        Some("wineserver")
    } else if lower.contains("reg.exe") {
        Some("reg")
    } else if lower.starts_with("/usr/bin/codesign") || lower.starts_with("/usr/bin/lipo") {
        Some("codesign")
    } else if lower.contains("c:\\windows\\") || lower.contains("\\windows\\system32") {
        Some("wine-service")
    } else if lower.contains("/contents/macos/wine") {
        Some("wine")
    } else {
        None
    }
}

struct Watcher {
    seen: Arc<Mutex<HashMap<u32, Seen>>>,
    stop: Arc<AtomicBool>,
    handle: Option<JoinHandle<()>>,
}

impl Watcher {
    fn start(t0: Instant, app_inside: String) -> Watcher {
        let seen: Arc<Mutex<HashMap<u32, Seen>>> = Arc::default();
        let stop = Arc::new(AtomicBool::new(false));
        let (s, f) = (seen.clone(), stop.clone());
        let handle = std::thread::spawn(move || {
            while !f.load(Ordering::SeqCst) {
                let at = t0.elapsed().as_secs_f64();
                for (pid, command) in night::processes() {
                    let Some(kind) = kind_of(&command, &app_inside) else { continue };
                    let mut map = s.lock().unwrap();
                    let entry = map.entry(pid).or_insert_with(|| Seen {
                        pid,
                        kind,
                        first: at,
                        last: at,
                        command: command.chars().take(160).collect(),
                    });
                    entry.last = at;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        });
        Watcher { seen, stop, handle: Some(handle) }
    }

    fn first(&self, kind: &str) -> Option<(u32, f64)> {
        self.seen.lock().unwrap().values().filter(|s| s.kind == kind).map(|s| (s.pid, s.first)).min_by(|a, b| a.1.total_cmp(&b.1))
    }

    fn alive(&self, kind: &str, now: f64) -> bool {
        self.seen.lock().unwrap().values().any(|s| s.kind == kind && now - s.last < 0.5)
    }

    fn finish(mut self) -> Vec<Seen> {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(h) = self.handle.take() {
            let _ = h.join();
        }
        let mut all: Vec<Seen> = self.seen.lock().unwrap().values().cloned().collect();
        all.sort_by(|a, b| a.first.total_cmp(&b.first));
        all
    }
}

/// CPU seconds a process has used so far (`ps -o time=`: [[H:]M:]S.ss).
fn cpu_seconds(pid: u32) -> Option<f64> {
    let out = Command::new("/bin/ps").args(["-o", "time=", "-p", &pid.to_string()]).output().ok()?;
    let text = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if text.is_empty() {
        return None;
    }
    text.split(':').try_fold(0.0, |acc, part| part.trim().parse::<f64>().ok().map(|v| acc * 60.0 + v))
}

/// Sample a process in chunks of at most 10 s until `stop`, or until `seconds` are covered.
struct Sampler {
    stop: Arc<AtomicBool>,
    handle: JoinHandle<Vec<PathBuf>>,
}

impl Sampler {
    fn start(pid: u32, dir: &Path, label: &str, seconds: f64) -> Sampler {
        let stop = Arc::new(AtomicBool::new(false));
        let (flag, dir, label) = (stop.clone(), dir.to_path_buf(), label.to_string());
        let handle = std::thread::spawn(move || {
            let mut files = Vec::new();
            let mut covered = 0.0;
            let mut chunk = 0;
            while !flag.load(Ordering::SeqCst) && covered < seconds {
                let length = (seconds - covered).clamp(1.0, 10.0).ceil();
                let file = dir.join(format!("{label}-{chunk}.txt"));
                let ok = Command::new("/usr/bin/sample")
                    .args([&pid.to_string(), &format!("{length}"), "1", "-mayDie", "-file"])
                    .arg(&file)
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status()
                    .is_ok_and(|s| s.success());
                if !ok || !file.is_file() {
                    break;
                }
                files.push(file);
                covered += length;
                chunk += 1;
            }
            files
        });
        Sampler { stop, handle }
    }

    fn finish(self) -> Vec<PathBuf> {
        self.stop.store(true, Ordering::SeqCst);
        self.handle.join().unwrap_or_default()
    }
}

/// /Users/me/Parts/a.SLDPRT → H:\Parts\a.SLDPRT through the drive letters of the prefix
/// (dosdevices). The launcher maps the home folder to H: while SOLIDWORKS runs.
fn windows_path(prefix: &Path, file: &Path) -> Option<String> {
    let file = file.canonicalize().ok()?;
    let mut best: Option<(usize, String)> = None;
    for entry in fs::read_dir(prefix.join("dosdevices")).ok()?.flatten() {
        let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
        if name.len() != 2 || !name.ends_with(':') || !name.as_bytes()[0].is_ascii_alphabetic() {
            continue;
        }
        let Ok(target) = entry.path().canonicalize() else { continue };
        if let Ok(rest) = file.strip_prefix(&target) {
            let depth = target.components().count();
            if best.as_ref().is_none_or(|(d, _)| depth > *d) {
                let parts: Vec<String> = rest.components().map(|c| c.as_os_str().to_string_lossy().into_owned()).collect();
                best = Some((depth, format!("{}\\{}", name.to_ascii_uppercase(), parts.join("\\"))));
            }
        }
    }
    best.map(|(_, path)| path)
}

fn kind_of_file(path: &Path) -> Option<&'static str> {
    let ext = path.extension()?.to_string_lossy().to_ascii_lowercase();
    match ext.as_str() {
        "sldprt" => Some("part"),
        "sldasm" => Some("assembly"),
        "slddrw" => Some("drawing"),
        _ => None,
    }
}

/// With no --file: the newest part, assembly and drawing in Documents, Desktop and Downloads.
fn newest_files() -> Vec<PathBuf> {
    let mut best: HashMap<&'static str, (std::time::SystemTime, PathBuf)> = HashMap::new();
    let mut stack: Vec<(PathBuf, u32)> = ["Documents", "Desktop", "Downloads"].iter().map(|d| (crate::home().join(d), 0)).collect();
    let mut visited = 0;
    while let Some((dir, depth)) = stack.pop() {
        let Ok(entries) = fs::read_dir(&dir) else { continue };
        for entry in entries.flatten() {
            visited += 1;
            if visited > 60_000 {
                break;
            }
            let name = entry.file_name().to_string_lossy().into_owned();
            if name.starts_with('.') || name.starts_with("~$") {
                continue;
            }
            let path = entry.path();
            let Ok(kind) = entry.file_type() else { continue };
            if kind.is_dir() && depth < 7 && !name.ends_with(".app") {
                stack.push((path, depth + 1));
            } else if kind.is_file() {
                if let (Some(k), Ok(modified)) = (kind_of_file(&path), entry.metadata().and_then(|m| m.modified())) {
                    if best.get(k).is_none_or(|(t, _)| modified > *t) {
                        best.insert(k, (modified, path));
                    }
                }
            }
        }
    }
    ["part", "assembly", "drawing"].iter().filter_map(|k| best.remove(k).map(|(_, p)| p)).collect()
}

/// The test copy of the launcher ("SOLIDWORKS 2025 Test", build-app.py --test-build): in the
/// Applications folders, else wherever Spotlight knows its bundle identifier. The installed
/// launcher is never used by default.
fn default_app() -> Option<PathBuf> {
    let usable = |p: &Path| p.join("Contents/MacOS").is_dir();
    if let Some(p) = [PathBuf::from("/Applications/SOLIDWORKS 2025 Test.app"), crate::home().join("Applications/SOLIDWORKS 2025 Test.app")]
        .into_iter()
        .find(|p| usable(p))
    {
        return Some(p);
    }
    let out = Command::new("/usr/bin/mdfind").arg(format!("kMDItemCFBundleIdentifier == '{TEST_BUNDLE_ID}'")).output().ok()?;
    let mut found: Vec<PathBuf> = String::from_utf8_lossy(&out.stdout)
        .lines()
        .map(PathBuf::from)
        .filter(|p| p.extension().is_some_and(|e| e == "app") && usable(p) && !p.components().any(|c| c.as_os_str() == ".Trash"))
        .collect();
    // The newest build when there are several.
    found.sort_by_key(|p| std::cmp::Reverse(fs::metadata(p).and_then(|m| m.modified()).ok()));
    found.into_iter().next()
}

const TEST_BUNDLE_ID: &str = "org.swv3.arm64-fex.test";

struct Env<'a> {
    wine: &'a Path,
    server: &'a Path,
    prefix: &'a Path,
    guest_windows: String,
}

fn guest(env: &Env, args: &[String], stdin: bool) -> Result<Child, String> {
    Command::new(env.wine)
        .arg(&env.guest_windows)
        .args(args)
        .env_clear()
        .envs(std::env::vars_os().filter(|(k, _)| {
            let k = k.to_string_lossy();
            !["WINE", "FEX", "DYLD_", "METALSHARP", "CX_"].iter().any(|p| k.starts_with(p))
        }))
        .env("WINEPREFIX", env.prefix)
        .env("WINESERVER", env.server)
        .env("WINEDEBUG", "-all")
        .current_dir(env.prefix.join("drive_c"))
        .stdin(if stdin { Stdio::piped() } else { Stdio::null() })
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("{}: {e}", env.wine.display()))
}

fn lines(child: &mut Child) -> impl Iterator<Item = Value> {
    BufReader::new(child.stdout.take().unwrap())
        .lines()
        .map_while(Result::ok)
        .filter_map(|l| serde_json::from_str::<Value>(&l).ok())
}

fn round3(x: f64) -> f64 {
    (x * 1000.0).round() / 1000.0
}

#[derive(Debug, Default, Serialize)]
struct Open {
    file: String,
    kind: String,
    round: u64,
    open_s: Option<f64>,
    close_s: Option<f64>,
    cpu_s: Option<f64>,
    components: Option<i64>,
    error: Option<i64>,
    warning: Option<i64>,
    note: Option<String>,
}

#[derive(Debug, Default, Serialize)]
struct Launch {
    number: u32,
    profiled: bool,
    /// Seconds from `open -a` until each process first showed up.
    launcher_s: Option<f64>,
    engine_s: Option<f64>,
    solidworks_process_s: Option<f64>,
    com_s: Option<f64>,
    ready_s: Option<f64>,
    startup_flag: Option<bool>,
    /// CPU seconds at ready: SOLIDWORKS and its Wine server.
    solidworks_cpu_s: Option<f64>,
    wineserver_cpu_s: Option<f64>,
    /// `wine reg` processes launch.py ran before SOLIDWORKS started, and their summed run time.
    reg_before: usize,
    reg_before_s: f64,
    wine_services_before: usize,
    checks_before: usize,
    checks_before_s: f64,
    opens: Vec<Open>,
    exit_s: Option<f64>,
    exit_hung: bool,
    teardown_s: Option<f64>,
    reg_after: usize,
    reg_after_s: f64,
    problems: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    processes: Vec<Seen>,
}

struct Windows {
    files: Vec<(PathBuf, &'static str)>,
}

fn stop_launcher(app: &Path) {
    let inside = format!("{}/Contents/MacOS/", app.display());
    let running = || night::processes().into_iter().filter(|(_, c)| c.starts_with(&inside)).map(|(p, _)| p).collect::<Vec<_>>();
    night::signal(&running(), "TERM");
    for _ in 0..20 {
        if running().is_empty() {
            return;
        }
        std::thread::sleep(Duration::from_millis(500));
    }
    night::signal(&running(), "KILL");
}

/// Sampling windows of the profiled launch: label → sample files.
type Samples = Vec<(String, Vec<PathBuf>)>;

#[allow(clippy::too_many_arguments)]
fn one_launch(
    number: u32,
    app: &Path,
    launch_command: Option<(&std::ffi::OsStr, &Path)>,
    env: &Env,
    files: &Windows,
    opens: u32,
    profile_dir: Option<&Path>,
    expected: &HashMap<String, f64>,
    samples: &mut Samples,
) -> Launch {
    let mut launch = Launch { number, profiled: profile_dir.is_some(), ..Default::default() };
    if launch_command.is_none() {
        stop_launcher(app);
    }
    let older_servers: Vec<u32> = night::processes().into_iter().filter(|(_, c)| kind_of(c, "\0") == Some("wineserver")).map(|(p, _)| p).collect();
    let t0 = Instant::now();
    let watcher = Watcher::start(t0, format!("{}/Contents/MacOS/", app.display()));
    let now = || round3(t0.elapsed().as_secs_f64());
    let mut starter: Option<Child> = None;
    match launch_command {
        Some((command, log_dir)) => {
            let log = fs::File::create(log_dir.join(format!("launch-{number}.log")));
            let spawned = log.and_then(|log| {
                let err = log.try_clone()?;
                Command::new("/bin/sh").arg("-c").arg(command).stdin(Stdio::null()).stdout(log).stderr(err).spawn()
            });
            match spawned {
                Ok(child) => starter = Some(child),
                Err(e) => {
                    launch.problems.push(format!("команда запуска: {e}"));
                    launch.processes = watcher.finish();
                    return launch;
                }
            }
        }
        None => match Command::new("/usr/bin/open").arg("-a").arg(app).args(["--args", "--launch"]).status() {
            Ok(s) if s.success() => {}
            other => {
                launch.problems.push(format!("open -a: {other:?}"));
                launch.processes = watcher.finish();
                return launch;
            }
        },
    }
    // SOLIDWORKS's own process.
    let deadline = Instant::now() + Duration::from_secs(600);
    let pid = loop {
        if let Some((pid, at)) = watcher.first("solidworks") {
            launch.solidworks_process_s = Some(round3(at));
            break Some(pid);
        }
        // A launch script that ended before SOLIDWORKS showed up failed (its log says why).
        if let Some(code) = starter.as_mut().and_then(|c| c.try_wait().ok().flatten()) {
            launch.problems.push(format!("команда запуска закончилась ({code}) без SOLIDWORKS; см. launch-{number}.log"));
            break None;
        }
        if Instant::now() > deadline {
            break None;
        }
        std::thread::sleep(Duration::from_millis(50));
    };
    let Some(pid) = pid else {
        launch.problems.push("sldworks.exe не появился за 10 минут".into());
        launch.processes = watcher.finish();
        return launch;
    };
    let startup_sampler = profile_dir.map(|dir| {
        let seconds = expected.get("startup").copied().map_or(900.0, |t| t + 2.0);
        Sampler::start(pid, dir, "startup", seconds)
    });
    match guest(env, &["--speed-ready".into(), "900".into()], false) {
        Ok(mut child) => {
            for event in lines(&mut child) {
                match event["event"].as_str() {
                    Some("com") => launch.com_s = Some(now()),
                    Some("ready") => {
                        launch.ready_s = Some(now());
                        launch.startup_flag = event["startup_flag"].as_bool();
                    }
                    Some("timeout") => launch.problems.push("SOLIDWORKS не закончил запуск за 15 минут (окно с вопросом?)".into()),
                    _ => {}
                }
            }
            let _ = child.wait();
        }
        Err(e) => launch.problems.push(e),
    }
    if let Some(s) = startup_sampler {
        samples.push(("startup".into(), s.finish()));
    }
    launch.solidworks_cpu_s = cpu_seconds(pid);
    // The Wine server of this session started with it; an older one (another prefix) is not counted.
    launch.wineserver_cpu_s = {
        let seen = watcher.seen.lock().unwrap();
        let ours: Vec<u32> = seen.values().filter(|s| s.kind == "wineserver" && !older_servers.contains(&s.pid)).map(|s| s.pid).collect();
        drop(seen);
        ours.iter().filter_map(|p| cpu_seconds(*p)).reduce(|a, b| a + b)
    };
    if launch.ready_s.is_some() {
        open_files(&mut launch, env, files, opens, pid, profile_dir, expected, samples, &now);
        if let Some(dir) = profile_dir {
            if let Ok(out) = Command::new("/usr/bin/vmmap").args(["-interleaved", &pid.to_string()]).output() {
                let _ = fs::write(dir.join("vmmap.txt"), &out.stdout);
            }
        }
    }
    // Close SOLIDWORKS: only with no document open.
    let exit_started = now();
    let mut asked = false;
    if let Ok(mut child) = guest(env, &["--speed-exit".into()], false) {
        for event in lines(&mut child) {
            match event["event"].as_str() {
                Some("exit") => asked = true,
                Some("busy") => launch.problems.push(format!("в SOLIDWORKS открыто документов: {}; не закрываю", event["documents"])),
                _ => {}
            }
        }
        let _ = child.wait();
    }
    if asked {
        let deadline = Instant::now() + Duration::from_secs(120);
        while night::sldworks_running() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(100));
        }
        if night::sldworks_running() {
            launch.exit_hung = true;
            launch.problems.push("SOLIDWORKS не закрылся за 120 с после ExitApp (зависание выхода); остановлен wineserver -k".into());
            let _ = Command::new(env.server).arg("-k").env("WINEPREFIX", env.prefix).env_remove("WINESERVER").status();
            std::thread::sleep(Duration::from_secs(5));
        } else {
            launch.exit_s = Some(round3(now() - exit_started));
        }
        let deadline = Instant::now() + Duration::from_secs(90);
        while watcher.alive("launch.py", now()) && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(200));
        }
        launch.teardown_s = Some(round3(now() - exit_started));
    }
    if let Some(mut child) = starter {
        let deadline = Instant::now() + Duration::from_secs(90);
        while child.try_wait().ok().flatten().is_none() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(200));
        }
        if child.try_wait().ok().flatten().is_none() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
    let all = watcher.finish();
    launch.launcher_s = all.iter().find(|s| s.kind == "launcher").map(|s| s.first);
    launch.engine_s = all.iter().find(|s| s.kind == "launch.py").map(|s| s.first);
    let sw_at = launch.solidworks_process_s.unwrap_or(f64::MAX);
    let life = |s: &Seen| s.last - s.first + 0.1;
    let before: Vec<&Seen> = all.iter().filter(|s| s.first < sw_at).collect();
    launch.reg_before = before.iter().filter(|s| s.kind == "reg").count();
    launch.reg_before_s = round3(before.iter().filter(|s| s.kind == "reg").map(|s| life(s)).sum());
    launch.wine_services_before = before.iter().filter(|s| s.kind == "wine-service").count();
    launch.checks_before = before.iter().filter(|s| s.kind == "codesign").count();
    launch.checks_before_s = round3(before.iter().filter(|s| s.kind == "codesign").map(|s| life(s)).sum());
    let after: Vec<&Seen> = all.iter().filter(|s| s.kind == "reg" && s.first >= exit_started).collect();
    launch.reg_after = after.len();
    launch.reg_after_s = round3(after.iter().map(|s| life(s)).sum());
    launch.processes = all;
    launch
}

#[allow(clippy::too_many_arguments)]
fn open_files(
    launch: &mut Launch,
    env: &Env,
    files: &Windows,
    opens: u32,
    pid: u32,
    profile_dir: Option<&Path>,
    expected: &HashMap<String, f64>,
    samples: &mut Samples,
    now: &dyn Fn() -> f64,
) {
    let mut args: Vec<String> = vec!["--speed-open".into(), "--rounds".into(), if profile_dir.is_some() { "1".into() } else { opens.to_string() }];
    let mut names: HashMap<String, String> = HashMap::new();
    for (mac, _) in &files.files {
        match windows_path(env.prefix, mac) {
            Some(w) => {
                names.insert(w.clone(), mac.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default());
                args.extend(["--file".into(), w]);
            }
            None => launch.problems.push(format!("{}: нет буквы диска Wine для этой папки (положите файл в домашнюю папку)", mac.display())),
        }
    }
    if names.is_empty() {
        return;
    }
    if profile_dir.is_some() {
        args.push("--sync".into());
    }
    let mut child = match guest(env, &args, profile_dir.is_some()) {
        Ok(c) => c,
        Err(e) => {
            launch.problems.push(e);
            return;
        }
    };
    let mut stdin = child.stdin.take();
    let mut cpu_before = None;
    let mut sampler: Option<(String, Sampler)> = None;
    let mut current: Option<Open> = None;
    for event in lines(&mut child) {
        let file = event["file"].as_str().map(|f| names.get(f).cloned().unwrap_or_else(|| f.to_string())).unwrap_or_default();
        let kind = event["kind"].as_str().unwrap_or_default().to_string();
        let round = event["round"].as_u64().unwrap_or(0);
        match event["event"].as_str() {
            Some("opening") => {
                cpu_before = cpu_seconds(pid);
                if let (Some(dir), Some(input)) = (profile_dir, stdin.as_mut()) {
                    let label = format!("open-{kind}");
                    let seconds = expected.get(&label).copied().map_or(900.0, |t| t + 1.0);
                    sampler = Some((label.clone(), Sampler::start(pid, dir, &label, seconds)));
                    // `sample` needs a moment to attach before the open starts.
                    std::thread::sleep(Duration::from_millis(400));
                    let _ = input.write_all(b"\n");
                    let _ = input.flush();
                }
            }
            Some("opened") => {
                let cpu = cpu_seconds(pid).zip(cpu_before).map(|(a, b)| round3(a - b));
                current = Some(Open {
                    file,
                    kind,
                    round,
                    open_s: event["ms"].as_f64().map(|ms| round3(ms / 1000.0)),
                    cpu_s: cpu,
                    components: event["components"].as_i64(),
                    error: event["error"].as_i64(),
                    warning: event["warning"].as_i64(),
                    ..Default::default()
                });
                if let Some((label, s)) = sampler.take() {
                    samples.push((label, s.finish()));
                }
            }
            Some("closed") => {
                let mut open = current.take().unwrap_or_default();
                open.close_s = event["ms"].as_f64().map(|ms| round3(ms / 1000.0));
                launch.opens.push(open);
            }
            Some("skipped") | Some("failed") => {
                if let Some((label, s)) = sampler.take() {
                    samples.push((label, s.finish()));
                }
                launch.opens.push(Open {
                    file,
                    kind,
                    round,
                    open_s: event["ms"].as_f64().map(|ms| round3(ms / 1000.0)),
                    error: event["error"].as_i64(),
                    note: Some(event["reason"].as_str().or(event["detail"].as_str()).unwrap_or("не открылся").to_string()),
                    ..Default::default()
                });
            }
            _ => {}
        }
    }
    let _ = now;
    let _ = child.wait();
}

fn median(values: &mut [f64]) -> Option<f64> {
    if values.is_empty() {
        return None;
    }
    values.sort_by(|a, b| a.total_cmp(b));
    Some(values[values.len() / 2])
}

fn secs(x: Option<f64>) -> String {
    x.map(|v| format!("{v:.1} с")).unwrap_or_else(|| "—".into())
}

fn summary(launches: &[Launch], files: &Windows, profiles: &[(String, Profile)]) -> String {
    let mut out = String::from("# Скорость SOLIDWORKS в порте\n\n");
    let timed: Vec<&Launch> = launches.iter().filter(|l| !l.profiled).collect();
    if !files.files.is_empty() {
        out.push_str("Файлы: ");
        out.push_str(&files.files.iter().map(|(p, k)| format!("{k} {}", p.file_name().unwrap_or_default().to_string_lossy())).collect::<Vec<_>>().join(", "));
        out.push_str("\n\n");
    }
    if !timed.is_empty() {
    out.push_str("## Запуск (с нажатия до готовности)\n\n");
    for l in &timed {
        let pre = l.solidworks_process_s;
        out.push_str(&format!(
            "- Запуск {}: готов через {} (COM отвечает {}). До старта sldworks.exe {}: launch.py {}, вызовов `wine reg` {} ({:.1} с), проверок codesign/lipo {} ({:.1} с), служб Wine {}. ЦП к готовности: SOLIDWORKS {}, wineserver {}.\n",
            l.number,
            secs(l.ready_s),
            secs(l.com_s),
            secs(pre),
            secs(l.engine_s),
            l.reg_before,
            l.reg_before_s,
            l.checks_before,
            l.checks_before_s,
            l.wine_services_before,
            secs(l.solidworks_cpu_s),
            secs(l.wineserver_cpu_s),
        ));
        if let (Some(ready), Some(sw), Some(cpu)) = (l.ready_s, l.solidworks_process_s, l.solidworks_cpu_s) {
            let wall = (ready - sw).max(0.1);
            out.push_str(&format!("  sldworks.exe → готов {:.1} с, в среднем занято ядер {:.2}{}\n", wall, cpu / wall,
                if cpu / wall < 0.7 { " (больше ждёт, чем считает)" } else { "" }));
        }
    }
    out.push_str("\n## Открытие файлов (первое в сеансе / повторное)\n\n");
    let mut seen_files: Vec<(String, String)> = Vec::new();
    for l in &timed {
        for o in &l.opens {
            if !seen_files.contains(&(o.file.clone(), o.kind.clone())) {
                seen_files.push((o.file.clone(), o.kind.clone()));
            }
        }
    }
    for (file, kind) in &seen_files {
        let pick = |round: u64| -> (Option<f64>, Option<f64>) {
            let mut times: Vec<f64> = Vec::new();
            let mut cpus: Vec<f64> = Vec::new();
            for l in &timed {
                for o in l.opens.iter().filter(|o| &o.file == file && o.round == round) {
                    times.extend(o.open_s);
                    cpus.extend(o.cpu_s);
                }
            }
            (median(&mut times), median(&mut cpus))
        };
        let (first, first_cpu) = pick(1);
        let (again, _) = pick(2);
        let components = timed.iter().flat_map(|l| l.opens.iter()).find(|o| &o.file == file).and_then(|o| o.components);
        let note = timed.iter().flat_map(|l| l.opens.iter()).find_map(|o| (&o.file == file).then(|| o.note.clone()).flatten());
        out.push_str(&format!(
            "- {kind} {file}{}: {} / {}{}{}\n",
            components.map(|c| format!(" ({c} компонентов)")).unwrap_or_default(),
            secs(first),
            secs(again),
            match (first, first_cpu) {
                (Some(w), Some(c)) if w > 0.2 => format!(", занято ядер {:.2}", c / w),
                _ => String::new(),
            },
            note.map(|n| format!(" — {n}")).unwrap_or_default(),
        ));
    }
    out.push_str("\n## Закрытие SOLIDWORKS\n\n");
    for l in &timed {
        out.push_str(&format!(
            "- Запуск {}: выход {}{}, лаунчер закончил через {}, вызовов `wine reg` после выхода {} ({:.1} с)\n",
            l.number,
            secs(l.exit_s),
            if l.exit_hung { " (ЗАВИС)" } else { "" },
            secs(l.teardown_s),
            l.reg_after,
            l.reg_after_s
        ));
    }
    }
    if !profiles.is_empty() {
        out.push_str("\n## Куда уходит время (отдельный запуск с профилировщиком)\n\n");
        for (label, p) in profiles {
            let Some((_, main)) = p.main_thread() else { continue };
            let total: u64 = main.values().sum();
            out.push_str(&format!(
                "- **{label}** ({total} отсчётов главного потока): {}\n  все потоки, работа: {}\n  функции: {}\n",
                profile::shares(main, 5),
                profile::shares(&p.busy_total(), 4),
                profile::top(&p.functions, 10),
            ));
            if !p.apis.is_empty() {
                out.push_str(&format!("  вызовы Windows из x64-кода SOLIDWORKS (работа Wine): {}\n", profile::top(&p.apis, 8)));
            }
            if !p.chains.is_empty() {
                out.push_str(&format!("  цепочки вызовов (работа): {}\n", profile::top(&p.chains, 6)));
            }
            if let Some(waits) = p.main_thread().and_then(|(name, _)| p.waits.get(name)) {
                out.push_str(&format!("  главный поток ждёт в: {}\n", profile::top(waits, 5)));
            }
            if let Some(waits) = p.main_thread().and_then(|(name, _)| p.wait_chains.get(name)) {
                out.push_str(&format!("  цепочки ожидания главного потока: {}\n", profile::top(waits, 4)));
            }
            if !p.disk.is_empty() {
                out.push_str(&format!("  ожидание файлов: {}\n", profile::top(&p.disk, 5)));
            }
        }
    }
    let problems: Vec<String> = launches.iter().flat_map(|l| l.problems.iter().map(move |p| format!("запуск {}: {p}", l.number))).collect();
    if !problems.is_empty() {
        out.push_str("\n## Проблемы\n\n");
        for p in problems {
            out.push_str(&format!("- {p}\n"));
        }
    }
    out
}

fn build_profiles(profile_dir: &Path, samples: &Samples) -> (Vec<(String, Profile)>, String) {
    let memory = fs::read_to_string(profile_dir.join("vmmap.txt")).map(|t| Memory::parse(&t)).unwrap_or_default();
    let mut profiles: Vec<(String, Profile)> = Vec::new();
    for (label, paths) in samples {
        let mut p = Profile::default();
        for path in paths {
            if let Ok(text) = fs::read_to_string(path) {
                p.add_report(&text, &memory);
            }
        }
        profiles.push((label.clone(), p));
    }
    let named = memory.named_dlls();
    let note = if named.is_empty() {
        String::new()
    } else {
        let exact: Vec<&str> = named.iter().filter(|(_, e)| *e).map(|(n, _)| n.as_str()).collect();
        let rough: Vec<&str> = named.iter().filter(|(_, e)| !*e).map(|(n, _)| n.as_str()).collect();
        format!(
            "\nИмена функций DLL Wine: точные (таблица символов) у {}; примерные (ближайший экспорт, «после …») у {}.\n",
            if exact.is_empty() { "ни одной".to_string() } else { exact.join(", ") },
            if rough.is_empty() { "ни одной".to_string() } else { rough.join(", ") }
        )
    };
    (profiles, note)
}

/// The sample files of an earlier run (profile/<label>-<n>.txt), in the order the run took them.
fn earlier_samples(profile_dir: &Path) -> Samples {
    let mut out: Samples = Vec::new();
    let mut files: Vec<PathBuf> = fs::read_dir(profile_dir).map(|r| r.flatten().map(|e| e.path()).collect()).unwrap_or_default();
    files.retain(|p| p.extension().is_some_and(|e| e == "txt") && p.file_name().is_some_and(|n| n != "vmmap.txt"));
    files.sort_by_key(|p| fs::metadata(p).and_then(|m| m.modified()).ok());
    for path in files {
        let stem = path.file_stem().unwrap_or_default().to_string_lossy().into_owned();
        let label = stem.rsplit_once('-').filter(|(_, n)| n.chars().all(|c| c.is_ascii_digit())).map(|(l, _)| l.to_string()).unwrap_or(stem);
        match out.iter_mut().find(|(l, _)| *l == label) {
            Some((_, list)) => list.push(path),
            None => out.push((label, vec![path])),
        }
    }
    out
}

/// `speed --analyze DIR`: read the samples of an earlier run again (no SOLIDWORKS), PROFILE.md.
pub fn analyze(dir: &Path) -> Result<PathBuf, String> {
    let samples = earlier_samples(&dir.join("profile"));
    if samples.is_empty() {
        return Err(format!("{}: нет profile/*.txt", dir.display()));
    }
    let (profiles, note) = build_profiles(&dir.join("profile"), &samples);
    let text = summary(&[], &Windows { files: Vec::new() }, &profiles) + &note;
    let path = dir.join("PROFILE.md");
    fs::write(&path, text).map_err(|e| e.to_string())?;
    Ok(path)
}

pub fn run(options: Options) -> Result<PathBuf, String> {
    let config: LauncherConfig = serde_json::from_str(
        &fs::read_to_string(&options.config).map_err(|e| format!("{}: {e}", options.config.display()))?,
    )
    .map_err(|e| format!("{}: {e}", options.config.display()))?;
    let contents = config.runtime_app.join("Contents");
    let (wine, server) = (contents.join("MacOS/wine"), contents.join("MacOS/wineserver"));
    if !wine.is_file() {
        return Err(format!("нет {}", wine.display()));
    }
    if night::sldworks_running() {
        return Err("SOLIDWORKS уже запущен. Сохраните работу, закройте SOLIDWORKS и запустите замер снова.".into());
    }
    let app = match (options.app.clone().or_else(default_app), &options.launch_command) {
        (Some(app), _) => app,
        // A launch command needs no launcher app.
        (None, Some(_)) => PathBuf::from("/nonexistent/launcher.app"),
        (None, None) => return Err("не найден «SOLIDWORKS 2025 Test.app» ни в Программах, ни через Spotlight; передайте --app ПУТЬ_К_.app".into()),
    };
    let files = if options.files.is_empty() { newest_files() } else { options.files.clone() };
    let mut list = Vec::new();
    for f in files {
        let kind = kind_of_file(&f).ok_or_else(|| format!("{}: нужен .SLDPRT, .SLDASM или .SLDDRW", f.display()))?;
        if !f.is_file() {
            return Err(format!("нет файла {}", f.display()));
        }
        list.push((f, kind));
    }
    if list.is_empty() {
        return Err("не нашёл файлов SOLIDWORKS в Документах, на Рабочем столе и в Загрузках; передайте --file ПУТЬ".into());
    }
    match &options.launch_command {
        Some(c) => println!("Запуск командой: {}", c.to_string_lossy()),
        None => println!("Лаунчер: {}", app.display()),
    }
    for (f, k) in &list {
        println!("{k}: {}", f.display());
    }
    let files = Windows { files: list };
    let dir = options.out.join(night::now());
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    // The guest program inside the prefix.
    let stamp = dir.file_name().unwrap().to_string_lossy().into_owned();
    let guest_windows_dir = format!("C:\\DisplaySweep\\speed-{stamp}");
    let guest_dir = night::unix_path(&config.prefix, &guest_windows_dir).ok_or("bad prefix path")?;
    fs::create_dir_all(&guest_dir).map_err(|e| e.to_string())?;
    fs::copy(&options.guest, guest_dir.join("sw-sweep.exe")).map_err(|e| format!("{}: {e}", options.guest.display()))?;
    if let Some(Ok(entries)) = options.guest.parent().map(fs::read_dir) {
        for path in entries.filter_map(|e| e.ok().map(|e| e.path())) {
            if path.extension().is_some_and(|x| x.eq_ignore_ascii_case("dll")) {
                let _ = fs::copy(&path, guest_dir.join(path.file_name().unwrap()));
            }
        }
    }
    let env = Env { wine: &wine, server: &server, prefix: &config.prefix, guest_windows: format!("{guest_windows_dir}\\sw-sweep.exe") };
    let mut launches = Vec::new();
    let mut samples: Samples = Vec::new();
    let mut expected: HashMap<String, f64> = HashMap::new();
    let total = options.launches + u32::from(options.profile);
    if total == 0 {
        return Err("нечего делать: --launches 0 без профилировщика".into());
    }
    for number in 1..=total {
        let profiled = options.profile && number == total;
        println!("Запуск {number} из {total}{}…", if profiled { " (с профилировщиком, его время не считается)" } else { "" });
        let _ = std::io::stdout().flush();
        let profile_dir = profiled.then(|| dir.join("profile"));
        if let Some(d) = &profile_dir {
            fs::create_dir_all(d).map_err(|e| e.to_string())?;
        }
        let command = options.launch_command.as_deref().map(|c| (c, dir.as_path()));
        let launch = one_launch(number, &app, command, &env, &files, options.opens, profile_dir.as_deref(), &expected, &mut samples);
        println!(
            "  готов через {}, открытия: {}",
            secs(launch.ready_s),
            launch.opens.iter().map(|o| format!("{} {}", o.kind, secs(o.open_s))).collect::<Vec<_>>().join(", ")
        );
        if number == 1 {
            if let (Some(r), Some(s)) = (launch.ready_s, launch.solidworks_process_s) {
                expected.insert("startup".into(), r - s);
            }
            for o in launch.opens.iter().filter(|o| o.round == 1) {
                if let Some(t) = o.open_s {
                    expected.insert(format!("open-{}", o.kind), t);
                }
            }
        }
        let failed = launch.ready_s.is_none();
        launches.push(launch);
        let _ = fs::write(dir.join("speed.json"), serde_json::to_string_pretty(&launches).unwrap_or_default());
        if failed {
            break;
        }
        std::thread::sleep(Duration::from_secs(3));
    }
    let (profiles, note) = build_profiles(&dir.join("profile"), &samples);
    let how = match &options.launch_command {
        Some(c) => format!("\nЗапуск командой: `{}`\n", c.to_string_lossy()),
        None => format!("\nЗапуск лаунчером: {}\n", app.display()),
    };
    let text = summary(&launches, &files, &profiles) + &note + &how;
    fs::write(dir.join("SUMMARY.md"), &text).map_err(|e| e.to_string())?;
    let _ = fs::remove_dir_all(&guest_dir);
    Ok(dir)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn processes_are_sorted_into_launch_steps() {
        let app = "/Applications/SOLIDWORKS 2025 Test.app/Contents/MacOS/";
        assert_eq!(kind_of(&format!("{app}SOLIDWORKS 2025 Test"), app), Some("launcher"));
        assert_eq!(kind_of("/x/python3 -E -s -B /Applications/SOLIDWORKS 2025 Test.app/Contents/Resources/engine/launch.py --config c", app), Some("launch.py"));
        assert_eq!(kind_of("C:\\windows\\system32\\reg.exe query HKCU\\Software", app), Some("reg"));
        assert_eq!(kind_of("C:\\Program Files\\SOLIDWORKS Corp\\SOLIDWORKS\\SLDWORKS.exe", app), Some("solidworks"));
        assert_eq!(kind_of("C:\\windows\\system32\\services.exe", app), Some("wine-service"));
        assert_eq!(kind_of("/Users/u/Wine.app/Contents/MacOS/wineserver", app), Some("wineserver"));
        assert_eq!(kind_of("C:\\DisplaySweep\\speed-1\\sw-sweep.exe --speed-ready 900", app), None);
        assert_eq!(kind_of("/usr/bin/codesign --verify --strict x", app), Some("codesign"));
        assert_eq!(kind_of("/bin/zsh", app), None);
    }

    #[test]
    fn mac_paths_become_wine_drive_paths() {
        let root = std::env::temp_dir().join(format!("speed-test-{}", std::process::id()));
        let home = root.join("home/Детали");
        fs::create_dir_all(&home).unwrap();
        fs::create_dir_all(root.join("prefix/dosdevices")).unwrap();
        fs::create_dir_all(root.join("prefix/drive_c")).unwrap();
        fs::write(home.join("Вал 1.SLDPRT"), b"x").unwrap();
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink(root.join("home"), root.join("prefix/dosdevices/h:")).unwrap();
            std::os::unix::fs::symlink("/", root.join("prefix/dosdevices/z:")).unwrap();
            std::os::unix::fs::symlink("../drive_c", root.join("prefix/dosdevices/c:")).unwrap();
            assert_eq!(windows_path(&root.join("prefix"), &home.join("Вал 1.SLDPRT")).as_deref(), Some("H:\\Детали\\Вал 1.SLDPRT"));
        }
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn ps_cpu_time_formats() {
        let parse = |t: &str| t.split(':').try_fold(0.0, |acc, part: &str| part.trim().parse::<f64>().ok().map(|v| acc * 60.0 + v));
        assert_eq!(parse("1:02.50"), Some(62.5));
        assert_eq!(parse("1:00:01.00"), Some(3601.0));
    }
}
