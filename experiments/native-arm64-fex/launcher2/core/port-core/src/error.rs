use serde::Serialize;
use std::fmt;

/// An error the app can show. `code` is stable and maps to the string `error.<code>` in the locales;
/// `message` is English detail for logs and reports, never shown as the only explanation.
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct CoreError {
    pub code: String,
    pub message: String,
}

pub type CoreResult<T> = Result<T, CoreError>;

impl CoreError {
    pub fn new(code: &str, message: impl Into<String>) -> Self {
        Self { code: code.to_string(), message: message.into() }
    }
    pub fn bad_args(message: impl Into<String>) -> Self {
        Self::new("bad_arguments", message)
    }
    pub fn io(context: &str, error: std::io::Error) -> Self {
        let code = match error.kind() {
            std::io::ErrorKind::NotFound => "not_found",
            std::io::ErrorKind::PermissionDenied => "permission_denied",
            _ => "io",
        };
        Self::new(code, format!("{context}: {error}"))
    }
}

impl fmt::Display for CoreError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.code, self.message)
    }
}

impl std::error::Error for CoreError {}

impl From<serde_json::Error> for CoreError {
    fn from(error: serde_json::Error) -> Self {
        Self::new("bad_json", error.to_string())
    }
}
