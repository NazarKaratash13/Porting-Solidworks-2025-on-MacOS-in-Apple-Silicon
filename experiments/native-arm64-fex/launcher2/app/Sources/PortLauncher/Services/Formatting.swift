import Foundation
import PortKit

/// Dates, sizes and durations in the launcher's language (not the system's), via Foundation's formatters.
@MainActor
struct Formats {
    let t: Localizer

    var locale: Locale { t.locale }

    func bytes(_ value: UInt64?) -> String {
        guard let value else { return "—" }
        return Int64(value).formatted(.byteCount(style: .file).locale(locale))
    }

    func bytes(_ value: Int64) -> String { value.formatted(.byteCount(style: .file).locale(locale)) }

    /// GB without decimals ("212 GB"), for disk space.
    func gigabytes(_ value: Int64) -> String {
        Measurement(value: (Double(value) / 1e9).rounded(), unit: UnitInformationStorage.gigabytes)
            .formatted(.measurement(width: .abbreviated, usage: .asProvided).locale(locale))
    }

    /// "14:26" today, "Yesterday" yesterday, "18 Dec" this year, "18.12.2025" before.
    func listDate(_ date: Date) -> String {
        let cal = Calendar.current
        if cal.isDateInToday(date) { return date.formatted(.dateTime.hour().minute().locale(locale)) }
        if cal.isDateInYesterday(date) { return t("date.yesterday") }
        if cal.isDate(date, equalTo: .now, toGranularity: .year) {
            return date.formatted(.dateTime.day().month(.abbreviated).locale(locale))
        }
        return date.formatted(.dateTime.day().month(.twoDigits).year().locale(locale))
    }

    /// "Today, 14:26", "Yesterday, 11:42", "16 Dec 2026, 09:10".
    func longDate(_ date: Date) -> String {
        let cal = Calendar.current
        let time = date.formatted(.dateTime.hour().minute().locale(locale))
        if cal.isDateInToday(date) { return t("date.today_at", ["time": time]) }
        if cal.isDateInYesterday(date) { return t("date.yesterday_at", ["time": time]) }
        return date.formatted(.dateTime.day().month(.abbreviated).year().hour().minute().locale(locale))
    }

    /// "28 h 13 min".
    func duration(_ seconds: Double) -> String {
        let formatter = DateComponentsFormatter()
        var calendar = Calendar.current
        calendar.locale = locale
        formatter.calendar = calendar
        formatter.unitsStyle = .short
        formatter.allowedUnits = seconds >= 3600 ? [.hour, .minute] : [.minute]
        formatter.zeroFormattingBehavior = .dropAll
        if seconds < 60 { return formatter.string(from: 60).map { "< " + $0 } ?? "" }
        return formatter.string(from: seconds) ?? ""
    }

    /// "34 s", "1 min 12 s".
    func seconds(_ value: Double) -> String {
        let units: Set<Duration.UnitsFormatStyle.Unit> = value < 60 ? [.seconds] : [.minutes, .seconds]
        return Duration.seconds(value.rounded(.down)).formatted(.units(allowed: units, width: .abbreviated).locale(locale))
    }

    func dayString(_ iso: String) -> String {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd"
        guard let d = f.date(from: iso) else { return iso }
        return d.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated).year().locale(locale))
    }

    func monthShort(_ month: Int) -> String {
        let f = DateFormatter()
        f.locale = locale
        let symbols = f.shortStandaloneMonthSymbols ?? []
        return symbols.indices.contains(month - 1) ? symbols[month - 1] : "\(month)"
    }

    func time(_ seconds: Double) -> String {
        Date(timeIntervalSince1970: seconds).formatted(.dateTime.hour(.twoDigits(amPM: .omitted)).minute().second().locale(locale))
    }
}
