//! What earlier runs on this Mac found out about each command, so a run spends its time where
//! windows are: the walk order, the commands known to open nothing (not run again), the known
//! hangs (run last), and how long to wait for late windows and for a command to return.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;

use sweep_core::protocol::{self, Event};

pub type Key = (String, String);

/// Ranks of the order file (lower runs first). Unlisted commands get 2 in the guest.
pub const OPENED: u8 = 0;
pub const LIKELY: u8 = 1;
pub const QUIET: u8 = 3;
pub const TROUBLE: u8 = 4;

#[derive(Default, Clone)]
struct Seen {
    opened: bool,
    /// Every record was NO_UI or UNAVAILABLE.
    only_quiet: bool,
    records: u32,
    /// Selections were tried at least once (part context).
    selections_tried: bool,
    trouble: bool,
}

/// Builds the knowledge from events, one run after another.
#[derive(Default, Clone)]
pub struct Learner {
    seen: BTreeMap<Key, Seen>,
    late: Vec<u32>,
    seconds: Vec<f64>,
    /// Seconds of every command record and restarts, for the time estimate.
    total_seconds: f64,
    total_records: u32,
    restarts: u32,
    pub runs: usize,
}

pub struct Knowledge {
    pub ranks: BTreeMap<Key, u8>,
    pub quiet: BTreeSet<Key>,
    pub trouble: BTreeSet<Key>,
    /// Wait for a window after a command returned, ms.
    pub late_ms: u64,
    /// How long a command may take, when enough commands were seen to tell; else the guest's 45 s.
    pub command_seconds: Option<u64>,
    /// Average seconds per command, restarts included, when known.
    pub per_command: Option<f64>,
}

/// Words in command names that usually open a dialog or a PropertyManager page.
const LIKELY_WORDS: &[&str] = &[
    "option", "propert", "insert", "feature", "pattern", "fillet", "chamfer", "hole", "shell", "draft", "rib", "sweep", "loft", "mirror", "plane", "axis",
    "measure", "mass", "section", "equation", "customize", "dialog", "manager", "editor", "wizard", "check", "evaluate", "analysis", "material", "config",
    "dimxpert", "move", "copy", "scale", "split", "combine", "intersect", "thicken", "boss", "cut", "revolve", "extrude", "curve", "surface", "sheetmetal",
    "weld", "mold", "export", "import", "find", "replace", "reference", "coordinate", "point", "sensor", "annotation", "note", "table", "design",
];

pub fn likely(name: &str) -> bool {
    let short = name.trim_start_matches("swCommands_").to_ascii_lowercase();
    LIKELY_WORDS.iter().any(|w| short.contains(w))
}

fn kind_is_trouble(kind: &str) -> bool {
    protocol::FATAL.contains(&kind) || kind == "COMMAND_NO_RETURN"
}

impl Learner {
    pub fn add_run<'a>(&mut self, events: impl IntoIterator<Item = &'a Event>) {
        self.runs += 1;
        for event in events {
            match event {
                Event::Command(c) if c.context == "plan" || c.context == "inspect" => {}
                Event::Command(c) => {
                    let s = self.seen.entry((c.context.clone(), c.name.clone())).or_insert(Seen { only_quiet: true, ..Default::default() });
                    s.records += 1;
                    s.opened |= c.status == "OPENED_UI";
                    s.only_quiet &= matches!(c.status.as_str(), "NO_UI" | "UNAVAILABLE");
                    s.selections_tried |= !c.tried.is_empty();
                    s.trouble |= matches!(c.status.as_str(), "TIMEOUT" | "NO_RETURN" | "LOST");
                    if let Some(ms) = c.late_ms {
                        self.late.push(ms);
                    }
                    if c.tried.is_empty() && matches!(c.status.as_str(), "OPENED_UI" | "NO_UI" | "UNAVAILABLE") {
                        self.seconds.push(c.seconds);
                    }
                    self.total_seconds += c.seconds.max(0.0);
                    self.total_records += 1;
                }
                Event::Problem { kind, subject, .. } if kind_is_trouble(kind) => {
                    if let Some((context, name)) = subject.split_once(" / ") {
                        self.seen.entry((context.to_string(), name.to_string())).or_insert(Seen { only_quiet: true, ..Default::default() }).trouble = true;
                    }
                }
                Event::Restart { .. } => self.restarts += 1,
                _ => {}
            }
        }
    }

    pub fn knowledge(&self) -> Knowledge {
        let mut ranks = BTreeMap::new();
        let (mut quiet, mut trouble) = (BTreeSet::new(), BTreeSet::new());
        for (key, s) in &self.seen {
            let rank = if s.trouble {
                trouble.insert(key.clone());
                TROUBLE
            } else if s.opened {
                OPENED
            } else if s.only_quiet && s.records > 0 && (key.0 != "part" || s.selections_tried) {
                // In a part a command is quiet only once selections were tried with it too.
                quiet.insert(key.clone());
                QUIET
            } else if likely(&key.1) {
                LIKELY
            } else {
                continue;
            };
            ranks.insert(key.clone(), rank);
        }
        // Late windows: the longest seen plus a margin; without enough of them, 1 s (it was 1.5 s
        // for every command; a window later than the wait is still caught before the next one).
        let late_ms = match self.late.iter().max() {
            Some(&max) if self.late.len() >= 5 => ((max as f64 * 1.3) as u64 + 150).clamp(600, 2000),
            _ => 1000,
        };
        // A command that does not return: 1.5 × the 99th percentile of commands that did, + 5 s.
        let command_seconds = (self.seconds.len() >= 100).then(|| {
            let mut s = self.seconds.clone();
            s.sort_by(|a, b| a.total_cmp(b));
            let p99 = s[(s.len() * 99 / 100).min(s.len() - 1)];
            ((p99 * 1.5) as u64 + 5).clamp(20, 45)
        });
        let per_command = (self.total_records >= 50).then(|| (self.total_seconds + self.restarts as f64 * 150.0) / self.total_records as f64);
        Knowledge { ranks, quiet, trouble, late_ms, command_seconds, per_command }
    }
}

/// Every other run folder next to this one (same parent), oldest first.
pub fn earlier_runs(root: &Path, current: &Path) -> Learner {
    let mut learner = Learner::default();
    let Ok(entries) = fs::read_dir(root) else { return learner };
    let mut dirs: Vec<_> = entries.filter_map(|e| e.ok().map(|e| e.path())).filter(|p| p.join("events.jsonl").is_file() && p != current).collect();
    dirs.sort();
    for dir in dirs {
        if let Ok(text) = fs::read_to_string(dir.join("events.jsonl")) {
            let events: Vec<Event> = text.lines().filter_map(protocol::parse_line).collect();
            learner.add_run(&events);
        }
    }
    learner
}

pub fn order_file(ranks: &BTreeMap<Key, u8>) -> String {
    ranks.iter().map(|((c, n), r)| format!("{c}\t{n}\t{r}\n")).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use sweep_core::protocol::CommandRecord;

    fn record(context: &str, name: &str, status: &str, tried: &[&str], late: Option<u32>) -> Event {
        Event::Command(CommandRecord {
            context: context.into(),
            name: name.into(),
            id: 1,
            status: status.into(),
            seconds: 2.0,
            windows: vec![],
            stuck: false,
            lost: vec![],
            tried: tried.iter().map(|t| t.to_string()).collect(),
            late_ms: late,
        })
    }

    #[test]
    fn earlier_runs_put_windows_first_and_quiet_and_hangs_last() {
        let mut l = Learner::default();
        l.add_run(&[
            record("part", "swCommands_Fillet", "NO_UI", &[], None),
            record("part", "swCommands_Fillet", "OPENED_UI", &["edge"], Some(400)),
            record("part", "swCommands_ZoomIn", "NO_UI", &["face", "edge"], None),
            record("part", "swCommands_Rebuild", "NO_UI", &[], None),
            record("none", "swCommands_Units", "UNAVAILABLE", &[], None),
            record("part", "swCommands_Measure", "OPENED_UI", &[], None),
            Event::Problem { kind: "COMMAND_HUNG".into(), severity: "high".into(), subject: "part / swCommands_Measure".into(), detail: String::new() },
            record("none", "swCommands_Options", "COM_ERROR", &[], None),
        ]);
        let k = l.knowledge();
        let key = |c: &str, n: &str| (c.to_string(), n.to_string());
        assert_eq!(k.ranks.get(&key("part", "swCommands_Fillet")), Some(&OPENED));
        assert!(k.quiet.contains(&key("part", "swCommands_ZoomIn")) && k.quiet.contains(&key("none", "swCommands_Units")));
        // A bare part command without selections tried, or a failed call, is not quiet.
        assert!(!k.quiet.contains(&key("part", "swCommands_Rebuild")) && !k.quiet.contains(&key("none", "swCommands_Options")));
        assert_eq!(k.ranks.get(&key("none", "swCommands_Options")), Some(&LIKELY));
        assert!(k.trouble.contains(&key("part", "swCommands_Measure")));
        assert_eq!(k.ranks.get(&key("part", "swCommands_Measure")), Some(&TROUBLE));
        // Too few late windows: the default wait; too few commands: no command limit.
        assert_eq!(k.late_ms, 1000);
        assert_eq!(k.command_seconds, None);
        assert!(order_file(&k.ranks).contains("part\tswCommands_Fillet\t0\n"));
    }

    #[test]
    fn waits_follow_what_was_measured() {
        let mut l = Learner::default();
        let mut events: Vec<Event> = (0..200).map(|i| record("none", &format!("swCommands_C{i}"), "NO_UI", &[], None)).collect();
        events.extend((0..6).map(|i| record("part", &format!("swCommands_W{i}"), "OPENED_UI", &[], Some(300 + i * 50))));
        l.add_run(&events);
        let k = l.knowledge();
        // Late windows up to 550 ms: 550 × 1.3 + 150 = 865.
        assert_eq!(k.late_ms, 865);
        // Commands took 2 s: 2 × 1.5 + 5 = 8, but never under 20 s.
        assert_eq!(k.command_seconds, Some(20));
        assert!(k.per_command.is_some());
    }
}
