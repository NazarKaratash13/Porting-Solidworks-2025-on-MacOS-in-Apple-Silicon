import SwiftUI

struct ActivityView: View {
    @ObservedObject var engine: Engine
    @Environment(\.dismiss) private var dismiss

    private let columnCount = 53
    private let cellSize: CGFloat = 9
    private let cellSpacing: CGFloat = 3
    private let levels: [Double] = [0, 0.30, 0.48, 0.67, 0.95]

    var body: some View {
        TimelineView(.periodic(from: .now, by: 30)) { context in
            let days = usage
            let settings = calendar
            let formatter = durationFormatter(calendar: settings)
            let today = settings.startOfDay(for: context.date)
            let currentWeek = settings.dateInterval(of: .weekOfYear, for: today)?.start ?? today
            let first = settings.date(byAdding: .weekOfYear, value: 1 - columnCount, to: currentWeek) ?? today
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(engine.t(.activity)).font(.title2.bold())
                        Text(engine.t(.totalTime) + " · " + duration(days.values.reduce(0, +), formatter: formatter))
                            .font(.subheadline.monospacedDigit())
                    }
                    Spacer()
                    Button(engine.t(.ok)) { dismiss() }.keyboardShortcut(.defaultAction)
                }

                HStack(alignment: .top, spacing: cellSpacing) {
                    ForEach(0..<columnCount, id: \.self) { week in
                        VStack(spacing: cellSpacing) {
                            let day = settings.date(byAdding: .day, value: week * 7, to: first) ?? today
                            let next = settings.date(byAdding: .day, value: 7, to: day) ?? today
                            let month = settings.component(.month, from: day)
                            let label = week == 0 ? day : next
                            Color.clear.frame(width: cellSize, height: 15)
                                .overlay(alignment: .leading) {
                                    if week == 0 || (week < columnCount - 3 && month != settings.component(.month, from: next)) {
                                        Text(label.formatted(.dateTime.month(.abbreviated).locale(settings.locale ?? .current)))
                                            .font(.caption2).foregroundStyle(.secondary).fixedSize()
                                    }
                                }

                            ForEach(0..<7, id: \.self) { offset in
                                let date = settings.date(byAdding: .day, value: offset, to: day) ?? today
                                let seconds = days[dayKey(date, calendar: settings)] ?? 0
                                let help = date.formatted(.dateTime.year().month().day().locale(settings.locale ?? .current))
                                    + " · " + duration(seconds, formatter: formatter)
                                cell(seconds, future: date > today)
                                    .help(help)
                                    .accessibilityLabel(help)
                            }
                        }
                    }
                }
                HStack {
                    Text(engine.t(.activityNote)).font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Text(engine.t(.lessTime)).font(.caption2)
                    ForEach([0.0, 60, 1800, 3600, 10800], id: \.self) { cell($0, future: false) }
                    Text(engine.t(.moreTime)).font(.caption2)
                }
                .foregroundStyle(.secondary)
            }
            .padding(22)
        }
        .frame(width: 710)
        .background(Color(nsColor: .windowBackgroundColor))
    }

    private var usage: [String: Double] {
        guard let data = try? Data(contentsOf: engine.usageFile),
              let values = try? JSONDecoder().decode([String: Double].self, from: data) else { return [:] }
        return values.filter { $0.value.isFinite && $0.value >= 0 }
    }

    private var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = Locale(identifier: engine.language.rawValue)
        return calendar
    }

    private func dayKey(_ date: Date, calendar: Calendar) -> String {
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
    }

    private func durationFormatter(calendar: Calendar) -> DateComponentsFormatter {
        let formatter = DateComponentsFormatter()
        formatter.calendar = calendar
        formatter.unitsStyle = .abbreviated
        formatter.allowedUnits = [.hour, .minute]
        formatter.zeroFormattingBehavior = .dropLeading
        return formatter
    }

    private func duration(_ seconds: Double, formatter: DateComponentsFormatter) -> String {
        return formatter.string(from: min(seconds, 3_155_760_000)) ?? "0"
    }

    private func cell(_ seconds: Double, future: Bool) -> some View {
        let level = seconds <= 0 ? 0 : seconds < 1800 ? 1 : seconds < 3600 ? 2 : seconds < 10800 ? 3 : 4
        return RoundedRectangle(cornerRadius: 2)
            .fill(future ? Color.clear : level == 0 ? Color.primary.opacity(0.10) : Color.red.opacity(levels[level]))
            .frame(width: cellSize, height: cellSize)
    }
}
