import PortKit
import SwiftUI

/// The steps of the latest launch, with times, and advice when it failed.
struct LaunchLogPage: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        if let session = model.launches.last {
            content(session)
        } else {
            EmptyState(picture: {
                Image(systemName: "doc.text").font(.system(size: 40)).foregroundStyle(Palette.sub)
            }, title: t("log.empty.title"), message: t("log.empty.message")) {
                Button { model.openLogs() } label: { IconLabel(title: t("support.logs"), systemImage: "folder") }
                    .buttonStyle(.secondary)
            }
        }
    }

    private func content(_ session: LaunchController.Session) -> some View {
        let product = model.product(session.program.product)?.name ?? session.program.product
        let document = session.document?.lastPathComponent
        let subtitle = [model.title(of: session.program), document ?? t("log.no_document")].joined(separator: " · ")
        return PageScaffold(title: t("log.title"), subtitle: subtitle) {
            if session.state == .launching {
                Button(t("action.stop")) { model.launches.stop(session) }.buttonStyle(.secondary)
            } else {
                Button { model.launches.retry(session) } label: { IconLabel(title: t("log.retry"), systemImage: "arrow.clockwise") }
                    .buttonStyle(.primary)
            }
        } content: {
            VStack(alignment: .leading, spacing: 0) {
                Hairline()
                ForEach(session.steps) { step in
                    StepRow(step: step, product: product)
                    Hairline()
                }
                if case .failed(let code, _) = session.state {
                    advice(code: code, product: product).padding(.top, Space.xl)
                }
                HStack(spacing: Space.m) {
                    Button {
                        if let path = session.document?.path { model.files.select(path) }
                        model.go(.files)
                    } label: {
                        IconLabel(title: session.state.isFailure ? t("log.back_to_error") : t("log.back_to_files"), systemImage: "chevron.left")
                    }
                    .buttonStyle(.port(.secondary, .small))
                    Spacer()
                    Button(t("support.logs")) { model.openLogs() }.buttonStyle(.port(.plain, .small))
                    if session.state.isFailure {
                        Button(t("support.report")) { model.modal = .report }.buttonStyle(.port(.plain, .small))
                    }
                }
                .padding(.top, Space.xl)
            }
        }
    }

    private func advice(code: String, product: String) -> some View {
        VStack(alignment: .leading, spacing: Space.s) {
            Text(t.first(["log.advice.\(code).title", "log.advice.generic.title"], ["product": product]))
                .font(Typography.bodyStrong).foregroundStyle(Palette.ink)
            Text(t.first(["log.advice.\(code).text", "log.advice.generic.text"], ["product": product]))
                .font(Typography.caption).foregroundStyle(Palette.sub).fixedSize(horizontal: false, vertical: true)
        }
    }
}

extension LaunchController.State {
    var isFailure: Bool { if case .failed = self { true } else { false } }
}

/// "14:30:08   ✓  Waiting for the document window          60 s"
struct StepRow: View {
    @Environment(Localizer.self) private var t
    let step: LaunchStep
    let product: String

    var body: some View {
        let failed = step.state == "error"
        HStack(spacing: Space.l) {
            Text(Formats(t: t).time(step.ts)).font(Typography.mono).foregroundStyle(Palette.sub).frame(width: 84, alignment: .leading)
            icon.frame(width: 18)
            Text(title).font(.system(size: 14, weight: .semibold)).foregroundStyle(failed ? Palette.warning : Palette.ink)
            Spacer(minLength: Space.l)
            Text(detail).font(Typography.caption).foregroundStyle(Palette.sub).lineLimit(1).truncationMode(.middle)
        }
        .frame(minHeight: 50)
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private var icon: some View {
        switch step.state {
        case "ok": Image(systemName: "checkmark").font(.system(size: 13, weight: .bold)).foregroundStyle(Palette.success)
        case "error": Image(systemName: "exclamationmark.triangle").font(.system(size: 13, weight: .semibold)).foregroundStyle(Palette.warning)
        case "warning": Image(systemName: "exclamationmark.circle").font(.system(size: 13, weight: .semibold)).foregroundStyle(Palette.warning)
        case "running": Spinner(size: 14)
        default: Image(systemName: "minus").foregroundStyle(Palette.sub)
        }
    }

    private var title: String {
        if step.state == "error", let code = step.code {
            return t.first(["log.error.\(code)", "log.error.generic"], ["product": product])
        }
        return t.first(["log.step.\(step.step)", "log.step.generic"], ["product": product, "step": step.step])
    }

    private var detail: String {
        if step.state == "error", let code = step.code, let text = t.optional("log.error_detail.\(code)") {
            return text
        }
        guard let detail = step.detail else { return "" }
        // "60s": a timeout in seconds.
        if detail.hasSuffix("s"), let seconds = Int(detail.dropLast()) {
            return Measurement(value: Double(seconds), unit: UnitDuration.seconds)
                .formatted(.measurement(width: .abbreviated).locale(t.locale))
        }
        return t.optional("log.detail.\(detail)") ?? detail
    }
}
