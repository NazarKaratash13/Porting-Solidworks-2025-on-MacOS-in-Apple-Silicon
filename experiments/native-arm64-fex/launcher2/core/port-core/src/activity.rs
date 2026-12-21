//! Time spent in a program, as a year of days (the "Activity" heatmap).
//!
//! The engine's supervisor writes `usage.json`: `{"2026-12-14": 17173.7, …}` — seconds with the program open,
//! without system sleep, split by local calendar day (launcher_runtime.py of 0.7.x). This module only reads it.

use crate::{dates, CoreError, CoreResult};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::Path;

#[derive(Debug, Deserialize)]
pub struct GridRequest {
    /// usage.json; a missing file means no activity yet.
    #[serde(default)]
    pub path: Option<String>,
    /// Or the days directly (tests, previews).
    #[serde(default)]
    pub days: Option<BTreeMap<String, f64>>,
    /// The local date, "YYYY-MM-DD".
    pub today: String,
    #[serde(default = "default_weeks")]
    pub weeks: u32,
    /// 1 = Sunday, 2 = Monday (Foundation's Calendar.firstWeekday).
    #[serde(default = "default_first_weekday")]
    pub first_weekday: u32,
}

fn default_weeks() -> u32 {
    53
}
fn default_first_weekday() -> u32 {
    2
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Cell {
    pub date: String,
    pub seconds: f64,
    /// 0 = none, 1…4 = more.
    pub level: u8,
    pub future: bool,
}

#[derive(Debug, Serialize)]
pub struct MonthMark {
    pub column: usize,
    pub month: u32,
    pub year: i64,
}

#[derive(Debug, Serialize)]
pub struct Grid {
    pub total_seconds: f64,
    pub last_7_days_seconds: f64,
    pub last_30_days_seconds: f64,
    pub active_days: usize,
    pub current_streak: usize,
    pub longest_streak: usize,
    pub best_day: Option<String>,
    pub columns: Vec<Vec<Cell>>,
    pub months: Vec<MonthMark>,
}

pub fn read_days(path: &Path) -> CoreResult<BTreeMap<String, f64>> {
    match std::fs::read(path) {
        Ok(bytes) => {
            let raw: BTreeMap<String, serde_json::Value> = serde_json::from_slice(&bytes)?;
            Ok(raw
                .into_iter()
                .filter_map(|(k, v)| {
                    let s = v.as_f64()?;
                    (s.is_finite() && s > 0.0 && dates::parse(&k).is_ok()).then_some((k, s))
                })
                .collect())
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(BTreeMap::new()),
        Err(e) => Err(CoreError::io("usage", e)),
    }
}

pub fn grid(req: &GridRequest) -> CoreResult<Grid> {
    let days = match (&req.days, &req.path) {
        (Some(d), _) => d.clone(),
        (None, Some(p)) => read_days(Path::new(p))?,
        (None, None) => BTreeMap::new(),
    };
    let today = dates::parse(&req.today)?;
    let weeks = req.weeks.clamp(1, 260) as i64;
    let first_weekday = req.first_weekday.clamp(1, 7);
    // Start of the current week, then go back.
    let back = (dates::weekday(today) as i64 - first_weekday as i64).rem_euclid(7);
    let start = today - back - (weeks - 1) * 7;

    let by_day: BTreeMap<i64, f64> = days
        .iter()
        .filter_map(|(k, v)| dates::parse(k).ok().map(|d| (d, *v)))
        .collect();
    let visible: Vec<f64> = by_day.range(start..=today).map(|(_, v)| *v).filter(|v| *v > 0.0).collect();
    let thresholds = thresholds(&visible);

    let mut columns = Vec::with_capacity(weeks as usize);
    let mut months = Vec::new();
    for w in 0..weeks {
        let mut column = Vec::with_capacity(7);
        for d in 0..7 {
            let day = start + w * 7 + d;
            let seconds = by_day.get(&day).copied().unwrap_or(0.0);
            let (_, _, dom) = dates::civil_from_days(day);
            if dom == 1 && day <= today {
                let (y, m, _) = dates::civil_from_days(day);
                months.push(MonthMark { column: w as usize, month: m, year: y });
            }
            column.push(Cell { date: dates::format(day), seconds, level: level(seconds, &thresholds), future: day > today });
        }
        columns.push(column);
    }
    // Label the first column too, unless a month label follows right away.
    if months.first().map_or(true, |m| m.column > 2) {
        let (y, m, _) = dates::civil_from_days(start);
        months.insert(0, MonthMark { column: 0, month: m, year: y });
    }

    let sum_since = |from: i64| by_day.range(from..=today).map(|(_, v)| v).sum::<f64>();
    let mut longest = 0;
    let mut run = 0;
    let mut previous: Option<i64> = None;
    for (&day, &v) in &by_day {
        if v <= 0.0 {
            continue;
        }
        run = if previous == Some(day - 1) { run + 1 } else { 1 };
        longest = longest.max(run);
        previous = Some(day);
    }
    let mut current = 0;
    let mut cursor = if by_day.get(&today).copied().unwrap_or(0.0) > 0.0 { today } else { today - 1 };
    while by_day.get(&cursor).copied().unwrap_or(0.0) > 0.0 {
        current += 1;
        cursor -= 1;
    }
    let best_day = by_day
        .iter()
        .max_by(|a, b| a.1.partial_cmp(b.1).unwrap_or(std::cmp::Ordering::Equal))
        .map(|(d, _)| dates::format(*d));

    Ok(Grid {
        total_seconds: by_day.values().sum(),
        last_7_days_seconds: sum_since(today - 6),
        last_30_days_seconds: sum_since(today - 29),
        active_days: by_day.values().filter(|v| **v > 0.0).count(),
        current_streak: current,
        longest_streak: longest,
        best_day,
        columns,
        months,
    })
}

/// Upper bounds of levels 1…3 (quartiles of the visible days); level 4 is above.
fn thresholds(values: &[f64]) -> [f64; 3] {
    if values.is_empty() {
        return [f64::MAX; 3];
    }
    let mut v = values.to_vec();
    v.sort_by(|a, b| a.partial_cmp(b).unwrap());
    if v.len() < 4 {
        let max = *v.last().unwrap();
        return [max * 0.25, max * 0.5, max * 0.75];
    }
    let q = |p: f64| v[((v.len() - 1) as f64 * p).round() as usize];
    [q(0.25), q(0.5), q(0.75)]
}

fn level(seconds: f64, t: &[f64; 3]) -> u8 {
    if seconds <= 0.0 {
        0
    } else if seconds <= t[0] {
        1
    } else if seconds <= t[1] {
        2
    } else if seconds <= t[2] {
        3
    } else {
        4
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn year_grid() {
        let mut days = BTreeMap::new();
        for (d, s) in [("2026-12-11", 1494.0), ("2026-12-12", 1100.0), ("2026-12-13", 5601.0), ("2026-12-14", 17173.0), ("2026-12-16", 874.0)] {
            days.insert(d.to_string(), s);
        }
        let g = grid(&GridRequest { path: None, days: Some(days), today: "2026-12-16".into(), weeks: 53, first_weekday: 2 }).unwrap();
        assert_eq!(g.columns.len(), 53);
        assert!(g.columns.iter().all(|c| c.len() == 7));
        let last = g.columns.last().unwrap();
        assert_eq!(last[0].date, "2026-12-14"); // a Monday
        assert_eq!(last[0].level, 4);
        assert!(last[3].future);
        assert_eq!(g.longest_streak, 4);
        assert_eq!(g.current_streak, 1);
        assert_eq!(g.active_days, 5);
        assert!(g.months.iter().any(|m| m.month == 12 && m.year == 2026));
    }
}
