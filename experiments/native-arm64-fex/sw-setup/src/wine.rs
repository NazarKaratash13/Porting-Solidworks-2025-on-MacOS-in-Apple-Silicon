//! Wine sessions of the program manager, and the drive letters they use.
use crate::fail::{other, problem, At, Fail, Result};
use crate::files::{expand_home, home, lexists, resolve, resolve_existing, TempFile};
use crate::run::{checked, code, run, to_stderr};
use crate::runtime::release_runtime;
use serde_json::Value;
use std::collections::BTreeMap;
use std::ffi::{OsStr, OsString};
use std::fs::{self, File};
use std::io::{ErrorKind, Read, Seek, Write};
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Duration;

/// The pinned wineserver -k normally waits at most about 10.5 seconds.
const SERVER_STOP_TIMEOUT: Duration = Duration::from_secs(20);

/// Settings of this process that must not reach a session.
const FOREIGN: [&str; 8] = [
    "WINE",
    "FEX",
    "DYLD_",
    "CADNATIVEUI_",
    "CADMETALGL_",
    "SWV3_WMGL_",
    "COR_",
    "CORECLR_",
];

/// The CADMetalGL settings of every session (FLAGS of launch.py, where each is explained).
pub const FLAGS: [(&str, &str); 16] = [
    ("SWV3_WMGL_BATCH_VERTEX3FV", "1"),
    ("SWV3_WMGL_COMPACT_IMMEDIATE", "1"),
    ("SWV3_WMGL_CONTEXT_LOCAL_VERTICES", "1"),
    ("SWV3_WMGL_VERTEX_SPANS", "1"),
    ("SWV3_WMGL_MERGE_IMMEDIATE", "1"),
    ("SWV3_WMGL_ZORDER_CLIP", "1"),
    ("CADMETALGL_COMPACT_NORMALS", "1"),
    ("CADMETALGL_IMMEDIATE_FAST_PATH", "1"),
    ("CADMETALGL_INDEXED_IMMEDIATE", "1"),
    ("CADMETALGL_FUSED_IMMEDIATE", "1"),
    ("CADMETALGL_PARALLEL_IMMEDIATE", "0"),
    ("WINEMETALGL_X87", "0"),
    ("WINEMETALGL_EXTENSIONS_LENGTH", "0"),
    ("WINEMETALGL_SMAA", "1"),
    ("WINEMETALGL_STILL_SAMPLES", "16"),
    ("WINEMETALGL_SHADOW_MAP_SCALE", "2"),
];

/// Which fixes each kind of program runs with. SOLIDWORKS has its own launcher (launch.py: the compatibility
/// win32u, its registry profile, the COM, menu and key bridges), ANSYS Student its runner (ansys.rs).
/// Every other Windows program gets the generic profile (docs/PROFILES.md): the fixes that belong to Wine
/// itself (the window-tree cache, execute-memory tracking, the surface flush) and CADMetalGL for OpenGL,
/// without anything that is specific to SOLIDWORKS.
const GENERIC_PROFILE: [(&str, &str); 6] = [
    ("CADNATIVEUI_TRANSACTIONS", "1"),
    ("CADNATIVEUI_MAC_COMMIT", "1"),
    ("CADNATIVEUI_WINDOW_TREE_CACHE", "1"),
    ("CADNATIVEUI_EXEC_TRACKING", "1"),
    ("CADNATIVEUI_FLUSH_TRYLOCK", "1"),
    (
        "WINEDLLOVERRIDES",
        "concrt140=n,b;winedbg.exe=d;opengl32=n,b;cadmetalgl=n,b",
    ),
];

/// A Wine locale such as ru_RU. The value goes into LANG, so nothing else is accepted.
pub fn is_locale(text: &str) -> bool {
    text.split_once('_').is_some_and(|(language, country)| {
        (2..=3).contains(&language.len())
            && language.bytes().all(|b| b.is_ascii_lowercase())
            && country.len() == 2
            && country.bytes().all(|b| b.is_ascii_uppercase())
    })
}

/// The release, the configuration and the folder of Wine trees that a session is made from.
pub struct Setup<'a> {
    pub cfg: &'a Value,
    pub release: &'a Path,
    pub cache: &'a Path,
}

/// The Wine tree of the release, checked as for a session, in a prefix.
pub struct Wine {
    pub wine: PathBuf,
    pub server: PathBuf,
    pub prefix: PathBuf,
    pub env: BTreeMap<OsString, OsString>,
}

impl Wine {
    /// `overlay` (the CADMetalGL files) selects the generic profile. Without it the session is the
    /// installer's, which has the SOLIDWORKS compatibility win32u.
    pub fn new(
        setup: &Setup,
        prefix: &Path,
        overlay: Option<&Path>,
        locale: Option<&str>,
    ) -> Result<Self> {
        let Some(app) = setup.cfg["runtime_app"].as_str() else {
            return other("The configuration names no Wine runtime (runtime_app)");
        };
        let stock = resolve_existing(&expand_home(app)?)?.join("Contents");
        let wine = release_runtime(setup.release, &stock, setup.cache)?;
        let server = wine.with_file_name("wineserver");
        let mut session = Wine {
            env: BTreeMap::new(),
            prefix: prefix.to_path_buf(),
            wine,
            server,
        };
        for (key, value) in std::env::vars_os() {
            if !FOREIGN
                .iter()
                .any(|start| key.as_encoded_bytes().starts_with(start.as_bytes()))
            {
                session.env.insert(key, value);
            }
        }
        session.set("WINESERVER", session.server.clone());
        session.set("WINEDEBUG", "-all,err+all");
        if let Some(locale) = locale {
            // Wine takes the language of the guest (installers, program menus) from these.
            session.set("LANG", format!("{locale}.UTF-8"));
            session.set("LC_ALL", format!("{locale}.UTF-8"));
        }
        match overlay {
            None => {
                session.set("CADNATIVEUI_SW_COMPAT", "1");
                session.set("CADNATIVEUI_MAC_COMMIT", "1");
            }
            Some(overlay) => {
                for (key, value) in FLAGS.iter().chain(&GENERIC_PROFILE) {
                    session.set(key, value);
                }
                session.set("WINEDLLPATH", overlay);
            }
        }
        Ok(session)
    }

    pub fn set(&mut self, key: &str, value: impl AsRef<OsStr>) {
        self.env.insert(key.into(), value.as_ref().into());
    }

    /// A program of the session, with its output in our log.
    pub fn command(&self, program: &Path) -> Result<Command> {
        let mut command = Command::new(program);
        command
            .env_clear()
            .envs(&self.env)
            .env("WINEPREFIX", &self.prefix);
        command.stdout(to_stderr()?).stderr(to_stderr()?);
        Ok(command)
    }

    /// Runs a guest command and returns its status.
    pub fn run(
        &self,
        args: &[&str],
        folder: Option<&Path>,
        limit: Option<Duration>,
    ) -> Result<i32> {
        let mut command = self.command(&self.wine)?;
        Ok(code(run(
            command
                .args(args)
                .current_dir(folder.unwrap_or(&self.prefix)),
            limit,
        )?))
    }

    pub fn run_checked(&self, args: &[&str]) -> Result<()> {
        match self.run(args, None, None)? {
            0 => Ok(()),
            status => other(format!("wine {} returned status {status}", args.join(" "))),
        }
    }

    /// Waits until every program of the prefix has gone.
    pub fn wait(&self, limit: Option<Duration>) -> Result<()> {
        checked(self.command(&self.server)?.arg("-w"), limit)
    }

    pub fn stop(&self) -> Result<()> {
        self.stop_within(SERVER_STOP_TIMEOUT)
    }

    fn stop_within(&self, limit: Duration) -> Result<()> {
        // A file, not a pipe: a process that outlives wineserver could keep a pipe open.
        let mut output = TempFile::new(&std::env::temp_dir(), "wineserver-", ".log")?;
        let log: File = output.file.try_clone()?;
        let ended = run(
            self.command(&self.server)?.arg("-k").stderr(log),
            Some(limit),
        );
        let mut text = Vec::new();
        output.file.rewind()?;
        output.file.read_to_end(&mut text)?;
        let _ = std::io::stderr().write_all(&text);
        // Wine returns 1 with no diagnostic when the server is absent, but 1 can also mean failure; a
        // diagnostic makes the latter explicit.
        match code(ended?) {
            0 => Ok(()),
            1 if text.is_empty() => Ok(()),
            status => problem(
                "failed",
                format!("wineserver stop exited with status {status}"),
            ),
        }
    }

    pub fn import_registry(&self, lines: &[String]) -> Result<()> {
        let mut file = TempFile::new(&self.prefix.join("drive_c"), ".setup-", ".reg")?;
        let mut data = String::from("REGEDIT4\r\n\r\n");
        for line in lines {
            data.push_str(line);
            data.push_str("\r\n");
        }
        file.file.write_all(data.as_bytes()).at(&file.path)?;
        self.run_checked(&[
            "reg",
            "import",
            &format!("C:\\{}", crate::files::name(&file.path)),
        ])?;
        self.wait(Some(Duration::from_secs(300)))
    }
}

/// The Windows path of something in `folder`, which has the drive `letter`.
pub fn guest_path(letter: &str, folder: &Path, path: &Path) -> Result<String> {
    let rest = path
        .strip_prefix(folder)
        .map_err(|_| Fail::Other(format!("Not in {}", folder.display())))?;
    let parts: Vec<_> = rest
        .components()
        .map(|part| part.as_os_str().to_string_lossy())
        .collect();
    Ok(format!("{letter}\\{}", parts.join("\\")))
}

enum Mapping {
    /// A link that was taken away, and where it led.
    Hidden(PathBuf, PathBuf),
    /// A link that was made, to this folder.
    Made(PathBuf, PathBuf),
}

/// Drive letters changed for the time of a session. They go back in `restore`. When that is not called,
/// because Wine could not be stopped, they stay: programs may still be using them.
#[derive(Default)]
pub struct Drives(Vec<Mapping>);

impl Drives {
    /// Reserves an unused DOS letter without replacing Wine's mounted devices.
    ///
    /// A raw-device link such as d:: can make mountmgr restore d: when Wine starts, so both names must be
    /// vacant. H is reserved for the home mapping of an installation; Z for Wine's Unix root mapping.
    pub fn assign(&mut self, drives: &Path, folder: &Path) -> Result<String> {
        for letter in "defgijklmnopqrstuvwxy".chars() {
            let (path, device) = (
                drives.join(format!("{letter}:")),
                drives.join(format!("{letter}::")),
            );
            if lexists(&device) {
                continue;
            }
            match symlink(folder, &path) {
                Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
                made => made.at(&path)?,
            }
            if lexists(&device) {
                remove_link(&path, folder);
                continue;
            }
            self.0.push(Mapping::Made(path, folder.to_path_buf()));
            return Ok(format!("{}:", letter.to_ascii_uppercase()));
        }
        problem("failed", "No free Windows drive letter for the installer")
    }

    /// Takes a link away for the time of a session.
    pub fn hide(&mut self, path: PathBuf) -> Result<()> {
        if let Ok(original) = fs::read_link(&path) {
            fs::remove_file(&path).at(&path)?;
            self.0.push(Mapping::Hidden(path, original));
        } else if lexists(&path) {
            return problem(
                "failed",
                format!("Cannot temporarily unmap {}: not a symlink", path.display()),
            );
        }
        Ok(())
    }

    /// The H: drive for the user's home folder.
    pub fn map_home(&mut self, drives: &Path) -> Result<()> {
        if lexists(&drives.join("h::")) {
            return problem("failed", "The H: drive is assigned to a device");
        }
        let (path, target) = (drives.join("h:"), resolve_existing(&home()?)?);
        if path.is_symlink() && resolve(&path) == target {
            return Ok(());
        }
        if lexists(&path) {
            return other("The H: drive already maps another folder");
        }
        symlink(&target, &path).at(&path)?;
        self.0.push(Mapping::Made(path, target));
        Ok(())
    }

    /// Puts everything back, without replacing what Wine or somebody else has put there since.
    pub fn restore(self) -> Result<()> {
        let mut result = Ok(());
        for mapping in self.0.into_iter().rev() {
            match mapping {
                Mapping::Made(path, folder) => remove_link(&path, &folder),
                Mapping::Hidden(path, original) => {
                    if let Err(error) = symlink(&original, &path) {
                        if error.kind() != ErrorKind::AlreadyExists {
                            result = Err(error).at(&path);
                        } else if fs::read_link(&path).ok() != Some(original) {
                            let text =
                                format!("Cannot restore {}: mapping changed", path.display());
                            result = problem("failed", text);
                        }
                    }
                }
            }
        }
        result
    }
}

fn remove_link(path: &Path, folder: &Path) {
    if fs::read_link(path).is_ok_and(|link| link == folder) {
        let _ = fs::remove_file(path);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::files::TempFolder;
    use std::os::unix::fs::PermissionsExt;
    use std::time::Instant;

    fn folder() -> TempFolder {
        TempFolder::new(&resolve(&std::env::temp_dir()), "wine-").unwrap()
    }

    fn server(root: &Path, body: &str) -> Wine {
        // Moved into place, so that no other test's child holds it open for writing while it starts.
        let (part, server) = (root.join("part"), root.join("server"));
        fs::write(&part, format!("#!/bin/sh\n{body}\n")).unwrap();
        fs::set_permissions(&part, fs::Permissions::from_mode(0o700)).unwrap();
        checked(Command::new("cp").arg("-p").arg(&part).arg(&server), None).unwrap();
        Wine {
            wine: root.join("wine"),
            server,
            prefix: root.into(),
            env: std::env::vars_os().collect(),
        }
    }

    #[test]
    fn stopping_reports_failures_and_accepts_an_absent_server() {
        let temp = folder();
        assert!(server(&temp.0, "exit 1").stop().is_ok());
        assert!(server(&temp.0, "exit 0").stop().is_ok());
        assert!(matches!(
            server(&temp.0, "exit 7").stop(),
            Err(Fail::Problem(_))
        ));
        assert!(matches!(
            server(&temp.0, "echo error >&2; exit 1").stop(),
            Err(Fail::Problem(_))
        ));
        let start = Instant::now();
        let slow = server(&temp.0, "exec /bin/sleep 10").stop_within(Duration::from_millis(250));
        assert!(matches!(slow, Err(Fail::Timeout(_))) && start.elapsed() < Duration::from_secs(5));
    }

    #[test]
    fn devices_and_existing_drives_are_not_replaced() {
        let temp = folder();
        let (drives, media) = (
            temp.0.join("dosdevices"),
            temp.0.join("установщик and spaces"),
        );
        fs::create_dir_all(&drives).unwrap();
        fs::create_dir_all(&media).unwrap();
        symlink("/dev/example", drives.join("d::")).unwrap();
        symlink("/Volumes/old", drives.join("e:")).unwrap();
        let mut mapped = Drives::default();
        assert_eq!(mapped.assign(&drives, &media).unwrap(), "F:");
        assert_eq!(resolve(&drives.join("f:")), media);
        mapped.restore().unwrap();
        assert!(!lexists(&drives.join("f:")));
        assert_eq!(
            fs::read_link(drives.join("e:")).unwrap(),
            Path::new("/Volumes/old")
        );

        let mut mapped = Drives::default();
        mapped.assign(&drives, &media).unwrap();
        fs::remove_file(drives.join("f:")).unwrap();
        symlink("/Volumes/new", drives.join("f:")).unwrap();
        mapped.restore().unwrap();
        assert_eq!(
            fs::read_link(drives.join("f:")).unwrap(),
            Path::new("/Volumes/new")
        );

        for letter in "defgijklmnopqrstuvwxy".chars() {
            let _ = symlink("/dev/example", drives.join(format!("{letter}::")));
        }
        assert!(Drives::default().assign(&drives, &media).is_err());
    }

    #[test]
    fn a_hidden_drive_does_not_replace_a_new_one() {
        let temp = folder();
        let path = temp.0.join("z:");
        symlink("/old", &path).unwrap();
        let mut hidden = Drives::default();
        hidden.hide(path.clone()).unwrap();
        assert!(!lexists(&path));
        symlink("/new", &path).unwrap();
        assert!(hidden.restore().is_err());
        assert_eq!(fs::read_link(&path).unwrap(), Path::new("/new"));
        fs::remove_file(&path).unwrap();
        fs::write(&path, "user data").unwrap();
        assert!(Drives::default().hide(path.clone()).is_err());
        assert_eq!(fs::read_to_string(&path).unwrap(), "user data");
    }

    #[test]
    fn only_a_locale_is_a_locale() {
        assert!(is_locale("ru_RU") && is_locale("fil_PH"));
        for bad in [
            "ru",
            "ru_ru",
            "ru_RU; rm",
            "../x",
            "",
            "ru_RU_X",
            "r_RU",
            "ру_RU",
        ] {
            assert!(!is_locale(bad), "{bad}");
        }
    }
}
