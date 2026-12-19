//! Part 3: find where SOLIDWORKS will break before anyone clicks there.
//!
//! Every import of every SOLIDWORKS module is resolved against the DLLs that would answer it:
//! the installation's own DLLs, native DLLs installed in the prefix, then Wine's builtins.
//! Imports Wine lacks or answers with a stub are listed, the ones that draw the interface first.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::path::{Path, PathBuf};

use crate::pe::{self, Exports, Image, Symbol};
use crate::report::{Finding, Severity};
use crate::wine::{Body, SourceIndex, SourceVerdict};

const PE_EXTENSIONS: [&str; 5] = ["dll", "exe", "ocx", "drv", "cpl"];
const MAX_FILES: usize = 60_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, serde::Serialize)]
pub enum Origin {
    /// A DLL shipped inside the SOLIDWORKS installation.
    App,
    /// A real (not placeholder) DLL in the prefix, such as the Visual C++ runtime.
    Native,
    Wine,
}

#[derive(Debug)]
pub struct Provider {
    pub origin: Origin,
    pub path: PathBuf,
    pub exports: Exports,
}

/// Every copy of each DLL name. An installation can ship several copies of one DLL in
/// different folders; an import is satisfied when any of them exports the symbol.
#[derive(Debug, Default)]
pub struct Providers {
    pub by_name: HashMap<String, Vec<Provider>>,
    pub unreadable: Vec<(PathBuf, String)>,
}

impl Providers {
    pub fn add_tree(&mut self, root: &Path, origin: Origin, recurse: bool, images: Option<&mut Vec<(PathBuf, Image)>>) {
        let mut files = Vec::new();
        collect(root, recurse, &mut files);
        let mut keep = images;
        for path in files {
            let name = path.file_name().unwrap().to_string_lossy().to_ascii_lowercase();
            let image = match pe::read(&path) {
                Ok(image) => image,
                Err(error) => {
                    self.unreadable.push((path, error.to_string()));
                    continue;
                }
            };
            // A placeholder in system32 only points to a builtin; Wine's own copy answers.
            let placeholder = origin == Origin::Native && (image.wine_builtin || is_placeholder(&path));
            if !placeholder {
                self.by_name.entry(name).or_default().push(Provider { origin, path: path.clone(), exports: image.exports.clone() });
            }
            if let Some(list) = keep.as_deref_mut() {
                list.push((path, image));
            }
        }
    }
}

fn is_placeholder(path: &Path) -> bool {
    use std::io::Read;
    let mut head = [0u8; 0x60];
    std::fs::File::open(path).and_then(|mut f| f.read_exact(&mut head)).is_ok()
        && head[0x40..].starts_with(b"Wine placeholder DLL")
}

fn collect(root: &Path, recurse: bool, out: &mut Vec<PathBuf>) {
    let Ok(entries) = std::fs::read_dir(root) else { return };
    let mut entries: Vec<_> = entries.filter_map(|e| e.ok()).collect();
    entries.sort_by_key(|e| e.file_name());
    for entry in entries {
        if out.len() >= MAX_FILES {
            return;
        }
        let path = entry.path();
        let Ok(kind) = entry.file_type() else { continue };
        if kind.is_symlink() {
            continue;
        }
        if kind.is_dir() {
            if recurse {
                collect(&path, recurse, out);
            }
        } else if path
            .extension()
            .and_then(|e| e.to_str())
            .is_some_and(|e| PE_EXTENSIONS.contains(&e.to_ascii_lowercase().as_str()))
        {
            out.push(path);
        }
    }
}

/// What a SOLIDWORKS import meets.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, serde::Serialize)]
pub enum Status {
    /// Between two modules of SOLIDWORKS itself: SOLIDWORKS loads, so this is the analysis
    /// (a copy or an export form it could not read), not Wine. Counted, never listed.
    AppInternal,
    OrdinalBySource,
    MissingDll,
    MissingExport,
    Stub,
    FixmeStub,
    NotImplemented,
    Partial,
}

impl Status {
    fn kind(&self) -> &'static str {
        match self {
            Status::AppInternal => "APP_INTERNAL_UNRESOLVED",
            Status::OrdinalBySource => "ORDINAL_IN_SPEC",
            Status::MissingDll => "MISSING_DLL",
            Status::MissingExport => "MISSING_EXPORT",
            Status::Stub => "WINE_STUB",
            Status::FixmeStub => "WINE_FIXME_STUB",
            Status::NotImplemented => "WINE_NOT_IMPLEMENTED",
            Status::Partial => "WINE_PARTIAL",
        }
    }
}

/// DLLs whose failures show on screen first.
pub fn area(dll: &str) -> &'static str {
    let stem = dll.trim_end_matches(".dll").trim_end_matches(".drv");
    match stem {
        "user32" | "win32u" | "comctl32" | "comdlg32" | "uxtheme" | "dwmapi" | "imm32" | "oleacc" | "riched20"
        | "riched32" | "msftedit" | "usp10" | "shell32" | "uiautomationcore" => "ui",
        "gdi32" | "gdiplus" | "opengl32" | "glu32" | "msimg32" | "windowscodecs" | "d2d1" | "dwrite" | "d3d9"
        | "d3d10" | "d3d11" | "d3d12" | "dxgi" | "ddraw" | "winemac" => "graphics",
        "ole32" | "oleaut32" | "combase" | "rpcrt4" | "mshtml" | "ieframe" | "urlmon" => "com",
        _ => "other",
    }
}

#[derive(Debug, Default, serde::Serialize)]
pub struct Totals {
    pub modules: usize,
    pub imports: usize,
    pub unresolved_apiset: usize,
    pub by_status: BTreeMap<String, usize>,
    pub unreadable_files: usize,
    /// Imports between SOLIDWORKS modules this analysis could not match (not Wine's fault).
    pub app_internal_unresolved: usize,
    /// Modules for another architecture (32-bit), not checked against x64 Wine.
    pub other_architecture: usize,
    /// Modules SLDWORKS.exe loads at start through its import tables.
    pub startup_modules: usize,
    /// Static imports reported missing in modules SLDWORKS.exe always loads: impossible, since
    /// SOLIDWORKS starts; counted as analysis gaps.
    pub impossible_misses: usize,
    /// Imports by ordinal that the built Wine DLL did not show but Wine's .spec declares.
    pub ordinal_by_source: usize,
    pub source_checked: bool,
}

struct Hit {
    importers: BTreeSet<String>,
    static_import: bool,
    status: Status,
    detail: String,
}

/// Resolve every import of `modules` and return findings worst first.
/// Modules SLDWORKS.exe loads through its import tables (static and delayed), transitively.
/// Add-ins and plug-ins loaded with LoadLibrary are not in it; separate programs never are.
pub fn startup_closure(modules: &[(PathBuf, Image)]) -> BTreeSet<String> {
    closure(modules, true)
}

/// Only static imports: these modules are certainly in the process once SLDWORKS.exe runs.
pub fn static_closure(modules: &[(PathBuf, Image)]) -> BTreeSet<String> {
    closure(modules, false)
}

fn closure(modules: &[(PathBuf, Image)], with_delayed: bool) -> BTreeSet<String> {
    let mut by_name: HashMap<String, Vec<&Image>> = HashMap::new();
    for (path, image) in modules {
        by_name.entry(path.file_name().unwrap().to_string_lossy().to_ascii_lowercase()).or_default().push(image);
    }
    let mut seen = BTreeSet::new();
    let mut queue = vec!["sldworks.exe".to_string()];
    while let Some(name) = queue.pop() {
        if !seen.insert(name.clone()) {
            continue;
        }
        for image in by_name.get(&name).into_iter().flatten() {
            for import in image.imports.iter().filter(|i| with_delayed || !i.delayed) {
                if by_name.contains_key(&import.dll) && !seen.contains(&import.dll) {
                    queue.push(import.dll.clone());
                }
            }
        }
    }
    seen.retain(|n| by_name.contains_key(n));
    seen
}

/// x64 code: what the SOLIDWORKS process runs (ARM64X/ARM64EC images count too).
fn runs_in_solidworks(image: &Image) -> bool {
    matches!(image.machine, 0x8664 | 0xAA64 | 0xA641)
}

pub fn analyze(modules: &[(PathBuf, Image)], providers: &Providers, source: Option<&SourceIndex>) -> (Vec<Finding>, Totals) {
    let mut totals = Totals { modules: modules.len(), source_checked: source.is_some(), ..Default::default() };
    totals.unreadable_files = providers.unreadable.len();
    let startup = startup_closure(modules);
    let certain = static_closure(modules);
    totals.startup_modules = startup.len();
    let mut hits: BTreeMap<(String, Symbol), Hit> = BTreeMap::new();
    for (path, image) in modules {
        if !runs_in_solidworks(image) {
            // 32-bit helpers run in their own process against 32-bit Wine DLLs.
            totals.other_architecture += 1;
            continue;
        }
        let importer = path.file_name().unwrap().to_string_lossy().to_string();
        for import in &image.imports {
            totals.imports += 1;
            let verdict = resolve(&import.dll, &import.symbol, providers, source, 0);
            let Some((status, detail)) = verdict else { continue };
            if status == Status::MissingDll && is_apiset(&import.dll) {
                // Wine resolves API sets through its schema, not a file; without a file this is unknown.
                totals.unresolved_apiset += 1;
                continue;
            }
            if status == Status::AppInternal {
                totals.app_internal_unresolved += 1;
                continue;
            }
            if status == Status::OrdinalBySource {
                totals.ordinal_by_source += 1;
                continue;
            }
            // SOLIDWORKS starts, so a static import of a module that always loads cannot be
            // missing: the analysis did not see what the loader sees (ARM64X exports, SxS).
            if !import.delayed
                && matches!(status, Status::MissingExport | Status::MissingDll)
                && certain.contains(&importer.to_ascii_lowercase())
            {
                totals.impossible_misses += 1;
                continue;
            }
            // A missing DLL is one problem, however many of its functions are imported.
            let symbol = if status == Status::MissingDll { Symbol::Name("*".into()) } else { import.symbol.clone() };
            let hit = hits.entry((import.dll.clone(), symbol)).or_insert(Hit {
                importers: BTreeSet::new(),
                static_import: false,
                status,
                detail,
            });
            hit.importers.insert(importer.clone());
            hit.static_import |= !import.delayed;
        }
    }
    let mut findings = Vec::new();
    for ((dll, symbol), hit) in hits {
        *totals.by_status.entry(hit.status.kind().to_string()).or_default() += 1;
        if hit.status == Status::Partial {
            continue; // Counted, not listed: a FIXME beside real work is rarely the cause of a break.
        }
        let area = area(&dll);
        let ui = matches!(area, "ui" | "graphics");
        let severity = match (&hit.status, hit.static_import) {
            (Status::MissingExport, true) => Severity::High,
            (Status::MissingExport, false) | (Status::MissingDll, true) => Severity::Medium,
            (Status::MissingDll, false) => Severity::Low,
            (Status::Stub, _) if ui => Severity::High,
            (Status::Stub, _) => Severity::Medium,
            (_, _) if ui => Severity::Medium,
            _ => Severity::Low,
        };
        // Only what SLDWORKS.exe loads at start keeps its weight; separate programs and
        // modules loaded later (add-ins, simulation) drop one level and say so.
        let loaded = hit.importers.iter().any(|i| startup.contains(&i.to_ascii_lowercase()));
        let only_programs = hit.importers.iter().all(|i| i.to_ascii_lowercase().ends_with(".exe") && !i.eq_ignore_ascii_case("sldworks.exe"));
        let severity = match (loaded, only_programs) {
            (true, _) => severity,
            (false, true) => Severity::Low.max(severity),
            (false, false) => match severity {
                Severity::Critical | Severity::High => Severity::Medium,
                other => Severity::Low.max(other),
            },
        };
        let place = if loaded {
            "грузится при старте SLDWORKS.exe"
        } else if only_programs {
            "отдельная программа, не процесс SOLIDWORKS"
        } else {
            "модуль не из стартовой загрузки (дополнение или по требованию)"
        };
        let count = hit.importers.len();
        let shown: Vec<_> = hit.importers.iter().take(4).cloned().collect();
        let more = if count > shown.len() { format!(" и ещё {}", count - shown.len()) } else { String::new() };
        let load = if hit.static_import { "статический импорт" } else { "отложенная загрузка" };
        findings.push(Finding::new(
            "stubs",
            hit.status.kind(),
            severity,
            format!("{dll}!{symbol}"),
            format!("{}; {load}; {place}; вызывают {}{more}", hit.detail, shown.join(", ")),
            "static",
        )
        .with_area(area)
        .with_weight(count as u32));
    }
    findings.sort_by(|a, b| {
        a.severity
            .cmp(&b.severity)
            .then_with(|| area_rank(&a.area).cmp(&area_rank(&b.area)))
            .then_with(|| b.weight.cmp(&a.weight))
            .then_with(|| a.subject.cmp(&b.subject))
    });
    (findings, totals)
}

fn area_rank(area: &str) -> u8 {
    match area {
        "ui" => 0,
        "graphics" => 1,
        "com" => 2,
        _ => 3,
    }
}

fn is_apiset(dll: &str) -> bool {
    dll.starts_with("api-ms-win-") || dll.starts_with("ext-ms-")
}

fn exported(exports: &Exports, symbol: &Symbol) -> bool {
    match symbol {
        Symbol::Name(n) => exports.names.contains(n),
        Symbol::Ordinal(o) => exports.ordinals.contains(o),
    }
}

fn resolve(dll: &str, symbol: &Symbol, providers: &Providers, source: Option<&SourceIndex>, depth: u8) -> Option<(Status, String)> {
    let Some(copies) = providers.by_name.get(dll) else {
        return Some((Status::MissingDll, format!("{dll} нет ни в SOLIDWORKS, ни в префиксе, ни в Wine")));
    };
    // Any copy outside Wine that exports it answers the import.
    if copies.iter().any(|p| p.origin != Origin::Wine && exported(&p.exports, symbol)) {
        return None;
    }
    let Some(wine) = copies.iter().find(|p| p.origin == Origin::Wine && exported(&p.exports, symbol)) else {
        if copies.iter().all(|p| p.origin == Origin::App) {
            return Some((Status::AppInternal, String::new()));
        }
        let in_wine = copies.iter().any(|p| p.origin == Origin::Wine);
        // An ordinal the built DLL does not show but the .spec declares: the binary's export view
        // (ARM64X keeps two) differs from what x64 code sees. Not a Wine gap.
        if let (true, Symbol::Ordinal(_), Some(index)) = (in_wine, symbol, source) {
            if !matches!(index.judge(dll, symbol), SourceVerdict::NotInSpec | SourceVerdict::NoSpec) {
                return Some((Status::OrdinalBySource, String::new()));
            }
        }
        let place = if in_wine { "Wine" } else { "нативная DLL префикса" };
        let how = if matches!(symbol, Symbol::Ordinal(_)) { " (импорт по номеру; без --wine-src не проверено по .spec)" } else { "" };
        return Some((Status::MissingExport, format!("{place} не экспортирует эту функцию{how}")));
    };
    if let Symbol::Name(name) = symbol {
        if depth < 4 {
            if let Some((_, target_dll, target)) = wine.exports.forwards.iter().find(|(n, _, _)| n == name) {
                return resolve(target_dll, target, providers, source, depth + 1)
                    .map(|(s, d)| (s, format!("{d} (переадресация {dll} → {target_dll})")));
            }
        }
    }
    match source?.judge(dll, symbol) {
        SourceVerdict::Stub { dll: owner } => Some((Status::Stub, format!("в {owner} это stub: вызов бросает исключение"))),
        SourceVerdict::Body(Body::FixmeStub) => Some((Status::FixmeStub, "в Wine только FIXME-заглушка".into())),
        SourceVerdict::Body(Body::NotImplemented) => Some((Status::NotImplemented, "в Wine возвращает «не реализовано»".into())),
        SourceVerdict::Body(Body::Partial) => Some((Status::Partial, "в Wine частично (есть FIXME)".into())),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pe::build::{pe, Spec};

    fn write(dir: &Path, name: &str, spec: Spec) {
        std::fs::write(dir.join(name), pe(&spec)).unwrap();
    }

    #[test]
    fn classifies_missing_stub_fixme_and_app_local() {
        let tmp = std::env::temp_dir().join(format!("sweep-risks-{}", std::process::id()));
        let (sw, wine) = (tmp.join("sw"), tmp.join("wine"));
        std::fs::create_dir_all(sw.join("sub")).unwrap();
        std::fs::create_dir_all(&wine).unwrap();
        write(
            &sw,
            "sldui.dll",
            Spec {
                imports: &[
                    ("user32.dll", &["GetWindowRect", "DrawCaptionTempA", "NoSuchExport"]),
                    ("sldhelper.dll", &["Help", "OnlyInTheOtherCopy"]),
                    ("sldcore.dll", &["Gone"]),
                    ("nothere.dll", &["X"]),
                    ("api-ms-win-core-foo-l1-1-0.dll", &["Y"]),
                ],
                delayed: &[("uxtheme.dll", &["LayoutThing"])],
                exports: &["UiThing"],
                forwards: &[],
                wine: false,
            },
        );
        write(&sw.join("sub"), "sldhelper.dll", Spec { imports: &[], delayed: &[], exports: &["Help"], forwards: &[], wine: false });
        // SLDWORKS.exe loads sldui.dll at start; tool.exe is a separate program with the same gap.
        write(&sw, "SLDWORKS.exe", Spec { imports: &[("sldui.dll", &["UiThing"])], delayed: &[], exports: &[], forwards: &[], wine: false });
        write(&sw, "tool.exe", Spec { imports: &[("user32.dll", &["AlsoMissing"])], delayed: &[], exports: &[], forwards: &[], wine: false });
        // A second, different copy of the same DLL elsewhere in the installation.
        std::fs::create_dir_all(sw.join("other")).unwrap();
        write(&sw.join("other"), "sldhelper.dll", Spec { imports: &[], delayed: &[], exports: &["OnlyInTheOtherCopy"], forwards: &[], wine: false });
        write(&sw.join("sub"), "sldcore.dll", Spec { imports: &[], delayed: &[], exports: &["Other"], forwards: &[], wine: false });
        write(&wine, "user32.dll", Spec { imports: &[], delayed: &[], exports: &["GetWindowRect", "DrawCaptionTempA"], forwards: &[], wine: true });
        write(&wine, "uxtheme.dll", Spec { imports: &[], delayed: &[], exports: &["LayoutThing"], forwards: &[], wine: true });

        let mut modules = Vec::new();
        let mut providers = Providers::default();
        providers.add_tree(&sw, Origin::App, true, Some(&mut modules));
        providers.add_tree(&wine, Origin::Wine, false, None);
        let mut source = SourceIndex::default();
        source.insert("user32.dll", "@ stdcall GetWindowRect(long ptr)\n@ stub DrawCaptionTempA\n", "BOOL WINAPI GetWindowRect( HWND h, RECT *r )\n{\n    return get_rect( h, r );\n}\n");
        source.insert("uxtheme.dll", "@ stdcall LayoutThing(long)\n", "HRESULT WINAPI LayoutThing( int a )\n{\n    FIXME(\"%d stub\\n\", a);\n    return E_NOTIMPL;\n}\n");

        let (findings, totals) = analyze(&modules, &providers, Some(&source));
        let got: Vec<(String, String, Severity)> =
            findings.iter().map(|f| (f.kind.clone(), f.subject.clone(), f.severity)).collect();
        assert_eq!(
            got,
            vec![
                ("WINE_STUB".into(), "user32.dll!DrawCaptionTempA".into(), Severity::High),
                ("WINE_FIXME_STUB".into(), "uxtheme.dll!LayoutThing".into(), Severity::Medium),
                ("MISSING_EXPORT".into(), "user32.dll!AlsoMissing".into(), Severity::Low),
            ]
        );
        assert!(findings.last().unwrap().detail.contains("отдельная программа"));
        assert_eq!(startup_closure(&modules).into_iter().collect::<Vec<_>>(), ["sldcore.dll", "sldhelper.dll", "sldui.dll", "sldworks.exe"]);
        assert_eq!(totals.unresolved_apiset, 1);
        // sldcore.dll!Gone: between SOLIDWORKS modules, counted but not listed.
        assert_eq!(totals.app_internal_unresolved, 1);
        // NoSuchExport and nothere.dll are static imports of sldui.dll, which SLDWORKS.exe always loads.
        assert_eq!(totals.impossible_misses, 2);
        assert_eq!(totals.modules, 6);
        std::fs::remove_dir_all(&tmp).unwrap();
    }
}
