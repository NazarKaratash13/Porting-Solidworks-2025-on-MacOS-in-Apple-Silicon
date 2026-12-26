import AppKit
import PortKit
import SwiftUI

/// Picks the dialog for a `Modal`. Each dialog is a small view; a new one is a case in `Modal` and a line here.
struct ModalView: View {
    let modal: Modal

    var body: some View {
        switch modal {
        case .update(let release): UpdateDialog(release: release)
        case .whatsNew: WhatsNewDialog()
        case .rollback(let version): RollbackDialog(version: version)
        case .activity(let product): ActivityDialog(product: product)
        case .report: ReportDialog()
        case .incident(let incident): IncidentDialog(incident: incident)
        case .prepare(let program): PrepareDialog(program: program)
        case .launchWithoutFile: LaunchWithoutFileDialog()
        case .betaInfo(let product): BetaInfoDialog(product: product)
        case .welcome(let plan): WelcomeDialog(plan: plan)
        case .unavailable(let feature): UnavailableDialog(feature: feature)
        case .removeRecent(let entry): RemoveRecentDialog(entry: entry)
        case .recovery(let offer): RecoveryDialog(offer: offer)
        case .moveFiles: MoveFilesDialog()
        case .newProject(let folder): NewProjectDialog(dropped: folder)
        case .projectSettings(let project): ProjectSettingsDialog(project: project)
        case .removeProject(let project): RemoveProjectDialog(project: project)
        case .versionComment(let version): VersionCommentDialog(version: version)
        case .restoreVersion(let request): RestoreVersionDialog(request: request)
        case .closeFiles(let request): CloseFilesDialog(request: request)
        case .restoreFolder(let kept): RestoreFolderDialog(kept: kept)
        case .discardFolder(let kept): DiscardFolderDialog(kept: kept)
        }
    }
}

/// The modal card with the launcher's close label and the model's close action.
struct Dialog<Content: View, Footer: View>: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let title: String
    var subtitle: String?
    var width: CGFloat = 470
    @ViewBuilder var content: () -> Content
    @ViewBuilder var footer: () -> Footer

    var body: some View {
        ModalCard(title: title, subtitle: subtitle, width: width, closeLabel: t("action.close"),
                  onClose: { model.modal = nil }, content: content, footer: footer)
    }
}

// MARK: Update

struct UpdateDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let release: Release

    var body: some View {
        let f = Formats(t: t)
        Dialog(title: t("update.title"),
               subtitle: "\(model.env.appVersion)  →  \(release.version)   ·   \(f.bytes(release.archive.size))") {
            VStack(alignment: .leading, spacing: Space.m) {
                if let notes = release.notes, !notes.isEmpty {
                    ScrollView {
                        Text(notes).font(Typography.body).foregroundStyle(Palette.ink).lineSpacing(3)
                            .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                    }
                    .frame(maxHeight: 180)
                    .fixedSize(horizontal: false, vertical: true)
                }
                if !release.components.isEmpty {
                    Text(t("update.components")).font(Typography.caption).foregroundStyle(Palette.sub)
                    ForEach(release.components, id: \.id) { c in
                        HStack {
                            Text(t.optional("update.component.\(c.id)") ?? c.id).font(Typography.label)
                            Spacer()
                            Text(c.version).font(Typography.mono).foregroundStyle(Palette.sub)
                        }
                    }
                }
                Text(t("update.keeps_data")).font(Typography.caption).foregroundStyle(Palette.sub)
                progress
            }
        } footer: {
            switch model.updates.state {
            case .downloading:
                Button(t("update.later")) { model.modal = nil }.buttonStyle(.secondary)
            case .ready:
                Button(t("update.later")) { model.modal = nil }.buttonStyle(.secondary)
                Button(t("update.restart")) {
                    if model.env.canSelfUpdate { model.unavailable("self_update") } else { model.show(notice: t("notice.preview_only")); model.modal = nil }
                }
                .buttonStyle(.primary)
            default:
                Button(t("update.skip")) { model.updates.skip(release) }.buttonStyle(.plainText)
                Button(t("update.later")) { model.modal = nil }.buttonStyle(.secondary)
                Button(t("update.install")) { model.updates.install(release) }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
            }
        }
    }

    @ViewBuilder private var progress: some View {
        switch model.updates.state {
        case .downloading(let p):
            VStack(alignment: .leading, spacing: Space.xs) {
                ProgressView(value: p).tint(Palette.accent)
                Text(t("update.downloading", ["percent": Int(p * 100)])).font(Typography.small).foregroundStyle(Palette.sub)
            }
        case .ready:
            StatusLabel(text: t("update.ready"), tone: .success)
        case .failed(let code):
            StatusLabel(text: t.optional("update.failed.\(code)") ?? t("update.failed"), tone: .warning)
        default:
            EmptyView()
        }
    }
}

struct WhatsNewDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        Dialog(title: t("whatsnew.title", ["version": model.env.appVersion]), width: 520) {
            VStack(alignment: .leading, spacing: Space.m) {
                ForEach(t("whatsnew.items").split(separator: "\n").map(String.init), id: \.self) { item in
                    HStack(alignment: .firstTextBaseline, spacing: Space.s + 2) {
                        Circle().fill(Palette.active).frame(width: 5, height: 5).offset(y: -2)
                        Text(item).font(Typography.body).foregroundStyle(Palette.ink).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        } footer: {
            if let repo = model.env.repository, let url = URL(string: "https://github.com/\(repo)/releases") {
                Button(t("whatsnew.all_releases")) { NSWorkspace.shared.open(url) }.buttonStyle(.plainText)
            }
            Button(t("action.done")) { model.modal = nil }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
        }
    }
}

struct RollbackDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let version: String

    var body: some View {
        Dialog(title: t("rollback.title", ["version": version])) {
            Text(t("rollback.message", ["version": version, "current": model.env.appVersion]))
                .font(Typography.body).foregroundStyle(Palette.sub).fixedSize(horizontal: false, vertical: true)
        } footer: {
            Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary).keyboardShortcut(.cancelAction)
            Button(t("rollback.action", ["version": version])) { Task { await model.updates.rollback() } }.buttonStyle(.port(.destructive))
        }
    }
}

// MARK: Launch

struct LaunchWithoutFileDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @State private var selected: String?

    var body: some View {
        let programs = model.programList.programs.filter { $0.status != "missing" }
        let current = selected ?? model.focusProduct.flatMap { model.defaultProgram(of: $0.id) }?.id ?? programs.first?.id
        Dialog(title: t("action.launch_without_file")) {
            VStack(alignment: .leading, spacing: Space.l) {
                if programs.isEmpty {
                    Text(t("programs.none")).font(Typography.body).foregroundStyle(Palette.sub)
                } else {
                    HStack {
                        Text(t("launch.version_of", ["product": model.focusProduct?.name ?? ""])).font(Typography.label)
                        Spacer()
                        PortPicker(options: programs.map(\.id), selection: Binding(get: { current ?? "" }, set: { selected = $0 }),
                                   title: { id in programs.first { $0.id == id }.map { programs.count > 1 && Set(programs.map(\.product)).count > 1 ? model.title(of: $0) : $0.versionLabel } ?? id })
                    }
                    Text(t("launch.empty_window")).font(Typography.caption).foregroundStyle(Palette.sub)
                }
            }
        } footer: {
            Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary).keyboardShortcut(.cancelAction)
            Button {
                if let program = programs.first(where: { $0.id == current }) { model.launchWithoutFile(program) }
            } label: { IconLabel(title: t("action.launch"), systemImage: "play.fill") }
                .buttonStyle(.primary)
                .keyboardShortcut(.defaultAction)
                .disabled(programs.isEmpty)
        }
    }
}

/// Quick launch: the .NET parts of SOLIDWORKS are compiled once, ahead of its next starts.
struct PrepareDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let program: Program
    @State private var running = false
    @State private var fraction = 0.0
    @State private var compiled: Int?
    @State private var failure: String?

    var body: some View {
        Dialog(title: t("settings.quick_launch"), subtitle: model.title(of: program)) {
            VStack(alignment: .leading, spacing: Space.m) {
                Text(t("prepare.message")).font(Typography.body).foregroundStyle(Palette.sub).fixedSize(horizontal: false, vertical: true)
                Text(t("prepare.note")).font(Typography.caption).foregroundStyle(Palette.sub).fixedSize(horizontal: false, vertical: true)
                if running {
                    ProgressView(value: fraction)
                    Text(t("prepare.running")).font(Typography.label).foregroundStyle(Palette.ink)
                }
                if let compiled { StatusLabel(text: t(compiled == 0 ? "prepare.nothing" : "prepare.done"), tone: .success) }
                if let failure {
                    StatusLabel(text: t("prepare.failed"), tone: .warning)
                    Text(t.optional("prepare.failed.\(failure)") ?? failure).font(Typography.caption).foregroundStyle(Palette.sub)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        } footer: {
            if compiled != nil || failure != nil {
                Button(t("action.done")) { model.modal = nil }.buttonStyle(.primary)
            } else {
                Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary)
                Button(t("prepare.start")) { running = true }.buttonStyle(.primary).disabled(running)
            }
        }
        .task(id: running) {
            guard running else { return }
            for await event in model.engine.prepare(program) {
                switch event {
                case .progress(let value): fraction = value
                case .finished(let count): compiled = count
                case .failed(let reason): failure = reason
                }
            }
            if !Task.isCancelled { running = false }
        }
    }
}

// MARK: Products

struct BetaInfoDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let product: String

    var body: some View {
        let name = model.product(product)?.name ?? product
        Dialog(title: t("beta.title", ["product": name])) {
            Text(t.first(["product.\(product).beta_info", "beta.message"], ["product": name]))
                .font(Typography.body).foregroundStyle(Palette.sub).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
        } footer: {
            Button(t("action.close")) { model.modal = nil }.buttonStyle(.secondary)
            Button(t("programs.install")) { model.modal = nil; model.openInstaller(product: product) }.buttonStyle(.primary)
        }
    }
}

// MARK: Migration

/// First start after 0.7.x: what came over, so nobody wonders where their files went.
struct WelcomeDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let plan: MigrationPlan

    var body: some View {
        Dialog(title: t("welcome.title", ["version": model.env.appVersion]), subtitle: t("welcome.subtitle"), width: 520) {
            VStack(alignment: .leading, spacing: Space.m) {
                line(t("welcome.programs", ["count": plan.programs]))
                line(t("welcome.recents", ["count": plan.recentFiles]))
                line(t("welcome.activity", ["count": plan.activityDays]))
                line(t("welcome.settings"))
                ForEach(plan.notes, id: \.self) { note in
                    if let text = t.optional("migration.note.\(note)") { line(text) }
                }
                if !plan.previousVersions.isEmpty {
                    Text(t("welcome.rollback", ["version": plan.previousVersions.last ?? ""]))
                        .font(Typography.caption).foregroundStyle(Palette.sub).padding(.top, Space.s)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        } footer: {
            Button(t("menu.whats_new")) { model.modal = .whatsNew }.buttonStyle(.secondary)
            Button(t("welcome.start")) { model.modal = nil }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
        }
    }

    private func line(_ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: Space.s + 2) {
            Image(systemName: "checkmark").font(.system(size: 12, weight: .bold)).foregroundStyle(Palette.success)
            Text(text).font(Typography.body).foregroundStyle(Palette.ink)
        }
    }
}

// MARK: Small dialogs

struct UnavailableDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let feature: String

    var body: some View {
        Dialog(title: t("unavailable.title")) {
            Text(t.first(["unavailable.\(feature)", "unavailable.generic"]))
                .font(Typography.body).foregroundStyle(Palette.sub).fixedSize(horizontal: false, vertical: true)
        } footer: {
            Button(t("action.ok")) { model.modal = nil }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
        }
    }
}

struct RemoveRecentDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry

    var body: some View {
        Dialog(title: t("files.remove.title", ["name": entry.name])) {
            Text(t("files.remove.message")).font(Typography.body).foregroundStyle(Palette.sub)
        } footer: {
            Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary).keyboardShortcut(.cancelAction)
            Button(t("files.remove_from_list")) { model.forget(entry) }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
        }
    }
}
