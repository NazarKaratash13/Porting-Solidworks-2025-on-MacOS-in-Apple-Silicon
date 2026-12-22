//! Calendar arithmetic on civil dates ("YYYY-MM-DD") without time zones: the app passes the local date.
//! Algorithms from Howard Hinnant's `days_from_civil`.

use crate::{CoreError, CoreResult};

/// Days since 1970-01-01.
pub fn days_from_civil(y: i64, m: u32, d: u32) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let mp = (m as i64 + 9) % 12;
    let doy = (153 * mp + 2) / 5 + d as i64 - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

pub fn civil_from_days(z: i64) -> (i64, u32, u32) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

/// The time now as RFC 3339 in UTC.
pub fn now_utc() -> String {
    let s = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0) as i64;
    let (y, m, d) = civil_from_days(s.div_euclid(86_400));
    let t = s.rem_euclid(86_400);
    format!("{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}Z", t / 3600, t / 60 % 60, t % 60)
}

/// 1 = Sunday … 7 = Saturday, as Foundation's `Calendar.component(.weekday)`.
pub fn weekday(days: i64) -> u32 {
    // 1970-01-01 was a Thursday (5).
    ((days + 4).rem_euclid(7) + 1) as u32
}

pub fn parse(date: &str) -> CoreResult<i64> {
    let mut parts = date.trim().splitn(3, '-');
    let y: i64 = parts.next().and_then(|s| s.parse().ok()).ok_or_else(|| bad(date))?;
    let m: u32 = parts.next().and_then(|s| s.parse().ok()).ok_or_else(|| bad(date))?;
    let d: u32 = parts.next().and_then(|s| s.parse().ok()).ok_or_else(|| bad(date))?;
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) {
        return Err(bad(date));
    }
    Ok(days_from_civil(y, m, d))
}

pub fn format(days: i64) -> String {
    let (y, m, d) = civil_from_days(days);
    format!("{y:04}-{m:02}-{d:02}")
}

fn bad(date: &str) -> CoreError {
    CoreError::bad_args(format!("not a date: {date:?}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip() {
        for z in [-800_000, -1, 0, 1, 19_000, 20_442, 100_000] {
            let (y, m, d) = civil_from_days(z);
            assert_eq!(days_from_civil(y, m, d), z);
        }
        assert_eq!(format(parse("2026-12-20").unwrap()), "2026-12-20");
        assert_eq!(weekday(parse("2026-12-20").unwrap()), 1); // a Sunday
        assert!(parse("2026-13-01").is_err());
    }
}
