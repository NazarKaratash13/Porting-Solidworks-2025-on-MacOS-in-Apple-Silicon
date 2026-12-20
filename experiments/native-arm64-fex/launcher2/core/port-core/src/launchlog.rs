//! The launch log the user sees ("Launch log" page): steps of one session with time, state and detail.
//!
//! The engine reports progress as JSON lines (`session-events.jsonl`, see docs/INTEGRATION.md):
//! `{"ts": 1734700201.5, "step": "environment", "state": "ok", "detail": "…", "code": null}`.
//! A step can be reported several times; the last report wins and keeps the first timestamp's order.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct Event {
    pub ts: f64,
    pub step: String,
    /// "running", "ok", "warning", "error", "skipped".
    pub state: String,
    #[serde(default)]
    pub detail: Option<String>,
    /// Machine-readable reason for warnings and errors ("timeout", "adl_missing"…), localized by the app.
    #[serde(default)]
    pub code: Option<String>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Summary {
    pub steps: Vec<Event>,
    /// "running", "ok", "error".
    pub outcome: String,
    pub failure_code: Option<String>,
}

/// Steps known to the app, in their usual order. Unknown steps are shown as they come.
pub const STEPS: [&str; 6] = ["file_check", "environment", "start", "wait_window", "open_document", "ready"];

pub fn summarize(lines: &str) -> Summary {
    let mut steps: Vec<Event> = Vec::new();
    for line in lines.lines().map(str::trim).filter(|l| !l.is_empty()) {
        let Ok(event) = serde_json::from_str::<Event>(line) else { continue };
        if event.step == "session" && event.state == "started" {
            steps.clear();
            continue;
        }
        match steps.iter_mut().find(|s| s.step == event.step) {
            Some(existing) => {
                let first = existing.ts;
                *existing = event;
                existing.ts = first.min(existing.ts);
            }
            None => steps.push(event),
        }
    }
    let failure = steps.iter().find(|s| s.state == "error");
    let outcome = if failure.is_some() {
        "error"
    } else if steps.iter().any(|s| s.step == "ready" && s.state == "ok") {
        "ok"
    } else {
        "running"
    };
    Summary { failure_code: failure.and_then(|f| f.code.clone()), outcome: outcome.into(), steps }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn last_report_wins() {
        let log = r#"
{"ts": 1, "step": "session", "state": "started"}
{"ts": 1, "step": "file_check", "state": "ok"}
{"ts": 2, "step": "start", "state": "running"}
{"ts": 3, "step": "start", "state": "ok", "detail": "pid 42"}
{"ts": 70, "step": "wait_window", "state": "error", "code": "timeout"}
not json
"#;
        let s = summarize(log);
        assert_eq!(s.steps.len(), 3);
        assert_eq!(s.steps[1].ts, 2.0);
        assert_eq!(s.steps[1].detail.as_deref(), Some("pid 42"));
        assert_eq!(s.outcome, "error");
        assert_eq!(s.failure_code.as_deref(), Some("timeout"));
    }
}
