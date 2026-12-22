//! Timing modes for `display-sweep speed` (host): how long SOLIDWORKS takes to start, and to open
//! and close parts, assemblies and drawings. One JSON object per line on stdout.
//!
//!   --speed-ready SECONDS      wait until SOLIDWORKS answers through COM and says its startup is done
//!   --speed-open --file W [--file W …] [--rounds N] [--sync]
//!                              open each file read-only and silently, close it without saving, N times
//!   --speed-exit               ExitApp, only when no document is open
//!
//! Files are opened read-only (DocumentSpecification.ReadOnly) and closed with QuitDoc, so nothing
//! is written to them. A file that is already open is left alone and reported as "skipped".

use std::io::{BufRead, Write};
use std::time::{Duration, Instant};

use serde_json::json;
use windows::Win32::System::Com::{CoInitializeEx, COINIT_APARTMENTTHREADED};

use crate::com::{self, Arg, Disp};

fn say(value: serde_json::Value) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{value}");
    let _ = out.flush();
}

fn init() {
    unsafe {
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
    }
}

fn ms(since: Instant) -> u64 {
    since.elapsed().as_millis() as u64
}

/// Wait for SOLIDWORKS: first the COM answer (the Running Object Table has it), then
/// StartupProcessCompleted (add-ins loaded, the window ready for work).
pub fn wait_ready(seconds: u64) -> i32 {
    init();
    let start = Instant::now();
    let deadline = start + Duration::from_secs(seconds.max(5));
    let mut answered = false;
    while Instant::now() < deadline {
        if let Ok(app) = com::active("SldWorks.Application") {
            if !answered {
                answered = true;
                say(json!({"event": "com", "ms": ms(start)}));
            }
            match app.get("StartupProcessCompleted").ok().and_then(|v| v.bool()) {
                Some(true) => {
                    say(json!({"event": "ready", "ms": ms(start), "startup_flag": true}));
                    return 0;
                }
                Some(false) => {}
                None => {
                    // An older interface without the property: the COM answer is all there is.
                    if app.call("GetProcessID", &[]).is_ok() {
                        say(json!({"event": "ready", "ms": ms(start), "startup_flag": false}));
                        return 0;
                    }
                }
            }
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    say(json!({"event": "timeout", "ms": ms(start), "com": answered}));
    1
}

fn kind(path: &str) -> &'static str {
    let lower = path.to_ascii_lowercase();
    if lower.ends_with(".sldprt") {
        "part"
    } else if lower.ends_with(".sldasm") {
        "assembly"
    } else if lower.ends_with(".slddrw") {
        "drawing"
    } else {
        "other"
    }
}

fn wait_for_host(sync: bool) {
    if sync {
        let mut line = String::new();
        let _ = std::io::stdin().lock().read_line(&mut line);
    }
}

fn open_once(app: &Disp, path: &str, round: u32, sync: bool) -> bool {
    let already = app.call("GetOpenDocumentByName", &[Arg::S(path)]).ok().and_then(|v| v.dispatch());
    if already.is_some() {
        say(json!({"event": "skipped", "file": path, "kind": kind(path), "round": round,
                   "reason": "документ уже открыт в SOLIDWORKS"}));
        return false;
    }
    let spec = match app.object("GetOpenDocSpec", &[Arg::S(path)]) {
        Ok(spec) => spec,
        Err(e) => {
            say(json!({"event": "failed", "file": path, "kind": kind(path), "round": round, "detail": e}));
            return false;
        }
    };
    let _ = spec.put("ReadOnly", Arg::B(true));
    let _ = spec.put("Silent", Arg::B(true));
    say(json!({"event": "opening", "file": path, "kind": kind(path), "round": round}));
    wait_for_host(sync);
    let start = Instant::now();
    let result = app.call("OpenDoc7", &[Arg::D(&spec.0)]);
    let open_ms = ms(start);
    let error = spec.get("Error").ok().and_then(|v| v.i64()).unwrap_or(-1);
    let warning = spec.get("Warning").ok().and_then(|v| v.i64()).unwrap_or(-1);
    let doc = match result.map(|v| v.dispatch()) {
        Ok(Some(doc)) => doc,
        Ok(None) | Err(_) => {
            say(json!({"event": "failed", "file": path, "kind": kind(path), "round": round, "ms": open_ms,
                       "error": error, "warning": warning}));
            return false;
        }
    };
    let components = if kind(path) == "assembly" {
        doc.call("GetComponentCount", &[Arg::B(false)]).ok().and_then(|v| v.i64())
    } else {
        None
    };
    say(json!({"event": "opened", "file": path, "kind": kind(path), "round": round, "ms": open_ms,
               "error": error, "warning": warning, "components": components}));
    let title = doc.call("GetTitle", &[]).ok().and_then(|v| v.string()).unwrap_or_default();
    drop(doc);
    let start = Instant::now();
    let closed = app.call("QuitDoc", &[Arg::S(&title)]).is_ok();
    say(json!({"event": "closed", "file": path, "kind": kind(path), "round": round, "ms": ms(start), "ok": closed}));
    true
}

pub fn open_files(files: &[String], rounds: u32, sync: bool) -> i32 {
    init();
    let app = match com::active("SldWorks.Application") {
        Ok(app) => app,
        Err(e) => {
            say(json!({"event": "failed", "detail": e}));
            return 2;
        }
    };
    let mut failures = 0;
    // Round 1 opens every file once (the first time in this session), round 2 opens them again.
    for round in 1..=rounds.max(1) {
        for path in files {
            if !open_once(&app, path, round, sync) {
                failures += 1;
            }
            // Let SOLIDWORKS finish what it does after a close before the next timing.
            std::thread::sleep(Duration::from_millis(1500));
        }
    }
    say(json!({"event": "done", "failures": failures}));
    if failures == 0 { 0 } else { 1 }
}

pub fn exit_app() -> i32 {
    init();
    let app = match com::active("SldWorks.Application") {
        Ok(app) => app,
        Err(e) => {
            say(json!({"event": "failed", "detail": e}));
            return 2;
        }
    };
    let open = app.call("GetDocumentCount", &[]).ok().and_then(|v| v.i64()).unwrap_or(-1);
    if open != 0 {
        say(json!({"event": "busy", "documents": open}));
        return 3;
    }
    let ok = app.call("ExitApp", &[]).is_ok();
    say(json!({"event": "exit", "ok": ok}));
    0
}
