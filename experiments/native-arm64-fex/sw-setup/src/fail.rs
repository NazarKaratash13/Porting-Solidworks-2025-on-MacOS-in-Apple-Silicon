//! Why a command of the program manager ended early, and what the launcher is told about it.
use crate::out::Problem;
use serde_json::{json, Value};
use std::io::{self, ErrorKind};
use std::path::{Path, PathBuf};

#[derive(Debug)]
pub enum Fail {
    /// A refusal the launcher has a translated text for.
    Problem(Problem),
    /// The launcher asked to stop (SIGTERM).
    Cancelled,
    /// A program that was started did not end in time.
    Timeout(String),
    Io(io::Error, Option<PathBuf>),
    Other(String),
}

pub type Result<T> = std::result::Result<T, Fail>;

pub fn problem<T>(code: &'static str, detail: impl Into<String>) -> Result<T> {
    Err(Fail::Problem(Problem::new(code, detail)))
}

pub fn other<T>(text: impl Into<String>) -> Result<T> {
    Err(Fail::Other(text.into()))
}

impl Fail {
    pub fn message(&self) -> String {
        match self {
            Fail::Problem(p) if p.detail.is_empty() => p.code.into(),
            Fail::Problem(p) => p.detail.clone(),
            Fail::Cancelled => "cancelled".into(),
            Fail::Timeout(text) | Fail::Other(text) => text.clone(),
            Fail::Io(error, Some(path)) => format!("{error}: {}", path.display()),
            Fail::Io(error, None) => error.to_string(),
        }
    }

    pub fn to_json(&self) -> Value {
        let place = |path: &Option<PathBuf>| match path {
            Some(path) => path.to_string_lossy().into_owned(),
            None => self.message(),
        };
        match self {
            Fail::Problem(p) => p.to_json(),
            Fail::Cancelled => json!({"error": "cancelled"}),
            Fail::Io(e, path) if e.kind() == ErrorKind::NotFound => {
                json!({"error": "missing", "detail": place(path)})
            }
            Fail::Io(e, path) if e.kind() == ErrorKind::PermissionDenied => {
                json!({"error": "write", "detail": place(path)})
            }
            _ => json!({"error": "failed", "detail": self.message()}),
        }
    }
}

impl From<Problem> for Fail {
    fn from(problem: Problem) -> Self {
        Fail::Problem(problem)
    }
}

impl From<io::Error> for Fail {
    fn from(error: io::Error) -> Self {
        Fail::Io(error, None)
    }
}

/// Names the file an operation was about.
pub trait At<T> {
    fn at(self, path: &Path) -> Result<T>;
}

impl<T> At<T> for io::Result<T> {
    fn at(self, path: &Path) -> Result<T> {
        self.map_err(|error| Fail::Io(error, Some(path.to_path_buf())))
    }
}
