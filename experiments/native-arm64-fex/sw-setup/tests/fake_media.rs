//! The whole install wizard path on a fake SOLIDWORKS kit, the way the launcher drives sw-setup.
//! No real kit, licence or Wine is needed, so this runs in CI on GitHub's Mac and Linux machines.
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

fn bin() -> &'static str {
    env!("CARGO_BIN_EXE_sw-setup")
}

/// Runs sw-setup; returns its exit status and every JSON line it printed.
fn run(args: &[&str], home: &Path) -> (i32, Vec<Value>) {
    let out = Command::new(bin())
        .args(args)
        .env("HOME", home)
        .output()
        .unwrap();
    let lines = String::from_utf8(out.stdout)
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    (out.status.code().unwrap(), lines)
}

fn last(r: &(i32, Vec<Value>)) -> &Value {
    r.1.last().unwrap()
}

fn scratch(name: &str) -> PathBuf {
    let d = std::env::temp_dir().join(format!("sw-setup-it-{name}-{}", std::process::id()));
    let _ = fs::remove_dir_all(&d);
    fs::create_dir_all(&d).unwrap();
    d
}

/// A kit laid out like "Download and share all files", with Windows spelling and a UTF-16 marker.
fn kit(root: &Path, marker: &str) -> PathBuf {
    let k = root.join("SOLIDWORKS 2025 SP5 kit");
    for d in [
        "sldim",
        "swwi/data",
        "Prerequisites/WebView2",
        "Prerequisites/VCRedist_2019",
    ] {
        fs::create_dir_all(k.join(d)).unwrap();
    }
    fs::write(k.join("Setup.EXE"), b"MZ fake").unwrap();
    fs::write(k.join("sldim/sldim.exe"), b"MZ fake").unwrap();
    fs::write(k.join("swwi/data/SOLIDWORKS.msi"), b"fake msi").unwrap();
    fs::write(k.join("swwi/data/data1.CAB"), b"fake cab").unwrap();
    let utf16: Vec<u8> = [0xff, 0xfe]
        .into_iter()
        .chain(marker.encode_utf16().flat_map(|u| u.to_le_bytes()))
        .collect();
    fs::write(k.join("swdata99.id"), utf16).unwrap();
    k
}

#[test]
fn accepts_a_complete_kit() {
    let d = scratch("ok");
    let k = kit(&d, "Product: SOLIDWORKS 2025 SP5.0 x64");
    let r = run(&["media", k.to_str().unwrap(), "--year", "2025"], &d);
    assert_eq!(r.0, 0, "{:?}", r.1);
    let v = last(&r);
    assert_eq!(v["service_pack"], "5");
    assert!(v["path"].as_str().unwrap().ends_with("Setup.EXE"));
    assert_eq!(v["prerequisites"], serde_json::json!(["webview2", "vc"]));
    assert!(v["total"].as_u64().unwrap() > 0);
    // Choosing the top-level setup.exe is the same kit.
    let r = run(&["media", k.join("Setup.EXE").to_str().unwrap()], &d);
    assert_eq!(r.0, 0);
}

#[test]
fn explains_what_is_wrong_with_a_kit() {
    let d = scratch("bad");
    let k = kit(&d, "SOLIDWORKS 2025 SP4.0");
    let r = run(&["media", k.to_str().unwrap()], &d);
    assert_eq!((r.0, last(&r)["error"].as_str()), (1, Some("media")));
    assert!(last(&r)["detail"].as_str().unwrap().contains("SP4"));

    let k = kit(&scratch("year"), "SOLIDWORKS 2024 SP5");
    assert!(last(&run(&["media", k.to_str().unwrap()], &d))["detail"]
        .as_str()
        .unwrap()
        .contains("2024"));

    let k = kit(&scratch("cab"), "SOLIDWORKS 2025 SP5");
    fs::remove_file(k.join("swwi/data/data1.CAB")).unwrap();
    assert!(last(&run(&["media", k.to_str().unwrap()], &d))["detail"]
        .as_str()
        .unwrap()
        .contains("cabinet"));

    let k = kit(&scratch("missing"), "SOLIDWORKS 2025 SP5");
    fs::write(k.join("sldim/sldim.exe"), b"").unwrap();
    assert!(last(&run(&["media", k.to_str().unwrap()], &d))["detail"]
        .as_str()
        .unwrap()
        .contains("sldim/sldim.exe"));

    let k = kit(&scratch("other"), "SOLIDWORKS 2025 SP5");
    fs::write(k.join("readme.exe"), b"MZ").unwrap();
    assert!(
        last(&run(&["media", k.join("readme.exe").to_str().unwrap()], &d))["detail"]
            .as_str()
            .unwrap()
            .contains("top-level setup.exe")
    );
}

#[cfg(unix)]
#[test]
fn a_link_out_of_the_kit_is_not_followed() {
    let d = scratch("link");
    let k = kit(&d, "SOLIDWORKS 2025 SP5");
    let outside = d.join("elsewhere.msi");
    fs::write(&outside, b"x").unwrap();
    fs::remove_file(k.join("swwi/data/SOLIDWORKS.msi")).unwrap();
    std::os::unix::fs::symlink(&outside, k.join("swwi/data/SOLIDWORKS.msi")).unwrap();
    assert_eq!(run(&["media", k.to_str().unwrap()], &d).0, 1);
}

#[test]
fn space_counts_wine_and_the_installation() {
    let d = scratch("space");
    let r = run(
        &[
            "space",
            d.join("Programs/new").to_str().unwrap(),
            "--free",
            "10000000000",
        ],
        &d,
    );
    assert_eq!(last(&r)["ok"], false);
    assert_eq!(last(&r)["path"], d.to_str().unwrap());
    let r = run(
        &[
            "space",
            d.to_str().unwrap(),
            "--wine-present",
            "--free",
            "40000000000",
        ],
        &d,
    );
    assert_eq!(last(&r)["ok"], true);
    assert_eq!(
        run(&["space", d.to_str().unwrap(), "--free", "lots"], &d).0,
        2
    );
}

/// The five wizard steps, as the launcher's trial mode runs them, with an interruption in the middle.
#[test]
fn trial_mode_walks_the_wizard_and_touches_nothing_else() {
    let d = scratch("trial");
    let home = d.join("home");
    fs::create_dir(&home).unwrap();
    let k = kit(&d, "SOLIDWORKS 2025 SP5");
    let journal = d.join("trial-journal.json");
    let j = journal.to_str().unwrap();
    let rec = |step: &str, extra: &[&str]| {
        let mut args = vec!["journal", "record", j, step, "--dry-run"];
        args.extend_from_slice(extra);
        let r = run(&args, &home);
        assert_eq!(r.0, 0, "{step}: {:?}", r.1);
        last(&r).clone()
    };

    rec("version", &["--year", "2025"]);
    assert_eq!(run(&["media", k.to_str().unwrap()], &home).0, 0);
    rec(
        "media",
        &["--media", k.to_str().unwrap(), "--service-pack", "5"],
    );
    rec("place", &["--folder", d.to_str().unwrap()]);
    // The launcher is closed here; opening it again continues at the installation.
    let v = last(&run(&["journal", "show", j], &home)).clone();
    assert_eq!(v["step"], "install");
    assert_eq!(v["dry_run"], true);

    for step in ["wine", "install", "toolbox", "finish"] {
        let r = run(&["rehearse", step, "--pace-ms", "0"], &home);
        assert_eq!(r.0, 0);
        assert!(r.1.iter().all(|m| m["rehearsal"] == true));
    }
    rec("install", &["--prefix", "/rehearsal/SOLIDWORKS 2025"]);
    let v = rec("finish", &[]);
    assert_eq!(v["step"], "done");

    // A rehearsal leaves the home folder as it was.
    assert_eq!(fs::read_dir(&home).unwrap().count(), 0);
}

#[test]
fn an_error_in_the_trial_shows_its_message() {
    let d = scratch("fail");
    let r = run(
        &[
            "rehearse",
            "install",
            "--pace-ms",
            "0",
            "--fail-at",
            "webView",
        ],
        &d,
    );
    assert_eq!(r.0, 1);
    assert_eq!(
        r.1.iter()
            .filter_map(|m| m["stage"].as_str())
            .collect::<Vec<_>>(),
        ["components", "prefix"]
    );
    assert_eq!(last(&r)["error"], "failed");
}

#[test]
fn cancelling_a_step_keeps_the_journal() {
    let d = scratch("cancel");
    let j = d.join("j.json");
    let js = j.to_str().unwrap();
    for (step, opt, value) in [
        ("version", "--year", "2025"),
        ("media", "--media", d.to_str().unwrap()),
        ("place", "--folder", d.to_str().unwrap()),
    ] {
        assert_eq!(run(&["journal", "record", js, step, opt, value], &d).0, 0);
    }
    assert_eq!(
        run(
            &[
                "journal",
                "attempt",
                js,
                d.join("SOLIDWORKS 2025").to_str().unwrap()
            ],
            &d
        )
        .0,
        0
    );
    let before = fs::read(&j).unwrap();
    // The launcher cancels by terminating the process, as it does with programs.py.
    let mut child = Command::new(bin())
        .args(["rehearse", "install", "--pace-ms", "5000"])
        .stdout(Stdio::null())
        .spawn()
        .unwrap();
    std::thread::sleep(Duration::from_millis(200));
    child.kill().unwrap();
    let started = Instant::now();
    child.wait().unwrap();
    assert!(started.elapsed() < Duration::from_secs(2));
    assert_eq!(fs::read(&j).unwrap(), before);
    let v = last(&run(&["journal", "show", js], &d)).clone();
    assert_eq!(v["step"], "install");
    assert!(v["attempt"].as_str().unwrap().ends_with("SOLIDWORKS 2025"));
}

#[test]
fn the_trial_kit_passes_the_check() {
    let d = scratch("sample");
    let r = run(&["sample-kit", d.to_str().unwrap()], &d);
    assert_eq!(r.0, 0, "{:?}", r.1);
    assert_eq!(last(&r)["service_pack"], "5");
    assert!(last(&r)["total"].as_u64().unwrap() < 4096);
}

#[test]
fn wrong_arguments_are_refused() {
    let d = scratch("args");
    assert_eq!(run(&["media"], &d).0, 2);
    assert_eq!(run(&["media", "x", "--bogus", "1"], &d).0, 2);
    assert_eq!(run(&["nothing"], &d).0, 2);
    assert_eq!(
        last(&run(&["--version"], &d))["version"],
        env!("CARGO_PKG_VERSION")
    );
    assert_eq!(
        run(
            &["journal", "record", d.join("j").to_str().unwrap(), "media"],
            &d
        )
        .0,
        1
    );
}
