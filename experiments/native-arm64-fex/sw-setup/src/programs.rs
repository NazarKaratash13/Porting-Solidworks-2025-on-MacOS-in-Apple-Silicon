//! `sw-setup programs` and `sw-setup ansys`: what the launcher calls to find, install, move and prepare
//! Windows programs.
use crate::ansys::{perform, Action, Request};
use crate::fail::Result;
use crate::files::{clean, read_json, text};
use crate::install::{install, installed, run_program, Installation};
use crate::prepare::{prepare, Way};
use crate::wine::{is_locale, Setup};
use crate::{media, moves, stop, toolbox, Args};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};

type Usage<T> = std::result::Result<T, String>;

fn needed(args: &Args, name: &str) -> Usage<PathBuf> {
    args.get(name)
        .map(|value| clean(Path::new(value)))
        .ok_or_else(|| format!("{name} is required"))
}

fn position(args: &Args, index: usize) -> Usage<PathBuf> {
    Ok(clean(Path::new(args.pos(index)?)))
}

/// Exactly so many arguments after "programs COMMAND".
fn count(args: &Args, expected: usize) -> Usage<()> {
    match args.positional.len() == 2 + expected {
        true => Ok(()),
        false => Err(format!("{} takes {expected} arguments", args.positional[1])),
    }
}

fn locale(args: &Args) -> Usage<Option<&str>> {
    match args.get("--locale") {
        Some(text) if !is_locale(text) => Err(format!("not a locale: {text:?}")),
        locale => Ok(locale),
    }
}

fn scan(prefixes: &[PathBuf]) -> Result<Value> {
    let mut found = Vec::new();
    for prefix in prefixes {
        let mut programs = installed(prefix);
        for program in &mut programs {
            program["toolbox"] = toolbox::ready(prefix, program)?.into();
        }
        found.push(json!({"prefix": text(prefix), "programs": programs}));
    }
    Ok(json!({"finished": true, "prefixes": found}))
}

/// Runs a command that needs Wine: with the configuration, the release and the folder of Wine trees.
fn with_wine(args: &Args, command: &dyn Fn(&Setup) -> Result<Value>) -> Usage<Result<Value>> {
    let (config, release, cache) = (
        needed(args, "--config")?,
        needed(args, "--release")?,
        needed(args, "--cache")?,
    );
    Ok(read_json(&config).and_then(|cfg| {
        command(&Setup {
            cfg: &cfg,
            release: &release,
            cache: &cache,
        })
    }))
}

/// Exit through `Usage` for wrong arguments; the inner result is the answer or the problem.
pub fn dispatch(args: &Args) -> Usage<Result<Value>> {
    // SAFETY: sets the mask for the files this process makes: the user's own.
    unsafe { libc::umask(0o077) };
    stop::listen();
    const WINE: [&str; 4] = ["--config", "--release", "--cache", "--prefix"];
    let wine_and = |more: &[&'static str]| args.check(&[&WINE, more].concat());
    match args.pos(1)? {
        "scan" => {
            args.check(&[])?;
            args.pos(2)?;
            let prefixes: Vec<_> = args.positional[2..]
                .iter()
                .map(|path| clean(Path::new(path)))
                .collect();
            Ok(scan(&prefixes))
        }
        "move" => {
            args.check(&["--config", "--name", "--keep-old"])?;
            count(args, 2)?;
            let (config, source, folder) = (
                needed(args, "--config")?,
                position(args, 2)?,
                position(args, 3)?,
            );
            let name = args.get("--name").filter(|name| !name.is_empty());
            if name.is_some_and(|name| name.contains('/') || name == "." || name == "..") {
                return Err("--name takes the name of a folder".into());
            }
            Ok(moves::relocate(
                &config,
                &source,
                &folder,
                name,
                args.flag("--keep-old"),
            ))
        }
        command @ ("restore" | "discard") => {
            args.check(&["--config"])?;
            count(args, 1)?;
            let act = if command == "restore" {
                moves::restore
            } else {
                moves::discard
            };
            Ok(act(&needed(args, "--config")?, &position(args, 2)?))
        }
        "recover" => {
            args.check(&["--config"])?;
            count(args, 0)?;
            Ok(moves::recover(&needed(args, "--config")?))
        }
        "install" => {
            wine_and(&[
                "--installer",
                "--kit-year",
                "--new-prefix",
                "--from",
                "--locale",
            ])?;
            count(args, 0)?;
            let prefix = std::path::absolute(needed(args, "--prefix")?)
                .map_err(|error| error.to_string())?;
            let (chosen, source) = (
                needed(args, "--installer")?,
                args.get("--from").map(Path::new),
            );
            let year = args.number("--kit-year")?.map(|year| year as u32);
            let locale = locale(args)?;
            let installer = match year.map(|year| media::inspect(&chosen, year)) {
                Some(Err(problem)) => return Ok(Err(problem.into())),
                Some(Ok(kit)) => kit.setup,
                None => chosen,
            };
            let wanted = Installation {
                prefix: &prefix,
                installer: &installer,
                source,
                new_prefix: args.flag("--new-prefix"),
                kit_year: year.map(i64::from),
                locale,
            };
            with_wine(args, &|setup| install(setup, &wanted))
        }
        "run" => {
            wine_and(&["--overlay", "--locale"])?;
            count(args, 1)?;
            let (overlay, prefix) = (needed(args, "--overlay")?, needed(args, "--prefix")?);
            let (program, locale) = (position(args, 2)?, locale(args)?);
            with_wine(args, &|setup| {
                run_program(setup, &overlay, &prefix, &program, locale)
            })
        }
        "toolbox" => {
            wine_and(&[])?;
            count(args, 1)?;
            let (prefix, source) = (needed(args, "--prefix")?, position(args, 2)?);
            with_wine(args, &|setup| toolbox::toolbox(setup, &prefix, &source))
        }
        "prepare" => {
            wine_and(&["--plan", "--undo"])?;
            count(args, 0)?;
            let way = match (args.flag("--plan"), args.flag("--undo")) {
                (true, true) => return Err("--plan and --undo exclude each other".into()),
                (true, false) => Way::Plan,
                (false, true) => Way::Undo,
                (false, false) => Way::Compile,
            };
            let prefix = needed(args, "--prefix")?;
            with_wine(args, &|setup| prepare(setup, &prefix, way))
        }
        other => Err(format!("unknown programs command {other}")),
    }
}

/// `sw-setup ansys`. Its problems are sentences ({"error": text}), which the launcher shows as they are.
pub fn ansys(args: &Args) -> Usage<std::result::Result<Value, Value>> {
    let options = [
        "--root",
        "--runner",
        "--runtime",
        "--archive",
        "--locale",
        "--limit",
        "--budget-root",
    ];
    args.check(&options)?;
    count(args, 0)?;
    let action = Action::parse(args.pos(1)?)
        .ok_or_else(|| format!("unknown ansys command {}", args.positional[1]))?;
    let (root, runner) = (needed(args, "--root")?, needed(args, "--runner")?);
    let (runtime, archive) = (args.get("--runtime"), args.get("--archive").map(Path::new));
    if matches!(action, Action::Inspect | Action::Probe | Action::Install) && archive.is_none() {
        return Err("--archive is required".into());
    }
    if matches!(action, Action::Probe | Action::Install | Action::Run) && runtime.is_none() {
        return Err("--runtime is required".into());
    }
    let request = Request {
        action,
        root: &root,
        runner: &runner,
        runtime,
        archive,
        locale: args.get("--locale").filter(|locale| !locale.is_empty()),
        limit: args.number("--limit")?.unwrap_or(0),
        budget_roots: args.all("--budget-root").map(PathBuf::from).collect(),
    };
    Ok(perform(&request).map_err(|fail| json!({"error": fail.message()})))
}
