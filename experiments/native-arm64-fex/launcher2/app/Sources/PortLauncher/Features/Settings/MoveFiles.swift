import AppKit
import Observation
import PortKit
import SwiftUI

/// Moves the port's folders: the choice of a place, the progress, and the folders left at their old places.
@MainActor
@Observable
final class MoveController {
    struct Plan: Equatable {
        let items: [MoveItem]
        let folder: URL
        /// Whether files are copied to another disk (else the folders are only renamed).
        let copies: Bool
        let free: Int64?
    }

    enum State: Equatable {
        case idle
        case asking(Plan)
        case moving(path: String, stage: String, fraction: Double?)
        case done(kept: Bool)
        case cancelled
        case failed(String)
    }

    weak var model: AppModel?
    private(set) var state: State = .idle
    private(set) var kept: [KeptFolder] = []

    var isMoving: Bool { if case .moving = state { true } else { false } }

    func refresh() async {
        guard let model else { return }
        kept = await model.engine.keptFolders()
    }

    func choose(_ items: [MoveItem]) {
        guard let model, !isMoving else { return }
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.message = model.t("move.choose")
        panel.prompt = model.t("action.choose")
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        let copies = items.contains { !Self.sameDisk(URL(fileURLWithPath: $0.path), folder) }
        let free = try? folder.resourceValues(forKeys: [.volumeAvailableCapacityKey]).volumeAvailableCapacity
        state = .asking(Plan(items: items, folder: folder, copies: copies, free: free.flatMap { $0 }.map(Int64.init)))
        model.modal = .moveFiles
    }

    private static func sameDisk(_ a: URL, _ b: URL) -> Bool {
        func volume(_ url: URL) -> NSObject? {
            (try? url.resourceValues(forKeys: [.volumeIdentifierKey]))?.volumeIdentifier as? NSObject
        }
        guard let first = volume(a), let second = volume(b) else { return false }
        return first.isEqual(second)
    }

    func start(_ plan: Plan) {
        guard let model, !isMoving, let first = plan.items.first else { return }
        state = .moving(path: first.path, stage: "copy", fraction: nil)
        Task {
            var keptAny = false
            var end = State.cancelled
            for await event in model.engine.move(plan.items, to: plan.folder) {
                switch event {
                case .progress(let path, let stage, let fraction):
                    state = .moving(path: path, stage: stage, fraction: fraction)
                case .moved(let from, let to, let kept):
                    keptAny = keptAny || kept
                    if !model.env.isPreview { try? CoreAPI.programsMoved(from: from, to: to) }
                case .finished: end = .done(kept: keptAny)
                case .cancelled: end = .cancelled
                case .failed(let reason): end = .failed(reason)
                }
            }
            await refresh()
            await model.portFilesChanged()
            state = end
            // The dialog may have been closed meanwhile.
            if model.modal?.id != Modal.moveFiles.id { model.show(notice: text(of: end)) }
        }
    }

    func cancel() {
        guard let model else { return }
        Task { await model.engine.cancelMove() }
    }

    func text(of state: State) -> String {
        guard let model else { return "" }
        return switch state {
        case .done: model.t("move.done")
        case .cancelled: model.t("move.cancelled")
        case .failed(let reason): reason
        default: ""
        }
    }

    func restore(_ folder: KeptFolder) async -> String? {
        guard let model else { return nil }
        let problem = await model.engine.restore(folder)
        if problem == nil, !model.env.isPreview { try? CoreAPI.programsMoved(from: folder.current, to: folder.old) }
        await refresh()
        await model.portFilesChanged()
        return problem
    }

    func discard(_ folder: KeptFolder) async -> String? {
        guard let model else { return nil }
        let problem = await model.engine.discard(folder)
        await refresh()
        return problem
    }
}

/// A folder a move has left at its old place: return to it or delete it.
struct KeptFolderRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let kept: KeptFolder

    var body: some View {
        HStack(spacing: Space.l) {
            VStack(alignment: .leading, spacing: 3) {
                Text(t("move.kept")).font(Typography.label).foregroundStyle(Palette.ink)
                Text(kept.old).font(Typography.small).foregroundStyle(Palette.sub)
                    .lineLimit(1).truncationMode(.middle).help(kept.old)
            }
            Spacer()
            Button(t("move.restore")) { model.modal = .restoreFolder(kept) }.buttonStyle(.port(.secondary, .small))
            Button(t("move.discard")) { model.modal = .discardFolder(kept) }.buttonStyle(.port(.secondary, .small))
        }
        .disabled(model.mover.isMoving)
        .frame(minHeight: Metrics.settingsRowHeight + 8)
    }
}

/// Asks before a move, then shows its progress and how it ended.
struct MoveFilesDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        let mover = model.mover
        Dialog(title: t("move.title"), width: 520) {
            VStack(alignment: .leading, spacing: Space.m) {
                switch mover.state {
                case .asking(let plan): question(plan)
                case .moving(let path, let stage, let fraction): progress(path, stage, fraction)
                case .done(let kept):
                    StatusLabel(text: t("move.done"), tone: .success)
                    if kept { note(t("move.done.kept")) }
                case .cancelled: StatusLabel(text: t("move.cancelled"), tone: .neutral)
                case .failed(let reason):
                    StatusLabel(text: t("move.failed"), tone: .warning)
                    note(reason)
                case .idle: EmptyView()
                }
            }
        } footer: {
            switch mover.state {
            case .asking(let plan):
                Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary)
                Button(t("move.start")) { mover.start(plan) }.buttonStyle(.primary)
            case .moving:
                Button(t("action.cancel")) { mover.cancel() }.buttonStyle(.secondary)
            default:
                Button(t("action.done")) { model.modal = nil }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
            }
        }
    }

    @ViewBuilder private func question(_ plan: MoveController.Plan) -> some View {
        ForEach(plan.items, id: \.path) { item in
            Text(item.path).font(Typography.small).foregroundStyle(Palette.sub).lineLimit(1).truncationMode(.middle).help(item.path)
        }
        Text("→ " + plan.folder.path).font(Typography.label).foregroundStyle(Palette.ink).lineLimit(1).truncationMode(.middle)
        if plan.copies, let free = plan.free {
            note(t("move.free", ["size": Formats(t: t).bytes(free)]))
        }
        note(t(plan.copies ? "move.note.copy" : "move.note.rename"))
        if plan.copies { note(t("move.note.license")) }
        note(t("move.note.close"))
    }

    @ViewBuilder private func progress(_ path: String, _ stage: String, _ fraction: Double?) -> some View {
        Text(t(stage == "verify" ? "move.stage.verify" : "move.stage.copy")).font(Typography.label).foregroundStyle(Palette.ink)
        Text(path).font(Typography.small).foregroundStyle(Palette.sub).lineLimit(1).truncationMode(.middle)
        if let fraction { ProgressView(value: min(1, max(0, fraction))).tint(Palette.accent) } else { ProgressView().controlSize(.small) }
    }

    private func note(_ text: String) -> some View {
        Text(text).font(Typography.caption).foregroundStyle(Palette.sub).fixedSize(horizontal: false, vertical: true)
    }
}

struct RestoreFolderDialog: View {
    @Environment(Localizer.self) private var t
    let kept: KeptFolder

    var body: some View {
        KeptFolderDialog(kept: kept, title: t("move.restore.title"), message: t("move.restore.message"),
                         button: t("move.restore.confirm"), done: t("move.restore.done")) { await $0.restore(kept) }
    }
}

struct DiscardFolderDialog: View {
    @Environment(Localizer.self) private var t
    let kept: KeptFolder

    var body: some View {
        KeptFolderDialog(kept: kept, title: t("move.discard.title"), message: t("move.discard.message"),
                         button: t("move.discard.confirm"), done: t("move.discard.done")) { await $0.discard(kept) }
    }
}

/// Confirms what happens to a kept folder and does it.
private struct KeptFolderDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let kept: KeptFolder
    let title: String
    let message: String
    let button: String
    let done: String
    let action: @MainActor (MoveController) async -> String?
    @State private var working = false
    @State private var problem: String?

    var body: some View {
        Dialog(title: title, width: 500) {
            VStack(alignment: .leading, spacing: Space.m) {
                Text(message).font(Typography.body).foregroundStyle(Palette.ink).fixedSize(horizontal: false, vertical: true)
                Text(t("move.old_place", ["path": kept.old])).font(Typography.small).foregroundStyle(Palette.sub).textSelection(.enabled)
                Text(t("move.new_place", ["path": kept.current])).font(Typography.small).foregroundStyle(Palette.sub).textSelection(.enabled)
                if let problem { StatusLabel(text: problem, tone: .warning) }
            }
        } footer: {
            Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary).disabled(working)
            Button(button) {
                working = true
                Task {
                    problem = await action(model.mover)
                    working = false
                    if problem == nil {
                        model.modal = nil
                        model.show(notice: done)
                    }
                }
            }
            .buttonStyle(.primary).disabled(working)
        }
    }
}
