//! What the tests of the program manager share: a scratch folder with a home and stand-ins for Wine, which
//! are shell scripts. No Wine, SOLIDWORKS or ANSYS is needed.
#![allow(dead_code)]
use serde_json::Value;
use std::fs;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::{Duration, Instant};

/// Notes how it was called, makes a prefix for wineboot, and does what $FAKE_RUN says for a program.
const WINE: &str = r#"#!/bin/sh
p="$WINEPREFIX"
{
    printf 'run %s\n' "$*"
    printf 'in %s\n' "$PWD"
    for d in "$p"/dosdevices/*; do printf 'drive %s %s\n' "${d##*/}" "$(readlink "$d")"; done
    env | sort | grep '^\(WINE\|CAD\|LANG\|LC_ALL\|SWV3\|FEX\)'
    printf 'end\n'
} >> "$FAKE/calls"
case "$1" in
    reg) for f in "$p"/drive_c/.setup-*.reg; do cat "$f" >> "$FAKE/registry"; done; exit 0 ;;
    wineboot)
        mkdir -p "$p/drive_c/users/user" "$p/dosdevices"
        ln -s "$HOME" "$p/drive_c/users/user/Documents"
        ln -s ../drive_c "$p/dosdevices/c:"; ln -s / "$p/dosdevices/z:"
        touch "$p/system.reg"; exit 0 ;;
esac
eval "$FAKE_RUN"
exit 0
"#;
const SERVER: &str = r#"#!/bin/sh
printf 'server %s\n' "$*" >> "$FAKE/calls"
[ "$1" = -k ] && eval "$FAKE_STOP"
exit 0
"#;

pub struct Lab {
    pub root: PathBuf,
    pub env: Vec<(&'static str, String)>,
}

static COUNT: AtomicU32 = AtomicU32::new(0);

impl Lab {
    pub fn new() -> Self {
        let number = COUNT.fetch_add(1, Ordering::Relaxed);
        let base = fs::canonicalize(std::env::temp_dir()).unwrap();
        let root = base.join(format!("sw-programs-{}-{number}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        for folder in ["home", "tmp", "cache", "release", "Wine.app/Contents"] {
            fs::create_dir_all(root.join(folder)).unwrap();
        }
        script(&root.join("bin/wine"), WINE);
        script(&root.join("bin/wineserver"), SERVER);
        let text = |name: &str| root.join(name).to_str().unwrap().to_string();
        let env = vec![
            ("HOME", text("home")),
            ("TMPDIR", text("tmp")),
            ("FAKE", root.to_str().unwrap().into()),
            ("SW_SETUP_TEST_WINE", text("bin/wine")),
            // Must not reach a session.
            ("WINEDLLPATH", "/foreign".into()),
            ("FEX_FOREIGN", "1".into()),
        ];
        Lab { root, env }
    }

    pub fn path(&self, name: &str) -> PathBuf {
        self.root.join(name)
    }

    /// The path as an argument.
    pub fn arg(&self, name: &str) -> String {
        self.path(name).to_str().unwrap().into()
    }

    pub fn put(&self, name: &str, data: impl AsRef<[u8]>) -> PathBuf {
        let path = self.path(name);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(&path, data).unwrap();
        path
    }

    pub fn read(&self, name: &str) -> String {
        fs::read_to_string(self.path(name)).unwrap_or_default()
    }

    pub fn config(&self) -> Value {
        serde_json::from_str(&self.read("config.json")).unwrap()
    }

    pub fn save(&self, config: &Value) {
        self.put("config.json", config.to_string());
    }

    /// The options of a command that needs Wine.
    pub fn wine(&self, command: &str, prefix: &str) -> Vec<String> {
        let mut args = vec![command.to_string()];
        for (option, value) in [
            ("--config", "config.json"),
            ("--release", "release"),
            ("--cache", "cache"),
            ("--prefix", prefix),
        ] {
            args.extend([option.to_string(), self.arg(value)]);
        }
        args
    }

    pub fn start(&self, group: &str, args: &[String]) -> Child {
        // SW_SETUP_UNDER_TEST names another program with the same commands to run the same tests on.
        let program =
            std::env::var("SW_SETUP_UNDER_TEST").unwrap_or(env!("CARGO_BIN_EXE_sw-setup").into());
        let mut command = Command::new(program);
        command.arg(group).args(args).envs(self.env.iter().cloned());
        command
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap()
    }

    pub fn run(&self, group: &str, args: &[String]) -> Answer {
        Answer::of(self.start(group, args))
    }

    pub fn programs(&self, args: &[String]) -> Answer {
        self.run("programs", args)
    }

    /// `programs` with paths in the scratch folder: "@name" stands for one.
    pub fn call(&self, args: &[&str]) -> Answer {
        let args: Vec<_> = args
            .iter()
            .map(|arg| {
                arg.strip_prefix('@')
                    .map_or(arg.to_string(), |name| self.arg(name))
            })
            .collect();
        self.programs(&args)
    }

    /// What was asked of the stand-in for Wine, one text for each call.
    pub fn calls(&self) -> Vec<String> {
        self.read("calls")
            .split_inclusive("end\n")
            .map(String::from)
            .collect()
    }
}

impl Drop for Lab {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

#[derive(Debug)]
pub struct Answer {
    pub code: Option<i32>,
    pub lines: Vec<Value>,
    pub errors: String,
}

impl Answer {
    pub fn of(child: Child) -> Self {
        let output = child.wait_with_output().unwrap();
        let text = String::from_utf8(output.stdout).unwrap();
        Answer {
            code: output.status.code(),
            lines: text
                .lines()
                .map(|line| serde_json::from_str(line).unwrap())
                .collect(),
            errors: String::from_utf8_lossy(&output.stderr).into(),
        }
    }

    pub fn last(&self) -> &Value {
        self.lines
            .last()
            .unwrap_or_else(|| panic!("no answer: {}", self.errors))
    }

    #[track_caller]
    pub fn finished(&self) -> &Value {
        assert!(
            self.code == Some(0) && self.last()["finished"] == true,
            "{self:?}"
        );
        self.last()
    }

    #[track_caller]
    pub fn failed(&self, code: &str) -> &str {
        assert!(
            self.code == Some(1) && self.last()["error"] == code,
            "expected {code}: {self:?}"
        );
        self.last()["detail"].as_str().unwrap_or_default()
    }

    pub fn stages(&self) -> Vec<&str> {
        let mut stages: Vec<_> = self
            .lines
            .iter()
            .filter_map(|line| line["stage"].as_str())
            .collect();
        stages.dedup();
        stages
    }
}

/// Copied into place by another process, so that no child of a parallel test holds it open for writing.
pub fn script(path: &Path, text: &str) {
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    let part = path.with_extension("part");
    fs::write(&part, text).unwrap();
    fs::set_permissions(&part, fs::Permissions::from_mode(0o755)).unwrap();
    assert!(Command::new("cp")
        .arg("-p")
        .arg(&part)
        .arg(path)
        .status()
        .unwrap()
        .success());
}

pub fn wait_for(path: &Path) {
    let end = Instant::now() + Duration::from_secs(10);
    while !path.exists() {
        assert!(Instant::now() < end, "{} did not appear", path.display());
        std::thread::sleep(Duration::from_millis(10));
    }
}

pub fn terminate(child: &Child) {
    assert!(Command::new("/bin/kill")
        .arg(child.id().to_string())
        .status()
        .unwrap()
        .success());
}

/// A ZIP archive; every second file is deflated.
pub fn zip(files: &[(&str, &[u8])]) -> Vec<u8> {
    let (mut data, mut list) = (Vec::new(), Vec::new());
    for (index, (name, content)) in files.iter().enumerate() {
        let mut crc = flate2::Crc::new();
        crc.update(content);
        let (method, stored) = if index % 2 == 0 {
            (0u16, content.to_vec())
        } else {
            let mut packer =
                flate2::write::DeflateEncoder::new(Vec::new(), flate2::Compression::default());
            packer.write_all(content).unwrap();
            (8, packer.finish().unwrap())
        };
        let mut common = Vec::new();
        common.extend([20, 0, 0, 0]); // version, flags
        common.extend(method.to_le_bytes());
        common.extend([0; 4]); // date
        common.extend(crc.sum().to_le_bytes());
        common.extend((stored.len() as u32).to_le_bytes());
        common.extend((content.len() as u32).to_le_bytes());
        common.extend((name.len() as u16).to_le_bytes());
        common.extend([0, 0]); // extra
        list.extend(b"PK\x01\x02\x14\x00");
        list.extend(&common);
        list.extend([0; 10]); // comment, disk, attributes
        list.extend((data.len() as u32).to_le_bytes());
        list.extend(name.as_bytes());
        data.extend(b"PK\x03\x04");
        data.extend(&common);
        data.extend(name.as_bytes());
        data.extend(stored);
    }
    let (count, start) = (files.len() as u16, data.len() as u32);
    data.extend(&list);
    data.extend(b"PK\x05\x06\0\0\0\0");
    data.extend(count.to_le_bytes());
    data.extend(count.to_le_bytes());
    data.extend((list.len() as u32).to_le_bytes());
    data.extend(start.to_le_bytes());
    data.extend([0, 0]);
    data
}

fn put16(data: &mut [u8], at: usize, value: u16) {
    data[at..at + 2].copy_from_slice(&value.to_le_bytes());
}

fn put32(data: &mut [u8], at: usize, value: u32) {
    data[at..at + 4].copy_from_slice(&value.to_le_bytes());
}

/// A 64-bit Windows module with nothing but a version resource.
pub fn module(major: u16, minor: u16) -> Vec<u8> {
    const START: usize = 64 + 24 + 240 + 40;
    let mut data = vec![0; START + 88 + 92];
    data[..2].copy_from_slice(b"MZ");
    put32(&mut data, 60, 64);
    data[64..68].copy_from_slice(b"PE\0\0");
    put16(&mut data, 64 + 4, 0x8664);
    put16(&mut data, 64 + 6, 1);
    put16(&mut data, 64 + 20, 240);
    put16(&mut data, 88, 0x20B);
    put32(&mut data, 88 + 112 + 16, 0x1000);
    let row = 88 + 240;
    put32(&mut data, row + 8, 180);
    put32(&mut data, row + 12, 0x1000);
    put32(&mut data, row + 16, 180);
    put32(&mut data, row + 20, START as u32);
    for (table, name, target) in [
        (0, 16, 0x8000_0000 | 24),
        (24, 1, 0x8000_0000 | 48),
        (48, 1033, 72),
    ] {
        put16(&mut data, START + table + 14, 1);
        put32(&mut data, START + table + 16, name);
        put32(&mut data, START + table + 20, target);
    }
    put32(&mut data, START + 72, 0x1000 + 88);
    put32(&mut data, START + 76, 92);
    put32(&mut data, START + 88 + 40, 0xFEEF_04BD);
    put32(
        &mut data,
        START + 88 + 48,
        u32::from(major) << 16 | u32::from(minor),
    );
    data
}

/// A Windows module with a CLR header (or none) and these flags in it.
pub fn assembly(wide: bool, flags: u32, managed: bool) -> Vec<u8> {
    let size: usize = if wide { 240 } else { 224 };
    let start = 88 + size + 40;
    let mut data = vec![0; start + 72];
    data[..2].copy_from_slice(b"MZ");
    put32(&mut data, 60, 64);
    data[64..68].copy_from_slice(b"PE\0\0");
    put16(&mut data, 68, if wide { 0x8664 } else { 0x14C });
    put16(&mut data, 70, 1);
    put16(&mut data, 84, size as u16);
    put16(&mut data, 88, if wide { 0x20B } else { 0x10B });
    if managed {
        let at = 88 + if wide { 112 } else { 96 } + 8 * 14;
        put32(&mut data, at, 0x2000);
        put32(&mut data, at + 4, 72);
    }
    let row = 88 + size;
    put32(&mut data, row + 8, 72);
    put32(&mut data, row + 12, 0x2000);
    put32(&mut data, row + 16, 72);
    put32(&mut data, row + 20, start as u32);
    put32(&mut data, start + 16, flags);
    data
}
