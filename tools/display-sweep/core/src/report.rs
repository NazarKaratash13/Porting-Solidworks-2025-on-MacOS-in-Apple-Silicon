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
        self.gate_failed = findings.iter().any(|f| {
            f.severity <= Severity::High && f.part != "stubs" && f.baseline.as_deref() != Some("KNOWN")
        });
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
        "ui" => "Интерфейс",
        "view" => "Картинка",
        "stubs" => "Заглушки Wine",
        _ => "Прочее",
    }
}

/// One page in Russian: totals, the worst findings of each part, coverage and blind spots.
pub fn summary(report: &Report, top: usize) -> String {
    let mut out = String::new();
    let count = |key: &str| report.counts.get(key).copied().unwrap_or(0);
    out.push_str(&format!("# Ночной прогон display-sweep — {}\n\n", report.created));
    if !report.revision.is_empty() {
        out.push_str(&format!("SOLIDWORKS {}.\n\n", report.revision));
    }
    let new = report.findings.iter().filter(|f| f.baseline.as_deref() == Some("NEW")).count();
    out.push_str(&format!(
        "Итого: критичных {}, высоких {}, средних {}, низких {}.",
        count("critical"),
        count("high"),
        count("medium"),
        count("low")
    ));
    if report.findings.iter().any(|f| f.baseline.is_some()) {
        out.push_str(&format!(" Новых по сравнению с эталоном: {new}, ушло: {}.", report.gone.len()));
    }
    out.push_str(if report.gate_failed {
        " **Есть новые проблемы высокой важности.**\n\n"
    } else {
        " Новых проблем высокой важности нет.\n\n"
    });
    for part in ["ui", "view", "stubs"] {
        let rows: Vec<&Finding> = report.findings.iter().filter(|f| f.part == part).collect();
        let coverage = report.coverage.get(part);
        if rows.is_empty() && coverage.is_none() {
            continue;
        }
        out.push_str(&format!("## {}\n\n", part_name(part)));
        if let Some(value) = coverage {
            out.push_str(&format!("Охват: {}\n\n", coverage_line(value)));
        }
        if rows.is_empty() {
            out.push_str("Проблем не найдено.\n\n");
            continue;
        }
        for finding in rows.iter().take(top) {
            let mark = match finding.baseline.as_deref() {
                Some("NEW") => " (новое)",
                _ => "",
            };
            let times = if finding.weight > 1 { format!(", ×{}", finding.weight) } else { String::new() };
            out.push_str(&format!(
                "- **{}** {}{}: {}. {}{}\n",
                finding.severity.word(),
                finding.kind,
                mark,
                finding.subject,
                finding.detail,
                times
            ));
        }
        if rows.len() > top {
            out.push_str(&format!("- …и ещё {} в report.json\n", rows.len() - top));
        }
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
        ];
        report.finish(Some(&base));
        let order: Vec<_> = report.findings.iter().map(|f| f.subject.as_str()).collect();
        assert_eq!(order, ["Front", "A", "user32!X", "B"]);
        assert_eq!(report.findings[1].weight, 2);
        assert_eq!(report.findings[1].baseline.as_deref(), Some("KNOWN"));
        assert_eq!(report.findings[0].baseline.as_deref(), Some("NEW"));
        assert_eq!(report.gone.len(), 1);
        assert!(report.gate_failed);
        let text = summary(&report, 5);
        assert!(text.contains("Картинка") && text.contains("Ушло с прошлого раза") && text.contains("(новое)"));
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
