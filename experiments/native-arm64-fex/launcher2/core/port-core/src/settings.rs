//! Typed launcher settings in `settings.json`, versioned by `schema`.
//!
//! * Unknown keys are kept (`extra`), so going back to an older launcher and forward again loses nothing.
//! * Program settings are generic: their ids, options and defaults come from the catalog, so a new product
//!   or a new engine switch needs no change here.

use crate::catalog::{self, SettingSpec};
use crate::state::{self, Roots};
use crate::{CoreError, CoreResult};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::BTreeMap;

pub const SCHEMA: u32 = 1;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Settings {
    #[serde(default = "schema")]
    pub schema: u32,
    #[serde(default)]
    pub launcher: Launcher,
    /// program id → setting id → value.
    #[serde(default)]
    pub programs: BTreeMap<String, BTreeMap<String, Value>>,
    /// product id → program id that opens its documents.
    #[serde(default)]
    pub default_programs: BTreeMap<String, String>,
    /// integration id → option → value ("excel" → {"open_tables": true}).
    #[serde(default)]
    pub integrations: BTreeMap<String, BTreeMap<String, Value>>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

fn schema() -> u32 {
    SCHEMA
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Launcher {
    /// "auto" or a catalog id ("ru", "zh-Hans").
    #[serde(default = "auto")]
    pub language: String,
    /// "auto", "light", "dark".
    #[serde(default = "auto")]
    pub appearance: String,
    #[serde(default = "yes")]
    pub check_updates: bool,
    /// "stable" or "beta".
    #[serde(default = "stable")]
    pub channel: String,
    #[serde(default = "yes")]
    pub finder_integration: bool,
    /// Reports about crashes: "ask", "always", "never".
    #[serde(default = "ask")]
    pub reports: String,
    #[serde(default)]
    pub skipped_version: Option<String>,
    /// Feeds a signed feed moved us to (newest first); empty = the ones in Info.plist.
    #[serde(default)]
    pub feeds: Vec<String>,
    /// "files", "programs", "integrations", "settings".
    #[serde(default = "files")]
    pub page: String,
    /// The product whose documents and settings are in front.
    #[serde(default = "solidworks")]
    pub focus_product: String,
    /// "list" or "grid".
    #[serde(default = "list")]
    pub file_view: String,
    /// "modified" or "name".
    #[serde(default = "modified")]
    pub file_sort: String,
    /// The launcher version settings were imported from, once.
    #[serde(default)]
    pub migrated_from: Option<String>,
    #[serde(flatten)]
    pub extra: Map<String, Value>,
}

fn auto() -> String {
    "auto".into()
}
fn yes() -> bool {
    true
}
fn ask() -> String {
    "ask".into()
}
fn stable() -> String {
    "stable".into()
}
fn files() -> String {
    "files".into()
}
fn solidworks() -> String {
    "solidworks".into()
}
fn list() -> String {
    "list".into()
}
fn modified() -> String {
    "modified".into()
}

impl Default for Launcher {
    fn default() -> Self {
        serde_json::from_value(Value::Object(Map::new())).unwrap()
    }
}

impl Default for Settings {
    fn default() -> Self {
        serde_json::from_value(Value::Object(Map::new())).unwrap()
    }
}

/// Reads settings, upgrading older schemas. A damaged file is set aside, not lost.
pub fn load(roots: &Roots) -> CoreResult<Settings> {
    let path = roots.settings_file();
    match std::fs::read(&path) {
        Ok(bytes) => match serde_json::from_slice::<Value>(&bytes) {
            Ok(value) => Ok(upgrade(value)),
            Err(_) => {
                let _ = std::fs::rename(&path, path.with_extension("damaged.json"));
                Ok(Settings::default())
            }
        },
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Settings::default()),
        Err(e) => Err(CoreError::io("settings", e)),
    }
}

pub fn save(roots: &Roots, settings: &Settings) -> CoreResult<()> {
    let mut s = settings.clone();
    s.schema = SCHEMA;
    let bytes = serde_json::to_vec_pretty(&s)?;
    state::write_atomic(&roots.settings_file(), &bytes)
}

/// Schema upgrades go here: `if schema < 2 { … }`. Version 1 is the first.
fn upgrade(value: Value) -> Settings {
    serde_json::from_value(value).unwrap_or_default()
}

/// Applies a JSON merge patch (RFC 7386: objects merge, `null` removes) and checks the result is still valid.
/// The app changes settings only this way, so fields it does not know survive.
pub fn merge(current: &Settings, patch: Value) -> CoreResult<Settings> {
    fn apply(target: &mut Value, patch: Value) {
        match patch {
            Value::Object(p) => {
                if !target.is_object() {
                    *target = Value::Object(Map::new());
                }
                let t = target.as_object_mut().unwrap();
                for (k, v) in p {
                    if v.is_null() {
                        t.remove(&k);
                    } else {
                        apply(t.entry(k).or_insert(Value::Null), v);
                    }
                }
            }
            other => *target = other,
        }
    }
    let mut value = serde_json::to_value(current)?;
    apply(&mut value, patch);
    serde_json::from_value(value).map_err(|e| CoreError::bad_args(format!("settings: {e}")))
}

/// The specs of a product's settings, with options resolved for a program (e.g. installed languages).
pub fn specs(product: &str) -> Vec<SettingSpec> {
    catalog::product(product).map(|p| p.settings.clone()).unwrap_or_default()
}

/// Every setting of a program with its value or the catalog default.
pub fn effective(settings: &Settings, program_id: &str, product: &str) -> BTreeMap<String, Value> {
    let own = settings.programs.get(program_id);
    specs(product)
        .into_iter()
        .map(|spec| {
            let value = own.and_then(|o| o.get(&spec.id)).cloned().unwrap_or(spec.default.clone());
            (spec.id, value)
        })
        .collect()
}

/// Whether a setting is greyed out by another one (`disabled_when` in the catalog).
pub fn is_disabled(spec: &SettingSpec, values: &BTreeMap<String, Value>) -> bool {
    spec.disabled_when.iter().any(|(k, v)| values.get(k) == Some(v))
}

/// The engine arguments of a program's settings: `--graphics maximum --new-units mmgs --smooth-view`.
/// Values equal to "auto"/"template" are the engine's own defaults and add nothing.
pub fn engine_args(settings: &Settings, program_id: &str, product: &str) -> Vec<String> {
    let values = effective(settings, program_id, product);
    let mut args = Vec::new();
    for spec in specs(product) {
        let Some(arg) = &spec.arg else { continue };
        if is_disabled(&spec, &values) {
            continue;
        }
        match values.get(&spec.id) {
            Some(Value::Bool(true)) => args.push(arg.clone()),
            Some(Value::String(s)) if s != "auto" && s != "template" => {
                args.push(arg.clone());
                args.push(s.clone());
            }
            _ => {}
        }
    }
    args
}

/// Sets one program setting, checked against the catalog.
pub fn set_program_value(settings: &mut Settings, program_id: &str, product: &str, key: &str, value: Value) -> CoreResult<()> {
    let spec = specs(product)
        .into_iter()
        .find(|s| s.id == key)
        .ok_or_else(|| CoreError::bad_args(format!("{product} has no setting {key}")))?;
    let ok = match spec.kind.as_str() {
        "toggle" => value.is_boolean(),
        "choice" => value.as_str().is_some_and(|v| spec.source.is_some() || spec.options.iter().any(|o| o == v)),
        _ => false,
    };
    if !ok {
        return Err(CoreError::bad_args(format!("{value} is not a value of {key}")));
    }
    settings.programs.entry(program_id.to_string()).or_default().insert(key.to_string(), value);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn defaults_and_unknown_keys() {
        let s: Settings = serde_json::from_value(json!({"launcher": {"language": "ru", "future_option": 3}, "new_section": [1]})).unwrap();
        assert_eq!(s.launcher.language, "ru");
        assert!(s.launcher.check_updates);
        let back = serde_json::to_value(&s).unwrap();
        assert_eq!(back["launcher"]["future_option"], 3);
        assert_eq!(back["new_section"], json!([1]));
    }

    #[test]
    fn merge_patch() {
        let s = Settings::default();
        let s = merge(&s, json!({"launcher": {"language": "fi"}, "programs": {"solidworks.main": {"units": "ips"}}})).unwrap();
        assert_eq!(s.launcher.language, "fi");
        assert!(s.launcher.check_updates);
        assert_eq!(s.programs["solidworks.main"]["units"], "ips");
        let s = merge(&s, json!({"programs": {"solidworks.main": {"units": null}}})).unwrap();
        assert!(s.programs["solidworks.main"].get("units").is_none());
        assert!(merge(&s, json!({"launcher": {"check_updates": "yes"}})).is_err());
    }

    #[test]
    fn engine_arguments() {
        let mut s = Settings::default();
        assert_eq!(engine_args(&s, "solidworks.main", "solidworks"), ["--graphics", "maximum"]);
        set_program_value(&mut s, "solidworks.main", "solidworks", "units", json!("mmgs")).unwrap();
        set_program_value(&mut s, "solidworks.main", "solidworks", "smooth_edges", json!(true)).unwrap();
        assert_eq!(
            engine_args(&s, "solidworks.main", "solidworks"),
            ["--new-units", "mmgs", "--graphics", "maximum", "--smooth-view"]
        );
        set_program_value(&mut s, "solidworks.main", "solidworks", "graphics", json!("compatible")).unwrap();
        assert!(!engine_args(&s, "solidworks.main", "solidworks").contains(&"--smooth-view".to_string()));
        assert!(set_program_value(&mut s, "solidworks.main", "solidworks", "graphics", json!("ultra")).is_err());
    }
}
