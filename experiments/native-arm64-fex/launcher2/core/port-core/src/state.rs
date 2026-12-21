//! Where the launcher keeps its files. The app resolves the folders (it knows the sandbox, test overrides and
//! whether this is a preview build) and hands them over once with `core.configure`.

use crate::{CoreError, CoreResult};
use serde::{Deserialize, Serialize};
use std::path::PathBuf;
use std::sync::RwLock;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Roots {
    /// Settings, recents, program state of this launcher.
    pub data: PathBuf,
    /// The 0.7.x launcher's folder (`~/Library/Application Support/SOLIDWORKS ARM64`). Read for migration and,
    /// in production, shared with the engine, which keeps config.json, session.json and usage.json there.
    #[serde(default)]
    pub legacy: Option<PathBuf>,
    pub logs: PathBuf,
    /// A preview build never writes into `legacy`.
    #[serde(default)]
    pub preview: bool,
    /// The user's home, for report redaction and `~` paths.
    #[serde(default)]
    pub home: Option<PathBuf>,
}

static ROOTS: RwLock<Option<Roots>> = RwLock::new(None);

pub fn configure(roots: Roots) -> CoreResult<()> {
    std::fs::create_dir_all(&roots.data).map_err(|e| CoreError::io("data folder", e))?;
    std::fs::create_dir_all(&roots.logs).map_err(|e| CoreError::io("logs folder", e))?;
    *ROOTS.write().unwrap() = Some(roots);
    Ok(())
}

pub fn roots() -> CoreResult<Roots> {
    ROOTS
        .read()
        .unwrap()
        .clone()
        .ok_or_else(|| CoreError::new("not_configured", "call core.configure first"))
}

impl Roots {
    pub fn settings_file(&self) -> PathBuf {
        self.data.join("settings.json")
    }
    pub fn program_state_file(&self) -> PathBuf {
        self.data.join("programs-state.json")
    }
    /// recents.json: shared with 0.7.x in production (same format), private in a preview.
    pub fn recents_file(&self) -> PathBuf {
        self.data.join("recents.json")
    }
    pub fn legacy_file(&self, name: &str) -> Option<PathBuf> {
        self.legacy.as_ref().map(|d| d.join(name)).filter(|p| p.exists())
    }
}

/// Writes `bytes` to `path` atomically (temporary file + rename), creating the folder.
pub fn write_atomic(path: &std::path::Path, bytes: &[u8]) -> CoreResult<()> {
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| CoreError::io("folder", e))?;
    }
    let tmp = path.with_extension(format!("tmp-{}", std::process::id()));
    std::fs::write(&tmp, bytes).map_err(|e| CoreError::io("write", e))?;
    std::fs::rename(&tmp, path).map_err(|e| {
        let _ = std::fs::remove_file(&tmp);
        CoreError::io("rename", e)
    })
}
