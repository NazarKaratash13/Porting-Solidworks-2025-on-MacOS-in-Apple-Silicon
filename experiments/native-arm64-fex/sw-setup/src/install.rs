//! Running the vendor's installer in a prefix of its own, and any other Windows program of the user's.
use crate::fail::{problem, At, Fail, Result};
use crate::files::{
    list, list_readable, name, remove_tree, resolve, resolve_existing, text, unlink_if_present,
};
use crate::locks::{idle_locks, session_locks};
use crate::moves::{copy, relink};
use crate::out::progress;
use crate::pe::file_version;
use crate::product::{release_year, EXECUTABLE};
use crate::run::run;
use crate::space::{free_bytes, INSTALL_SPACE};
use crate::wine::{guest_path, Drives, Setup, Wine};
use crate::{runtime, webview};
use serde_json::{json, Value};
use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;

/// Wine's settings in the prefix the port is tested with: sharp text and lines on Retina displays.
const NEW_PREFIX: [&str; 9] = [
    r"[HKEY_CURRENT_USER\Software\Wine\Mac Driver]",
    r#""RetinaMode"="y""#,
    "",
    r"[HKEY_CURRENT_USER\Control Panel\Desktop]",
    r#""LogPixels"=dword:000000c0"#,
    "",
    r"[HKEY_CURRENT_USER\Software\Wine\Fonts]",
    r#""LogPixels"=dword:000000c0"#,
    "",
];

/// The SOLIDWORKS versions in a prefix, newest first.
pub fn installed(prefix: &Path) -> Vec<Value> {
    let programs = prefix.join("drive_c/Program Files");
    let mut places = vec![programs.clone()];
    for folder in list_readable(&programs)
        .into_iter()
        .filter(|path| path.is_dir())
    {
        places.extend(
            list_readable(&folder)
                .into_iter()
                .filter(|path| path.is_dir()),
        );
        places.push(folder);
    }
    let mut found = Vec::new();
    for path in places
        .iter()
        .map(|place| place.join(EXECUTABLE))
        .filter(|path| path.exists())
    {
        let Ok(Some((major, minor))) = file_version(&path) else {
            continue;
        };
        if let Some(year) = release_year(major) {
            let program = text(path.strip_prefix(prefix).unwrap_or(&path));
            found.push((-year, program, format!("{major}.{minor}")));
        }
    }
    found.sort();
    let entry = |(year, program, version): (i64, String, String)| json!({"year": -year, "version": version, "program": program});
    found.into_iter().map(entry).collect()
}

/// An installed setup with its Windows components (.NET, Visual C++, fonts) for another version. On the
/// same APFS disk the copy shares its blocks with the original and takes no space.
fn copy_setup(source: &Path, target: &Path) -> Result<()> {
    let mut clone = Command::new("/bin/cp");
    clone
        .args(["-c", "-R", "-p"])
        .arg(source)
        .arg(target)
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    let copied = run(&mut clone, None).and_then(|status| {
        if status.success() {
            return Ok(());
        }
        remove_tree(target, false)?;
        copy(source, target)
    });
    if copied.is_err() {
        remove_tree(target, false)?;
        return copied;
    }
    relink(target, source, target)?;
    for drive in list(&target.join("dosdevices"))? {
        if name(&drive) != "c:" {
            fs::remove_file(&drive).at(&drive)?;
        }
    }
    for file in [".swv3-fex-session.json", ".swv3-fex.lock"] {
        unlink_if_present(&target.join(file))?;
    }
    Ok(())
}

/// Wine creates links from Desktop, Documents and so on to the Mac when it makes a prefix. An installer
/// gets folders of its own instead.
fn protect_profile_folders(prefix: &Path) -> Result<()> {
    let users = prefix.join("drive_c/users");
    if !users.is_dir() || users.is_symlink() {
        return problem("failed", "Wine did not create an isolated Windows profile.");
    }
    for profile in list(&users)?
        .into_iter()
        .filter(|path| !path.is_symlink() && path.is_dir())
    {
        for name in [
            "Desktop",
            "Documents",
            "Downloads",
            "Music",
            "Pictures",
            "Videos",
            "Templates",
        ] {
            let folder = profile.join(name);
            if folder.is_symlink() && !resolve(&folder).starts_with(prefix) {
                fs::remove_file(&folder).at(&folder)?;
                fs::create_dir(&folder).at(&folder)?;
            }
        }
    }
    Ok(())
}

fn log_tail(log: &Path) -> std::io::Result<String> {
    const TAIL: u64 = 256 * 1024;
    let mut file = File::open(log)?;
    let mut start = Vec::new();
    (&mut file).take(2).read_to_end(&mut start)?;
    file.seek(SeekFrom::Start(
        file.metadata()?.len().saturating_sub(TAIL) & !1,
    ))?;
    let mut data = Vec::new();
    file.take(TAIL).read_to_end(&mut data)?;
    if start != [0xFF, 0xFE] {
        return Ok(String::from_utf8_lossy(&data).to_lowercase());
    }
    let units: Vec<u16> = data
        .as_chunks::<2>()
        .0
        .iter()
        .map(|&two| u16::from_le_bytes(two))
        .collect();
    Ok(String::from_utf16_lossy(&units).to_lowercase())
}

/// A known failure in the installer's own log.
fn vendor_failure(prefix: &Path) -> Result<()> {
    for user in list_readable(&prefix.join("drive_c/users")) {
        let logs = user.join("AppData/Roaming/SOLIDWORKS/Installation Logs");
        let found = list_readable(&logs)
            .into_iter()
            .flat_map(|run| list_readable(&run.join("Other Logs")));
        let ours =
            found.filter(|log| name(log).starts_with("sldIMLog") && name(log).ends_with(".txt"));
        let newest =
            ours.max_by_key(|log| fs::metadata(log).and_then(|state| state.modified()).ok());
        let Some(log) = newest else { continue };
        let content = log_tail(&log).at(&log)?;
        let failure = content
            .rfind("failed to create webviewcontroller")
            .max(content.rfind("corruptedwebview2 prompting"));
        if failure > content.rfind("success = yes") {
            return problem(
                "webView",
                "Installation Manager did not complete WebView2 initialization. \
                 Keep the prefix and include its SOLIDWORKS Installation Logs in a report.",
            );
        }
    }
    Ok(())
}

pub struct Installation<'a> {
    pub prefix: &'a Path,
    pub installer: &'a Path,
    /// An installed setup whose Windows components are copied first.
    pub source: Option<&'a Path>,
    pub new_prefix: bool,
    pub kit_year: Option<i64>,
    pub locale: Option<&'a str>,
}

/// Runs an installer in a new prefix (or again in one that was made earlier).
pub fn install(setup: &Setup, wanted: &Installation) -> Result<Value> {
    let installer = resolve_existing(wanted.installer)?;
    let media = installer.parent().unwrap_or(Path::new("/")).to_path_buf();
    let parent = resolve(wanted.prefix.parent().unwrap_or(Path::new("/")));
    let prefix = parent.join(name(wanted.prefix));
    if wanted.new_prefix {
        if parent
            .ancestors()
            .any(|p| p.join("system.reg").is_file() && p.join("drive_c").is_dir())
        {
            return problem("inside", "Choose a location outside other Wine prefixes.");
        }
        if prefix == media || installer.starts_with(&prefix) {
            return problem("inside", "Choose a location outside the installer media.");
        }
    }
    let mut session = Wine::new(setup, &prefix, None, wanted.locale)?;

    let fresh = !prefix.exists();
    fs::create_dir_all(&parent).at(&parent)?;
    if fresh && free_bytes(&parent).at(&parent)? < INSTALL_SPACE {
        return problem("space", INSTALL_SPACE.to_string());
    }
    if wanted.new_prefix {
        if wanted.source.is_some() {
            return problem(
                "inside",
                "A clean installation must use a fresh Windows environment.",
            );
        }
        // Making the folder is the reservation. A concurrent setup or dangling link cannot turn this
        // request into changes to an existing installation.
        match fs::create_dir(&prefix) {
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                return problem("exists", text(&prefix));
            }
            made => made.at(&prefix)?,
        }
    }
    if let Some(source) = wanted.source.filter(|_| fresh) {
        let source = resolve_existing(source)?;
        let _held = idle_locks(setup.cfg, &source)?;
        progress(json!({"stage": "components"}))?;
        copy_setup(&source, &prefix)?;
    }
    if !prefix.is_dir() {
        fs::create_dir(&prefix).at(&prefix)?;
    }
    let prefix = resolve(&prefix);
    session.prefix.clone_from(&prefix);
    let _locks = session_locks(setup.cfg, &prefix)?;
    let mut drives = Drives::default();
    let result = run_installer(setup, wanted, &session, &installer, &mut drives);
    // Wine goes before its drive letters. When it does not stop, they stay: its programs may use them.
    match session.stop() {
        Err(Fail::Cancelled) => {
            let place = prefix.display();
            return problem("failed", format!(
                "Wine shutdown was interrupted; any temporary drive mappings were retained in {place}"
            ));
        }
        stopped => stopped?,
    }
    drives.restore()?;
    let before = result?;
    let programs = installed(&prefix);
    let new: Vec<_> = programs
        .iter()
        .filter(|item| !before.contains(item))
        .collect();
    Ok(
        json!({"finished": true, "prefix": text(&prefix), "programs": programs, "status": 0, "new": new}),
    )
}

/// The part of `install` with Wine running; returns the versions that were there before.
fn run_installer(
    setup: &Setup,
    wanted: &Installation,
    session: &Wine,
    installer: &Path,
    mapped: &mut Drives,
) -> Result<Vec<Value>> {
    let prefix = &session.prefix;
    progress(json!({"stage": "prefix"}))?;
    if !prefix.join("system.reg").is_file() {
        // mscoree and mshtml off: Wine offers to download its own .NET and browser while it makes a prefix.
        let mut boot = session.command(&session.wine)?;
        boot.args(["wineboot", "--init"])
            .env("WINEDLLOVERRIDES", "mscoree=;mshtml=")
            .current_dir(prefix);
        crate::run::checked(&mut boot, None)?;
        session.wait(Some(Duration::from_secs(300)))?;
    }
    session.import_registry(&NEW_PREFIX.map(String::from))?;
    let drives = prefix.join("dosdevices");
    mapped.hide(drives.join("z:"))?;
    if wanted.new_prefix {
        protect_profile_folders(prefix)?;
    } else {
        mapped.map_home(&drives)?;
    }
    if wanted.new_prefix && wanted.kit_year == Some(2025) {
        progress(json!({"stage": "webView"}))?;
        webview::prepare(session, &setup.cache.join("prerequisites"))?;
    }
    let media = installer.parent().unwrap_or(Path::new("/"));
    let drive = mapped.assign(&drives, media)?;
    let before = installed(prefix);
    progress(json!({"stage": "installer"}))?;
    let guest = guest_path(&drive, media, installer)?;
    let program = installer
        .extension()
        .is_some_and(|kind| kind.eq_ignore_ascii_case("exe"));
    let command = if program {
        vec![guest.as_str()]
    } else {
        vec!["msiexec", "/i", &guest]
    };
    let status = session.run(&command, Some(media), None)?;
    session.wait(None)?; // the installer goes on in processes of its own
    if let Some(year) = wanted.kit_year {
        if status != 0 || !installed(prefix).iter().any(|item| item["year"] == year) {
            vendor_failure(prefix)?;
        }
    }
    if status != 0 {
        return problem(
            "failed",
            format!(
                "Installer process returned status {status}; installation is unverified. \
             Windows exit codes may be truncated; inspect the installer log before retrying."
            ),
        );
    }
    Ok(before)
}

/// Starts a Windows program of the user's with the generic profile and waits until it and everything it
/// started has gone. A program inside the prefix's drive C is started where it is; any other is started from
/// its folder, which gets a drive letter of its own for as long as it runs (never the whole Mac).
pub fn run_program(
    setup: &Setup,
    overlay: &Path,
    prefix: &Path,
    program: &Path,
    locale: Option<&str>,
) -> Result<Value> {
    let (program, prefix) = (resolve_existing(program)?, resolve_existing(prefix)?);
    if !program.is_file()
        || !program
            .extension()
            .is_some_and(|kind| kind.eq_ignore_ascii_case("exe"))
    {
        return problem("program", text(&program));
    }
    let drive_c = prefix.join("drive_c");
    if !prefix.join("system.reg").is_file() || !drive_c.is_dir() {
        return problem("prefix", text(&prefix));
    }
    runtime::verify_overlay(overlay)?;
    let session = Wine::new(setup, &prefix, Some(&resolve_existing(overlay)?), locale)?;
    let _locks = session_locks(setup.cfg, &prefix)?;
    let mut drives = Drives::default();
    let folder: PathBuf = program.parent().unwrap_or(Path::new("/")).to_path_buf();
    let guest = if program.starts_with(&drive_c) {
        guest_path("C:", &drive_c, &program)?
    } else {
        let letter = drives.assign(&prefix.join("dosdevices"), &folder)?;
        guest_path(&letter, &folder, &program)?
    };
    let result: Result<i32> = (|| {
        progress(json!({"stage": "running"}))?;
        let status = session.run(&[&guest], Some(&folder), None)?;
        session.wait(None)?; // the program goes on in processes of its own
        Ok(status)
    })();
    let stopped = if result.is_err() {
        session.stop()
    } else {
        Ok(())
    };
    drives.restore()?;
    stopped?;
    Ok(json!({"finished": true, "status": result?}))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::files::TempFolder;
    use std::os::unix::fs::symlink;

    fn folder() -> TempFolder {
        TempFolder::new(&resolve(&std::env::temp_dir()), "install-").unwrap()
    }

    #[test]
    fn documents_of_the_mac_are_not_linked_into_the_profile() {
        let temp = folder();
        let (prefix, host) = (temp.0.join("prefix"), temp.0.join("my documents"));
        let guest = prefix.join("drive_c/users/user");
        fs::create_dir_all(guest.join("Pictures")).unwrap();
        fs::create_dir_all(&host).unwrap();
        fs::write(host.join("part.sldprt"), "untouched").unwrap();
        symlink(&host, guest.join("Documents")).unwrap();
        symlink(guest.join("Pictures"), guest.join("Music")).unwrap();
        protect_profile_folders(&prefix).unwrap();
        assert!(!guest.join("Documents").is_symlink() && guest.join("Documents").is_dir());
        assert!(guest.join("Music").is_symlink());
        assert_eq!(
            fs::read_to_string(host.join("part.sldprt")).unwrap(),
            "untouched"
        );
    }

    #[test]
    fn reads_the_failure_from_the_installers_log() {
        let temp = folder();
        let logs =
            "drive_c/users/user/AppData/Roaming/SOLIDWORKS/Installation Logs/2025 SP5/Other Logs";
        fs::create_dir_all(temp.0.join(logs)).unwrap();
        let write = |text: &str| {
            let units = std::iter::once(0xFEFF).chain(text.encode_utf16());
            let data: Vec<u8> = units.flat_map(u16::to_le_bytes).collect();
            fs::write(temp.0.join(logs).join("sldIMLog_test.txt"), data).unwrap();
        };
        write("WebView2 component is not found");
        assert!(vendor_failure(&temp.0).is_ok());
        write("Failed to create WebViewController");
        assert!(matches!(vendor_failure(&temp.0), Err(Fail::Problem(p)) if p.code == "webView"));
        write("Failed to create WebViewController\nOnNavigationCompleted: Success = Yes");
        assert!(vendor_failure(&temp.0).is_ok());
    }
}
