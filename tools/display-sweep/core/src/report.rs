//! Findings, the machine-readable report and the one-page summary.

use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Severity {
    Critical,
    High,
    Medium,
    Low,
    Info,
}

impl Severity {
    pub fn word(self) -> &'static str {
        match self {
            Severity::Critical => "критично",
            Severity::High => "высокая",
            Severity::Medium => "средняя",
            Severity::Low => "низкая",
            Severity::Info => "к сведению",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Finding {
    /// Stable across runs: a hash of part, kind and subject (no window handles or times).
    pub id: String,
    /// "ui" (interface sweep), "view" (picture check) or "stubs" (static risk list).
    pub part: String,
    pub kind: String,
    pub severity: Severity,
    pub subject: String,
    pub detail: String,
    /// "screen" (seen in the macOS capture), "guest" (seen only inside Wine), "static".
    pub verified: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub area: String,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub evidence: Vec<String>,
    /// How many places share it (importers, commands); orders findings of equal severity.
    #[serde(default)]
    pub weight: u32,
    /// NEW or KNOWN after comparison with a baseline.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub baseline: Option<String>,
}

pub fn stable_id(parts: &[&str]) -> String {
    // FNV-1a 64: small, deterministic, no dependency.
    let mut hash: u64 = 0xcbf29ce484222325;
    for part in parts {
        for byte in part.bytes().chain(std::iter::once(0x1f)) {
            hash ^= byte as u64;
            hash = hash.wrapping_mul(0x100000001b3);
        }
    }
    format!("{hash:016x}")
}

impl Finding {
    pub fn new(part: &str, kind: &str, severity: Severity, subject: String, detail: String, verified: &str) -> Finding {
        Finding {
            id: stable_id(&[part, kind, &subject]),
            part: part.into(),
            kind: kind.into(),
            severity,
            subject,
            detail,
            verified: verified.into(),
            area: String::new(),
            evidence: Vec::new(),
            weight: 1,
            baseline: None,
        }
    }

    pub fn with_area(mut self, area: &str) -> Finding {
        self.area = area.into();
        self
    }

    pub fn with_weight(mut self, weight: u32) -> Finding {
        self.weight = weight;
        self
    }

    /// Identity from language-independent parts (command names, control ids), so a run in
    /// English and a run in Russian name the same finding the same way.
    pub fn with_key(mut self, parts: &[&str]) -> Finding {
        let mut all = vec![self.part.as_str(), self.kind.as_str()];
        all.extend_from_slice(parts);
        self.id = stable_id(&all);
        self
    }

    pub fn with_evidence(mut self, file: impl Into<String>) -> Finding {
        self.evidence.push(file.into());
        self
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Report {
    pub schema: u32,
    pub tool: String,
    pub created: String,
    #[serde(default)]
    pub revision: String,
    /// Free-form coverage numbers of each part (commands run, views compared, modules read).
    pub coverage: BTreeMap<String, serde_json::Value>,
    pub counts: BTreeMap<String, usize>,
    pub findings: Vec<Finding>,
    /// Findings of the baseline that this run no longer sees.
    #[serde(default)]
    pub gone: Vec<Finding>,
    /// What this run did not or could not check.
    pub not_checked: Vec<String>,
    /// Problems of the run itself that make its results incomplete (shown first).
    #[serde(default)]
    pub warnings: Vec<String>,
    /// Exit status for automation: true when a NEW critical or high finding exists.
    pub gate_failed: bool,
}

impl Report {
    pub fn new(created: String) -> Report {
        Report { schema: 1, tool: format!("display-sweep {}", env!("CARGO_PKG_VERSION")), created, ..Default::default() }
    }

    /// Merge duplicates, sort worst first, count, and compare with a baseline.
    pub fn finish(&mut self, baseline: Option<&Report>) {
        let mut merged: BTreeMap<String, Finding> = BTreeMap::new();
        for finding in self.findings.drain(..) {
            match merged.get_mut(&finding.id) {
                Some(existing) => {
                    existing.weight += finding.weight;
                    for file in finding.evidence {
                        if existing.evidence.len() < 6 && !existing.evidence.contains(&file) {
                            existing.evidence.push(file);
                        }
                    }
                    existing.severity = existing.severity.min(finding.severity);
                }
                None => {
                    merged.insert(finding.id.clone(), finding);
                }
            }
        }
        let mut findings: Vec<Finding> = merged.into_values().collect();
        findings.sort_by(|a, b| {
            a.severity
                .cmp(&b.severity)
                .then_with(|| part_rank(&a.part).cmp(&part_rank(&b.part)))
                .then_with(|| b.weight.cmp(&a.weight))
                .then_with(|| a.subject.cmp(&b.subject))
        });
        if let Some(base) = baseline {
            let known: BTreeSet<&str> = base.findings.iter().map(|f| f.id.as_str()).collect();
            let now: BTreeSet<String> = findings.iter().map(|f| f.id.clone()).collect();
            for finding in &mut findings {
                finding.baseline = Some(if known.contains(finding.id.as_str()) { "KNOWN" } else { "NEW" }.into());
            }
            // Only parts this run actually covered can declare a finding gone.
            let covered: BTreeSet<&str> = findings.iter().map(|f| f.part.as_str()).chain(
                self.coverage.keys().map(|k| k.as_str()),
            ).collect();
            self.gone = base
                .findings
                .iter()
                .filter(|f| !now.contains(&f.id) && covered.contains(f.part.as_str()))
                .cloned()
                .collect();
        }
        self.counts.clear();
        for finding in &findings {
            *self.counts.entry(format!("{}:{}", finding.part, severity_key(finding.severity))).or_default() += 1;
            *self.counts.entry(severity_key(finding.severity).into()).or_default() += 1;
        }
        self.gate_failed = findings
            .iter()
            .any(|f| f.severity <= Severity::High && confirmed(f) && f.baseline.as_deref() != Some("KNOWN"));
        self.findings = findings;
    }
}

fn severity_key(severity: Severity) -> &'static str {
    match severity {
        Severity::Critical => "critical",
        Severity::High => "high",
        Severity::Medium => "medium",
        Severity::Low => "low",
        Severity::Info => "info",
    }
}

fn part_rank(part: &str) -> u8 {
    match part {
        "ui" => 0,
        "view" => 1,
        _ => 2,
    }
}

fn part_name(part: &str) -> &'static str {
    match part {
        "app" => "Приложение",
        "ui" => "Интерфейс",
        "view" => "Картинка",
        "cached" => "Пропущено по прошлым прогонам",
        "stubs" => "Заглушки Wine",
        "restarts" => "Перезапуски SOLIDWORKS",
        "shots" => "Снимки для просмотра",
        "reference" => "Сверка с эталоном Windows",
        _ => "Прочее",
    }
}

/// Seen for certain: on the screen, or a fact of the run (a crash, a hang, a lost toolbar).
pub fn confirmed(f: &Finding) -> bool {
    f.part != "stubs"
        && (f.verified == "screen"
            || ["CRASH", "CRASH_ON_CLOSE", "COMMAND_HUNG", "SETTINGS_CHANGED"].contains(&f.kind.as_str()))
}

fn line(f: &Finding) -> String {
    let mark = if f.baseline.as_deref() == Some("NEW") { " (новое)" } else { "" };
    let times = if f.weight > 1 { format!(", ×{}", f.weight) } else { String::new() };
    format!("- **{}** {}{}: {}. {}{}\n", f.severity.word(), f.kind, mark, f.subject, f.detail, times)
}

/// One page in Russian: what is confirmed first, then coverage, static risks, and the
/// unconfirmed signals only as counts.
pub fn summary(report: &Report, top: usize) -> String {
    let mut out = String::new();
    out.push_str(&format!("# Ночной прогон display-sweep — {}\n\n", report.created));
    if !report.revision.is_empty() {
        out.push_str(&format!("SOLIDWORKS {}.\n\n", report.revision));
    }
    let sure: Vec<&Finding> = report.findings.iter().filter(|f| confirmed(f)).collect();
    let unsure: Vec<&Finding> = report
        .findings
        .iter()
        .filter(|f| !confirmed(f) && f.part != "stubs" && f.verified != "heuristic" && f.severity < Severity::Info)
        .collect();
    let heuristic: Vec<&Finding> = report.findings.iter().filter(|f| f.verified == "heuristic" && f.severity < Severity::Info).collect();
    let stubs: Vec<&Finding> = report.findings.iter().filter(|f| f.part == "stubs" && f.severity < Severity::Info).collect();
    let by = |list: &[&Finding], s: Severity| list.iter().filter(|f| f.severity == s).count();
    out.push_str(&format!(
        "Подтверждено: критичных {}, высоких {}, средних {}. Неподтверждённых сигналов: {}. Статических рисков Wine: {} (высоких {}).",
        by(&sure, Severity::Critical),
        by(&sure, Severity::High),
        by(&sure, Severity::Medium),
        unsure.len(),
        stubs.len(),
        by(&stubs, Severity::High)
    ));
    if report.findings.iter().any(|f| f.baseline.is_some()) {
        let new = sure.iter().filter(|f| f.baseline.as_deref() == Some("NEW")).count();
        out.push_str(&format!(" Новых подтверждённых с прошлого прогона: {new}, ушло: {}.", report.gone.len()));
    }
    out.push_str(if report.gate_failed {
        " **Есть новые подтверждённые проблемы высокой важности.**\n\n"
    } else {
        " Новых подтверждённых проблем высокой важности нет.\n\n"
    });
    for warning in &report.warnings {
        out.push_str(&format!("**Внимание:** {warning}\n\n"));
    }
    out.push_str("## Подтверждено\n\n");
    if sure.is_empty() {
        out.push_str("Ничего.\n\n");
    } else {
        for f in sure.iter().take(top) {
            out.push_str(&line(f));
        }
        if sure.len() > top {
            out.push_str(&format!("- …и ещё {} в report.json\n", sure.len() - top));
        }
        out.push('\n');
    }
    let coverage: Vec<String> = ["app", "ui", "cached", "view", "restarts", "shots", "reference", "stubs"]
        .iter()
        .filter_map(|p| report.coverage.get(*p).map(|v| format!("- {}: {}", part_name(p), coverage_line(v))))
        .collect();
    if !coverage.is_empty() {
        out.push_str("## Охват\n\n");
        out.push_str(&coverage.join("\n"));
        out.push_str("\n\n");
    }
    if !stubs.is_empty() {
        out.push_str("## Риски Wine (статически, до запуска команд)\n\n");
        for f in stubs.iter().take(top) {
            out.push_str(&line(f));
        }
        if stubs.len() > top {
            out.push_str(&format!("- …и ещё {} в report.json\n", stubs.len() - top));
        }
        out.push('\n');
    }
    if !heuristic.is_empty() {
        out.push_str("## Эвристики (по снимку, проверить глазами: увеличенные вырезки в crops/)\n\n");
        let mut kinds: BTreeMap<&str, usize> = BTreeMap::new();
        for f in &heuristic {
            *kinds.entry(f.kind.as_str()).or_default() += 1;
        }
        let list: Vec<String> = kinds.into_iter().map(|(k, n)| format!("{k} ×{n}")).collect();
        out.push_str(&format!("{}.\n\n", list.join(", ")));
        for f in heuristic.iter().take(top) {
            out.push_str(&line(f));
        }
        if heuristic.len() > top {
            out.push_str(&format!("- …и ещё {} в report.json\n", heuristic.len() - top));
        }
        out.push('\n');
    }
    if !unsure.is_empty() {
        out.push_str("## Не подтверждено (шум, нужен снимок экрана)\n\n");
        let mut kinds: BTreeMap<&str, usize> = BTreeMap::new();
        for f in &unsure {
            *kinds.entry(f.kind.as_str()).or_default() += 1;
        }
        let list: Vec<String> = kinds.into_iter().map(|(k, n)| format!("{k} ×{n}")).collect();
        out.push_str(&format!("{}. Подробно в report.json.\n\n", list.join(", ")));
    }
    let info: Vec<&Finding> = report.findings.iter().filter(|f| f.severity == Severity::Info && f.part != "stubs").collect();
    for f in info.iter().take(3) {
        out.push_str(&format!("К сведению: {}: {}.\n", f.kind, f.detail));
    }
    if !info.is_empty() {
        out.push('\n');
    }
    if !report.gone.is_empty() {
        out.push_str("## Ушло с прошлого раза\n\n");
        for finding in report.gone.iter().take(top) {
            out.push_str(&format!("- {}: {}\n", finding.kind, finding.subject));
        }
        out.push('\n');
    }
    if !report.not_checked.is_empty() {
        out.push_str("## Не проверялось\n\n");
        for line in &report.not_checked {
            out.push_str(&format!("- {line}\n"));
        }
    }
    out
}

fn coverage_line(value: &serde_json::Value) -> String {
    match value {
        serde_json::Value::Object(map) => map
            .iter()
            .map(|(k, v)| format!("{k} {}", v.as_str().map(str::to_string).unwrap_or_else(|| v.to_string())))
            .collect::<Vec<_>>()
            .join(", "),
        other => other.to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn f(part: &str, kind: &str, severity: Severity, subject: &str) -> Finding {
        Finding::new(part, kind, severity, subject.into(), "x".into(), "screen")
    }

    #[test]
    fn merges_sorts_and_compares_with_baseline() {
        let mut base = Report::new("old".into());
        base.findings = vec![f("ui", "NO_GLYPHS", Severity::High, "A"), f("ui", "NO_GLYPHS", Severity::High, "Gone")];
        base.finish(None);
        let mut report = Report::new("now".into());
        report.coverage.insert("ui".into(), serde_json::json!({"команд": 3}));
        report.findings = vec![
            f("stubs", "WINE_STUB", Severity::High, "user32!X"),
            f("ui", "NO_GLYPHS", Severity::High, "A"),
            f("ui", "NO_GLYPHS", Severity::High, "A"),
            f("view", "VIEW_MISSING", Severity::Critical, "Front"),
            f("ui", "LAYOUT_EMPTY", Severity::Medium, "B"),
            Finding::new("ui", "NO_GLYPHS", Severity::Low, "C".into(), "x".into(), "guest"),
        ];
        report.finish(Some(&base));
        let order: Vec<_> = report.findings.iter().map(|f| f.subject.as_str()).collect();
        assert_eq!(order, ["Front", "A", "user32!X", "B", "C"]);
        assert_eq!(report.findings[1].weight, 2);
        assert_eq!(report.findings[1].baseline.as_deref(), Some("KNOWN"));
        assert_eq!(report.findings[0].baseline.as_deref(), Some("NEW"));
        assert_eq!(report.gone.len(), 1);
        assert!(report.gate_failed);
        let text = summary(&report, 5);
        assert!(text.contains("## Подтверждено") && text.contains("Ушло с прошлого раза") && text.contains("(новое)"));
        assert!(text.contains("Не подтверждено") && text.contains("Риски Wine"));
        assert!(text.lines().count() < 60);
    }

    #[test]
    fn known_high_findings_do_not_fail_the_gate() {
        let mut base = Report::new("old".into());
        base.findings = vec![f("ui", "NO_GLYPHS", Severity::High, "A")];
        base.finish(None);
        let mut report = Report::new("now".into());
        report.findings = vec![f("ui", "NO_GLYPHS", Severity::High, "A"), f("stubs", "WINE_STUB", Severity::High, "s")];
        report.finish(Some(&base));
        assert!(!report.gate_failed);
        assert_eq!(stable_id(&["a", "b"]), stable_id(&["a", "b"]));
        assert_ne!(stable_id(&["ab", ""]), stable_id(&["a", "b"]));
    }
}
