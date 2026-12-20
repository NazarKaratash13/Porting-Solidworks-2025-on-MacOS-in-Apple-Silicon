//! Translations. Each language is one flat JSON file in `locales/` (`"key": "message"` plus `_meta`), embedded
//! at build time. Lookups fall back along `pt-BR → pt → _meta.fallback → en`, so a partial translation
//! never shows a key.

pub mod message;
pub mod plural;

use crate::{CoreError, CoreResult};
use serde::Serialize;
use serde_json::{Map, Value};
use std::collections::{BTreeMap, HashMap};
use std::sync::OnceLock;

pub const BASE: &str = "en";

#[derive(Debug, Clone, Serialize)]
pub struct LanguageInfo {
    pub id: String,
    /// The language's own name ("Deutsch"), shown in the language menu.
    pub name: String,
    pub english: String,
    /// "ltr" or "rtl".
    pub dir: String,
    /// Share of the base catalog's keys translated, 0…1.
    pub completeness: f64,
}

pub struct Catalog {
    pub info: LanguageInfo,
    pub fallback: Option<String>,
    pub messages: HashMap<String, String>,
}

fn catalogs() -> &'static BTreeMap<String, Catalog> {
    static ALL: OnceLock<BTreeMap<String, Catalog>> = OnceLock::new();
    ALL.get_or_init(|| {
        let mut map = BTreeMap::new();
        for (id, json) in crate::embedded::CATALOGS {
            let value: Map<String, Value> = match serde_json::from_str(json) {
                Ok(v) => v,
                Err(e) => panic!("locales/{id}.json is not valid JSON: {e}"),
            };
            let meta = value.get("_meta").and_then(Value::as_object).cloned().unwrap_or_default();
            let text = |k: &str| meta.get(k).and_then(Value::as_str).map(str::to_string);
            let messages: HashMap<String, String> = value
                .iter()
                .filter(|(k, _)| !k.starts_with('_'))
                .filter_map(|(k, v)| v.as_str().map(|s| (k.clone(), s.to_string())))
                .collect();
            map.insert(
                id.to_string(),
                Catalog {
                    info: LanguageInfo {
                        id: id.to_string(),
                        name: text("name").unwrap_or_else(|| id.to_string()),
                        english: text("english").unwrap_or_else(|| id.to_string()),
                        dir: text("dir").unwrap_or_else(|| "ltr".into()),
                        completeness: 0.0,
                    },
                    fallback: text("fallback"),
                    messages,
                },
            );
        }
        let base_count = map.get(BASE).map(|c| c.messages.len()).unwrap_or(1).max(1) as f64;
        let base_keys: Vec<String> = map.get(BASE).map(|c| c.messages.keys().cloned().collect()).unwrap_or_default();
        for c in map.values_mut() {
            let have = base_keys.iter().filter(|k| c.messages.contains_key(*k)).count() as f64;
            c.info.completeness = (have / base_count * 1000.0).round() / 1000.0;
        }
        map
    })
}

pub fn languages() -> Vec<LanguageInfo> {
    let mut list: Vec<LanguageInfo> = catalogs().values().map(|c| c.info.clone()).collect();
    list.sort_by(|a, b| a.english.cmp(&b.english));
    list
}

/// Languages to try for `lang`, most specific first, ending with the base language.
pub fn chain(lang: &str) -> Vec<String> {
    let all = catalogs();
    let mut out: Vec<String> = Vec::new();
    let push = |id: &str, out: &mut Vec<String>| {
        if all.contains_key(id) && !out.iter().any(|x| x == id) {
            out.push(id.to_string());
        }
    };
    let mut current = Some(lang.to_string());
    let mut guard = 0;
    while let Some(id) = current.take() {
        guard += 1;
        if guard > 8 {
            break;
        }
        push(&id, &mut out);
        if let Some((parent, _)) = id.rsplit_once('-') {
            push(parent, &mut out);
        }
        current = all.get(&id).and_then(|c| c.fallback.clone());
    }
    push(BASE, &mut out);
    out
}

pub fn lookup(lang: &str, key: &str) -> Option<&'static str> {
    let all = catalogs();
    chain(lang).iter().find_map(|id| all.get(id).and_then(|c| c.messages.get(key)).map(String::as_str))
}

/// The message `key` in `lang` with `args`. A missing key renders as the key itself, so it is visible in the UI
/// and caught by `port-cli l10n-check`.
pub fn format(lang: &str, key: &str, args: &Map<String, Value>) -> String {
    let Some(source) = lookup(lang, key) else { return key.to_string() };
    if !source.contains('{') {
        return source.to_string();
    }
    match message::parse(source) {
        Ok(parts) => message::render(&parts, lang, args),
        Err(_) => source.to_string(),
    }
}

/// Every message of `lang` without arguments, resolved with fallbacks: the app caches this table and asks
/// [`format`] only for messages with arguments.
pub fn table(lang: &str) -> BTreeMap<String, String> {
    let all = catalogs();
    let mut out = BTreeMap::new();
    for id in chain(lang).iter().rev() {
        if let Some(c) = all.get(id) {
            for (k, v) in &c.messages {
                out.insert(k.clone(), v.clone());
            }
        }
    }
    out.retain(|_, v| !v.contains('{'));
    out
}

/// The supported language closest to the user's preferences (`Locale.preferredLanguages`: "ru-RU",
/// "zh-Hant-TW", "pt-BR"…).
pub fn best_match(preferred: &[String]) -> String {
    let all = catalogs();
    for tag in preferred {
        let tag = tag.replace('_', "-");
        let parts: Vec<&str> = tag.split('-').collect();
        let lang = parts[0].to_ascii_lowercase();
        if lang == "zh" {
            let traditional = parts.iter().any(|p| matches!(*p, "Hant" | "TW" | "HK" | "MO"));
            let id = if traditional { "zh-Hant" } else { "zh-Hans" };
            if all.contains_key(id) {
                return id.to_string();
            }
            continue;
        }
        if all.contains_key(&tag) {
            return tag;
        }
        if parts.len() > 1 {
            let two = format!("{}-{}", lang, parts[parts.len() - 1]);
            if all.contains_key(&two) {
                return two;
            }
        }
        if all.contains_key(&lang) {
            return lang;
        }
        // pt-PT → pt-BR, the Portuguese we ship.
        if let Some(id) = all.keys().find(|id| id.split('-').next() == Some(lang.as_str())) {
            return id.clone();
        }
    }
    BASE.to_string()
}

#[derive(Debug, Default, Serialize)]
pub struct CheckReport {
    pub languages: usize,
    pub keys: usize,
    pub problems: Vec<String>,
    pub missing: BTreeMap<String, Vec<String>>,
}

/// Validates every catalog against the base: syntax, the same arguments, the plural categories the language
/// needs, and no keys the base does not have.
pub fn check() -> CheckReport {
    let all = catalogs();
    let mut report = CheckReport { languages: all.len(), ..Default::default() };
    let Some(base) = all.get(BASE) else {
        report.problems.push("no base catalog en.json".into());
        return report;
    };
    report.keys = base.messages.len();
    let mut base_sigs = HashMap::new();
    for (k, v) in &base.messages {
        match message::parse(v) {
            Ok(p) => {
                base_sigs.insert(k.clone(), message::signature(&p).0);
            }
            Err(e) => report.problems.push(format!("en: {k}: {e}")),
        }
    }
    for (id, c) in all {
        if id == BASE {
            continue;
        }
        let missing: Vec<String> = base.messages.keys().filter(|k| !c.messages.contains_key(*k)).cloned().collect();
        if !missing.is_empty() {
            report.missing.insert(id.clone(), missing);
        }
        for (k, v) in &c.messages {
            let Some(expected) = base_sigs.get(k) else {
                report.problems.push(format!("{id}: {k}: key is not in en.json"));
                continue;
            };
            match message::parse(v) {
                Err(e) => report.problems.push(format!("{id}: {k}: {e}")),
                Ok(parts) => {
                    let (names, plurals) = message::signature(&parts);
                    if &names != expected {
                        report.problems.push(format!("{id}: {k}: arguments {names:?}, en has {expected:?}"));
                    }
                    for cats in plurals {
                        for need in plural::required(id) {
                            if !cats.iter().any(|c| c == need) {
                                report.problems.push(format!("{id}: {k}: plural needs '{need}'"));
                            }
                        }
                    }
                }
            }
        }
    }
    report.missing.retain(|_, v| !v.is_empty());
    report
}

pub fn keys() -> Vec<String> {
    let mut k: Vec<String> = catalogs().get(BASE).map(|c| c.messages.keys().cloned().collect()).unwrap_or_default();
    k.sort();
    k
}

pub fn require_language(lang: &str) -> CoreResult<()> {
    if catalogs().contains_key(lang) || lang == "auto" {
        Ok(())
    } else {
        Err(CoreError::new("unknown_language", format!("no catalog {lang}")))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn catalogs_are_valid() {
        let report = check();
        assert!(report.problems.is_empty(), "{:#?}", report.problems);
        assert!(report.languages >= 2);
    }

    #[test]
    fn matching() {
        let m = |v: &[&str]| best_match(&v.iter().map(|s| s.to_string()).collect::<Vec<_>>());
        assert_eq!(m(&["ru-RU", "en-US"]), "ru");
        assert_eq!(m(&["xx-YY", "de-AT"]), "de");
        assert_eq!(m(&["zh-Hant-TW"]), "zh-Hant");
        assert_eq!(m(&["zh-CN"]), "zh-Hans");
        assert_eq!(m(&["pt-PT"]), "pt-BR");
        assert_eq!(m(&["xx"]), "en");
    }

    #[test]
    fn fallback() {
        assert!(lookup("ru", "files.count").is_some());
        assert_eq!(chain("pt-BR").last().map(String::as_str), Some("en"));
        assert_eq!(format("ru", "no.such.key", &Map::new()), "no.such.key");
    }
}
