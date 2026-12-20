//! Where the install wizard stopped, so that opening it again continues from there.
//!
//! The journal is a small JSON file in the launcher's support folder (a rehearsal keeps its own).
//! Steps are done in order; going back to a step clears it and every later one, because a later step
//! was decided on the earlier answer (another kit, another folder). A path that is gone when the journal
//! is read sends the wizard back to the step that chose it.
use crate::out::{Outcome, Problem};
use serde_json::{json, Map, Value};
use std::fs;
use std::path::{Path, PathBuf};

pub const STEPS: [&str; 5] = ["version", "media", "place", "install", "finish"];
const FIELDS: [&str; 6] = [
    "year",
    "media",
    "service_pack",
    "folder",
    "prefix",
    "attempt",
];
/// The step that chose a path: if the path is gone, the wizard goes back there.
const PATHS: [(&str, &str); 3] = [
    ("media", "media"),
    ("folder", "place"),
    ("prefix", "install"),
];

#[derive(Default)]
pub struct Change {
    pub fields: Vec<(String, Value)>,
    pub dry_run: bool,
}

fn index(step: &str) -> Result<usize, Problem> {
    STEPS
        .iter()
        .position(|s| *s == step)
        .ok_or_else(|| Problem::new("journal", format!("unknown step {step}")))
}

fn fresh() -> Map<String, Value> {
    let mut m = Map::new();
    m.insert("schema".into(), json!(1));
    m.insert("completed".into(), json!([]));
    m
}

pub fn read(file: &Path) -> Map<String, Value> {
    match fs::read(file)
        .ok()
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
    {
        Some(Value::Object(m)) if m.get("schema") == Some(&json!(1)) => m,
        _ => fresh(),
    }
}

fn completed(m: &Map<String, Value>) -> Vec<String> {
    m.get("completed")
        .and_then(Value::as_array)
        .map_or_else(Vec::new, |a| {
            // Keep only a prefix of STEPS in order: a hand-edited or damaged list cannot skip a step.
            let mut out = Vec::new();
            for (i, v) in a.iter().enumerate() {
                match v.as_str() {
                    Some(s) if i < STEPS.len() && STEPS[i] == s => out.push(s.to_string()),
                    _ => break,
                }
            }
            out
        })
}

fn current(done: &[String]) -> &'static str {
    STEPS.get(done.len()).copied().unwrap_or("done")
}

fn write(file: &Path, m: &Map<String, Value>) -> Result<(), Problem> {
    let dir = file.parent().unwrap_or(Path::new("."));
    fs::create_dir_all(dir).map_err(|e| Problem::new("write", e.to_string()))?;
    let tmp: PathBuf = dir.join(format!(
        ".{}.{}",
        file.file_name().unwrap_or_default().to_string_lossy(),
        std::process::id()
    ));
    let body = serde_json::to_vec_pretty(&Value::Object(m.clone())).expect("a map serializes");
    fs::write(&tmp, body)
        .and_then(|_| fs::rename(&tmp, file))
        .map_err(|e| {
            let _ = fs::remove_file(&tmp);
            Problem::new("write", e.to_string())
        })
}

/// Drops the steps from `step` on, and the answers they gave.
fn rewind(m: &mut Map<String, Value>, step: usize) {
    let mut done = completed(m);
    done.truncate(step);
    for (field, owner) in [
        ("year", "version"),
        ("media", "media"),
        ("service_pack", "media"),
        ("folder", "place"),
        ("prefix", "install"),
        ("attempt", "install"),
    ] {
        if index(owner).unwrap() >= step {
            m.remove(field);
        }
    }
    m.insert("completed".into(), json!(done));
}

fn view(mut m: Map<String, Value>, stale: Vec<&str>) -> Value {
    let done = completed(&m);
    m.insert("step".into(), json!(current(&done)));
    m.insert("completed".into(), json!(done));
    if !stale.is_empty() {
        m.insert("stale".into(), json!(stale));
    }
    m.insert("finished".into(), json!(true));
    Value::Object(m)
}

pub fn show(file: &Path) -> Outcome {
    let mut m = read(file);
    let mut stale = Vec::new();
    for (field, owner) in PATHS {
        let gone = m
            .get(field)
            .and_then(Value::as_str)
            .is_some_and(|p| !Path::new(p).exists());
        if gone {
            let step = index(owner)?;
            // A prefix that is gone after a finished installation is the user's choice to remove it.
            if field == "prefix" && completed(&m).len() > step {
                continue;
            }
            stale.push(field);
            rewind(&mut m, step);
        }
    }
    if !stale.is_empty() {
        write(file, &m)?;
    }
    Ok(view(m, stale))
}

/// Marks `step` done with its answers. Steps before it must be done; steps after it are cleared.
pub fn record(file: &Path, step: &str, change: Change) -> Outcome {
    let at = index(step)?;
    let mut m = read(file);
    let done = completed(&m);
    if done.len() < at {
        return Err(Problem::new(
            "journal",
            format!("step {step} comes after {}", current(&done)),
        ));
    }
    if change.dry_run != m.get("dry_run").and_then(Value::as_bool).unwrap_or(false)
        && !done.is_empty()
    {
        return Err(Problem::new(
            "journal",
            "a rehearsal and an installation do not share a journal",
        ));
    }
    rewind(&mut m, at);
    for (k, v) in change.fields {
        if !FIELDS.contains(&k.as_str()) {
            return Err(Problem::new("journal", format!("unknown field {k}")));
        }
        m.insert(k, v);
    }
    let mut now = completed(&m);
    now.push(step.to_string());
    m.insert("completed".into(), json!(now));
    m.insert("dry_run".into(), json!(change.dry_run));
    write(file, &m)?;
    Ok(view(m, vec![]))
}

/// Notes the prefix an installation is about to create, before it exists, so an interrupted
/// attempt can be found and offered for removal when the wizard opens again.
pub fn attempt(file: &Path, prefix: &Path) -> Outcome {
    let mut m = read(file);
    let done = completed(&m);
    if current(&done) != "install" {
        return Err(Problem::new(
            "journal",
            format!("the installation starts after {}", current(&done)),
        ));
    }
    m.insert("attempt".into(), json!(prefix));
    write(file, &m)?;
    Ok(view(m, vec![]))
}

pub fn back(file: &Path, step: &str) -> Outcome {
    let at = index(step)?;
    let mut m = read(file);
    rewind(&mut m, at);
    write(file, &m)?;
    Ok(view(m, vec![]))
}

pub fn reset(file: &Path) -> Outcome {
    match fs::remove_file(file) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(Problem::new("write", e.to_string())),
    }
    Ok(view(fresh(), vec![]))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(name: &str) -> PathBuf {
        let d =
            std::env::temp_dir().join(format!("sw-setup-journal-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    fn with(fields: &[(&str, Value)]) -> Change {
        Change {
            fields: fields
                .iter()
                .map(|(k, v)| (k.to_string(), v.clone()))
                .collect(),
            dry_run: false,
        }
    }

    #[test]
    fn steps_go_in_order_and_resume() {
        let d = tmp("order");
        let f = d.join("journal.json");
        assert_eq!(show(&f).unwrap()["step"], "version");
        assert!(record(&f, "media", with(&[])).is_err());
        record(&f, "version", with(&[("year", json!(2025))])).unwrap();
        let kit = d.join("kit");
        fs::create_dir(&kit).unwrap();
        record(
            &f,
            "media",
            with(&[("media", json!(kit)), ("service_pack", json!("5"))]),
        )
        .unwrap();
        let v = show(&f).unwrap();
        assert_eq!(v["step"], "place");
        assert_eq!(v["year"], 2025);
    }

    #[test]
    fn going_back_clears_later_answers() {
        let d = tmp("back");
        let f = d.join("journal.json");
        record(&f, "version", with(&[("year", json!(2025))])).unwrap();
        record(&f, "media", with(&[("media", json!(d))])).unwrap();
        record(&f, "place", with(&[("folder", json!(d))])).unwrap();
        let v = back(&f, "media").unwrap();
        assert_eq!(v["step"], "media");
        assert!(v.get("folder").is_none() && v.get("media").is_none());
        assert_eq!(v["year"], 2025);
    }

    #[test]
    fn a_missing_kit_sends_the_wizard_back() {
        let d = tmp("stale");
        let f = d.join("journal.json");
        let kit = d.join("kit");
        fs::create_dir(&kit).unwrap();
        record(&f, "version", with(&[("year", json!(2025))])).unwrap();
        record(&f, "media", with(&[("media", json!(kit))])).unwrap();
        record(&f, "place", with(&[("folder", json!(d))])).unwrap();
        fs::remove_dir(&kit).unwrap();
        let v = show(&f).unwrap();
        assert_eq!(v["step"], "media");
        assert_eq!(v["stale"], json!(["media"]));
        assert!(v.get("folder").is_none());
    }

    #[test]
    fn a_damaged_journal_starts_over() {
        let d = tmp("damaged");
        let f = d.join("journal.json");
        fs::write(&f, b"{not json").unwrap();
        assert_eq!(show(&f).unwrap()["step"], "version");
        fs::write(&f, br#"{"schema":1,"completed":["version","install"]}"#).unwrap();
        assert_eq!(show(&f).unwrap()["step"], "media");
    }

    #[test]
    fn rehearsal_and_real_journals_stay_apart() {
        let d = tmp("dry");
        let f = d.join("journal.json");
        record(&f, "version", with(&[("year", json!(2025))])).unwrap();
        let dry = Change {
            fields: vec![],
            dry_run: true,
        };
        assert!(record(&f, "media", dry).is_err());
    }

    #[test]
    fn an_attempt_is_only_noted_at_the_install_step() {
        let d = tmp("attempt");
        let f = d.join("journal.json");
        assert!(attempt(&f, &d.join("p")).is_err());
        record(&f, "version", with(&[("year", json!(2025))])).unwrap();
        record(&f, "media", with(&[("media", json!(d))])).unwrap();
        record(&f, "place", with(&[("folder", json!(d))])).unwrap();
        assert_eq!(
            attempt(&f, &d.join("p")).unwrap()["attempt"],
            json!(d.join("p"))
        );
        assert_eq!(reset(&f).unwrap()["step"], "version");
    }
}
