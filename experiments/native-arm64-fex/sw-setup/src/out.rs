//! One JSON object per line on stdout, in the shape the launcher reads (`SetupMessage` in
//! Sources/SetupTool.swift, `ToolMessage` in Sources/Programs.swift): progress has `stage`, the last line has `finished`
//! or `error` and `detail`.
use serde_json::{Map, Value};
use std::io::Write;

pub fn tell(message: Value) {
    let mut out = std::io::stdout().lock();
    // A closed pipe means the launcher went away; there is nobody left to tell.
    let _ = writeln!(out, "{message}");
    let _ = out.flush();
}

/// A progress line of a step that changes the Mac. Without a launcher to read it the step ends, and what it
/// has begun is undone.
pub fn progress(message: Value) -> std::io::Result<()> {
    let mut out = std::io::stdout().lock();
    writeln!(out, "{message}")?;
    out.flush()
}

/// A problem the launcher shows to the user: `code` selects its translated sentence.
#[derive(Debug, PartialEq)]
pub struct Problem {
    pub code: &'static str,
    pub detail: String,
}

impl Problem {
    pub fn new(code: &'static str, detail: impl Into<String>) -> Self {
        Problem {
            code,
            detail: detail.into(),
        }
    }

    pub fn to_json(&self) -> Value {
        let mut m = Map::new();
        m.insert("error".into(), Value::from(self.code));
        m.insert("detail".into(), Value::from(self.detail.clone()));
        Value::Object(m)
    }
}

pub type Outcome = Result<Value, Problem>;
