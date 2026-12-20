import PortKit
import SwiftUI

/// Time spent in a product over the last year, as a calendar heat map (0.7.x "SOLIDWORKS activity").
struct ActivityDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let product: String
    @State private var grid: ActivityGrid?
    @State private var hovered: ActivityGrid.Cell?

    private let cell: CGFloat = 11
    private let gap: CGFloat = 3

    var body: some View {
        let f = Formats(t: t)
        let name = model.product(product)?.name ?? product
        Dialog(title: t("activity.title", ["product": name]),
               subtitle: grid.map { t("activity.total", ["time": f.duration($0.totalSeconds)]) }, width: 820) {
            VStack(alignment: .leading, spacing: Space.l) {
                if let grid {
                    stats(grid, f)
                    heatmap(grid, f)
                    HStack(spacing: Space.s) {
                        Text(hovered.map { describe($0, f) } ?? t("activity.note"))
                            .font(Typography.small).foregroundStyle(Palette.sub)
                        Spacer()
                        legend
                    }
                } else {
                    HStack { Spacer(); Spinner(); Spacer() }.frame(height: 200)
                }
            }
        } footer: {
            Button(t("action.done")) { model.modal = nil }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
        }
        .task(id: product) {
            let today = Self.isoDay(.now)
            let first = Calendar.current.firstWeekday
            grid = await Task.detached { try? CoreAPI.activity(product: product, today: today, firstWeekday: first) }.value
        }
    }

    private func stats(_ grid: ActivityGrid, _ f: Formats) -> some View {
        HStack(spacing: Space.xxl) {
            stat(t("activity.last_7"), f.duration(grid.last7DaysSeconds))
            stat(t("activity.last_30"), f.duration(grid.last30DaysSeconds))
            stat(t("activity.active_days"), "\(grid.activeDays)")
            stat(t("activity.streak"), t("activity.days", ["count": grid.longestStreak]))
            if let best = grid.bestDay { stat(t("activity.best_day"), f.dayString(best)) }
        }
    }

    private func stat(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text(title).font(Typography.small).foregroundStyle(Palette.sub)
            Text(value).font(.system(size: 15, weight: .semibold)).foregroundStyle(Palette.ink)
        }
    }

    private func heatmap(_ grid: ActivityGrid, _ f: Formats) -> some View {
        let step = cell + gap
        let weekdaySymbols = Self.weekdayLabels(locale: t.locale)
        return HStack(alignment: .top, spacing: Space.s) {
            // Weekday labels: every other row, as calendars do.
            VStack(alignment: .trailing, spacing: gap) {
                Color.clear.frame(height: 14)
                ForEach(0..<7, id: \.self) { row in
                    Text(row % 2 == 1 ? weekdaySymbols[row] : "").font(.system(size: 10)).foregroundStyle(Palette.sub)
                        .frame(height: cell)
                }
            }
            VStack(alignment: .leading, spacing: 0) {
                ZStack(alignment: .topLeading) {
                    ForEach(grid.months, id: \.self) { mark in
                        Text(f.monthShort(mark.month)).font(.system(size: 10)).foregroundStyle(Palette.sub)
                            .offset(x: CGFloat(mark.column) * step)
                    }
                }
                .frame(height: 14, alignment: .topLeading)
                HStack(alignment: .top, spacing: gap) {
                    ForEach(grid.columns.indices, id: \.self) { c in
                        VStack(spacing: gap) {
                            ForEach(grid.columns[c], id: \.self) { day in
                                RoundedRectangle(cornerRadius: 2.5, style: .continuous)
                                    .fill(day.future ? Color.clear : Palette.heat[min(max(day.level, 0), 4)])
                                    .frame(width: cell, height: cell)
                                    .overlay {
                                        if hovered == day {
                                            RoundedRectangle(cornerRadius: 2.5).strokeBorder(Palette.ink.opacity(0.7), lineWidth: 1)
                                        }
                                    }
                                    .onHover { inside in hovered = inside && !day.future ? day : (hovered == day ? nil : hovered) }
                                    .help(day.future ? "" : describe(day, f))
                            }
                        }
                    }
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(t("activity.total", ["time": f.duration(grid.totalSeconds)]))
    }

    private var legend: some View {
        HStack(spacing: 3) {
            Text(t("activity.less")).font(Typography.small).foregroundStyle(Palette.sub).padding(.trailing, 2)
            ForEach(0..<5, id: \.self) { level in
                RoundedRectangle(cornerRadius: 2.5).fill(Palette.heat[level]).frame(width: cell, height: cell)
            }
            Text(t("activity.more")).font(Typography.small).foregroundStyle(Palette.sub).padding(.leading, 2)
        }
    }

    private func describe(_ day: ActivityGrid.Cell, _ f: Formats) -> String {
        let time = day.seconds > 0 ? f.duration(day.seconds) : t("activity.none")
        return "\(f.dayString(day.date)) · \(time)"
    }

    static func isoDay(_ date: Date) -> String {
        let c = Calendar.current.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", c.year ?? 2026, c.month ?? 1, c.day ?? 1)
    }

    /// Short weekday names in grid order (starting at the user's first weekday).
    static func weekdayLabels(locale: Locale) -> [String] {
        var calendar = Calendar.current
        calendar.locale = locale
        let symbols = calendar.veryShortStandaloneWeekdaySymbols.count == 7 ? calendar.shortStandaloneWeekdaySymbols : Array(repeating: "", count: 7)
        let first = Calendar.current.firstWeekday - 1
        return (0..<7).map { symbols[(first + $0) % 7] }
    }
}
