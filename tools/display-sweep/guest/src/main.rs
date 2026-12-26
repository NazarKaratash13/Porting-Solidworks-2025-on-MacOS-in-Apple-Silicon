//! sw-sweep.exe: runs inside the SOLIDWORKS prefix (under Wine) next to a running SOLIDWORKS.
//!
//! It walks the commands of swCommands_e through COM, inspects every window a command opens,
//! closes it with Cancel/Close/Escape (never OK), and asks SOLIDWORKS for reference pictures of
//! the graphics view (SaveBMP). It writes one JSON event per line on stdout; display-sweep on
//! macOS reads them, takes the screen pictures and writes the report.
//!
//!   sw-sweep.exe [--contexts none,part,sketch] [--limit N] [--only a,b] [--deny a,b]
//!                [--allow swCommands_X] [--plan] [--no-views] [--out-dir C:\DisplaySweep\run]
//!                [--tlb PATH] [--host] [--use-open-document]
//!                [--skip FILE] [--wait-com SECONDS] [--seq-start N]   (continuing a run)
//!                [--command-seconds S] [--drop-context NAME]
//!                [--order FILE] [--late-ms MS] [--stress] [--deep] [--careful]
//!                contexts also: assembly, drawing, functions (model tests with expected numbers)
//!   sw-sweep.exe --reference [--limit N] [--contexts …]   on an ordinary Windows computer: a
//!                reference run, pictures by PrintWindow, one folder and one zip beside the exe
//!   sw-sweep.exe --inspect-pid PID [--host]     windows of one process, no COM
//!   sw-sweep.exe --selftest-com                 IDispatch plumbing against Scripting.Dictionary
//!   sw-sweep.exe --speed-ready S | --speed-open --file W… [--rounds N] [--sync] | --speed-exit
//!                timing for `display-sweep speed` (speed.rs)

#[cfg(windows)]
mod com;
#[cfg(windows)]
mod control;
#[cfg(windows)]
mod selftest_stress;
#[cfg(windows)]
mod stress;
#[cfg_attr(not(windows), allow(dead_code))]
mod policy;
#[cfg(windows)]
mod speed;
#[cfg(windows)]
mod sweep;
#[cfg(windows)]
mod win;

#[cfg(windows)]
fn list(value: Option<String>) -> Vec<String> {
    value.map(|v| v.split(',').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect()).unwrap_or_default()
}

#[cfg(windows)]
fn selftest() -> i32 {
    use com::Arg;
    use windows::Win32::System::Com::{CoInitializeEx, COINIT_APARTMENTTHREADED};
    use windows::Win32::System::Ole::{RegisterActiveObject, ACTIVEOBJECT_STRONG};
    unsafe {
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
    }
    let mut failures = Vec::new();
    let mut check = |name: &str, ok: bool| {
        println!("{} {name}", if ok { "PASS" } else { "FAIL" });
        if !ok {
            failures.push(name.to_string());
        }
    };
    match com::create("Scripting.Dictionary") {
        Ok(d) => {
            check("put CompareMode", d.put("CompareMode", Arg::I(1)).is_ok());
            check("call Add", d.call("Add", &[Arg::S("a"), Arg::I(5)]).is_ok());
            check("get Count", d.get("Count").ok().and_then(|v| v.i64()) == Some(1));
            check("call Item", d.call("Item", &[Arg::S("A")]).ok().and_then(|v| v.i64()) == Some(5));
            check("call Exists", d.call("Exists", &[Arg::S("a")]).ok().and_then(|v| v.bool()) == Some(true));
            check("unknown member fails cleanly", d.call("NoSuchMember", &[]).is_err());
            check("Items array", d.call("Items", &[]).ok().and_then(|v| v.f64_array()) == Some(vec![5.0]));
            // GetActiveObject through the Running Object Table, the way the sweep finds SOLIDWORKS.
            let clsid = unsafe { windows::Win32::System::Com::CLSIDFromProgID(windows::core::w!("Scripting.Dictionary")) }.unwrap();
            let unknown: windows::core::IUnknown = windows::core::Interface::cast(&d.0).unwrap();
            let mut cookie = 0u32;
            let registered = unsafe { RegisterActiveObject(&unknown, &clsid, ACTIVEOBJECT_STRONG, &mut cookie) }.is_ok();
            check("register active object", registered);
            let found = com::active("Scripting.Dictionary").ok().and_then(|a| a.get("Count").ok()).and_then(|v| v.i64());
            check("GetActiveObject finds it", found == Some(1));
        }
        Err(e) => check(&format!("create Scripting.Dictionary: {e}"), false),
    }
    match com::enum_constants("C:\\windows\\system32\\stdole2.tlb", "OLE_TRISTATE") {
        Ok(values) => check(&format!("type library enum {values:?}"), values.len() == 3 && values.iter().any(|(n, v)| n == "Gray" && *v == 2)),
        Err(e) => check(&format!("type library: {e}"), false),
    }
    if failures.is_empty() { 0 } else { 1 }
}

#[cfg(windows)]
fn main() {
    // args_os: a path argument may hold bytes that are not UTF-8.
    let mut args = std::env::args_os().skip(1).map(|a| a.to_string_lossy().into_owned());
    let mut options = sweep::Options {
        contexts: Vec::new(),
        limit: 0,
        only: vec![],
        deny: vec![],
        allow: vec![],
        plan: false,
        out_dir: "C:\\DisplaySweep".into(),
        views: true,
        tlb: None,
        host: false,
        use_open_document: false,
        skip: Default::default(),
        wait_com: 0,
        seq_start: 0,
        command_seconds: 45,
        reference: None,
        select: true,
        order: Default::default(),
        late_ms: 1500,
        stress: false,
        deep: false,
        careful: false,
    };
    let mut reference = false;
    let mut dropped: Vec<String> = Vec::new();
    let mut inspect_pid = None;
    let (mut speed_ready, mut speed_open, mut speed_exit, mut speed_sync) = (None, false, false, false);
    let (mut speed_files, mut speed_rounds) = (Vec::new(), 2u32);
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--speed-ready" => speed_ready = Some(args.next().and_then(|v| v.parse().ok()).unwrap_or(600)),
            "--speed-open" => speed_open = true,
            "--speed-exit" => speed_exit = true,
            "--sync" => speed_sync = true,
            "--file" => speed_files.extend(args.next()),
            "--rounds" => speed_rounds = args.next().and_then(|v| v.parse().ok()).unwrap_or(2),
            "--contexts" => options.contexts = list(args.next()),
            "--limit" => options.limit = args.next().and_then(|v| v.parse().ok()).unwrap_or(0),
            "--only" => options.only = list(args.next()),
            "--deny" => options.deny = list(args.next()),
            "--allow" => options.allow = list(args.next()),
            "--plan" => options.plan = true,
            "--no-views" => options.views = false,
            "--out-dir" => options.out_dir = args.next().unwrap_or_default(),
            "--tlb" => options.tlb = args.next(),
            "--host" => options.host = true,
            "--use-open-document" => options.use_open_document = true,
            "--skip" => {
                let path = args.next().unwrap_or_default();
                match std::fs::read(&path) {
                    Ok(bytes) => options.skip = policy::parse_skip(&String::from_utf8_lossy(&bytes)),
                    Err(e) => {
                        eprintln!("sw-sweep: {path}: {e}");
                        std::process::exit(2);
                    }
                }
            }
            "--order" => {
                let path = args.next().unwrap_or_default();
                match std::fs::read(&path) {
                    Ok(bytes) => options.order = policy::parse_order(&String::from_utf8_lossy(&bytes)),
                    Err(e) => {
                        eprintln!("sw-sweep: {path}: {e}");
                        std::process::exit(2);
                    }
                }
            }
            "--late-ms" => options.late_ms = args.next().and_then(|v| v.parse().ok()).unwrap_or(1500).clamp(300, 3000),
            "--wait-com" => options.wait_com = args.next().and_then(|v| v.parse().ok()).unwrap_or(0),
            "--command-seconds" => options.command_seconds = args.next().and_then(|v| v.parse().ok()).unwrap_or(45).max(10),
            "--drop-context" => dropped.push(args.next().unwrap_or_default()),
            "--reference" => reference = true,
            "--no-select" => options.select = false,
            "--stress" => {
                options.stress = true;
                options.deep = true;
            }
            "--deep" => options.deep = true,
            "--careful" => options.careful = true,
            "--selftest-stress" => std::process::exit(selftest_stress::run()),
            "--seq-start" => options.seq_start = args.next().and_then(|v| v.parse().ok()).unwrap_or(0),
            "--inspect-pid" => inspect_pid = args.next().and_then(|v| v.parse::<u32>().ok()),
            "--selftest-com" => std::process::exit(selftest()),
            other => {
                eprintln!("sw-sweep: unknown argument {other}");
                std::process::exit(2);
            }
        }
    }
    if let Some(seconds) = speed_ready {
        std::process::exit(speed::wait_ready(seconds));
    }
    if speed_open {
        std::process::exit(speed::open_files(&speed_files, speed_rounds, speed_sync));
    }
    if speed_exit {
        std::process::exit(speed::exit_app());
    }
    if options.contexts.is_empty() {
        let mut contexts = vec!["none", "part", "sketch"];
        // The tester goes everywhere: many commands exist only in an assembly or a drawing.
        if options.stress {
            contexts.extend(["assembly", "drawing"]);
        }
        options.contexts = contexts.into_iter().map(String::from).collect();
    }
    if !dropped.is_empty() {
        options.contexts.retain(|c| !dropped.contains(c));
        for c in &dropped {
            sweep::emit(&sweep_core::protocol::Event::Problem {
                kind: "CONTEXT_DROPPED".into(),
                severity: "info".into(),
                subject: format!("контекст {c}"),
                detail: "после повторных зависаний или падений остальные команды этого контекста не проверялись".into(),
            });
        }
    }
    if reference {
        std::process::exit(reference_run(options));
    }
    let code = match inspect_pid {
        Some(pid) => sweep::inspect(pid, options.host),
        None => sweep::run(options),
    };
    std::process::exit(code);
}

/// Ctrl+C: the first one asks the walk to stop after the current command (settings are restored
/// and the folder is packed), a second one ends the program at once.
#[cfg(windows)]
unsafe extern "system" fn on_ctrl(_kind: u32) -> windows::core::BOOL {
    use std::sync::atomic::Ordering;
    if sweep::STOP.swap(true, Ordering::SeqCst) {
        return false.into();
    }
    eprintln!("\nОстанавливаю после текущей команды: верну настройки и упакую то, что есть…");
    true.into()
}

/// Reference mode on an ordinary Windows computer with SOLIDWORKS: the same walk, pictures of
/// each opened window (PrintWindow, only that window), everything in one folder next to this
/// program and one zip of it. Nothing goes to the network, nothing is installed.
#[cfg(windows)]
fn reference_run(mut options: sweep::Options) -> i32 {
    use windows::Win32::System::Console::SetConsoleCtrlHandler;
    use windows::Win32::System::SystemInformation::GetLocalTime;
    let t = unsafe { GetLocalTime() };
    let stamp = format!("{:04}{:02}{:02}-{:02}{:02}{:02}", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond);
    let base = std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.to_path_buf())).unwrap_or_else(|| ".".into());
    let dir = base.join(format!("sw-reference-{stamp}"));
    if let Err(e) = std::fs::create_dir_all(dir.join("windows")) {
        eprintln!("Не удалось создать папку {}: {e}", dir.display());
        return 2;
    }
    match std::fs::File::create(dir.join("events.jsonl")) {
        Ok(file) => {
            let _ = sweep::EVENTS.set(std::sync::Mutex::new(file));
        }
        Err(e) => {
            eprintln!("{}: {e}", dir.display());
            return 2;
        }
    }
    unsafe {
        let _ = SetConsoleCtrlHandler(Some(on_ctrl), true);
    }
    let folder = dir.to_string_lossy().into_owned();
    options.reference = Some(folder.clone());
    options.out_dir = folder.clone();
    options.host = false;
    options.views = false;
    eprintln!("Эталон SOLIDWORKS: обхожу команды через COM. Ничего не сохраняется и не отправляется,");
    eprintln!("изменённые настройки в конце возвращаются. Папка: {folder}");
    eprintln!("Прервать: Ctrl+C (один раз, дождаться упаковки).\n");
    let code = sweep::run(options);
    let meta = serde_json::json!({
        "schema": 1,
        "tool": concat!("sw-sweep ", env!("CARGO_PKG_VERSION")),
        "created": stamp,
        "mode": "reference",
        "stopped_by_user": sweep::STOP.load(std::sync::atomic::Ordering::SeqCst),
        "exit_code": code,
    });
    let _ = std::fs::write(dir.join("reference.json"), serde_json::to_string_pretty(&meta).unwrap_or_default());
    let zip = base.join(format!("ОТПРАВЬ_НАЗАРУ_эталон_SOLIDWORKS_{stamp}.zip"));
    match sweep_core::zipstore::pack(&dir, &zip) {
        Ok(n) => {
            eprintln!("\nГотово: {} (файлов {n}). Этот файл и нужно отправить Назару.", zip.display());
            show_result(&zip, "Готово. Отправь Назару выделенный файл (он открыт в Проводнике).");
            0
        }
        Err(e) => {
            eprintln!("\nНе удалось упаковать: {e}. Отправьте папку {folder} целиком.");
            show_result(&dir, "Архив не получился. Отправь Назару выделенную папку целиком.");
            1
        }
    }
}

/// Open Explorer with the file to send already selected, and say so in a window.
#[cfg(windows)]
fn show_result(path: &std::path::Path, message: &str) {
    use std::os::windows::process::CommandExt;
    use windows::core::PCWSTR;
    use windows::Win32::UI::WindowsAndMessaging::{MessageBoxW, MB_ICONINFORMATION, MB_OK, MB_SETFOREGROUND};
    let _ = std::process::Command::new("explorer.exe").raw_arg(format!("/select,\"{}\"", path.display())).spawn();
    let wide = |s: &str| s.encode_utf16().chain(std::iter::once(0)).collect::<Vec<u16>>();
    let (text, title) = (wide(message), wide("Эталон SOLIDWORKS"));
    unsafe {
        MessageBoxW(None, PCWSTR(text.as_ptr()), PCWSTR(title.as_ptr()), MB_OK | MB_ICONINFORMATION | MB_SETFOREGROUND);
    }
}

#[cfg(not(windows))]
fn main() {
    eprintln!("sw-sweep is a Windows program: build it with --target x86_64-pc-windows-gnu(llvm) and run it under Wine");
    std::process::exit(2);
}
