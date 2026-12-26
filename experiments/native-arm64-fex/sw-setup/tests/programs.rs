//! Finding, installing, running and preparing Windows programs, with a stand-in for Wine.
mod common;
use common::{assembly, module, terminate, wait_for, zip, Answer, Lab};
use serde_json::{json, Value};
use std::fs::{self, File};
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

fn link(path: &Path) -> Option<PathBuf> {
    fs::read_link(path).ok()
}

fn strings(args: &[&str]) -> Vec<String> {
    args.iter().map(|arg| arg.to_string()).collect()
}

// Installing

/// An existing prefix and an installer beside it.
fn installer() -> Lab {
    let lab = Lab::new();
    lab.put("prefix/system.reg", "");
    lab.put("prefix/drive_c/keep", "");
    fs::create_dir(lab.path("prefix/dosdevices")).unwrap();
    symlink("/", lab.path("prefix/dosdevices/z:")).unwrap();
    lab.put("носитель and spaces/setup.exe", "MZ");
    lab.put("носитель and spaces/setup.msi", "");
    lab.save(&json!({"runtime_app": lab.path("Wine.app")}));
    lab
}

fn install_args(lab: &Lab, more: &[&str]) -> Vec<String> {
    let mut args = lab.wine("install", "prefix");
    args.extend([
        "--installer".into(),
        lab.arg("носитель and spaces/setup.exe"),
    ]);
    args.extend(strings(more));
    args
}

fn install(lab: &Lab, more: &[&str]) -> Answer {
    lab.programs(&install_args(lab, more))
}

fn drive(lab: &Lab, letter: &str) -> Option<PathBuf> {
    link(&lab.path("prefix/dosdevices").join(letter))
}

#[test]
fn an_installer_runs_from_a_free_drive_and_every_drive_goes_back() {
    for (name, command) in [
        ("setup.exe", r"F:\setup.exe"),
        ("setup.msi", r"msiexec /i F:\setup.msi"),
    ] {
        let lab = installer();
        symlink("/dev/example", lab.path("prefix/dosdevices/d::")).unwrap();
        symlink("/Volumes/existing", lab.path("prefix/dosdevices/e:")).unwrap();
        let mut args = install_args(&lab, &["--locale", "de_DE"]);
        let at = args.iter().position(|arg| arg == "--installer").unwrap();
        args[at + 1] = lab.arg(&format!("носитель and spaces/{name}"));
        let answer = lab.programs(&args);
        let expected = json!({"finished": true, "prefix": lab.path("prefix"), "programs": [], "status": 0, "new": []});
        assert_eq!(answer.finished(), &expected);
        assert_eq!(answer.stages(), ["prefix", "installer"]);
        let calls = lab.calls();
        let call = calls
            .iter()
            .find(|call| call.contains(&format!("run {command}\n")))
            .unwrap_or_else(|| panic!("{calls:?}"));
        let media = lab.arg("носитель and spaces");
        for line in [
            format!("in {media}\n"),
            format!("drive f: {media}\n"),
            format!("drive h: {}\n", lab.arg("home")),
            "drive e: /Volumes/existing\n".into(),
            "CADNATIVEUI_SW_COMPAT=1\n".into(),
            "CADNATIVEUI_MAC_COMMIT=1\n".into(),
            "LANG=de_DE.UTF-8\n".into(),
            "LC_ALL=de_DE.UTF-8\n".into(),
            "WINEDEBUG=-all,err+all\n".into(),
            format!("WINEPREFIX={}\n", lab.arg("prefix")),
            format!("WINESERVER={}\n", lab.arg("bin/wineserver")),
        ] {
            assert!(call.contains(&line), "{line} is not in {call}");
        }
        for foreign in ["drive z:", "WINEDLLPATH", "FEX_", "WINEDLLOVERRIDES"] {
            assert!(!call.contains(foreign), "{foreign} is in {call}");
        }
        assert!(lab.read("calls").ends_with("server -w\nserver -k\n"));
        assert_eq!((drive(&lab, "f:"), drive(&lab, "h:")), (None, None));
        assert_eq!(drive(&lab, "z:").unwrap(), Path::new("/"));
        assert_eq!(drive(&lab, "d::").unwrap(), Path::new("/dev/example"));
        let start = "REGEDIT4\r\n\r\n[HKEY_CURRENT_USER\\Software\\Wine\\Mac Driver]\r\n\"RetinaMode\"=\"y\"\r\n";
        assert!(lab.read("registry").starts_with(start));
        let left = fs::read_dir(lab.path("prefix/drive_c")).unwrap().flatten();
        assert_eq!(
            left.map(|item| item.file_name()).collect::<Vec<_>>(),
            ["keep"]
        );
    }
}

#[test]
fn a_failed_installer_is_reported_after_the_cleanup() {
    for (status, shown) in [("exit 67", "status 67"), ("kill -9 $$", "status -9")] {
        let mut lab = installer();
        lab.env.push(("FAKE_RUN", status.into()));
        let answer = install(&lab, &[]);
        assert!(answer.failed("failed").contains(shown));
        assert!(lab.read("calls").ends_with("server -w\nserver -k\n"));
        assert_eq!((drive(&lab, "d:"), drive(&lab, "h:")), (None, None));
        assert_eq!(drive(&lab, "z:").unwrap(), Path::new("/"));
    }
}

#[test]
fn a_server_that_does_not_stop_keeps_the_drives() {
    let mut lab = installer();
    lab.env
        .push(("FAKE_STOP", "echo 'still running' >&2; exit 7".into()));
    let answer = install(&lab, &[]);
    assert!(
        answer.failed("failed").contains("status 7") && answer.errors.contains("still running")
    );
    assert_eq!(drive(&lab, "d:").unwrap(), lab.path("носитель and spaces"));
    assert_eq!(drive(&lab, "h:").unwrap(), lab.path("home"));
    assert_eq!(drive(&lab, "z:"), None);
}

#[test]
fn a_home_drive_of_somebody_else_is_not_replaced() {
    for (name, target) in [("h:", "/Volumes/keep"), ("h::", "/dev/device")] {
        let lab = installer();
        symlink(target, lab.path("prefix/dosdevices").join(name)).unwrap();
        install(&lab, &[]).failed("failed");
        assert!(!lab.read("calls").contains("setup.exe"));
        assert_eq!(drive(&lab, name).unwrap(), Path::new(target));
        assert_eq!(drive(&lab, "z:").unwrap(), Path::new("/"));
    }
}

#[test]
fn an_installation_waits_for_every_lock_of_its_prefix() {
    let lab = installer();
    let (prefix, lock) = (lab.path("prefix"), lab.path("second.lock"));
    lab.save(&json!({"runtime_app": lab.path("Wine.app"), "prefix": prefix, "lock": lab.path("first.lock"),
                     "programs": [{"prefix": prefix, "lock": lock},
                                  {"prefix": lab.path("another"), "lock": lab.path("other.lock")}]}));
    let other = File::create(lab.path("other.lock")).unwrap();
    other.lock().unwrap();
    let held = File::create(&lock).unwrap();
    held.lock().unwrap();
    let child = lab.start("programs", &install_args(&lab, &[]));
    std::thread::sleep(Duration::from_millis(400));
    assert_eq!(lab.read("calls"), "", "the installation did not wait");
    drop(held);
    Answer::of(child).finished();
}

#[test]
fn the_locks_are_held_while_the_installer_runs() {
    let mut lab = installer();
    let run = "touch \"$FAKE/running\"; while [ ! -e \"$FAKE/go\" ]; do sleep 0.02; done";
    lab.env.push(("FAKE_RUN", run.into()));
    let child = lab.start("programs", &install_args(&lab, &[]));
    wait_for(&lab.path("running"));
    let lock = File::options()
        .write(true)
        .open(lab.path("prefix/.swv3-fex.lock"))
        .unwrap();
    assert!(lock.try_lock().is_err());
    lab.put("go", "");
    Answer::of(child).finished();
    assert!(lock.try_lock().is_ok());
}

/// The installer runs until it is told to stop; the server takes a moment to stop it.
fn cancel(repeat: bool, during_stop: bool, stop_status: &str) -> (Lab, Answer) {
    let mut lab = installer();
    let run = if during_stop {
        "touch \"$FAKE/ready\""
    } else {
        "touch \"$FAKE/ready\"; exec sleep 30"
    };
    lab.env.push(("FAKE_RUN", run.into()));
    let stop =
        format!("touch \"$FAKE/stopping\"; sleep 0.6; {stop_status}; touch \"$FAKE/stopped\"");
    lab.env.push(("FAKE_STOP", stop));
    let start = Instant::now();
    let child = lab.start("programs", &install_args(&lab, &[]));
    wait_for(&lab.path(if during_stop { "stopping" } else { "ready" }));
    terminate(&child);
    if repeat {
        wait_for(&lab.path("stopping"));
        terminate(&child);
    }
    let answer = Answer::of(child);
    assert!(start.elapsed() < Duration::from_secs(10));
    (lab, answer)
}

#[test]
fn a_cancel_cleans_up_and_a_second_one_does_not_interrupt_it() {
    for repeat in [false, true] {
        let (lab, answer) = cancel(repeat, false, ":");
        assert_eq!(answer.last(), &json!({"error": "cancelled"}));
        assert_eq!(answer.code, Some(1));
        assert!(lab.path("stopped").exists(), "the cleanup was interrupted");
        assert_eq!((drive(&lab, "d:"), drive(&lab, "h:")), (None, None));
        assert_eq!(drive(&lab, "z:").unwrap(), Path::new("/"));
    }
}

#[test]
fn an_incomplete_cleanup_after_a_cancel_keeps_the_drives() {
    let failed = cancel(true, false, "echo broken >&2; exit 7");
    assert!(failed.1.failed("failed").contains("status 7"));
    let interrupted = cancel(false, true, ":");
    assert!(interrupted.1.failed("failed").contains("interrupted"));
    for (lab, _) in [failed, interrupted] {
        assert_eq!(drive(&lab, "d:").unwrap(), lab.path("носитель and spaces"));
        assert_eq!(drive(&lab, "h:").unwrap(), lab.path("home"));
        assert_eq!(drive(&lab, "z:"), None);
    }
}

/// Whether the disk has the 25 GB that a new prefix needs.
fn space(lab: &Lab) -> bool {
    let output = std::process::Command::new("df")
        .arg("-Pk")
        .arg(&lab.root)
        .output()
        .unwrap();
    let text = String::from_utf8(output.stdout).unwrap();
    let free: u64 = text
        .lines()
        .last()
        .unwrap()
        .split_whitespace()
        .nth(3)
        .unwrap()
        .parse()
        .unwrap();
    let enough = free > 26 << 20;
    if !enough {
        eprintln!("SKIPPED: a new prefix needs 25 GB of free space");
    }
    enough
}

/// A complete kit of SOLIDWORKS 2024: the 2025 one would download WebView2.
fn kit(lab: &Lab) -> String {
    for file in [
        "setup.exe",
        "sldim/sldim.exe",
        "swwi/data/solidworks.msi",
        "swwi/data/data1.cab",
    ] {
        lab.put(&format!("kit/{file}"), "x");
    }
    lab.put("kit/swdata99.id", "SOLIDWORKS 2024 SP3.0");
    lab.arg("kit")
}

fn new_installation(lab: &Lab, prefix: &str) -> Answer {
    let mut args = lab.wine("install", prefix);
    args.extend([
        "--installer".into(),
        kit(lab),
        "--kit-year".into(),
        "2024".into(),
        "--new-prefix".into(),
    ]);
    lab.programs(&args)
}

#[test]
fn a_new_prefix_is_made_and_isolated_from_the_mac() {
    let mut lab = installer();
    if !space(&lab) {
        return;
    }
    lab.put("module", module(32, 3));
    let made = "d=\"$WINEPREFIX/drive_c/Program Files/SOLIDWORKS\"; mkdir -p \"$d\"; \
                cp \"$FAKE/module\" \"$d/SLDWORKS.exe\"";
    lab.env.push(("FAKE_RUN", made.into()));
    let answer = new_installation(&lab, "places/SOLIDWORKS 2024");
    let program = json!([{"year": 2024, "version": "32.3", "program": "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe"}]);
    let last = answer.finished();
    assert_eq!((&last["programs"], &last["new"]), (&program, &program));
    let documents = lab.path("places/SOLIDWORKS 2024/drive_c/users/user/Documents");
    assert!(
        documents.is_dir() && !documents.is_symlink(),
        "the profile links to the Mac"
    );
    let calls = lab.calls();
    assert!(
        calls[0].contains("run wineboot --init\n")
            && calls[0].contains("WINEDLLOVERRIDES=mscoree=;mshtml=\n")
    );
    assert!(!lab.read("calls").contains("drive h:"));
}

#[test]
fn a_new_prefix_does_not_touch_another_installation() {
    let lab = installer();
    lab.put("prefix/system.reg", "protected");
    fs::create_dir(lab.path("empty")).unwrap();
    new_installation(&lab, "prefix/subdirectory").failed("inside");
    new_installation(&lab, "kit").failed("inside");
    symlink("/no/such/place", lab.path("dangling")).unwrap();
    for name in ["prefix", "empty", "dangling"] {
        if name != "dangling" || space(&lab) {
            new_installation(&lab, name).failed("exists");
        }
    }
    assert_eq!(lab.read("prefix/system.reg"), "protected");
    assert!(!lab.path("prefix/subdirectory").exists());
    assert_eq!(lab.read("calls"), "");
}

#[test]
fn a_known_failure_of_the_vendors_installer_is_named() {
    let mut lab = installer();
    let logs =
        "drive_c/users/user/AppData/Roaming/SOLIDWORKS/Installation Logs/2024 SP3/Other Logs";
    let run = format!(
        "d=\"$WINEPREFIX/{logs}\"; mkdir -p \"$d\"; echo 'Failed to create WebViewController' > \"$d/sldIMLog_1.txt\""
    );
    lab.env.push(("FAKE_RUN", run));
    let kit = kit(&lab);
    let mut args = lab.wine("install", "prefix");
    args.extend([
        "--installer".into(),
        kit,
        "--kit-year".into(),
        "2024".into(),
    ]);
    lab.programs(&args).failed("webView");
}

#[test]
fn an_incomplete_kit_is_refused_before_anything_starts() {
    let lab = installer();
    let answer = install(&lab, &["--kit-year", "2025", "--new-prefix"]);
    assert!(answer.failed("media").contains("Missing from this folder"));
    assert_eq!(lab.read("calls"), "");
}

#[test]
fn components_are_copied_only_from_a_prefix_at_rest() {
    let lab = installer();
    if !space(&lab) {
        return;
    }
    symlink("../drive_c", lab.path("prefix/dosdevices/c:")).unwrap();
    symlink(
        lab.path("prefix/drive_c/keep"),
        lab.path("prefix/drive_c/link"),
    )
    .unwrap();
    let mut args = lab.wine("install", "second");
    let media = lab.arg("носитель and spaces/setup.exe");
    args.extend([
        "--installer".into(),
        media,
        "--from".into(),
        lab.arg("prefix"),
    ]);
    let lock = File::create(lab.path("prefix/.swv3-fex.lock")).unwrap();
    lock.lock().unwrap();
    lab.programs(&args).failed("busy");
    assert!(!lab.path("second").exists());
    drop(lock);
    assert_eq!(lab.programs(&args).stages().first(), Some(&"components"));
    assert_eq!(
        link(&lab.path("second/drive_c/link")).unwrap(),
        lab.path("second/drive_c/keep")
    );
    assert_eq!(
        link(&lab.path("second/dosdevices/c:")).unwrap(),
        Path::new("../drive_c")
    );
    assert_eq!(link(&lab.path("second/dosdevices/z:")), None);
    assert!(lab.path("prefix/dosdevices/z:").is_symlink());
}

// Running

fn game() -> Lab {
    let lab = installer();
    lab.put("prefix/drive_c/Games/game.EXE", "MZ");
    lab.put("Downloads/tool.exe", "MZ");
    let mut manifest = serde_json::Map::new();
    for name in [
        "aarch64-unix/libcadmetalgl.dylib",
        "aarch64-unix/cadmetalgl.so",
        "aarch64-windows/opengl32.dll",
        "aarch64-windows/cadmetalgl.dll",
        "i386-windows/opengl32.dll",
        "i386-windows/cadmetalgl.dll",
    ] {
        lab.put(&format!("overlay/{name}"), [1, 2, 3, 4]);
        let sum = "9f64a747e1b97f131fabb6b447296c9b6f0201e79fb3c5356e6c77e89b6a806a";
        manifest.insert(name.into(), sum.into());
    }
    lab.put("overlay/manifest.json", Value::from(manifest).to_string());
    lab
}

fn start(lab: &Lab, program: &str, more: &[&str]) -> Answer {
    let mut args = lab.wine("run", "prefix");
    args.extend(["--overlay".into(), lab.arg("overlay"), lab.arg(program)]);
    args.extend(strings(more));
    lab.programs(&args)
}

#[test]
fn a_program_runs_with_the_generic_profile() {
    let mut lab = game();
    lab.env.push(("FAKE_RUN", "exit 3".into()));
    let answer = start(
        &lab,
        "prefix/drive_c/Games/game.EXE",
        &["--locale", "ru_RU"],
    );
    assert_eq!(answer.finished(), &json!({"finished": true, "status": 3}));
    assert_eq!(answer.stages(), ["running"]);
    let call = lab.read("calls");
    assert!(
        call.starts_with("run C:\\Games\\game.EXE\n") && call.ends_with("end\nserver -w\n"),
        "{call}"
    );
    let overrides = "WINEDLLOVERRIDES=concrt140=n,b;winedbg.exe=d;opengl32=n,b;cadmetalgl=n,b\n";
    for line in [
        format!("in {}\n", lab.arg("prefix/drive_c/Games")),
        format!("WINEDLLPATH={}\n", lab.arg("overlay")),
        overrides.into(),
        "CADNATIVEUI_WINDOW_TREE_CACHE=1\n".into(),
        "SWV3_WMGL_ZORDER_CLIP=1\n".into(),
        "LANG=ru_RU.UTF-8\n".into(),
    ] {
        assert!(call.contains(&line), "{line} is not in {call}");
    }
    assert!(!call.contains("CADNATIVEUI_SW_COMPAT") && !call.contains("CADNATIVEUI_NATIVE_MENU"));
}

#[test]
fn a_program_outside_gets_a_drive_only_while_it_runs() {
    let lab = game();
    start(&lab, "Downloads/tool.exe", &[]).finished();
    let call = lab.read("calls");
    assert!(
        call.contains("run D:\\tool.exe\n")
            && call.contains(&format!("drive d: {}\n", lab.arg("Downloads")))
    );
    assert_eq!(drive(&lab, "d:"), None);
    assert_eq!(drive(&lab, "z:").unwrap(), Path::new("/"));
}

#[test]
fn a_cancelled_program_stops_the_session() {
    let mut lab = game();
    lab.env
        .push(("FAKE_RUN", "touch \"$FAKE/ready\"; exec sleep 30".into()));
    let mut args = lab.wine("run", "prefix");
    args.extend([
        "--overlay".into(),
        lab.arg("overlay"),
        lab.arg("Downloads/tool.exe"),
    ]);
    let child = lab.start("programs", &args);
    wait_for(&lab.path("ready"));
    terminate(&child);
    assert_eq!(Answer::of(child).last(), &json!({"error": "cancelled"}));
    assert!(lab.read("calls").ends_with("server -k\n"));
    assert_eq!(drive(&lab, "d:"), None);
}

#[test]
fn refuses_what_is_not_a_program_or_a_prefix() {
    let lab = game();
    lab.put("notes.txt", "x");
    start(&lab, "notes.txt", &[]).failed("program");
    start(&lab, "absent.exe", &[]).failed("missing");
    start(&lab, "overlay", &[]).failed("program");
    assert_eq!(
        start(&lab, "Downloads/tool.exe", &["--locale", "ru; rm"]).code,
        Some(2)
    );
    let lab = game();
    fs::rename(lab.path("prefix/system.reg"), lab.path("aside")).unwrap();
    start(&lab, "Downloads/tool.exe", &[]).failed("prefix");
    assert_eq!(lab.read("calls"), "");
}

// Finding

#[test]
fn finds_the_installed_versions() {
    let lab = Lab::new();
    let programs = "prefix/drive_c/Program Files";
    lab.put(
        &format!("{programs}/SOLIDWORKS/SLDWORKS.exe"),
        module(33, 5),
    );
    lab.put(
        &format!("{programs}/SOLIDWORKS Corp/SOLIDWORKS/SLDWORKS.exe"),
        module(35, 0),
    );
    lab.put(&format!("{programs}/Old/SLDWORKS.exe"), module(20, 0));
    lab.put(&format!("{programs}/Bad/SLDWORKS.exe"), "not a module");
    lab.put(
        &format!("{programs}/Too/Deep/Down/SLDWORKS.exe"),
        module(33, 0),
    );
    fs::create_dir(lab.path("empty")).unwrap();
    let answer = lab.call(&["scan", "@prefix/", "@empty", "@absent"]);
    let program = |year, version, folder: &str| {
        let program = format!("drive_c/Program Files/{folder}/SLDWORKS.exe");
        json!({"year": year, "version": version, "toolbox": false, "program": program})
    };
    let found = [
        program(2027, "35.0", "SOLIDWORKS Corp/SOLIDWORKS"),
        program(2025, "33.5", "SOLIDWORKS"),
    ];
    let expected = json!([
        {"prefix": lab.path("prefix"), "programs": found},
        {"prefix": lab.path("empty"), "programs": []},
        {"prefix": lab.path("absent"), "programs": []},
    ]);
    assert_eq!(answer.finished()["prefixes"], expected);
}

#[test]
fn wrong_arguments_are_told_apart_from_problems() {
    let lab = Lab::new();
    for args in [
        &["scan"][..],
        &["unknown"],
        &["move", "a", "b"],
        &["recover"],
        &["install", "--config", "x"],
        &["discard", "--config", "x"],
    ] {
        assert_eq!(lab.call(args).code, Some(2), "{args:?}");
    }
}

// Toolbox

fn toolbox(setting: &str, year: &str) -> Lab {
    let lab = Lab::new();
    lab.put(
        "prefix/drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe",
        module(33, 5),
    );
    lab.put(
        "prefix/drive_c/SOLIDWORKS Data/lang/english/swbrowser.sldedb",
        "",
    );
    fs::create_dir(lab.path("prefix/dosdevices")).unwrap();
    symlink("../drive_c", lab.path("prefix/dosdevices/c:")).unwrap();
    let registry = format!(
        "[Software\\\\SolidWorks\\\\SOLIDWORKS 2025\\\\General] 179\n#time=1\n\"Other\"=dword:00000001\n\
         \"Toolbox Data Location\"=\"{setting}\"\n\n[Software\\\\Wine] 1\n"
    );
    lab.put("prefix/user.reg", registry);
    lab.save(
        &json!({"runtime_app": lab.path("Wine.app"), "prefix": lab.path("prefix"), "year": 2025}),
    );
    toolbox_kit(&lab, year);
    lab
}

fn toolbox_kit(lab: &Lab, year: &str) {
    let files: [(&str, &[u8]); 4] = [
        ("ISO/bolts/bolt.sldprt", b"model"),
        ("../../outside.sldprt", b"bad"),
        ("ISO/empty/", b""),
        ("ISO\\nuts\\big nut.SLDPRT", &[b'n'; 100_000]),
    ];
    lab.put(&format!("kits/SW {year}/Toolbox/iso.zip"), zip(&files));
    lab.put(
        &format!("kits/SW {year}/Toolbox/notes.zip"),
        "not an archive",
    );
    let note: Vec<u8> = std::iter::once(0xFEFF)
        .chain(format!("Release = {year}0-40500-110\r\n").encode_utf16())
        .flat_map(u16::to_le_bytes)
        .collect();
    lab.put(
        &format!("kits/SW {year}/CheckFile_Toolbox_iso.exe.dat"),
        note,
    );
}

fn add_toolbox(lab: &Lab, kit: &str) -> Answer {
    let mut args = lab.wine("toolbox", "prefix");
    args.push(lab.arg(kit));
    lab.programs(&args)
}

fn has_toolbox(lab: &Lab) -> bool {
    lab.call(&["scan", "@prefix"]).finished()["prefixes"][0]["programs"][0]["toolbox"] == true
}

#[test]
fn toolbox_models_are_added_and_sizes_stay() {
    let lab = toolbox(r"C:\\SOLIDWORKS Data", "2025");
    let browser = "prefix/drive_c/SOLIDWORKS Data/browser";
    assert!(!has_toolbox(&lab));
    let answer = add_toolbox(&lab, "kits/SW 2025");
    assert_eq!(
        answer.finished(),
        &json!({"finished": true, "path": lab.path(browser), "count": 2})
    );
    assert!(has_toolbox(&lab));
    let nut = format!("{browser}/ISO/nuts/big nut.SLDPRT");
    assert_eq!(
        lab.read(&format!("{browser}/ISO/bolts/bolt.sldprt")),
        "model"
    );
    assert_eq!(lab.read(&nut).len(), 100_000);
    assert!(
        !lab.path("prefix/outside.sldprt").exists()
            && !lab.path("prefix/drive_c/outside.sldprt").exists()
    );
    let registry = lab.read("registry");
    assert!(registry.contains("Toolbox Browser]") && !registry.contains("Data Location"));
    assert!(lab.read("calls").ends_with("server -k\n"));
    // A model with the user's sizes stays, the list of an empty folder goes.
    lab.put(&format!("{browser}/ISO/bolts/bolt.sldprt"), "with sizes");
    fs::rename(lab.path(&nut), lab.path("aside")).unwrap();
    lab.put(&format!("{browser}/ToolboxFiles.index"), "empty");
    assert_eq!(add_toolbox(&lab, "kits").finished()["count"], 1);
    assert_eq!(
        lab.read(&format!("{browser}/ISO/bolts/bolt.sldprt")),
        "with sizes"
    );
    assert!(!lab.path(&format!("{browser}/ToolboxFiles.index")).exists());
}

#[test]
fn a_relative_toolbox_folder_is_repaired() {
    let lab = toolbox("SOLIDWORKS Data", "2025");
    add_toolbox(&lab, "kits/SW 2025/Toolbox").finished();
    assert!(lab
        .path("prefix/drive_c/SOLIDWORKS Data/browser/ISO/bolts/bolt.sldprt")
        .exists());
    let expected = "[HKEY_CURRENT_USER\\Software\\SolidWorks\\SOLIDWORKS 2025\\General]\r\n\
                    \"Toolbox Data Location\"=\"C:\\\\SOLIDWORKS Data\"\r\n";
    assert!(lab.read("registry").contains(expected));
}

#[test]
fn refuses_a_kit_without_the_right_toolbox() {
    let lab = toolbox(r"C:\\SOLIDWORKS Data", "2024");
    assert_eq!(
        add_toolbox(&lab, "kits/SW 2024").failed("toolboxYear"),
        "SOLIDWORKS 2024"
    );
    assert_eq!(
        add_toolbox(&lab, "kits").failed("toolboxYear"),
        "SOLIDWORKS 2024"
    );
    add_toolbox(&lab, "home").failed("toolboxKit");
    toolbox_kit(&lab, "2025");
    fs::rename(
        lab.path("prefix/drive_c/SOLIDWORKS Data/lang"),
        lab.path("aside"),
    )
    .unwrap();
    add_toolbox(&lab, "kits").failed("toolboxData");
    assert_eq!(lab.read("calls"), "");
}

#[test]
fn a_damaged_toolbox_archive_leaves_no_half_model() {
    let lab = toolbox(r"C:\\SOLIDWORKS Data", "2025");
    let mut data = zip(&[("ISO/bolt.sldprt", b"model")]);
    data[30 + 15] ^= 1; // the first byte of the contents
    lab.put("kits/SW 2025/Toolbox/iso.zip", data);
    assert_eq!(add_toolbox(&lab, "kits").code, Some(1));
    let folder = lab.path("prefix/drive_c/SOLIDWORKS Data/browser/ISO");
    assert_eq!(fs::read_dir(folder).unwrap().count(), 0);
}

// Quick start

const IMAGES: &str = "prefix/drive_c/windows/assembly/NativeImages_v4.0.30319_64";
const FOLDER: &str = "prefix/drive_c/Program Files/SOLIDWORKS";

/// The stand-in makes or takes away an image, or fails for "Broken".
fn dotnet() -> Lab {
    let mut lab = Lab::new();
    let ngen = r#"name=${3##*\\}; name=${name%.dll}
image="$WINEPREFIX/drive_c/windows/assembly/NativeImages_v4.0.30319_64/$name/1"
[ "$name" = Broken ] && exit 255
if [ "$2" = install ]; then mkdir -p "$image"; touch "$image/$name.ni.dll"
else mv "$image/$name.ni.dll" "$FAKE/"; fi"#;
    lab.env.push(("FAKE_RUN", ngen.into()));
    lab.put(
        "prefix/drive_c/windows/Microsoft.NET/Framework64/v4.0.30319/ngen.exe",
        "",
    );
    lab.put(&format!("{IMAGES}/Ready/1/Ready.ni.dll"), "");
    lab.put(&format!("{FOLDER}/SLDWORKS.exe"), assembly(true, 0, false));
    for (name, data) in [
        ("First.dll", assembly(false, 1, true)),
        ("Second.dll", assembly(true, 1, true)),
        ("ready.dll", assembly(false, 1, true)),
        ("Broken.dll", assembly(false, 1, true)),
        ("Native.dll", assembly(true, 1, false)),
        ("Narrow.dll", assembly(false, 3, true)),
        ("First.resources.dll", assembly(false, 1, true)),
        ("Junk.dll", b"MZ".to_vec()),
    ] {
        lab.put(&format!("{FOLDER}/{name}"), data);
    }
    fs::create_dir(lab.path("prefix/dosdevices")).unwrap();
    lab.save(&json!({"runtime_app": lab.path("Wine.app"), "prefix": lab.path("prefix")}));
    lab
}

fn prepare(lab: &Lab, more: &[&str]) -> Answer {
    let mut args = lab.wine("prepare", "prefix");
    args.extend(strings(more));
    lab.programs(&args)
}

fn recorded(lab: &Lab) -> Value {
    serde_json::from_str(&lab.read("prefix/.port-native-images.json")).unwrap()
}

#[test]
fn compiles_the_assemblies_then_removes_only_its_own_images() {
    let lab = dotnet();
    assert_eq!(
        prepare(&lab, &["--plan"]).finished(),
        &json!({"finished": true, "count": 3, "added": 0})
    );
    assert_eq!(lab.read("calls"), "");
    let answer = prepare(&lab, &[]);
    assert_eq!(
        answer.finished(),
        &json!({"finished": true, "count": 2, "failed": 1})
    );
    assert_eq!(
        answer.lines[answer.lines.len() - 2],
        json!({"stage": "compile", "bytes": 3, "total": 3})
    );
    let tool = r"C:\windows\Microsoft.NET\Framework64\v4.0.30319\ngen.exe";
    let call = format!("run {tool} install C:\\Program Files\\SOLIDWORKS\\First.dll /nologo\n");
    assert!(lab.read("calls").contains(&call) && lab.read("calls").ends_with("server -w\n"));
    assert_eq!(recorded(&lab)["added"], json!(["First.dll", "Second.dll"]));
    let refused: Vec<_> = recorded(&lab)["refused"]
        .as_object()
        .unwrap()
        .keys()
        .cloned()
        .collect();
    assert_eq!(refused, ["Broken.dll"]);
    assert_eq!(
        prepare(&lab, &[]).finished(),
        &json!({"finished": true, "count": 0, "failed": 0})
    );
    assert_eq!(
        prepare(&lab, &["--undo"]).finished(),
        &json!({"finished": true, "count": 2, "failed": 0})
    );
    assert!(lab.path(&format!("{IMAGES}/Ready/1/Ready.ni.dll")).exists());
    assert!(!lab.path(&format!("{IMAGES}/First/1/First.ni.dll")).exists());
    assert_eq!(recorded(&lab), json!({"added": [], "refused": {}}));
    assert!(
        !lab.read("calls").contains("server -k"),
        "the server was killed"
    );
}

#[test]
fn a_refused_assembly_is_tried_again_once_it_changes() {
    let lab = dotnet();
    prepare(&lab, &[]).finished();
    let mut data = assembly(false, 1, true);
    data.push(0);
    lab.put(&format!("{FOLDER}/Broken.dll"), data);
    assert_eq!(prepare(&lab, &["--plan"]).finished()["count"], 1);
}

#[test]
fn a_cancel_lets_the_running_part_finish() {
    let mut lab = dotnet();
    lab.env
        .last_mut()
        .unwrap()
        .1
        .insert_str(0, "touch \"$FAKE/ready\"; sleep 0.5\n");
    // Without Broken.dll the first part is one that works.
    fs::rename(lab.path(&format!("{FOLDER}/Broken.dll")), lab.path("aside")).unwrap();
    let child = lab.start("programs", &lab.wine("prepare", "prefix"));
    wait_for(&lab.path("ready"));
    terminate(&child);
    assert_eq!(Answer::of(child).last(), &json!({"error": "cancelled"}));
    assert_eq!(lab.read("calls").matches("ngen.exe").count(), 1);
    assert!(lab.read("calls").ends_with("server -w\n"));
    assert_eq!(recorded(&lab)["added"], json!(["First.dll"]));
}

#[test]
fn quick_start_refuses_a_running_program_and_a_prefix_without_dotnet() {
    let lab = dotnet();
    let held = File::create(lab.path("prefix/.swv3-fex.lock")).unwrap();
    held.lock().unwrap();
    prepare(&lab, &[]).failed("busy");
    drop(held);
    fs::rename(
        lab.path("prefix/drive_c/windows/Microsoft.NET"),
        lab.path("aside"),
    )
    .unwrap();
    prepare(&lab, &[]).failed("dotnet");
    assert_eq!(lab.read("calls"), "");
}
