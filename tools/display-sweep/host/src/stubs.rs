//! Part 3 on the host: read the installation and Wine, list the imports that will break, and
//! mark which known risks of the Wine risk register SOLIDWORKS actually reaches.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

use serde::Deserialize;
use sweep_core::pe::{Image, Symbol};
use sweep_core::report::{Finding, Report, Severity};
use sweep_core::risks::{self, Origin, Providers};
use sweep_core::wine::SourceIndex;

pub struct Inputs {
    /// The SOLIDWORKS program folder (holds SLDWORKS.exe).
    pub solidworks: PathBuf,
    /// The prefix's system32, for native runtimes such as the Visual C++ DLLs.
    pub native: Option<PathBuf>,
    /// Wine's builtin DLL folders, such as lib/wine/aarch64-windows.
    pub wine: Vec<PathBuf>,
    pub wine_source: Option<PathBuf>,
    pub register: Option<PathBuf>,
}

#[derive(Deserialize)]
struct Register {
    risks: Vec<RegisterRisk>,
}

#[derive(Deserialize)]
struct RegisterRisk {
    id: String,
    #[serde(default)]
    apis: Vec<String>,
    #[serde(default)]
    status: String,
    #[serde(default)]
    severity: u8,
    #[serde(default)]
    area: String,
}

/// Which modules import each (dll, symbol), and each dll at all.
fn importers(modules: &[(PathBuf, Image)]) -> (BTreeMap<(String, String), BTreeSet<String>>, BTreeMap<String, BTreeSet<String>>) {
    let mut by_symbol: BTreeMap<(String, String), BTreeSet<String>> = BTreeMap::new();
    let mut by_dll: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
    for (path, image) in modules {
        let name = path.file_name().unwrap().to_string_lossy().to_string();
        for import in &image.imports {
            if let Symbol::Name(symbol) = &import.symbol {
                by_symbol.entry((import.dll.clone(), symbol.clone())).or_default().insert(name.clone());
            }
            by_dll.entry(import.dll.clone()).or_default().insert(name.clone());
        }
    }
    (by_symbol, by_dll)
}

/// Risks of the register whose functions SOLIDWORKS imports. Classes (`#ListView`) and COM
/// methods (`IHTMLDocument2::open`) cannot be seen in imports; `dll!*` counts any import of the DLL.
fn register_findings(path: &Path, modules: &[(PathBuf, Image)]) -> Result<(Vec<Finding>, usize), String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let register: Register = serde_json::from_str(&text).map_err(|e| format!("{}: {e}", path.display()))?;
    let (by_symbol, by_dll) = importers(modules);
    let mut out = Vec::new();
    for risk in &register.risks {
        let mut used: BTreeSet<String> = BTreeSet::new();
        let mut apis = Vec::new();
        for api in &risk.apis {
            let Some((dll, symbol)) = api.split_once('!') else { continue };
            let dll = dll.to_ascii_lowercase();
            let users = if symbol == "*" {
                by_dll.get(&dll)
            } else if symbol.starts_with('#') || symbol.contains("::") {
                None
            } else {
                by_symbol.get(&(dll.clone(), symbol.to_string()))
            };
            if let Some(users) = users {
                apis.push(api.clone());
                used.extend(users.iter().cloned());
            }
        }
        if used.is_empty() {
            continue;
        }
        let severity = match (risk.status.as_str(), risk.severity) {
            ("confirmed_fixed", _) => Severity::Info,
            (_, 4..) => Severity::High,
            (_, 3) => Severity::Medium,
            _ => Severity::Low,
        };
        let shown: Vec<_> = used.iter().take(4).cloned().collect();
        out.push(
            Finding::new(
                "stubs",
                "KNOWN_RISK",
                severity,
                format!("{} {}", risk.id, apis.join(", ")),
                format!("{}; статус в реестре: {}; вызывают {} модулей: {}", risk.area, risk.status, used.len(), shown.join(", ")),
                "static",
            )
            .with_weight(used.len() as u32),
        );
    }
    Ok((out, register.risks.len()))
}

pub fn run(inputs: &Inputs, report: &mut Report) -> Result<(), String> {
    if !inputs.solidworks.is_dir() {
        return Err(format!("нет папки SOLIDWORKS {}", inputs.solidworks.display()));
    }
    let mut modules = Vec::new();
    let mut providers = Providers::default();
    providers.add_tree(&inputs.solidworks, Origin::App, true, Some(&mut modules));
    if let Some(native) = &inputs.native {
        providers.add_tree(native, Origin::Native, false, None);
    }
    for dir in &inputs.wine {
        providers.add_tree(dir, Origin::Wine, false, None);
    }
    let source = match &inputs.wine_source {
        Some(dir) => Some(SourceIndex::load(dir).map_err(|e| format!("исходники Wine {}: {e}", dir.display()))?),
        None => None,
    };
    let (findings, totals) = risks::analyze(&modules, &providers, source.as_ref());
    let mut coverage = serde_json::json!({
        "модулей SOLIDWORKS": totals.modules,
        "импортов": totals.imports,
        "нечитаемых файлов": totals.unreadable_files,
        "API-наборов без файла": totals.unresolved_apiset,
        "внутренних импортов SOLIDWORKS не сопоставлено (не Wine, не в списке)": totals.app_internal_unresolved,
        "модулей при старте SLDWORKS.exe": totals.startup_modules,
        "32-битных модулей (не в процессе SOLIDWORKS, пропущены)": totals.other_architecture,
        "импортов по номеру, найденных только в .spec": totals.ordinal_by_source,
        "«пропаж» в модулях, без которых SOLIDWORKS не запустился бы (ошибка анализа, не в списке)": totals.impossible_misses,
    });
    report.findings.extend(findings);
    if source.is_none() {
        report.not_checked.push("заглушки Wine по исходникам: не передан --wine-src, найдены только отсутствующие DLL и функции".into());
    }
    if let Some(path) = &inputs.register {
        match register_findings(path, &modules) {
            Ok((findings, total)) => {
                coverage["рисков реестра задействовано"] = serde_json::json!(format!("{} из {total}", findings.len()));
                report.findings.extend(findings);
            }
            Err(e) => report.not_checked.push(format!("реестр рисков Wine не прочитан: {e}")),
        }
    }
    report.coverage.insert("stubs".into(), coverage);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use sweep_core::pe::{Exports, Import};

    #[test]
    fn register_risks_are_matched_by_symbol_and_wildcard() {
        let image = Image {
            machine: 0x8664,
            pe32_plus: true,
            is_dll: true,
            wine_builtin: false,
            imports: vec![
                Import { dll: "glu32.dll".into(), symbol: Symbol::Name("gluNewNurbsRenderer".into()), delayed: false },
                Import { dll: "mshtml.dll".into(), symbol: Symbol::Ordinal(3), delayed: true },
            ],
            exports: Exports::default(),
            symbols: Vec::new(),
        };
        let modules = vec![(PathBuf::from("sldrgl4u.dll"), image)];
        let dir = std::env::temp_dir().join(format!("sweep-register-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("wine_risks.json");
        std::fs::write(
            &file,
            r#"{"schema":1,"risks":[
              {"id":"W08-glu-nurbs","apis":["glu32.dll!gluNewNurbsRenderer"],"status":"confirmed_open","severity":5,"area":"glu"},
              {"id":"W05-mshtml","apis":["mshtml.dll!*"],"status":"confirmed_fixed","severity":3,"area":"web"},
              {"id":"W14-listview","apis":["comctl32.dll!#ListView"],"status":"hypothesis","severity":2,"area":"lv"},
              {"id":"W99-unused","apis":["user32.dll!LockWindowUpdate"],"status":"hypothesis","severity":2,"area":"x"}]}"#,
        )
        .unwrap();
        let (found, total) = register_findings(&file, &modules).unwrap();
        assert_eq!(total, 4);
        let got: Vec<(&str, Severity)> = found.iter().map(|f| (f.subject.split(' ').next().unwrap(), f.severity)).collect();
        assert_eq!(got, [("W08-glu-nurbs", Severity::High), ("W05-mshtml", Severity::Info)]);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
