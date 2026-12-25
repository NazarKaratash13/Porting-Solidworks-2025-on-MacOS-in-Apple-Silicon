//! Moving the installation, going back, and finishing what was interrupted.
mod common;
use common::{module, Answer, Lab};
use serde_json::{json, Value};
use std::fs::{self, File};
use std::os::unix::fs::{symlink, MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::Command;

const PROGRAM: &str = "drive_c/Program Files/SOLIDWORKS";

struct Move {
    lab: Lab,
    prefix: PathBuf,
}

fn installation() -> Move {
    let lab = Lab::new();
    let prefix = lab.path("old/prefix");
    lab.put(&format!("old/prefix/{PROGRAM}/SLDWORKS.exe"), module(33, 5));
    lab.put(&format!("old/prefix/{PROGRAM}/lang/й.txt"), "text");
    let tool = lab.put(&format!("old/prefix/{PROGRAM}/tool"), "#!/bin/sh\n");
    fs::set_permissions(tool, fs::Permissions::from_mode(0o755)).unwrap();
    symlink(prefix.join(PROGRAM).join("lang"), prefix.join("inside")).unwrap();
    symlink("drive_c", prefix.join("relative")).unwrap();
    symlink("/usr/bin/true", prefix.join("outside")).unwrap();
    fs::create_dir(lab.path("new")).unwrap();
    lab.save(&json!({
        "prefix": prefix, "runtime_app": lab.path("Wine.app"), "lock": lab.path("main.lock"), "язык": "русский",
        "programs": [{"id": "solidworks-2024", "year": 2024, "prefix": prefix.join("nested")}],
    }));
    Move { lab, prefix }
}

/// Another file system: a disk image on the Mac, the memory disk elsewhere.
struct Disk(PathBuf);

impl Disk {
    fn new(lab: &Lab) -> Option<Self> {
        if cfg!(target_os = "macos") {
            let (image, mount) = (lab.path("disk.dmg"), lab.path("disk"));
            fs::create_dir(&mount).unwrap();
            let hdiutil = |args: &[&str], path: &Path| {
                assert!(Command::new("hdiutil")
                    .args(args)
                    .arg(path)
                    .status()
                    .unwrap()
                    .success());
            };
            let create = "create -quiet -size 1200m -type SPARSE -fs APFS -volname SWTEST";
            hdiutil(&create.split(' ').collect::<Vec<_>>(), &image);
            let place = mount.to_str().unwrap();
            hdiutil(
                &["attach", "-quiet", "-nobrowse", "-mountpoint", place],
                &lab.path("disk.dmg.sparseimage"),
            );
            return Some(Disk(mount));
        }
        let memory = Path::new("/dev/shm");
        if !memory.is_dir()
            || fs::metadata(memory).unwrap().dev() == fs::metadata(&lab.root).unwrap().dev()
        {
            eprintln!("SKIPPED: no second file system");
            return None;
        }
        let folder = memory.join(lab.root.file_name().unwrap());
        fs::create_dir(&folder).unwrap();
        Some(Disk(folder))
    }
}

impl Drop for Disk {
    fn drop(&mut self) {
        if cfg!(target_os = "macos") {
            let _ = Command::new("hdiutil")
                .args(["detach", "-quiet", "-force"])
                .arg(&self.0)
                .status();
        } else {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
}

impl Move {
    fn call(&self, command: &str, args: &[&Path]) -> Answer {
        let mut all = vec![
            command.to_string(),
            "--config".into(),
            self.lab.arg("config.json"),
        ];
        all.extend(args.iter().map(|arg| arg.to_str().unwrap().to_string()));
        self.lab.programs(&all)
    }

    #[track_caller]
    fn check_moved(&self, target: &Path) {
        assert!(!self.prefix.exists());
        let config = self.lab.config();
        assert_eq!(config["prefix"], json!(target));
        assert_eq!(
            config["programs"][0]["prefix"],
            json!(target.join("nested"))
        );
        assert_eq!(config["runtime_app"], json!(self.lab.path("Wine.app")));
        assert_eq!(config["язык"], "русский");
        assert!(config["moving"].is_null());
        assert_eq!(
            fs::read_link(target.join("inside")).unwrap(),
            target.join(PROGRAM).join("lang")
        );
        assert_eq!(
            fs::read_link(target.join("relative")).unwrap(),
            Path::new("drive_c")
        );
        assert_eq!(
            fs::read_link(target.join("outside")).unwrap(),
            Path::new("/usr/bin/true")
        );
        assert_eq!(
            fs::read_to_string(target.join("inside/й.txt")).unwrap(),
            "text"
        );
        assert_eq!(
            fs::metadata(target.join(PROGRAM).join("tool"))
                .unwrap()
                .mode()
                & 0o777,
            0o755
        );
    }

    fn intact(&self) -> bool {
        fs::read_to_string(self.prefix.join("inside/й.txt")).is_ok_and(|text| text == "text")
    }

    /// Moves the prefix to another disk with the old folder kept.
    fn keep(&self, disk: &Disk) -> PathBuf {
        fs::write(self.prefix.join("system.reg"), "WINE REGISTRY").unwrap();
        let target = disk.0.join("SOLIDWORKS 2025");
        let answer = self.call(
            "move",
            &[
                Path::new("--keep-old"),
                Path::new("--name"),
                Path::new("SOLIDWORKS 2025"),
                &self.prefix,
                &disk.0,
            ],
        );
        assert_eq!(
            answer.finished(),
            &json!({"finished": true, "path": target, "left": self.prefix})
        );
        target
    }
}

#[test]
fn moves_on_the_same_disk() {
    let m = installation();
    let order = |config: &Value| {
        config
            .as_object()
            .unwrap()
            .keys()
            .cloned()
            .collect::<Vec<_>>()
    };
    let before = order(&m.lab.config());
    let target = m.lab.path("new/SOLIDWORKS 2025");
    let args = [
        Path::new("--name"),
        Path::new("SOLIDWORKS 2025"),
        &m.prefix,
        &m.lab.path("new"),
    ];
    let answer = m.call("move", &args);
    assert_eq!(
        answer.finished(),
        &json!({"finished": true, "path": target, "left": null})
    );
    m.check_moved(&target);
    assert_eq!(order(&m.lab.config()), before);
    let mode = fs::metadata(m.lab.path("config.json")).unwrap().mode();
    assert_eq!(mode & 0o777, 0o600);
}

#[test]
fn moves_to_another_disk_and_deletes_the_old_folder() {
    let m = installation();
    let Some(disk) = Disk::new(&m.lab) else {
        return;
    };
    let answer = m.call("move", &[&m.prefix, &disk.0]);
    assert_eq!(
        answer.finished(),
        &json!({"finished": true, "path": disk.0.join("prefix"), "left": null})
    );
    assert_eq!(answer.stages().last(), Some(&"clean"));
    m.check_moved(&disk.0.join("prefix"));
}

/// A large sparse file keeps the comparison busy long enough to cancel in it.
#[cfg(target_os = "linux")]
#[test]
fn a_cancelled_move_changes_nothing() {
    use std::io::{BufRead, BufReader};
    let m = installation();
    let Some(disk) = Disk::new(&m.lab) else {
        return;
    };
    File::create(m.prefix.join("large"))
        .unwrap()
        .set_len(6 << 30)
        .unwrap();
    let before = m.lab.config();
    let args = [
        "move",
        "--config",
        &m.lab.arg("config.json"),
        m.prefix.to_str().unwrap(),
        disk.0.to_str().unwrap(),
    ];
    let mut child = m.lab.start("programs", &args.map(String::from));
    let mut lines = BufReader::new(child.stdout.take().unwrap())
        .lines()
        .map_while(Result::ok);
    assert!(lines.any(|line| line.contains("verify")));
    common::terminate(&child);
    let last: Value = serde_json::from_str(&lines.last().unwrap()).unwrap();
    assert_eq!(last, json!({"error": "cancelled"}));
    assert_eq!(child.wait().unwrap().code(), Some(1));
    assert_eq!(m.lab.config(), before);
    assert!(m.intact());
    assert_eq!(
        fs::read_dir(&disk.0).unwrap().count(),
        0,
        "a partial copy stays"
    );
}

#[test]
fn refuses_places_and_a_running_program() {
    let m = installation();
    fs::create_dir(m.lab.path("new/prefix")).unwrap();
    m.call("move", &[&m.prefix, &m.lab.path("new")])
        .failed("exists");
    m.call("move", &[&m.prefix, &m.prefix.join("drive_c")])
        .failed("inside");
    m.call("move", &[&m.prefix, &m.lab.path("absent")])
        .failed("missing");
    m.call("move", &[&m.lab.path("absent"), &m.lab.path("new")])
        .failed("missing");
    let cloud = m.lab.path("home/Library/CloudStorage/Drive");
    fs::create_dir_all(&cloud).unwrap();
    m.call("move", &[&m.prefix, &cloud]).failed("place");
    let locks = [m.lab.path("main.lock"), m.prefix.join(".swv3-fex.lock")];
    for path in locks {
        let held = File::create(&path).unwrap();
        held.lock().unwrap();
        m.call("move", &[&m.prefix, &m.lab.root]).failed("busy");
    }
    assert!(m.intact());
    assert!(m.lab.config()["moving"].is_null());
}

#[test]
fn the_old_folder_stays_until_it_is_discarded() {
    let m = installation();
    let Some(disk) = Disk::new(&m.lab) else {
        return;
    };
    let target = m.keep(&disk);
    let config = m.lab.config();
    assert_eq!(config["prefix"], json!(target));
    let id = fs::metadata(&m.prefix).unwrap().ino();
    assert_eq!(
        config["moved"],
        json!([{"from": m.prefix, "to": target, "id": id}])
    );
    assert!(m.intact());
    let answer = m.call("discard", &[&m.prefix]);
    assert_eq!(
        answer.finished(),
        &json!({"finished": true, "path": target, "left": null})
    );
    m.check_moved(&target);
    assert!(m.lab.config()["moved"].is_null());
}

#[test]
fn returns_to_the_old_folder() {
    let m = installation();
    let Some(disk) = Disk::new(&m.lab) else {
        return;
    };
    let before = m.lab.config();
    let target = m.keep(&disk);
    m.call("restore", &[&m.prefix]).finished();
    let config = m.lab.config();
    assert_eq!(config["prefix"], json!(m.prefix));
    assert_eq!(
        (&config["moved"][0]["from"], &config["moved"][0]["to"]),
        (&json!(target), &json!(m.prefix))
    );
    m.call("discard", &[&target]).finished();
    assert!(!target.exists() && m.intact());
    assert_eq!(m.lab.config(), before);
}

#[test]
fn returns_when_the_new_disk_is_gone() {
    let m = installation();
    let Some(disk) = Disk::new(&m.lab) else {
        return;
    };
    let before = m.lab.config();
    let target = m.keep(&disk);
    fs::rename(&target, target.with_file_name("elsewhere")).unwrap();
    m.call("discard", &[&m.prefix]).failed("missing"); // the old folder is the only copy at hand
    assert!(m.intact());
    assert_eq!(
        m.call("restore", &[&m.prefix]).finished()["left"],
        Value::Null
    );
    assert_eq!(m.lab.config(), before);
}

#[test]
fn deletes_only_the_folder_it_left() {
    let m = installation();
    let Some(disk) = Disk::new(&m.lab) else {
        return;
    };
    let target = m.keep(&disk);
    for path in [&m.lab.path("new"), &target, &m.lab.root] {
        m.call("discard", &[path]).failed("missing");
    }
    fs::rename(&m.prefix, m.lab.path("aside")).unwrap();
    m.lab.put("old/prefix/mine.txt", "mine"); // another folder at the old place
    m.call("discard", &[&m.prefix]).finished();
    assert_eq!(m.lab.read("old/prefix/mine.txt"), "mine");
    assert!(m.lab.config()["moved"].is_null());
}

#[test]
fn a_kept_folder_in_use_is_not_deleted() {
    let m = installation();
    let Some(disk) = Disk::new(&m.lab) else {
        return;
    };
    let target = m.keep(&disk);
    let config = m.lab.config();
    let mut used = config.clone();
    used["local_workspace"] = json!(m.prefix.join("drive_c"));
    m.lab.save(&used);
    m.call("discard", &[&m.prefix]).failed("inside");
    m.lab.save(&config);
    for path in [
        m.lab.path("main.lock"),
        target.join(".swv3-fex.lock"),
        m.prefix.join(".swv3-fex.lock"),
    ] {
        let held = File::create(&path).unwrap();
        held.lock().unwrap();
        for command in ["discard", "restore"] {
            m.call(command, &[&m.prefix]).failed("busy");
        }
    }
    assert_eq!(m.lab.config(), config);
    assert!(m.intact());
}

#[test]
fn a_later_move_keeps_track_of_the_old_folder() {
    let m = installation();
    let Some(disk) = Disk::new(&m.lab) else {
        return;
    };
    let target = m.keep(&disk);
    m.call(
        "move",
        &[
            Path::new("--keep-old"),
            Path::new("--name"),
            Path::new("Renamed"),
            &target,
            &disk.0,
        ],
    )
    .finished();
    let renamed = disk.0.join("Renamed");
    let config = m.lab.config();
    assert_eq!(
        (&config["moved"][0]["from"], &config["moved"][0]["to"]),
        (&json!(m.prefix), &json!(renamed))
    );
    assert_eq!(config["moved"].as_array().unwrap().len(), 1);
    m.call("discard", &[&m.prefix]).finished();
    m.check_moved(&renamed);
}

#[test]
fn recovers_an_interrupted_move() {
    let m = installation();
    let (before, target) = (m.lab.config(), m.lab.path("new/SOLIDWORKS 2025"));
    let mut cut = before.clone();
    cut["moving"] = json!({"from": m.prefix, "to": target});
    m.call("recover", &[]).finished();
    assert_eq!(m.lab.config(), before);

    m.lab.save(&cut); // cut off while the copy was made
    let partial = m.lab.put("new/.SOLIDWORKS 2025.partial/file", "");
    m.call("recover", &[]).finished();
    assert_eq!(m.lab.config(), before);
    assert!(!partial.exists() && m.intact());

    m.lab.save(&cut); // cut off after the folder moved
    fs::rename(&m.prefix, &target).unwrap();
    m.call("recover", &[]).finished();
    m.check_moved(&target);
}

#[test]
fn recovers_a_move_cut_off_before_the_configuration() {
    let m = installation();
    let Some(disk) = Disk::new(&m.lab) else {
        return;
    };
    let mut cut = m.lab.config();
    let target = m.keep(&disk);
    cut["moving"] = json!({"from": m.prefix, "to": target});
    m.lab.save(&cut);
    m.call("recover", &[]).finished();
    let config = m.lab.config();
    assert_eq!(
        (&config["prefix"], &config["moved"][0]["from"]),
        (&json!(target), &json!(m.prefix))
    );
    assert!(m.intact());
}

#[test]
fn a_damaged_configuration_is_reported() {
    let m = installation();
    m.lab.put("config.json", "{");
    m.call("move", &[&m.prefix, &m.lab.path("new")])
        .failed("failed");
    fs::remove_file(m.lab.path("config.json")).unwrap();
    let absent = m.call("recover", &[]);
    assert_eq!(absent.failed("missing"), m.lab.arg("config.json"));
    assert!(m.intact());
}
