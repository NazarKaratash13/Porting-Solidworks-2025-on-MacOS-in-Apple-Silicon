//! display-sweep: finds display bugs of the SOLIDWORKS port without Claude. See ../README_RU.md.
//!
//!   display-sweep night [--quick] [--use-open-document] [--config FILE] [--out DIR] [--guest sw-sweep.exe]
//!                       [--replay-host PATH] [--host-pid PID] [--wine-src DIR] [--risks FILE]
//!                       [--baseline report.json] [--no-stubs] [--max-hours H] [--max-restarts N]
//!                       [--hang-seconds S] [--launcher-app APP] [--restart-command SH] [--no-restart]
//!                       [--resume RUN_DIR] [--no-shots] [--shots-max-mb MB] [--retry-no-ui] [--max-gb GB] [--budget-hours H] [--all-commands]
//!                       [-- GUEST ARGS...]
//!   display-sweep night --full   everything at once: all contexts with the tester, every tab and
//!                       the function tests (12 hours unless --max-hours says otherwise)
//!   display-sweep night --careful [--full|--quick] [--detach]   on the installation the user works
//!                in: no restarts, nothing stopped by force, the first hang or licence window ends it
//!   display-sweep pause | resume | stop [--config FILE]
//!   display-sweep analyze --run DIR [--baseline report.json]
//!   display-sweep reference --zip sw-reference-….zip --run DIR   compare with a Windows reference
//!   display-sweep stubs --sw DIR [--native DIR] --wine DIR [--wine DIR] [--wine-src DIR] [--risks FILE] --out DIR
//!   display-sweep compare --reference BMP --screen PNG --out DIR
//!   display-sweep speed [--file PATH …] [--app APP] [--launches N] [--opens N] [--no-profile] [--profile-only] [--launch-command SH] | speed --analyze RUN_DIR
//!                       [--config FILE] [--out DIR] [--guest sw-sweep.exe]
//!                       how fast SOLIDWORKS starts and opens files, and where the time goes
//!
//! Exit status: 0 nothing new of high importance, 1 new high or critical findings, 2 error.

mod analyze;
#[cfg(test)]
mod audit_tests;
mod checks;
mod control;
mod diag;
mod knowledge;
mod night;
mod profile;
mod reference;
mod shots;
mod speed;
mod stubs;

use std::ffi::OsString;
use std::path::{Path, PathBuf};
use std::process::Command;

use sweep_core::imagecmp;
use sweep_core::report::{self, Report};

const REPO: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../../..");

pub fn write_outputs(dir: &Path, report: &Report) -> Result<(), String> {
    std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let json = serde_json::to_string_pretty(report).map_err(|e| e.to_string())?;
    std::fs::write(dir.join("report.json"), json + "\n").map_err(|e| e.to_string())?;
    std::fs::write(dir.join("SUMMARY.md"), report::summary(report, 8)).map_err(|e| e.to_string())?;
    Ok(())
}

/// Command-line arguments as the OS gave them: paths may hold Cyrillic, spaces or bytes that
/// are not UTF-8, so nothing here decodes a value unless it must be text.
struct Args(Vec<OsString>);

impl Args {
    fn take(&mut self, flag: &str) -> Option<OsString> {
        let at = self.0.iter().position(|a| a == flag)?;
        self.0.remove(at);
        (at < self.0.len()).then(|| self.0.remove(at))
    }
    fn all(&mut self, flag: &str) -> Vec<OsString> {
        let mut out = Vec::new();
        while let Some(v) = self.take(flag) {
            out.push(v);
        }
        out
    }
    fn flag(&mut self, flag: &str) -> bool {
        match self.0.iter().position(|a| a == flag) {
            Some(at) => {
                self.0.remove(at);
                true
            }
            None => false,
        }
    }
    fn path(&mut self, flag: &str) -> Option<PathBuf> {
        self.take(flag).map(PathBuf::from)
    }
    fn number<T: std::str::FromStr>(&mut self, flag: &str) -> Option<T> {
        self.take(flag).and_then(|v| v.to_str().and_then(|t| t.parse().ok()))
    }
    fn need(&mut self, flag: &str) -> Result<PathBuf, String> {
        self.path(flag).ok_or_else(|| format!("нужен {flag}"))
    }
    fn done(&self) -> Result<(), String> {
        match self.0.first() {
            Some(extra) => Err(format!("непонятный аргумент {}", extra.to_string_lossy())),
            None => Ok(()),
        }
    }
}

pub fn home() -> PathBuf {
    std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("."))
}

fn default_out() -> PathBuf {
    home().join("Library/Logs/SOLIDWORKS-ARM64/display-sweep")
}

fn default_config() -> PathBuf {
    home().join("Library/Application Support/SOLIDWORKS ARM64/config.json")
}

/// Build ReplayHost from the repository once and keep it beside the runs.
fn replay_host(out: &Path) -> Result<PathBuf, String> {
    let binary = out.join(".bin/ReplayHost");
    if binary.is_file() {
        return Ok(binary);
    }
    let source = Path::new(REPO).join("experiments/native-arm64-fex/ui-lab/CADNativeUI/ReplayHost.swift");
    std::fs::create_dir_all(out.join(".bin")).map_err(|e| e.to_string())?;
    let status = Command::new("/usr/bin/swiftc").arg("-O").arg(&source).arg("-o").arg(&binary).status();
    match status {
        Ok(s) if s.success() => Ok(binary),
        _ => Err(format!("не удалось собрать {}; передайте --replay-host", source.display())),
    }
}

fn night(mut args: Args) -> Result<i32, String> {
    let explicit = args.0.iter().any(|a| a == "--");
    let guest_args = match args.0.iter().position(|a| a == "--") {
        Some(at) => args.0.split_off(at).into_iter().skip(1).collect(),
        None => Vec::new(),
    };
    let quick = args.flag("--quick");
    let open_document = args.flag("--use-open-document");
    let out = args.path("--out").unwrap_or_else(default_out);
    let config = args.path("--config").unwrap_or_else(default_config);
    let default_guest = Path::new(env!("CARGO_MANIFEST_DIR")).join("../target/x86_64-pc-windows-gnullvm/release/sw-sweep.exe");
    let guest = args.path("--guest").unwrap_or(default_guest);
    let replay = match args.path("--replay-host") {
        Some(p) => p,
        None => replay_host(&out)?,
    };
    let default_register = Path::new(REPO).join("tools/compat_lab/wine_risks.json");
    let register = args.path("--risks").or_else(|| default_register.is_file().then_some(default_register));
    let mut guest_args = guest_args;
    if quick && guest_args.is_empty() {
        guest_args = ["--contexts", "part", "--limit", "15"].map(OsString::from).to_vec();
    }
    if open_document {
        guest_args.push("--use-open-document".into());
    }
    let careful = args.flag("--careful");
    let full = args.flag("--full");
    if full {
        guest_args.extend(["--contexts", "none,part,sketch,assembly,drawing,functions"].map(OsString::from));
    }
    let stress = args.flag("--stress") || full;
    if stress {
        guest_args.push("--stress".into());
    }
    let restart_command = args.take("--restart-command");
    if careful {
        if open_document || restart_command.is_some() || guest_args.iter().any(|a| a == "--allow") {
            return Err("--careful не сочетается с --use-open-document, --restart-command и --allow".into());
        }
        guest_args.push("--careful".into());
    }
    let no_restart = args.flag("--no-restart") || careful;
    let budget: Option<f64> = args.number("--budget-hours");
    let options = night::Options {
        careful,
        config,
        out: out.clone(),
        guest,
        replay_host: Some(replay),
        host_pid: args.number("--host-pid"),
        guest_args,
        stubs: !args.flag("--no-stubs"),
        wine_source: args.path("--wine-src"),
        register,
        baseline: args.path("--baseline"),
        max_hours: budget.or(args.number("--max-hours")).unwrap_or(if quick { 0.25 } else if full { 12.0 } else { 6.0 }),
        budget_hours: budget,
        all_commands: args.flag("--all-commands"),
        guest_args_given: explicit || quick || open_document || stress || careful,
        resume: args.path("--resume"),
        max_restarts: if no_restart { 0 } else { args.number("--max-restarts").unwrap_or(60) },
        hang_seconds: args.number("--hang-seconds").unwrap_or(180),
        launcher_app: args.path("--launcher-app"),
        restart_command,
        shots: !args.flag("--no-shots"),
        shots_mb: args.number("--shots-max-mb").unwrap_or(2000),
        keep_captures: args.flag("--keep-captures"),
        retry_no_ui: args.flag("--retry-no-ui"),
        max_gb: args.number("--max-gb").unwrap_or(4),
    };
    args.done()?;
    let (dir, failed) = night::run(options)?;
    println!("{}", dir.join("SUMMARY.md").display());
    if !night::completed(&dir) {
        println!("Прогон не дошёл до конца. Продолжить с того же места:");
        println!("  {} night --resume '{}'", std::env::args_os().next().map(|a| a.to_string_lossy().into_owned()).unwrap_or_else(|| "display-sweep".into()), dir.display());
    }
    Ok(if failed { 1 } else { 0 })
}

fn speed(mut args: Args) -> Result<i32, String> {
    // --profile-only: just the sampled launch (where the time goes), no timing launches.
    let profile_only = args.flag("--profile-only");
    if let Some(run) = args.path("--analyze") {
        args.done()?;
        let path = speed::analyze(&run)?;
        println!("{}", std::fs::read_to_string(&path).unwrap_or_default());
        println!("Отчёт: {}", path.display());
        return Ok(0);
    }
    let default_guest = Path::new(env!("CARGO_MANIFEST_DIR")).join("../target/x86_64-pc-windows-gnullvm/release/sw-sweep.exe");
    let options = speed::Options {
        config: args.path("--config").unwrap_or_else(|| home().join("Library/Application Support/SOLIDWORKS ARM64/config.json")),
        app: args.path("--app"),
        files: args.all("--file").into_iter().map(PathBuf::from).collect(),
        launches: if profile_only { 0 } else { args.number("--launches").unwrap_or(2).clamp(1, 10) },
        opens: args.number("--opens").unwrap_or(2).clamp(1, 5),
        profile: !args.flag("--no-profile"),
        out: args.path("--out").unwrap_or_else(|| home().join("Library/Logs/SOLIDWORKS-ARM64/speed")),
        guest: args.path("--guest").unwrap_or(default_guest),
        launch_command: args.take("--launch-command"),
    };
    args.done()?;
    let dir = speed::run(options)?;
    let summary = dir.join("SUMMARY.md");
    println!("\n{}", std::fs::read_to_string(&summary).unwrap_or_default());
    println!("Отчёт: {}", summary.display());
    Ok(0)
}

fn analyze_again(mut args: Args) -> Result<i32, String> {
    let dir = args.need("--run")?;
    let baseline: Option<Report> = match args.path("--baseline") {
        Some(p) => Some(serde_json::from_str(&std::fs::read_to_string(&p).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?),
        None => None,
    };
    args.done()?;
    let run = analyze::Run::load(&dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    // Keep the static part of the earlier report: it does not depend on the screen.
    let earlier: Option<Report> = std::fs::read_to_string(dir.join("report.json")).ok().and_then(|t| serde_json::from_str(&t).ok());
    let mut report = Report::new(earlier.as_ref().map(|r| r.created.clone()).unwrap_or_default());
    if let Some(earlier) = earlier {
        report.findings.extend(earlier.findings.into_iter().filter(|f| f.part == "stubs").map(|mut f| {
            f.baseline = None;
            f
        }));
        if let Some(c) = earlier.coverage.get("stubs") {
            report.coverage.insert("stubs".into(), c.clone());
        }
        report.not_checked = earlier.not_checked;
    }
    analyze::analyze(&run, &mut report, &imagecmp::Options::default());
    report.finish(baseline.as_ref());
    write_outputs(&dir, &report)?;
    println!("{}", dir.join("SUMMARY.md").display());
    Ok(if report.gate_failed { 1 } else { 0 })
}

fn stubs_only(mut args: Args) -> Result<i32, String> {
    let inputs = stubs::Inputs {
        solidworks: args.need("--sw")?,
        native: args.path("--native"),
        wine: args.all("--wine").into_iter().map(PathBuf::from).collect(),
        wine_source: args.path("--wine-src"),
        register: args.path("--risks"),
    };
    let out = args.need("--out")?;
    args.done()?;
    let mut report = Report::new("только статическая сверка".into());
    stubs::run(&inputs, &mut report)?;
    report.finish(None);
    write_outputs(&out, &report)?;
    println!("{}", out.join("SUMMARY.md").display());
    Ok(0)
}

fn compare(mut args: Args) -> Result<i32, String> {
    let reference = image::open(args.need("--reference")?).map_err(|e| e.to_string())?.to_rgb8();
    let screen = image::open(args.need("--screen")?).map_err(|e| e.to_string())?.to_rgb8();
    let out = args.need("--out")?;
    args.done()?;
    let screen = image::imageops::resize(&screen, reference.width(), reference.height(), image::imageops::FilterType::Triangle);
    let result = imagecmp::compare(&reference, &screen, &imagecmp::Options::default());
    std::fs::create_dir_all(&out).map_err(|e| e.to_string())?;
    imagecmp::annotate(&screen, &result).save(out.join("diff.png")).map_err(|e| e.to_string())?;
    println!("{}", serde_json::to_string_pretty(&result).unwrap());
    Ok(if matches!(result.verdict, imagecmp::Verdict::Match | imagecmp::Verdict::Inconclusive) { 0 } else { 1 })
}

fn run(mut all: Vec<OsString>) -> Result<i32, String> {
    if all.is_empty() {
        return Err("display-sweep night|analyze|reference|stubs|compare …  (подробности в tools/display-sweep/README_RU.md)".into());
    }
    let action = all.remove(0);
    let mut args = Args(all);
    match action.to_str() {
        Some("night") if args.flag("--detach") => {
            let mut again = vec![OsString::from("night")];
            again.extend(args.0.iter().cloned());
            let out = args.path("--out").unwrap_or_else(default_out);
            let log = out.join("detached.log");
            let pid = control::detach(&again, &log)?;
            println!("Прогон идёт отдельно от этого окна: процесс {pid}, журнал {}", log.display());
            Ok(0)
        }
        Some("night") => night(args),
        Some(ask @ ("pause" | "resume" | "stop")) => {
            let config = args.path("--config").unwrap_or_else(default_config);
            args.done()?;
            let prefix = night::prefix_of(&config)?;
            println!("{}", control::ask(&control::root(&prefix), ask, std::time::Duration::from_secs(120))?);
            Ok(0)
        }
        Some("reference") => {
            let zip = args.need("--zip")?;
            let run = args.need("--run")?;
            args.done()?;
            let summary = reference::import(&zip, &run)?;
            println!("{}", summary.display());
            Ok(0)
        }
        Some("analyze") => analyze_again(args),
        Some("stubs") => stubs_only(args),
        Some("compare") => compare(args),
        Some("speed") => speed(args),
        _ => Err(format!("неизвестная команда {}", action.to_string_lossy())),
    }
}

fn main() {
    // args_os: the program's own path and the arguments may not be valid UTF-8.
    match run(std::env::args_os().skip(1).collect()) {
        Ok(code) => std::process::exit(code),
        Err(e) => {
            eprintln!("display-sweep: {e}");
            std::process::exit(2);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(unix)]
    fn odd_bytes() -> OsString {
        use std::os::unix::ffi::OsStringExt;
        // "/tmp/Р" with the second byte broken: not UTF-8.
        OsString::from_vec(b"/tmp/\xd0\x83\x80 x".to_vec())
    }

    #[test]
    fn cyrillic_spaces_and_non_utf8_paths_pass_through_untouched() {
        let lab = OsString::from("/Users/ehm/Documents/Реверс солидворкс/lab");
        let mut args = Args(vec!["--wine-src".into(), lab.clone(), "--quick".into(), "--max-hours".into(), "0.5".into()]);
        assert!(args.flag("--quick"));
        assert_eq!(args.number::<f64>("--max-hours"), Some(0.5));
        assert_eq!(args.path("--wine-src"), Some(PathBuf::from(lab)));
        assert!(args.done().is_ok());
        #[cfg(unix)]
        {
            let mut args = Args(vec!["--out".into(), odd_bytes()]);
            assert_eq!(args.path("--out").map(PathBuf::into_os_string), Some(odd_bytes()));
            // Unknown leftovers are reported, not a panic.
            assert!(Args(vec![odd_bytes()]).done().is_err());
            assert!(run(vec![odd_bytes()]).is_err());
            assert!(run(vec!["compare".into(), "--reference".into(), odd_bytes(), "--screen".into(), odd_bytes(), "--out".into(), odd_bytes()]).is_err());
        }
    }
}
