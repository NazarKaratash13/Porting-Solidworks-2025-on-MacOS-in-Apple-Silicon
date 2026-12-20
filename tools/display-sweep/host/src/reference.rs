//! A reference run from an ordinary Windows computer (sw-sweep.exe --reference, maybe another
//! SOLIDWORKS version) against a run under Wine: the same command should open a window with
//! the same controls, and a control with a caption there should have one here. Structure only,
//! no pixels: the versions and the fonts differ.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

use sweep_core::protocol::{self, CommandRecord, ControlRecord, Event, WindowRecord};
use sweep_core::report::{Finding, Report, Severity};

fn key(c: &ControlRecord) -> Option<String> {
    (c.ctrl_id != 0).then(|| format!("{}#{}", c.class.to_ascii_lowercase(), c.ctrl_id))
}

fn keys(w: &WindowRecord) -> BTreeSet<String> {
    w.controls.iter().filter_map(key).collect()
}

fn jaccard(a: &BTreeSet<String>, b: &BTreeSet<String>) -> f64 {
    let union = a.union(b).count();
    if union == 0 { 0.0 } else { a.intersection(b).count() as f64 / union as f64 }
}

fn commands(events: &[Event]) -> BTreeMap<(String, String), CommandRecord> {
    let mut out = BTreeMap::new();
    for e in events {
        if let Event::Command(c) = e {
            if c.context != "plan" && c.context != "inspect" {
                out.insert((c.context.clone(), c.name.clone()), c.clone());
            }
        }
    }
    out
}

pub struct Compared {
    pub findings: Vec<Finding>,
    pub commands: usize,
    pub windows: usize,
}

/// Compare the commands both runs did.
pub fn compare(reference: &[Event], ours: &[Event], revision: &str) -> Compared {
    let (theirs, mine) = (commands(reference), commands(ours));
    let note = format!("эталон: Windows, SOLIDWORKS {revision}; другая версия, различие может быть штатным, проверить глазами");
    let mut out = Compared { findings: Vec::new(), commands: 0, windows: 0 };
    for (k, r) in &theirs {
        let Some(m) = mine.get(k) else { continue };
        if ["LOST", "TIMEOUT", "NO_RETURN"].contains(&m.status.as_str()) || ["LOST", "TIMEOUT"].contains(&r.status.as_str()) {
            continue;
        }
        out.commands += 1;
        let place = format!("{}/{}", k.0, k.1.trim_start_matches("swCommands_"));
        let ref_tops: Vec<&WindowRecord> = r.windows.iter().filter(|w| w.top_level).collect();
        if !ref_tops.is_empty() && m.windows.is_empty() {
            out.findings.push(
                Finding::new("reference", "REF_NO_WINDOW", Severity::Low, place.clone(), format!("на Windows команда открывает окно «{}», под Wine окна нет; {note}", ref_tops[0].title), "heuristic")
                    .with_key(&[&k.0, &k.1]),
            );
            continue;
        }
        for rw in &r.windows {
            let rk = keys(rw);
            if rk.len() < 3 {
                continue;
            }
            let best = m.windows.iter().map(|w| (jaccard(&rk, &keys(w)), w)).max_by(|a, b| a.0.total_cmp(&b.0));
            let Some((score, mw)) = best else { continue };
            if score < 0.3 {
                continue;
            }
            out.windows += 1;
            let mk = keys(mw);
            let missing: Vec<String> = rw
                .controls
                .iter()
                .filter(|c| c.has_content)
                .filter_map(|c| key(c).filter(|x| !mk.contains(x)).map(|x| format!("{x} «{}»", c.text.trim())))
                .collect();
            let window = format!("{place} → [{}]", rw.class);
            if !missing.is_empty() {
                out.findings.push(
                    Finding::new(
                        "reference",
                        "REF_CONTROL_MISSING",
                        Severity::Low,
                        window.clone(),
                        format!("нет элементов, которые есть на Windows ({}): {}; {note}", missing.len(), missing.iter().take(6).cloned().collect::<Vec<_>>().join(", ")),
                        "heuristic",
                    )
                    .with_key(&[&k.0, &k.1, &rw.class]),
                );
            }
            let ours: BTreeMap<String, &ControlRecord> = mw.controls.iter().filter_map(|c| key(c).map(|x| (x, c))).collect();
            let empty: Vec<String> = rw
                .controls
                .iter()
                .filter(|c| !c.text.trim().is_empty())
                .filter_map(|c| {
                    let x = key(c)?;
                    ours.get(&x).filter(|o| o.text.trim().is_empty()).map(|_| format!("{x} «{}»", c.text.trim()))
                })
                .collect();
            if !empty.is_empty() {
                out.findings.push(
                    Finding::new(
                        "reference",
                        "REF_TEXT_EMPTY",
                        Severity::Low,
                        window,
                        format!("у элементов нет подписи, а на Windows есть ({}): {}; {note}", empty.len(), empty.iter().take(6).cloned().collect::<Vec<_>>().join(", ")),
                        "heuristic",
                    )
                    .with_key(&[&k.0, &k.1, &rw.class, "text"]),
                );
            }
        }
    }
    out
}

fn events(path: &Path) -> Vec<Event> {
    fs::read_to_string(path).map(|t| t.lines().filter_map(protocol::parse_line).collect()).unwrap_or_default()
}

/// `display-sweep reference --zip FILE --run DIR`: unpack the reference beside the run, compare,
/// and add the differences to the run's report.
pub fn import(zip: &Path, run: &Path) -> Result<PathBuf, String> {
    let stem = zip.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_else(|| "reference".into());
    let target = run.join("reference").join(&stem);
    // Someone else's zip: look at the names before anything is written.
    let listing = Command::new("/usr/bin/unzip").arg("-Z1").arg(zip).output().map_err(|e| format!("unzip: {e}"))?;
    let names = String::from_utf8_lossy(&listing.stdout).into_owned();
    if !listing.status.success() || names.lines().any(|n| n.starts_with('/') || n.split(['/', '\\']).any(|p| p == "..")) {
        return Err(format!("{}: не архив эталона или в нём пути наружу", zip.display()));
    }
    fs::create_dir_all(&target).map_err(|e| e.to_string())?;
    let status = Command::new("/usr/bin/unzip").arg("-o").arg("-q").arg(zip).arg("-d").arg(&target).status().map_err(|e| format!("unzip: {e}"))?;
    if !status.success() {
        return Err(format!("unzip не распаковал {}", zip.display()));
    }
    let theirs = events(&target.join("events.jsonl"));
    if theirs.is_empty() {
        return Err(format!("в {} нет events.jsonl эталона", zip.display()));
    }
    let revision = theirs
        .iter()
        .find_map(|e| match e {
            Event::Hello { revision, .. } => Some(revision.clone()),
            _ => None,
        })
        .unwrap_or_default();
    let compared = compare(&theirs, &events(&run.join("events.jsonl")), &revision);
    let mut report: Report = fs::read_to_string(run.join("report.json"))
        .ok()
        .and_then(|t| serde_json::from_str(&t).ok())
        .ok_or_else(|| format!("{}: нет report.json, сначала закончите или разберите прогон", run.display()))?;
    report.findings.retain(|f| f.part != "reference");
    report.findings.extend(compared.findings.iter().cloned());
    report.coverage.insert(
        "reference".into(),
        serde_json::json!({"эталон": format!("SOLIDWORKS {revision} на Windows"), "команд сравнено": compared.commands,
                           "окон сопоставлено": compared.windows, "различий": compared.findings.len()}),
    );
    crate::write_outputs(run, &report)?;
    Ok(run.join("SUMMARY.md"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn control(id: i32, text: &str) -> ControlRecord {
        ControlRecord { hwnd: 1, class: "Button".into(), text: text.into(), rect: [0, 0, 10, 10], has_content: true, guest_ink: None, style: 3, ctrl_id: id, text_size: None, parent: 1, outside: 0 }
    }

    fn window(controls: Vec<ControlRecord>) -> WindowRecord {
        WindowRecord { hwnd: 1, class: "#32770".into(), title: "Fillet".into(), frame: [0, 0, 1, 1], rect: [0, 0, 1, 1], top_level: true, capture: None, guest_ink: None, style: 0, ex_style: 0, layered_attributes: None, over_view: false, controls }
    }

    fn command(name: &str, windows: Vec<WindowRecord>) -> Event {
        Event::Command(CommandRecord { context: "part".into(), name: name.into(), id: 1, status: if windows.is_empty() { "NO_UI" } else { "OPENED_UI" }.into(), seconds: 1.0, windows, stuck: false, lost: vec![], tried: vec![], late_ms: None })
    }

    #[test]
    fn missing_windows_controls_and_captions_are_found() {
        let reference = vec![
            command("swCommands_Fillet", vec![window(vec![control(1, "A"), control(2, "B"), control(3, "C"), control(4, "D")])]),
            command("swCommands_Chamfer", vec![window(vec![control(1, "A"), control(2, "B"), control(3, "C")])]),
        ];
        let ours = vec![
            command("swCommands_Fillet", vec![window(vec![control(1, "A"), control(2, ""), control(3, "C")])]),
            command("swCommands_Chamfer", vec![]),
        ];
        let c = compare(&reference, &ours, "34.0");
        let kinds: Vec<&str> = c.findings.iter().map(|f| f.kind.as_str()).collect();
        assert_eq!(kinds, ["REF_NO_WINDOW", "REF_CONTROL_MISSING", "REF_TEXT_EMPTY"]);
        assert!(c.findings[1].detail.contains("button#4"));
        assert!(c.findings[2].detail.contains("button#2") && c.findings[2].detail.contains("34.0"));
        assert_eq!((c.commands, c.windows), (2, 1));
    }
}
