//! Microsoft WebView2 for the vendor's installer: the version that was verified with the 2025 SP5 wizard.
use crate::fail::{other, problem, At, Fail, Result};
use crate::files::{list_readable, name, TempFile, TempFolder};
use crate::run::{checked, to_stderr};
use crate::runtime::digest;
use crate::wine::Wine;
use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Duration;

struct Pin {
    version: &'static str,
    url: &'static str,
    sha256: &'static str,
    size: u64,
}

const PIN: Pin = Pin {
    version: "159.0.4402.55",
    url: "https://msedge.sf.dl.delivery.mp.microsoft.com/filestreamingservice/files/\
          43207df9-e138-4c66-b6d4-73b5f82d6702/MicrosoftEdgeWebView2RuntimeInstallerX64.exe",
    sha256: "00e9d4b9a1fc262393234092f4aa5ec565479caed2801d2df01634a7429674eb",
    size: 295_406_344,
};

fn verified(path: &Path, pin: &Pin) -> bool {
    let sized = path
        .symlink_metadata()
        .is_ok_and(|state| state.is_file() && state.len() == pin.size);
    sized && digest(path).is_ok_and(|sum| sum == pin.sha256)
}

fn curl(url: &str, size: u64, target: &Path) -> Result<()> {
    let mut command = Command::new("/usr/bin/curl");
    command.args([
        "--fail",
        "--silent",
        "--show-error",
        "--location",
        "--proto",
        "=https",
    ]);
    command.args([
        "--proto-redir",
        "=https",
        "--retry",
        "2",
        "--max-time",
        "180",
        "--max-filesize",
    ]);
    command
        .arg(size.to_string())
        .arg("--output")
        .arg(target)
        .arg(url);
    checked(command.stdout(to_stderr()?), None)
}

fn download(
    cache: &Path,
    pin: &Pin,
    fetch: &dyn Fn(&str, u64, &Path) -> Result<()>,
) -> Result<PathBuf> {
    fs::create_dir_all(cache).at(cache)?;
    let target = cache.join(format!("WebView2-{}-x64.exe", pin.version));
    if verified(&target, pin) {
        return Ok(target);
    }
    let stage = TempFolder::new(cache, ".webview2-").at(cache)?;
    let part = stage.0.join("installer.exe");
    fetch(pin.url, pin.size, &part)?;
    if !verified(&part, pin) {
        return other("The Microsoft WebView2 download does not match the pinned installer.");
    }
    fs::rename(&part, &target).at(&target)?;
    Ok(target)
}

fn numbers(version: &str) -> Option<[u64; 4]> {
    let parts: Option<Vec<u64>> = version.split('.').map(|part| part.parse().ok()).collect();
    parts?.try_into().ok()
}

/// Whether a prefix has this version of WebView2 or a newer one.
fn present(prefix: &Path) -> bool {
    ["Program Files (x86)", "Program Files"]
        .iter()
        .any(|folder| {
            let base = prefix
                .join("drive_c")
                .join(folder)
                .join("Microsoft/EdgeWebView/Application");
            list_readable(&base).iter().any(|version| {
                numbers(&name(version)).is_some_and(|found| Some(found) >= numbers(PIN.version))
                    && version.join("msedgewebview2.exe").is_file()
            })
        })
}

fn install(session: &Wine, cache: &Path) -> Result<()> {
    let archive = download(cache, &PIN, &curl)?;
    let status = {
        let mut stage = TempFile::new(&session.prefix.join("drive_c"), "sw-webview2-", ".exe")?;
        std::io::copy(&mut File::open(&archive).at(&archive)?, &mut stage.file).at(&stage.path)?;
        let guest = format!("C:\\{}", name(&stage.path));
        session.run(
            &[&guest, "/silent", "/install"],
            None,
            Some(Duration::from_secs(240)),
        )?
    };
    if status != 0 || !present(&session.prefix) {
        return other(format!(
            "Microsoft WebView2 setup did not install a supported runtime (status {status})."
        ));
    }
    // Evergreen may leave the updater running after installation. Stop only this disposable setup prefix
    // before going on with Installation Manager.
    session.stop()?;
    session.wait(Some(Duration::from_secs(30)))
}

pub fn prepare(session: &Wine, cache: &Path) -> Result<()> {
    if present(&session.prefix) {
        return Ok(());
    }
    install(session, cache).or_else(|error| match error {
        Fail::Problem(_) | Fail::Cancelled => Err(error),
        _ => problem("webViewPrerequisite", error.message()),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::files::list;
    use std::cell::Cell;

    const PAYLOAD: Pin = Pin {
        version: "1.2.3.4",
        url: "https://example.invalid/",
        sha256: "9f64a747e1b97f131fabb6b447296c9b6f0201e79fb3c5356e6c77e89b6a806a", // the bytes 1, 2, 3, 4
        size: 4,
    };

    #[test]
    fn a_bad_download_never_becomes_the_cached_one() {
        let temp = TempFolder::new(&std::env::temp_dir(), "webview-").unwrap();
        let bad = |_: &str, _, target: &Path| fs::write(target, b"bad!").at(target);
        assert!(download(&temp.0, &PAYLOAD, &bad)
            .unwrap_err()
            .message()
            .contains("pinned"));
        assert!(list(&temp.0).unwrap().is_empty());
    }

    #[test]
    fn a_verified_download_is_reused_and_a_link_is_not_trusted() {
        let temp = TempFolder::new(&std::env::temp_dir(), "webview-").unwrap();
        let calls = Cell::new(0);
        let good = |_: &str, _, target: &Path| {
            calls.set(calls.get() + 1);
            fs::write(target, [1, 2, 3, 4]).at(target)
        };
        let file = download(&temp.0, &PAYLOAD, &good).unwrap();
        assert_eq!(download(&temp.0, &PAYLOAD, &good).unwrap(), file);
        assert_eq!(calls.get(), 1);
        let link = temp.0.join("link");
        std::os::unix::fs::symlink(&file, &link).unwrap();
        assert!(!verified(&link, &PAYLOAD));
    }

    #[test]
    fn only_a_supported_version_counts() {
        let temp = TempFolder::new(&std::env::temp_dir(), "webview-").unwrap();
        let base = temp
            .0
            .join("drive_c/Program Files (x86)/Microsoft/EdgeWebView/Application");
        for (version, supported) in [
            ("158.9.9999.99", false),
            ("Beta", false),
            ("159.0.4402.55", true),
        ] {
            fs::create_dir_all(base.join(version)).unwrap();
            fs::write(base.join(version).join("msedgewebview2.exe"), "").unwrap();
            assert_eq!(present(&temp.0), supported, "{version}");
        }
    }
}
