import PortKit
import SwiftUI

/// Under the top bar while SOLIDWORKS loads: the stage the engine has reported, the time, and the way to a
/// question SOLIDWORKS may be asking. Then, for a few seconds, that it is ready; a failure stays.
struct LaunchStrip: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let session: LaunchController.Session

    var body: some View {
        VStack(spacing: 0) {
            switch session.state {
            case .launching:
                TimelineView(.periodic(from: session.started, by: 1)) { context in
                    loading(elapsed: max(0, context.date.timeIntervalSince(session.started)))
                }
            case .failed(let code, _): failed(code)
            case .ready, .stopped: row(icon: { Image(systemName: "checkmark.circle").foregroundStyle(Palette.success) },
                                       title: t("launch.ready", ["product": product]), detail: nil) {}
            }
            Hairline()
        }
        .background(Palette.surface)
    }

    private var product: String { model.product(session.program.product)?.name ?? session.program.product }

    private func loading(elapsed: Double) -> some View {
        let slow = StartProgress.isSlow(elapsed, usual: session.usual)
        return row(icon: {
            if slow {
                Image(systemName: "exclamationmark.triangle").foregroundStyle(Palette.warning)
            } else {
                ProductGlyph(product: model.product(session.program.product), size: 20)
            }
        }, title: slow ? t("launch.slow") : t("launch.loading", ["program": "\(product) \(session.program.year)"]),
           detail: slow ? t("launch.slow.detail", ["product": product]) : stage) {
            Text(time(elapsed)).font(Typography.caption.monospacedDigit()).foregroundStyle(Palette.sub)
            Button(t("action.stop")) { model.launches.stop(session) }.buttonStyle(.port(.plain, .small))
            Button(t("launch.show_window")) { model.launches.bringToFront(session) }
                .buttonStyle(.port(slow ? .primary : .secondary, .small))
                .disabled(!session.has("start"))  // there is no program yet
        }
        .overlay(alignment: .bottomLeading) {
            // Time against the usual time, not a share of the work: SOLIDWORKS does not say how much is left.
            if let usual = session.usual {
                Rectangle().fill(Palette.active).frame(height: 2)
                    .scaleEffect(x: min(elapsed / usual, 0.95), anchor: .leading)
                    .accessibilityHidden(true)
            }
        }
    }

    private var stage: String {
        if let document = session.document, session.isDone("document_sent") {
            return t("launch.opening_file", ["name": document.lastPathComponent])
        }
        if session.has("finish_start") { return t("launch.stage.finish_start", ["product": product]) }
        return t(session.has("start") ? "launch.stage.start" : "launch.stage.environment")
    }

    private func time(_ elapsed: Double) -> String {
        let f = Formats(t: t)
        guard let usual = session.usual else { return f.seconds(elapsed) }
        return t("launch.elapsed_usual", ["time": f.seconds(elapsed), "usual": f.seconds(usual)])
    }

    private func failed(_ code: String) -> some View {
        row(icon: { Image(systemName: "exclamationmark.triangle").foregroundStyle(Palette.warning) },
            title: t.first(["launch.failed.\(code)", "launch.failed.generic"]),
            detail: t.first(["launch.failed.\(code).detail", "launch.failed.generic.detail"])) {
            Button(t("launch.open_log")) { model.go(.log) }.buttonStyle(.port(.secondary, .small))
            Button(t("action.retry")) { model.launches.retry(session) }.buttonStyle(.port(.primary, .small))
            IconButton(systemImage: "xmark", help: t("action.close"), size: 24) { model.launches.dismissStrip() }
        }
    }

    private func row(@ViewBuilder icon: () -> some View, title: String, detail: String?,
                     @ViewBuilder actions: () -> some View) -> some View {
        HStack(spacing: Space.m) {
            icon().font(.system(size: 16, weight: .semibold)).frame(width: 24)
            VStack(alignment: .leading, spacing: 1) {
                Text(title).font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                if let detail { Text(detail).font(Typography.caption).foregroundStyle(Palette.sub) }
            }
            .lineLimit(1).truncationMode(.middle)
            .accessibilityElement(children: .combine)
            Spacer(minLength: Space.m)
            HStack(spacing: Space.s) { actions() }.fixedSize()
        }
        .padding(.horizontal, Space.xl)
        .frame(height: Metrics.launchStripHeight)
    }
}
