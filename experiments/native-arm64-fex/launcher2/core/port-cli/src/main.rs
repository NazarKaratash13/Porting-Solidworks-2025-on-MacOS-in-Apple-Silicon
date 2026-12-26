//! port-cli: the core from the command line, for development and CI.
//!
//!   port-cli l10n-check [--swift DIR]      validate every catalog; with --swift also keys used in Swift code
//!   port-cli call METHOD [JSON]            call any core method (same as the app)
//!   port-cli feed-sign PAYLOAD.json KEY    sign a test feed with a 32-byte key file (never the release key)
//!   port-cli document-check FILE...        how a project history would store SOLIDWORKS documents (reads only)
//!   port-cli catalog-doc-types             CFBundleDocumentTypes for Info.plist, as JSON

use port_core::{api, catalog, i18n, projects, updates};
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("l10n-check") => l10n_check(args.iter().position(|a| a == "--swift").and_then(|i| args.get(i + 1))),
        Some("call") => {
            let method = args.get(1).cloned().unwrap_or_default();
            let input: Value = args.get(2).map(|s| serde_json::from_str(s).expect("JSON arguments")).unwrap_or(Value::Null);
            if let Ok(home) = std::env::var("HOME") {
                let preview = std::env::temp_dir().join("port-cli");
                let _ = api::dispatch(
                    "core.configure",
                    &json!({"data": preview.join("data"), "logs": preview.join("logs"), "preview": true, "home": home,
                            "legacy": format!("{home}/Library/Application Support/SOLIDWORKS ARM64")}),
                );
            }
            match api::dispatch(&method, &input) {
                Ok(v) => {
                    println!("{}", serde_json::to_string_pretty(&v).unwrap());
                    ExitCode::SUCCESS
                }
                Err(e) => {
                    eprintln!("{e}");
                    ExitCode::FAILURE
                }
            }
        }
        Some("feed-sign") => {
            let payload: updates::Payload = serde_json::from_slice(&std::fs::read(&args[1]).expect("payload")).expect("payload JSON");
            let key: [u8; 32] = std::fs::read(&args[2]).expect("key").try_into().expect("32-byte key");
            println!("{}", updates::sign(&payload, &key, 2).unwrap());
            eprintln!("public key: {}", updates::public_key(&key));
            ExitCode::SUCCESS
        }
        Some("document-check") => {
            for path in &args[1..] {
                let start = std::time::Instant::now();
                let data = std::fs::read(path).expect("document");
                let summary = projects::document::check(&data).expect("summary");
                println!("{}", json!({"ms": start.elapsed().as_millis() as u64, "summary": summary}));
            }
            ExitCode::SUCCESS
        }
        Some("catalog-doc-types") => {
            let types: Vec<Value> = catalog::catalog()
                .products
                .iter()
                .flat_map(|p| p.documents.iter().map(move |d| (p, d)))
                .map(|(p, d)| {
                    json!({"CFBundleTypeName": format!("{} {}", p.name, d.kind), "CFBundleTypeRole": "Editor",
                           "LSHandlerRank": "Default", "LSItemContentTypes": [d.uti], "CFBundleTypeExtensions": [d.ext]})
                })
                .collect();
            println!("{}", serde_json::to_string_pretty(&types).unwrap());
            ExitCode::SUCCESS
        }
        _ => {
            eprintln!("usage: port-cli l10n-check [--swift DIR] | call METHOD [JSON] | feed-sign PAYLOAD KEY | catalog-doc-types");
            ExitCode::FAILURE
        }
    }
}

fn l10n_check(swift_dir: Option<&String>) -> ExitCode {
    let report = i18n::check();
    let mut failed = !report.problems.is_empty();
    println!("{} languages, {} keys", report.languages, report.keys);
    for p in &report.problems {
        println!("error: {p}");
    }
    for (lang, keys) in &report.missing {
        println!("warning: {lang}: {} untranslated (falls back): {}", keys.len(), keys.iter().take(8).cloned().collect::<Vec<_>>().join(", "));
    }
    if let Some(dir) = swift_dir {
        let known: BTreeSet<String> = i18n::keys().into_iter().collect();
        let mut used = BTreeSet::new();
        let mut prefixes = BTreeSet::new();
        collect_keys(std::path::Path::new(dir), &mut used, &mut prefixes);
        for key in used.iter().filter(|k| !known.contains(*k)) {
            println!("error: Swift uses missing key {key}");
            failed = true;
        }
        let unused: Vec<_> = known
            .iter()
            .filter(|k| !used.contains(*k) && !prefixes.iter().any(|p: &String| k.starts_with(p.as_str())))
            .collect();
        if !unused.is_empty() {
            println!("note: {} keys not referenced literally (dynamic keys are fine): {}", unused.len(),
                     unused.iter().take(12).map(|s| s.as_str()).collect::<Vec<_>>().join(", "));
        }
    }
    if failed {
        ExitCode::FAILURE
    } else {
        println!("ok");
        ExitCode::SUCCESS
    }
}

/// Keys in `t("key")` / `t("key", …)` / `L("key")`, and prefixes of dynamic keys (`t("setting.\(id)")`).
fn collect_keys(dir: &std::path::Path, used: &mut BTreeSet<String>, prefixes: &mut BTreeSet<String>) {
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for e in entries.flatten() {
        let p = e.path();
        if p.is_dir() {
            collect_keys(&p, used, prefixes);
        } else if p.extension().is_some_and(|x| x == "swift") {
            let text = std::fs::read_to_string(&p).unwrap_or_default();
            for marker in ["t(\"", "tr(\"", "L(\"", "key: \"", "t.optional(\"", "t.first([\""] {
                let mut rest = text.as_str();
                while let Some(i) = rest.find(marker) {
                    // `t(` must not end a longer name (`appendingPathComponent("…")`).
                    let before = rest[..i].chars().next_back();
                    rest = &rest[i + marker.len()..];
                    if before.is_some_and(|c| c.is_alphanumeric() || c == '_') {
                        continue;
                    }
                    let end = rest.find('"').unwrap_or(0);
                    let key = &rest[..end];
                    if let Some(prefix) = key.split("\\(").next().filter(|_| key.contains("\\(")) {
                        prefixes.insert(prefix.to_string());
                    } else if key.contains('.') && !key.contains(' ') {
                        used.insert(key.to_string());
                    }
                }
            }
        }
    }
}
