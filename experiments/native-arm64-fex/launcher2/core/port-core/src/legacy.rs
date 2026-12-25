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
    /// What the user called it, for programs the catalog does not know ("other"); None for catalog products.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
}

/// The product id of programs the user added by hand: any Windows program, run with the generic profile.
pub const CUSTOM_PRODUCT: &str = "other";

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
            name: None,
            product: "solidworks".into(),
            id,
        });
    }
    // ANSYS Student, installed by the launcher's own runner under the 0.7.x folder.
    if let Some(program) = ansys_program(roots, &states) {
        list.push(program);
    }
    // Programs the user added (`add_custom`) and the ones this launcher installed itself.
    for mut own in read_own(roots) {
        if list.iter().any(|p| p.id == own.id) {
            continue;
        }
        let exists = own.executable.as_ref().is_some_and(|e| Path::new(e).is_file());
        own.status = status_of(exists, states.get(&own.id), false).into();
        list.push(own);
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

fn status_of(exists: bool, state: Option<&ProgramState>, used_before: bool) -> &'static str {
    if !exists {
        "missing"
    } else if state.and_then(|s| s.last_success).is_some() || used_before {
        "verified"
    } else if state.and_then(|s| s.last_failure).is_some() {
        "failed"
    } else {
        "never_launched"
    }
}

/// Where an ANSYS kit puts Workbench inside the runner's prefix: `Program Files/ANSYS Inc/<edition>/v271/…` or
/// without an edition folder (AnsysNative `workbench()` looks in the same places). `v271` is 2027 R1.
const ANSYS_WORKBENCH: &str = "Framework/bin/Win64/RunWB2.exe";
pub const ANSYS_PRODUCT: &str = "ansys-student";

/// "v271" → (2027, "R1"); anything else is not a release folder.
fn ansys_release(folder: &str) -> Option<(u32, String)> {
    let digits = folder.strip_prefix('v')?;
    if digits.len() != 3 || !digits.chars().all(|c| c.is_ascii_digit()) {
        return None;
    }
    Some((2000 + digits[..2].parse::<u32>().ok()?, format!("R{}", &digits[2..])))
}

/// The newest Workbench of the runner's ANSYS prefix: (executable, year, edition label).
fn find_workbench(drive: &Path) -> Option<(PathBuf, u32, String)> {
    let mut parents: Vec<(PathBuf, String)> = vec![
        (drive.join("Program Files/ANSYS Inc"), String::new()),
        (drive.join("Program Files/ANSYS Student"), "Student".into()),
        (drive.join("ANSYS Student"), "Student".into()),
        (drive.join("ANSYS Inc"), String::new()),
    ];
    if let Ok(entries) = std::fs::read_dir(drive.join("Program Files/ANSYS Inc")) {
        for e in entries.flatten() {
            let name = e.file_name().to_string_lossy().to_string();
            if e.path().is_dir() && !e.path().is_symlink() && ansys_release(&name).is_none() {
                let edition = name.strip_prefix("ANSYS ").unwrap_or(&name).to_string();
                parents.push((e.path(), edition));
            }
        }
    }
    let mut best: Option<(PathBuf, u32, String, String)> = None;
    for (parent, edition) in parents {
        let Ok(entries) = std::fs::read_dir(&parent) else { continue };
        for e in entries.flatten() {
            let folder = e.file_name().to_string_lossy().to_string();
            let Some((year, release)) = ansys_release(&folder) else { continue };
            let exe = e.path().join(ANSYS_WORKBENCH);
            if !exe.is_file() {
                continue;
            }
            let newer = best.as_ref().is_none_or(|b| folder > b.3);
            if newer {
                let label = if edition.is_empty() { release } else { format!("{release} {edition}") };
                best = Some((exe, year, label, folder));
            }
        }
    }
    best.map(|(exe, year, label, _)| (exe, year, label))
}

/// ANSYS (any edition), when the launcher's runner has installed it (`ansys-student-271/student/prefix`).
fn ansys_program(roots: &Roots, states: &BTreeMap<String, ProgramState>) -> Option<Program> {
    let prefix = roots.legacy.as_ref()?.join("ansys-student-271/student/prefix");
    let drive = prefix.join("drive_c");
    if prefix.is_symlink() || !drive.is_dir() {
        return None;
    }
    let (exe, year, edition) = find_workbench(&drive)?;
    let id = format!("{ANSYS_PRODUCT}.main");
    Some(Program {
        status: status_of(true, states.get(&id), false).into(),
        year,
        edition,
        prefix: Some(prefix.to_string_lossy().to_string()),
        executable: Some(exe.to_string_lossy().to_string()),
        is_default: false,
        source: "port".into(),
        legacy_id: None,
        last_launch: states.get(&id).and_then(|s| s.last_success),
        name: None,
        product: ANSYS_PRODUCT.into(),
        id,
    })
}

fn own_file(roots: &Roots) -> PathBuf {
    roots.data.join("programs.json")
}

fn read_own(roots: &Roots) -> Vec<Program> {
    std::fs::read(own_file(roots)).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default()
}

/// Adds a Windows program of the user's choice, to run with the generic profile in `prefix` (a prefix the
/// launcher already has). Returns it; adding the same program again only renames it.
pub fn add_custom(roots: &Roots, name: &str, executable: &str, prefix: &str) -> CoreResult<Program> {
    let exe = Path::new(executable);
    let is_exe = exe.extension().is_some_and(|e| e.eq_ignore_ascii_case("exe"));
    if !is_exe || !exe.is_file() {
        return Err(CoreError::new("not_a_program", executable.to_string()));
    }
    let root = Path::new(prefix);
    if !root.join("system.reg").is_file() || !root.join("drive_c").is_dir() {
        return Err(CoreError::new("not_a_prefix", prefix.to_string()));
    }
    let stem = exe.file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_default();
    let name = if name.trim().is_empty() { stem } else { name.trim().to_string() };
    use sha2::{Digest, Sha256};
    let digest = Sha256::digest(format!("{prefix}\n{executable}").as_bytes());
    let id = format!("{CUSTOM_PRODUCT}.{}", digest.iter().take(4).map(|b| format!("{b:02x}")).collect::<String>());
    let program = Program {
        id: id.clone(),
        product: CUSTOM_PRODUCT.into(),
        year: 0,
        edition: String::new(),
        prefix: Some(prefix.to_string()),
        executable: Some(executable.to_string()),
        status: "never_launched".into(),
        is_default: false,
        source: "port".into(),
        legacy_id: None,
        last_launch: None,
        name: Some(name),
    };
    let mut own = read_own(roots);
    own.retain(|p| p.id != id);
    own.push(program.clone());
    crate::fsx::write_atomic_json(&own_file(roots), &own)?;
    Ok(program)
}

/// Takes a program the user added off the list (the files stay where they are).
pub fn remove_custom(roots: &Roots, id: &str) -> CoreResult<()> {
    if !id.starts_with(&format!("{CUSTOM_PRODUCT}.")) {
        return Err(CoreError::new("unknown_program", id.to_string()));
    }
    let mut own = read_own(roots);
    own.retain(|p| p.id != id);
    crate::fsx::write_atomic_json(&own_file(roots), &own)
}

/// Leads the programs the user added from a moved folder to its new place. Their ids stay, so that settings and
/// launch results still belong to them.
pub fn moved(roots: &Roots, from: &str, to: &str) -> CoreResult<()> {
    let mut own = read_own(roots);
    let mut changed = false;
    for path in own.iter_mut().flat_map(|p| [&mut p.prefix, &mut p.executable]).flatten() {
        if let Some(new) = crate::fsx::relocated(path, from, to) {
            *path = new;
            changed = true;
        }
    }
    if changed { crate::fsx::write_atomic_json(&own_file(roots), &own) } else { Ok(()) }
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

    fn scratch(tag: &str) -> (PathBuf, Roots) {
        let dir = std::env::temp_dir().join(format!("port-core-{tag}-{}", std::process::id()));
        std::fs::remove_dir_all(&dir).ok();
        std::fs::create_dir_all(dir.join("legacy")).unwrap();
        let roots = Roots { data: dir.join("data"), legacy: Some(dir.join("legacy")), logs: dir.join("logs"), preview: true, home: None };
        (dir, roots)
    }

    #[test]
    fn ansys_student_is_listed_once_its_workbench_is_installed() {
        let (dir, roots) = scratch("ansys");
        let settings = Settings::default();
        assert!(programs(&roots, &settings).programs.iter().all(|p| p.product != ANSYS_PRODUCT));
        assert!(programs(&roots, &settings).available.iter().any(|a| a.product == ANSYS_PRODUCT));
        let drive = dir.join("legacy/ansys-student-271/student/prefix/drive_c/Program Files/ANSYS Inc");
        let bench = drive.join("ANSYS Student/v271").join(ANSYS_WORKBENCH);
        std::fs::create_dir_all(bench.parent().unwrap()).unwrap();
        std::fs::write(&bench, b"MZ").unwrap();
        let list = programs(&roots, &settings);
        let ansys = list.programs.iter().find(|p| p.product == ANSYS_PRODUCT).expect("ANSYS listed");
        assert_eq!((ansys.id.as_str(), ansys.year, ansys.status.as_str()), ("ansys-student.main", 2027, "never_launched"));
        assert_eq!(ansys.edition, "R1 Student");
        assert!(ansys.is_default, "the only program of a product is its default");
        assert!(list.available.iter().all(|a| a.product != ANSYS_PRODUCT));
        // Another edition, without a folder of its own, and a newer release: the newest Workbench is listed.
        let newer = drive.join("v281").join(ANSYS_WORKBENCH);
        std::fs::create_dir_all(newer.parent().unwrap()).unwrap();
        std::fs::write(&newer, b"MZ").unwrap();
        let again = programs(&roots, &settings);
        let ansys = again.programs.iter().find(|p| p.product == ANSYS_PRODUCT).unwrap();
        assert_eq!((ansys.year, ansys.edition.as_str()), (2028, "R1"));
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn ansys_release_folders_are_read() {
        assert_eq!(ansys_release("v271"), Some((2027, "R1".into())));
        assert_eq!(ansys_release("v252"), Some((2025, "R2".into())));
        assert_eq!(ansys_release("v2711"), None);
        assert_eq!(ansys_release("ANSYS Student"), None);
    }

    #[test]
    fn added_programs_follow_a_moved_prefix() {
        let (dir, roots) = scratch("moved");
        let prefix = dir.join("prefix");
        std::fs::create_dir_all(prefix.join("drive_c/Games")).unwrap();
        std::fs::write(prefix.join("system.reg"), b"WINE REGISTRY").unwrap();
        let (inside, outside) = (prefix.join("drive_c/Games/a.exe"), dir.join("prefix-b.exe"));
        std::fs::write(&inside, b"MZ").unwrap();
        std::fs::write(&outside, b"MZ").unwrap();
        let text = |p: &Path| p.to_string_lossy().to_string();
        let first = add_custom(&roots, "", &text(&inside), &text(&prefix)).unwrap();
        let second = add_custom(&roots, "", &text(&outside), &text(&prefix)).unwrap();
        moved(&roots, &text(&prefix), "/new/place").unwrap();
        let own = read_own(&roots);
        let of = |id: &str| own.iter().find(|p| p.id == id).unwrap();
        assert_eq!(of(&first.id).prefix.as_deref(), Some("/new/place"));
        assert_eq!(of(&first.id).executable.as_deref(), Some("/new/place/drive_c/Games/a.exe"));
        assert_eq!(of(&second.id).executable, Some(text(&outside)), "only whole folder names match");
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn custom_programs_are_added_listed_and_removed() {
        let (dir, roots) = scratch("custom");
        let prefix = dir.join("prefix");
        std::fs::create_dir_all(prefix.join("drive_c")).unwrap();
        std::fs::write(prefix.join("system.reg"), b"WINE REGISTRY").unwrap();
        let exe = dir.join("Game.exe");
        std::fs::write(&exe, b"MZ").unwrap();
        let (exe_s, prefix_s) = (exe.to_string_lossy().to_string(), prefix.to_string_lossy().to_string());

        assert_eq!(add_custom(&roots, "", "/nope.exe", &prefix_s).unwrap_err().code, "not_a_program");
        assert_eq!(add_custom(&roots, "", &exe_s, &dir.to_string_lossy()).unwrap_err().code, "not_a_prefix");
        let added = add_custom(&roots, " ", &exe_s, &prefix_s).unwrap();
        assert_eq!(added.name.as_deref(), Some("Game"));
        assert!(added.id.starts_with("other."));
        // The same program again renames it and does not duplicate it.
        let again = add_custom(&roots, "My game", &exe_s, &prefix_s).unwrap();
        assert_eq!(again.id, added.id);
        let list = programs(&roots, &Settings::default());
        let mine: Vec<_> = list.programs.iter().filter(|p| p.product == CUSTOM_PRODUCT).collect();
        assert_eq!((mine.len(), mine[0].name.as_deref(), mine[0].status.as_str()), (1, Some("My game"), "never_launched"));
        std::fs::remove_file(&exe).unwrap();
        assert_eq!(programs(&roots, &Settings::default()).programs.iter().find(|p| p.id == added.id).unwrap().status, "missing");
        assert_eq!(remove_custom(&roots, "solidworks.main").unwrap_err().code, "unknown_program");
        remove_custom(&roots, &added.id).unwrap();
        assert!(programs(&roots, &Settings::default()).programs.iter().all(|p| p.product != CUSTOM_PRODUCT));
        std::fs::remove_dir_all(dir).ok();
    }
}
