//! sw-setup: the install-from-zero helper of the SOLIDWORKS 2025 launcher for Apple Silicon.
//!
//!     sw-setup media SELECTION [--year 2025]
//!     sw-setup sample-kit FOLDER
//!     sw-setup space FOLDER [--wine-present] [--free BYTES]
//!     sw-setup journal show|reset FILE
//!     sw-setup journal record FILE STEP [--year N] [--media P] [--service-pack S] [--folder P] [--prefix P] [--dry-run]
//!     sw-setup journal attempt FILE PREFIX
//!     sw-setup journal back FILE STEP
//!     sw-setup rehearse wine|install|toolbox|finish [--pace-ms N] [--fail-at STAGE] [--prefix P]
//!
//! Every command prints JSON lines; the last has "finished" or "error" and "detail". Exit status 0 on
//! success, 1 on a problem the launcher explains, 2 on wrong arguments. Nothing in the user's kit is
//! executed. Only journal writes (its own file) and sample-kit (a placeholder kit for trial mode, in the
//! folder it is given).
mod journal;
mod media;
mod out;
mod rehearse;
mod space;

use out::{tell, Outcome, Problem};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::Duration;

struct Args {
    positional: Vec<String>,
    options: Vec<(String, Option<String>)>,
}

const FLAGS: [&str; 3] = ["--wine-present", "--dry-run", "--version"];

fn parse(raw: impl Iterator<Item = String>) -> Result<Args, String> {
    let mut a = Args {
        positional: vec![],
        options: vec![],
    };
    let mut it = raw.peekable();
    while let Some(arg) = it.next() {
        if FLAGS.contains(&arg.as_str()) {
            a.options.push((arg, None));
        } else if arg.starts_with("--") {
            let value = it.next().ok_or_else(|| format!("{arg} needs a value"))?;
            a.options.push((arg, Some(value)));
        } else {
            a.positional.push(arg);
        }
    }
    Ok(a)
}

impl Args {
    fn get(&self, name: &str) -> Option<&str> {
        self.options
            .iter()
            .rev()
            .find(|(k, _)| k == name)
            .and_then(|(_, v)| v.as_deref())
    }
    fn flag(&self, name: &str) -> bool {
        self.options.iter().any(|(k, _)| k == name)
    }
    fn pos(&self, i: usize) -> Result<&str, String> {
        self.positional
            .get(i)
            .map(String::as_str)
            .ok_or_else(|| "missing argument".to_string())
    }
    fn check(&self, allowed: &[&str]) -> Result<(), String> {
        match self
            .options
            .iter()
            .find(|(k, _)| !allowed.contains(&k.as_str()))
        {
            Some((k, _)) => Err(format!("unknown option {k}")),
            None => Ok(()),
        }
    }
    fn number(&self, name: &str) -> Result<Option<u64>, String> {
        self.get(name)
            .map(|v| v.parse().map_err(|_| format!("{name} takes a number")))
            .transpose()
    }
}

fn dispatch(a: &Args) -> Result<Outcome, String> {
    if a.positional.is_empty() && a.flag("--version") {
        return Ok(Ok(
            json!({"finished": true, "version": env!("CARGO_PKG_VERSION")}),
        ));
    }
    Ok(match a.pos(0)? {
        "media" => {
            a.check(&["--year"])?;
            media::run(
                Path::new(a.pos(1)?),
                a.number("--year")?.unwrap_or(2025) as u32,
            )
        }
        "sample-kit" => {
            a.check(&[])?;
            media::sample(Path::new(a.pos(1)?))
        }
        "space" => {
            a.check(&["--wine-present", "--free"])?;
            space::run(
                Path::new(a.pos(1)?),
                a.flag("--wine-present"),
                a.number("--free")?,
            )
        }
        "journal" => {
            let file = PathBuf::from(a.pos(2)?);
            match a.pos(1)? {
                "show" => {
                    a.check(&[])?;
                    journal::show(&file)
                }
                "reset" => {
                    a.check(&[])?;
                    journal::reset(&file)
                }
                "back" => {
                    a.check(&[])?;
                    journal::back(&file, a.pos(3)?)
                }
                "attempt" => {
                    a.check(&[])?;
                    journal::attempt(&file, Path::new(a.pos(3)?))
                }
                "record" => {
                    let names = [
                        "--year",
                        "--media",
                        "--service-pack",
                        "--folder",
                        "--prefix",
                        "--dry-run",
                    ];
                    a.check(&names)?;
                    let mut change = journal::Change {
                        dry_run: a.flag("--dry-run"),
                        ..Default::default()
                    };
                    if let Some(y) = a.number("--year")? {
                        change.fields.push(("year".into(), json!(y)));
                    }
                    for (opt, field) in [
                        ("--media", "media"),
                        ("--service-pack", "service_pack"),
                        ("--folder", "folder"),
                        ("--prefix", "prefix"),
                    ] {
                        if let Some(v) = a.get(opt) {
                            change.fields.push((field.into(), Value::from(v)));
                        }
                    }
                    journal::record(&file, a.pos(3)?, change)
                }
                other => return Err(format!("unknown journal command {other}")),
            }
        }
        "rehearse" => {
            a.check(&["--pace-ms", "--fail-at", "--prefix"])?;
            let pace = Duration::from_millis(a.number("--pace-ms")?.unwrap_or(900));
            rehearse::run(
                a.pos(1)?,
                rehearse::Options {
                    pace,
                    fail_at: a.get("--fail-at"),
                    prefix: a.get("--prefix"),
                },
            )
        }
        other => return Err(format!("unknown command {other}")),
    })
}

fn main() {
    let result = parse(std::env::args().skip(1)).and_then(|a| dispatch(&a));
    let code = match result {
        Ok(Ok(v)) => {
            tell(v);
            0
        }
        Ok(Err(problem)) => {
            tell(problem.to_json());
            1
        }
        Err(usage) => {
            tell(Problem::new("usage", usage).to_json());
            2
        }
    };
    std::process::exit(code);
}
