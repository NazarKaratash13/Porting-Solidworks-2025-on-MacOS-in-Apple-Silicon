//! The 0.7.x launcher ("SOLIDWORKS 2025.app", bundle `org.swv3.arm64-fex`): its programs in config.json,
//! its preferences (UserDefaults, passed in by the app) and the migration of both into [`Settings`].
//!
//! Nothing here writes into the legacy folder. config.json stays owned by the engine (launch.py reads it).

use crate::settings::Settings;
use crate::state::Roots;
use crate::{activity, catalog, CoreError, CoreResult};
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub const DEFAULT_PROGRAM: &str = "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe";

/// An installed program, whatever product.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Program {
    /// "solidworks.main", "solidworks.sw2026"…
    pub id: String,
    pub product: String,
    pub year: u32,
    /// "SP5"; empty when unknown.
    pub edition: String,
    pub prefix: Option<String>,
    pub executable: Option<String>,
    /// "verified", "never_launched", "missing", "failed".
    pub status: String,
    pub is_default: bool,
    /// Where the record lives: "legacy" (0.7.x config.json) or "port".
    pub source: String,
    /// The id inside config.json ("main" or an entry of "programs").
    pub legacy_id: Option<String>,
    pub last_launch: Option<f64>,
}

/// A catalog product without an installation, offered in Programs ("ANSYS Student · Not installed").
#[derive(Debug, Clone, Serialize)]
pub struct Available {
    pub product: String,
    pub year: u32,
    pub beta: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct ProgramList {
    pub programs: Vec<Program>,
    pub available: Vec<Available>,
    pub runtime_app: Option<String>,
    pub workspace: Option<String>,
    pub home_drive: String,
}

/// Per-program launch results the launcher records (`programs-state.json`).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ProgramState {
    pub last_success: Option<f64>,
    pub last_failure: Option<f64>,
    pub last_failure_code: Option<String>,
}

pub fn read_config(roots: &Roots) -> Option<Map<String, Value>> {
    let path = roots.legacy_file("config.json")?;
    serde_json::from_slice(&std::fs::read(path).ok()?).ok()
}

fn edition_of(version: Option<&str>) -> String {
    // "33.5" → SP5 (33 = 2025). Some installs store "2025 SP5" or "SP5.0".
    let Some(v) = version else { return String::new() };
    let v = v.trim();
    if let Some(sp) = v.to_ascii_uppercase().split_whitespace().find(|p| p.starts_with("SP")) {
        return sp.split('.').next().unwrap_or(sp).to_string();
    }
    match v.split_once('.').and_then(|(_, minor)| minor.parse::<u32>().ok()) {
        Some(sp) => format!("SP{sp}"),
        None => String::new(),
    }
}

pub fn program_states(roots: &Roots) -> BTreeMap<String, ProgramState> {
    std::fs::read(roots.program_state_file())
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default()
}

pub fn record_launch(roots: &Roots, program_id: &str, ok: bool, code: Option<String>, at: f64) -> CoreResult<()> {
    let mut states = program_states(roots);
    let s = states.entry(program_id.to_string()).or_default();
    if ok {
        s.last_success = Some(at);
    } else {
        s.last_failure = Some(at);
        s.last_failure_code = code;
    }
    crate::state::write_atomic(&roots.program_state_file(), &serde_json::to_vec_pretty(&states)?)
}

/// Every installed program: the 0.7.x config (SOLIDWORKS) plus `programs.json` of this launcher (other
/// products, installed by the new installer).
pub fn programs(roots: &Roots, settings: &Settings) -> ProgramList {
    let config = read_config(roots).unwrap_or_default();
    let states = program_states(roots);
    let used_before = roots
        .legacy_file("usage.json")
        .and_then(|p| activity::read_days(&p).ok())
        .is_some_and(|d| !d.is_empty());
    let mut list = Vec::new();

    let mut entries: Vec<(String, Map<String, Value>)> = Vec::new();
    if config.get("prefix").and_then(Value::as_str).is_some() {
        entries.push(("main".into(), config.clone()));
    }
    for item in config.get("programs").and_then(Value::as_array).into_iter().flatten() {
        if let (Some(obj), Some(id)) = (item.as_object(), item.get("id").and_then(Value::as_str)) {
            if obj.get("prefix").and_then(Value::as_str).is_some() {
                entries.push((id.to_string(), obj.clone()));
            }
        }
    }
    let active = config.get("active_program").and_then(Value::as_str).unwrap_or("main").to_string();
    for (legacy_id, e) in entries {
        let prefix = e.get("prefix").and_then(Value::as_str).map(str::to_string);
        let rel = e.get("program").and_then(Value::as_str).unwrap_or(DEFAULT_PROGRAM);
        let executable = prefix.as_ref().map(|p| Path::new(p).join(rel).to_string_lossy().to_string());
        let id = format!("solidworks.{legacy_id}");
        let exists = prefix.as_ref().is_some_and(|p| Path::new(p).is_dir());
        let state = states.get(&id);
        let status = if !exists {
            "missing"
        } else if state.and_then(|s| s.last_success).is_some() || (legacy_id == "main" && used_before) {
            "verified"
        } else if state.and_then(|s| s.last_failure).is_some() {
            "failed"
        } else {
            "never_launched"
        };
        list.push(Program {
            year: e.get("year").and_then(Value::as_u64).unwrap_or(2025) as u32,
            edition: edition_of(e.get("version").and_then(Value::as_str)),
            prefix,
            executable,
            status: status.into(),
            is_default: false,
            source: "legacy".into(),
            legacy_id: Some(legacy_id.clone()),
            last_launch: state.and_then(|s| s.last_success),
            product: "solidworks".into(),
            id,
        });
    }
    // Programs this launcher installed itself.
    if let Ok(bytes) = std::fs::read(roots.data.join("programs.json")) {
        if let Ok(own) = serde_json::from_slice::<Vec<Program>>(&bytes) {
            let known: Vec<String> = list.iter().map(|p| p.id.clone()).collect();
            list.extend(own.into_iter().filter(|p| !known.contains(&p.id)));
        }
    }
    // The default of each product: the user's choice, else 0.7.x's active program, else the first.
    let legacy_default = format!("solidworks.{active}");
    for product in catalog::catalog().products.iter().map(|p| p.id.clone()) {
        let chosen = settings.default_programs.get(&product).cloned().filter(|id| list.iter().any(|p| &p.id == id));
        let fallback = if product == "solidworks" && list.iter().any(|p| p.id == legacy_default) {
            Some(legacy_default.clone())
        } else {
            list.iter().find(|p| p.product == product).map(|p| p.id.clone())
        };
        if let Some(id) = chosen.or(fallback) {
            if let Some(p) = list.iter_mut().find(|p| p.id == id) {
                p.is_default = true;
            }
        }
    }
    let available = catalog::catalog()
        .products
        .iter()
        .filter(|p| !list.iter().any(|q| q.product == p.id))
        .map(|p| Available { product: p.id.clone(), year: p.years.last().copied().unwrap_or(0), beta: p.beta })
        .collect();
    ProgramList {
        programs: list,
        available,
        runtime_app: config.get("runtime_app").and_then(Value::as_str).map(str::to_string),
        workspace: config.get("local_workspace").and_then(Value::as_str).map(str::to_string),
        home_drive: config.get("home_drive").and_then(Value::as_str).unwrap_or("H").to_string(),
    }
}

/// SOLIDWORKS languages installed next to the program (`…/SOLIDWORKS/lang/<name>`), as 0.7.x lists them.
pub fn installed_languages(program: &Program) -> Vec<String> {
    const KNOWN: [&str; 14] = [
        "english", "chinese-simplified", "chinese", "czech", "french", "german", "italian", "japanese", "korean",
        "polish", "portuguese-brazilian", "russian", "spanish", "turkish",
    ];
    let Some(exe) = &program.executable else { return vec![] };
    let lang = Path::new(exe).parent().map(|p| p.join("lang"));
    let mut found: Vec<String> = lang
        .and_then(|d| std::fs::read_dir(d).ok())
        .into_iter()
        .flatten()
        .filter_map(|e| e.ok())
        .filter(|e| e.path().is_dir())
        .map(|e| e.file_name().to_string_lossy().to_ascii_lowercase())
        .filter(|n| KNOWN.contains(&n.as_str()))
        .collect();
    found.sort_by_key(|n| (n != "english", n.clone()));
    found
}

/// What a first start of the new launcher finds of 0.7.x.
#[derive(Debug, Clone, Serialize)]
pub struct MigrationPlan {
    pub found: bool,
    pub folder: Option<String>,
    pub programs: usize,
    pub recent_files: usize,
    pub activity_days: usize,
    pub previous_versions: Vec<String>,
    pub settings: Settings,
    pub notes: Vec<String>,
}

/// `defaults`: the 0.7.x UserDefaults (`org.swv3.arm64-fex`) as JSON, read by the app.
pub fn plan(roots: &Roots, defaults: &Map<String, Value>, current: &Settings) -> MigrationPlan {
    let config = read_config(roots);
    let mut s = current.clone();
    let mut notes = Vec::new();
    let text = |k: &str| defaults.get(k).and_then(Value::as_str).map(str::to_string);
    let flag = |k: &str| defaults.get(k).and_then(|v| v.as_bool().or_else(|| v.as_i64().map(|n| n != 0)));

    if let Some(lang) = text("launcherLanguage") {
        let lang = if lang == "zh" { "zh-Hans".to_string() } else { lang };
        if crate::i18n::require_language(&lang).is_ok() {
            s.launcher.language = lang;
            notes.push("language".into());
        }
    }
    if let Some(v) = text("skippedVersion") {
        s.launcher.skipped_version = Some(v);
    }
    if let Some(feeds) = defaults.get("updateFeeds").and_then(Value::as_array) {
        s.launcher.feeds = feeds.iter().filter_map(Value::as_str).map(str::to_string).collect();
    }
    if let Some(page) = text("page") {
        s.launcher.page = match page.as_str() {
            "programs" => "programs",
            "excel" | "tables" => "integrations",
            "settings" => "settings",
            _ => "files",
        }
        .into();
    }

    let list = programs(roots, &s);
    let mut program_values = Map::new();
    if let Some(g) = text("graphics").filter(|g| ["maximum", "balanced", "compatible"].contains(&g.as_str())) {
        program_values.insert("graphics".into(), json!(g));
    }
    if let Some(smooth) = flag("smoothView") {
        program_values.insert("smooth_edges".into(), json!(smooth));
    }
    if let Some(u) = text("newUnits").filter(|u| ["template", "mmgs", "cgs", "mks", "ips"].contains(&u.as_str())) {
        program_values.insert("units".into(), json!(u));
    }
    if let Some(l) = text("swLanguage") {
        program_values.insert("language".into(), json!(l));
    }
    if !program_values.is_empty() {
        notes.push("program_settings".into());
        for p in list.programs.iter().filter(|p| p.product == "solidworks") {
            let entry = s.programs.entry(p.id.clone()).or_default();
            for (k, v) in &program_values {
                entry.entry(k.clone()).or_insert(v.clone());
            }
        }
    }
    if let Some(tables) = config.as_ref().and_then(|c| c.get("design_tables")).and_then(Value::as_object) {
        let excel = s.integrations.entry("excel".into()).or_default();
        if let Some(v) = tables.get("enabled") {
            excel.insert("open_tables".into(), v.clone());
        }
        if let Some(v) = tables.get("update_table") {
            excel.insert("update_workbook".into(), v.clone());
        }
    }
    if let Some(d) = list.programs.iter().find(|p| p.is_default && p.product == "solidworks") {
        s.default_programs.entry("solidworks".into()).or_insert(d.id.clone());
    }

    let recents = roots
        .legacy_file("recents.json")
        .and_then(|p| std::fs::read(p).ok())
        .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
        .and_then(|v| v.get("opened").and_then(Value::as_object).map(|o| o.len()))
        .unwrap_or(0);
    let activity_days = roots
        .legacy_file("usage.json")
        .and_then(|p| activity::read_days(&p).ok())
        .map(|d| d.len())
        .unwrap_or(0);
    MigrationPlan {
        found: config.is_some() || !defaults.is_empty(),
        folder: roots.legacy.as_ref().map(|p| p.to_string_lossy().to_string()),
        programs: list.programs.len(),
        recent_files: recents,
        activity_days,
        previous_versions: previous_versions(roots),
        settings: s,
        notes,
    }
}

/// Launcher versions kept for "Go back" (`Updates/Previous/<version>.zip`), newest first.
pub fn previous_versions(roots: &Roots) -> Vec<String> {
    let mut dirs: Vec<PathBuf> = vec![roots.data.join("Updates/Previous")];
    if let Some(l) = &roots.legacy {
        dirs.push(l.join("Updates/Previous"));
    }
    let mut out: Vec<String> = dirs
        .iter()
        .filter_map(|d| std::fs::read_dir(d).ok())
        .flatten()
        .filter_map(|e| e.ok())
        .filter_map(|e| e.file_name().to_string_lossy().strip_suffix(".zip").map(str::to_string))
        .filter(|v| crate::version::Version::parse(v).is_some())
        .collect();
    out.sort_by(|a, b| crate::version::Version::parse(b).cmp(&crate::version::Version::parse(a)));
    out.dedup();
    out
}

pub fn require<'a>(list: &'a ProgramList, id: &str) -> CoreResult<&'a Program> {
    list.programs.iter().find(|p| p.id == id).ok_or_else(|| CoreError::new("unknown_program", id.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn editions() {
        assert_eq!(edition_of(Some("33.5")), "SP5");
        assert_eq!(edition_of(Some("2025 SP5")), "SP5");
        assert_eq!(edition_of(Some("34.1")), "SP1");
        assert_eq!(edition_of(Some("34.0")), "SP0");
        assert_eq!(edition_of(None), "");
    }

    #[test]
    fn migration_from_a_legacy_folder() {
        let dir = std::env::temp_dir().join(format!("port-core-legacy-{}", std::process::id()));
        let legacy = dir.join("legacy");
        let prefix = dir.join("prefix");
        std::fs::create_dir_all(&legacy).unwrap();
        std::fs::create_dir_all(prefix.join("drive_c/Program Files/SOLIDWORKS/lang/russian")).unwrap();
        std::fs::create_dir_all(prefix.join("drive_c/Program Files/SOLIDWORKS/lang/english")).unwrap();
        std::fs::write(
            legacy.join("config.json"),
            serde_json::to_vec(&json!({"prefix": prefix, "year": 2025, "version": "33.5", "local_workspace": "/tmp/w",
                "design_tables": {"enabled": true, "update_table": false}})).unwrap(),
        )
        .unwrap();
        std::fs::write(legacy.join("usage.json"), br#"{"2026-12-11": 100.5}"#).unwrap();
        let roots = Roots { data: dir.join("data"), legacy: Some(legacy), logs: dir.join("logs"), preview: true, home: None };
        let defaults: Map<String, Value> =
            serde_json::from_value(json!({"launcherLanguage": "ru", "graphics": "balanced", "smoothView": 1, "newUnits": "mmgs", "page": "excel"})).unwrap();
        let plan = plan(&roots, &defaults, &Settings::default());
        assert!(plan.found);
        assert_eq!(plan.programs, 1);
        assert_eq!(plan.activity_days, 1);
        let s = &plan.settings;
        assert_eq!(s.launcher.language, "ru");
        assert_eq!(s.launcher.page, "integrations");
        assert_eq!(s.programs["solidworks.main"]["graphics"], "balanced");
        assert_eq!(s.programs["solidworks.main"]["smooth_edges"], true);
        assert_eq!(s.integrations["excel"]["open_tables"], true);
        assert_eq!(s.default_programs["solidworks"], "solidworks.main");
        let list = programs(&roots, s);
        assert_eq!(list.programs[0].status, "verified");
        assert_eq!(list.programs[0].edition, "SP5");
        assert_eq!(installed_languages(&list.programs[0]), ["english", "russian"]);
        assert!(list.available.iter().any(|a| a.product == "ansys-student"));
        std::fs::remove_dir_all(dir).ok();
    }
}
