import AppKit
import PortKit
import SwiftUI

/// The time of the last seven days in the product in front, as small bars; opens the whole year.
struct ActivityButton: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @State private var week: Week?

    private struct Week: Equatable {
        let days: [ActivityGrid.Cell]
        let seconds: Double
    }

    private static let barHeight: CGFloat = 16

    private var product: String { model.focusProduct?.id ?? "solidworks" }

    var body: some View {
        Button { model.modal = .activity(product: product) } label: {
            HStack(spacing: Space.s) {
                if let week, week.seconds > 0 {
                    bars(week.days)
                    Text(t("activity.week", ["time": Formats(t: t).duration(week.seconds)]))
                } else {
                    Text(t("support.activity_short"))
                }
            }
        }
        .buttonStyle(.port(.secondary, .small))
        .help(t("support.activity_short"))
        .task(id: product) { await load() }
        // The engine saves the time while SOLIDWORKS runs: read it again when the user comes back.
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            Task { await load() }
        }
    }

    private func bars(_ days: [ActivityGrid.Cell]) -> some View {
        let longest = max(days.map(\.seconds).max() ?? 0, 1)
        return HStack(alignment: .bottom, spacing: 3) {
            ForEach(days, id: \.date) { day in
                RoundedRectangle(cornerRadius: 1.5, style: .continuous)
                    .fill(Palette.bars[min(max(day.level, 0), 4)])
                    .frame(width: 5, height: max(2, Self.barHeight * day.seconds / longest))
            }
        }
        .frame(height: Self.barHeight, alignment: .bottom)
        .accessibilityHidden(true)
    }

    private func load() async {
        let product = product, today = ActivityDialog.isoDay(.now), first = Calendar.current.firstWeekday
        let grid = await Task.detached { try? CoreAPI.activity(product: product, today: today, weeks: 2, firstWeekday: first) }.value
        guard let grid, product == self.product else { return }
        week = Week(days: Array(grid.columns.joined().filter { !$0.future }.suffix(7)), seconds: grid.last7DaysSeconds)
    }
}
