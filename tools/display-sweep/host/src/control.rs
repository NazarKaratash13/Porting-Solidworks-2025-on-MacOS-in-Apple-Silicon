//! Pause, continue or stop a running walk, and start one that outlives the terminal that started it.
//! The walk looks for the files of sweep_core::control in C:\DisplaySweep of the prefix.

use std::ffi::OsString;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

pub use sweep_core::control::{PAUSE, PAUSED, STOP};

pub fn root(prefix: &Path) -> PathBuf {
    prefix.join("drive_c/DisplaySweep")
}

/// A new run must not obey what was asked of an earlier one.
pub fn clear(root: &Path) {
    for name in [PAUSE, PAUSED, STOP] {
        let _ = fs::remove_file(root.join(name));
    }
}

/// `display-sweep pause|resume|stop`: what was asked, and what came of it within `wait`.
pub fn ask(root: &Path, action: &str, wait: Duration) -> Result<String, String> {
    let write = |name: &str| {
        fs::create_dir_all(root).and_then(|_| fs::write(root.join(name), "")).map_err(|e| format!("{}: {e}", root.join(name).display()))
    };
    match action {
        "pause" => {
            write(PAUSE)?;
            let until = Instant::now() + wait;
            while !root.join(PAUSED).exists() {
                if Instant::now() >= until {
                    return Ok("Пауза запрошена, но прогон её пока не подтвердил: он заканчивает команду или не идёт".into());
                }
                std::thread::sleep(Duration::from_millis(300));
            }
            Ok("Прогон на паузе. SOLIDWORKS можно пользоваться; свои документы закройте перед продолжением".into())
        }
        "resume" => {
            let _ = fs::remove_file(root.join(PAUSE));
            Ok("Прогон продолжится, когда в SOLIDWORKS не будет открытых ваших документов".into())
        }
        "stop" => {
            write(STOP)?;
            Ok("Прогон остановится после текущей команды, закроет тестовые документы и вернёт настройки".into())
        }
        other => Err(format!("неизвестная команда {other}")),
    }
}

fn quoted(path: &Path) -> String {
    format!("'{}'", path.to_string_lossy().replace('\'', "'\\''"))
}

/// Пауза, Продолжить and Стоп beside the run, to be double-clicked in Finder.
pub fn write_buttons(dir: &Path, program: &Path, config: &Path) {
    use std::os::unix::fs::PermissionsExt;
    for (name, action) in [("Пауза", "pause"), ("Продолжить", "resume"), ("Стоп", "stop")] {
        let file = dir.join(format!("{name}.command"));
        let script = format!("#!/bin/sh\nexec {} {action} --config {}\n", quoted(program), quoted(config));
        if fs::write(&file, script).is_ok() {
            let _ = fs::set_permissions(&file, fs::Permissions::from_mode(0o755));
        }
    }
}

/// Start this program again in a session of its own, writing to `log`: closing the terminal, or
/// the app that ran the command, does not end it. Answers the process id.
pub fn detach(args: &[OsString], log: &Path) -> Result<u32, String> {
    use std::os::unix::process::CommandExt;
    extern "C" {
        fn setsid() -> i32;
    }
    if let Some(dir) = log.parent() {
        fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let out = fs::OpenOptions::new().create(true).append(true).open(log).map_err(|e| format!("{}: {e}", log.display()))?;
    let err = out.try_clone().map_err(|e| e.to_string())?;
    let mut command = Command::new(std::env::current_exe().map_err(|e| e.to_string())?);
    command.args(args).stdin(Stdio::null()).stdout(Stdio::from(out)).stderr(Stdio::from(err));
    // setsid is safe to call between fork and exec.
    unsafe {
        command.pre_exec(|| {
            setsid();
            Ok(())
        });
    }
    command.spawn().map(|child| child.id()).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_pause_waits_for_the_walk_and_a_new_run_forgets_it() {
        let dir = std::env::temp_dir().join(format!("sweep-control-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        assert!(ask(&dir, "pause", Duration::ZERO).unwrap().contains("не подтвердил"));
        assert!(dir.join(PAUSE).exists());
        fs::write(dir.join(PAUSED), "").unwrap();
        assert!(ask(&dir, "pause", Duration::ZERO).unwrap().starts_with("Прогон на паузе"));
        ask(&dir, "resume", Duration::ZERO).unwrap();
        assert!(!dir.join(PAUSE).exists());
        ask(&dir, "stop", Duration::ZERO).unwrap();
        clear(&dir);
        assert!(!dir.join(STOP).exists() && !dir.join(PAUSED).exists());
        write_buttons(&dir, Path::new("/a b/it's/display-sweep"), Path::new("/c.json"));
        let script = fs::read_to_string(dir.join("Пауза.command")).unwrap();
        assert!(script.contains(r"exec '/a b/it'\''s/display-sweep' pause --config '/c.json'"), "{script}");
        fs::remove_dir_all(&dir).unwrap();
    }
}
