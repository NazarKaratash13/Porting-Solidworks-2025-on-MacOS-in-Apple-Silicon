import AppKit
import PortKit
import SwiftUI
import UniformTypeIdentifiers

/// The installation window of the prototype: steps on the left, the current step on the right.
struct InstallerWindow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @Environment(\.dismissWindow) private var dismissWindow

    var body: some View {
        let installer = model.installer
        HStack(spacing: 0) {
            InstallerSidebar().frame(width: 214)
            Hairline(vertical: true)
            VStack(alignment: .leading, spacing: 0) {
                ZStack {
                    WindowDragArea()
                    HStack {
                        Text(t("installer.step_of", ["step": installer.step.rawValue, "total": InstallerModel.Step.allCases.count]))
                            .font(Typography.small).foregroundStyle(Palette.sub)
                        Spacer()
                        IconButton(systemImage: "circle.lefthalf.filled", help: t("action.toggle_theme"), size: 28) { model.toggleAppearance() }
                    }
                }
                .frame(height: 52)
                Group {
                    if !model.engine.capabilities.installs {
                        StepPage(title: t("installer.unavailable.title"), message: t("installer.unavailable.message")) { EmptyView() }
                    } else {
                        switch installer.step {
                        case .kit: KitStep()
                        case .disk: DiskStep()
                        case .confirm: ConfirmStep()
                        case .install: InstallStep()
                        case .verify: VerifyStep()
                        }
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                Hairline()
                InstallerFooter(close: close).frame(height: 72)
            }
            .padding(.horizontal, Space.xxl)
            .background(Palette.paper)
        }
        .frame(width: Metrics.installerSize.width, height: Metrics.installerSize.height)
        .background(Palette.panel)
        .ignoresSafeArea(.container, edges: .top)
        .overlay { if installer.confirmingCancel { cancelConfirmation } }
        .background(WindowConfigurator(autosaveName: "PortLauncher.installer"))
        .onAppear {
            installer.model = model
            if let kit = model.installerKit {
                model.installerKit = nil
                installer.choose(kit)
            }
        }
        .onChange(of: model.installerKit) { _, kit in
            if let kit { model.installerKit = nil; installer.choose(kit) }
        }
    }

    private func close() {
        model.installer.reset()
        dismissWindow(id: "installer")
    }

    private var cancelConfirmation: some View {
        ZStack {
            Palette.scrim.ignoresSafeArea()
            ModalCard(title: t("installer.cancel.title"), width: 430, closeLabel: t("action.close"),
                      onClose: { model.installer.confirmingCancel = false }) {
                Text(t("installer.cancel.message")).font(Typography.body).foregroundStyle(Palette.sub)
                    .fixedSize(horizontal: false, vertical: true)
            } footer: {
                Button(t("installer.cancel.keep")) { model.installer.confirmingCancel = false }.buttonStyle(.secondary)
                    .keyboardShortcut(.cancelAction)
                Button(t("installer.cancel.confirm")) {
                    model.installer.cancel()
                    dismissWindow(id: "installer")
                }
                .buttonStyle(.port(.destructive))
            }
        }
    }
}

// MARK: Sidebar

struct InstallerSidebar: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        let installer = model.installer
        VStack(alignment: .leading, spacing: 0) {
            WindowDragArea().frame(height: 52)
            HStack(spacing: Space.s + 2) {
                ProductGlyph(product: installer.product, size: 26)
                Text(installer.product?.name ?? "Port").font(.system(size: 16, weight: .bold)).foregroundStyle(Palette.ink)
            }
            .padding(.top, Space.m)
            Text(installer.versionLabel.map { t("installer.version_on_mac", ["version": $0]) } ?? t("installer.on_mac"))
                .font(Typography.caption).foregroundStyle(Palette.sub).padding(.top, Space.s)
            VStack(alignment: .leading, spacing: 0) {
                ForEach(InstallerModel.Step.allCases, id: \.self) { step in
                    stepRow(step, current: installer.step, last: step == .verify)
                }
            }
            .padding(.top, Space.xl + Space.xs)
            Spacer()
            BlueprintShaft().frame(height: 110).padding(.bottom, Space.xl).opacity(0.9)
        }
        .padding(.horizontal, Space.l + 4)
    }

    private func stepRow(_ step: InstallerModel.Step, current: InstallerModel.Step, last: Bool) -> some View {
        let done = step.rawValue < current.rawValue || (step == .verify && isFinished)
        let active = step == current && !done
        return HStack(alignment: .top, spacing: Space.m) {
            VStack(spacing: 0) {
                ZStack {
                    if done {
                        Circle().strokeBorder(Palette.success, lineWidth: 1.5)
                        Image(systemName: "checkmark").font(.system(size: 10, weight: .bold)).foregroundStyle(Palette.success)
                    } else if active {
                        Circle().fill(Palette.ink)
                        Text("\(step.rawValue)").font(.system(size: 11, weight: .bold)).foregroundStyle(Palette.paper)
                    } else {
                        Circle().strokeBorder(Palette.line, lineWidth: 1.5)
                        Text("\(step.rawValue)").font(.system(size: 11, weight: .medium)).foregroundStyle(Palette.sub)
                    }
                }
                .frame(width: 22, height: 22)
                if !last { Rectangle().fill(Palette.line).frame(width: 1.5, height: 15) }
            }
            Text(t("installer.step.\(String(describing: step))"))
                .font(.system(size: 14, weight: active ? .semibold : .regular))
                .foregroundStyle(active ? Palette.ink : Palette.sub)
                .padding(.top, 2)
        }
    }

    private var isFinished: Bool { if case .finished = model.installer.progress { true } else { false } }
}

// MARK: Footer

struct InstallerFooter: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let close: () -> Void

    var body: some View {
        let installer = model.installer
        HStack(spacing: Space.m) {
            if case .finished = installer.progress {
                Button(t("installer.to_files")) { model.go(.files); close() }.buttonStyle(.plainText)
            } else {
                Button(t("installer.cancel")) {
                    if installer.isRunning { installer.confirmingCancel = true } else { close() }
                }
                .buttonStyle(.plainText)
            }
            Spacer()
            trailing
        }
    }

    @ViewBuilder private var trailing: some View {
        let installer = model.installer
        switch installer.step {
        case .kit:
            if installer.kit != .empty {
                Button(t("action.back")) { installer.reset() }.buttonStyle(.secondary)
            }
            if installer.kit != .empty || installer.report != nil {
                Button(t("installer.choose_disk")) { installer.loadVolumes(); installer.step = .disk }
                    .buttonStyle(.primary)
                    .disabled(installer.report?.status != "complete")
                    .keyboardShortcut(.defaultAction)
            }
        case .disk:
            Button(t("action.back")) { installer.step = .kit }.buttonStyle(.secondary)
            Button(t("action.continue")) { installer.step = .confirm }
                .buttonStyle(.primary)
                .disabled(installer.volume.map { !installer.hasSpace($0) } ?? true)
                .keyboardShortcut(.defaultAction)
        case .confirm:
            Button(t("action.back")) { installer.step = .disk }.buttonStyle(.secondary)
            Button(t("installer.open_wizard")) { installer.startInstall() }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
        case .install:
            switch installer.progress {
            case .waitingForWizard:
                Button(t("installer.show_wizard")) { installer.showWizard() }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
            case .failed:
                Button(t("support.logs")) { model.openLogs() }.buttonStyle(.secondary)
                Button(t("action.retry")) { installer.startInstall() }.buttonStyle(.primary)
            default:
                Text(t("installer.can_minimize")).font(Typography.caption).foregroundStyle(Palette.sub)
            }
        case .verify:
            if case .finished(let program) = installer.progress {
                Button {
                    model.launchWithoutFile(program)
                    close()
                } label: { IconLabel(title: t("installer.launch", ["product": model.product(program.product)?.name ?? ""]), systemImage: "play.fill") }
                    .buttonStyle(.primary)
                    .keyboardShortcut(.defaultAction)
            } else {
                Text(t("installer.can_minimize")).font(Typography.caption).foregroundStyle(Palette.sub)
            }
        }
    }
}

// MARK: Steps

/// Title, text and content of a step, on the installer's grid.
struct StepPage<Content: View>: View {
    let title: String
    let message: String
    @ViewBuilder var content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title).font(Typography.pageTitle).foregroundStyle(Palette.ink).padding(.top, Space.l)
            Text(message).font(Typography.body).foregroundStyle(Palette.sub).lineSpacing(3)
                .frame(maxWidth: 420, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                .padding(.top, Space.m)
            content().padding(.top, Space.xl)
        }
    }
}

struct KitStep: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @State private var targeted = false

    var body: some View {
        let installer = model.installer
        let product = installer.product?.name ?? "SOLIDWORKS"
        switch installer.kit {
        case .empty:
            StepPage(title: t("installer.kit.title"), message: t("installer.kit.message", ["product": product])) {
                VStack(alignment: .leading, spacing: Space.l) {
                    dropZone
                    Label(t("installer.kit.local"), systemImage: "lock").font(Typography.caption).foregroundStyle(Palette.sub)
                }
            }
        case .inspecting:
            StepPage(title: t("installer.kit.checking_title"), message: t("installer.kit.checking_message", ["product": product])) {
                VStack(alignment: .leading, spacing: 0) {
                    Hairline()
                    kitRow(replace: false)
                    Hairline()
                    HStack(spacing: Space.m) {
                        Spinner()
                        Text(t("installer.kit.checking")).font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                    }
                    .padding(.top, Space.xl)
                }
            }
        case .inspected(let report):
            inspected(report)
        case .failed(let code):
            StepPage(title: t("installer.kit.failed_title"), message: t.first(["error.\(code)", "installer.kit.failed_message"])) {
                VStack(alignment: .leading, spacing: 0) {
                    Hairline()
                    kitRow(replace: true)
                    Hairline()
                }
            }
        }
    }

    @ViewBuilder private func inspected(_ report: KitReport) -> some View {
        let installer = model.installer
        let name = installer.product?.name ?? "SOLIDWORKS"
        let label = [name, installer.versionLabel ?? ""].filter { !$0.isEmpty }.joined(separator: " ")
        let f = Formats(t: t)
        switch report.status {
        case "complete":
            StepPage(title: t("installer.kit.ok_title"), message: t("installer.kit.ok_message", ["program": label])) {
                VStack(alignment: .leading, spacing: 0) {
                    Hairline()
                    kitRow(replace: true)
                    Hairline()
                    HStack(alignment: .top, spacing: Space.m) {
                        Image(systemName: "checkmark.circle").font(.system(size: 17)).foregroundStyle(Palette.success)
                        VStack(alignment: .leading, spacing: Space.xs + 2) {
                            Text(label).font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                            Text(t("installer.kit.needs", ["size": f.gigabytes(Int64(report.requiredBytes))]))
                                .font(Typography.caption).foregroundStyle(Palette.sub)
                        }
                    }
                    .padding(.top, Space.xl)
                }
            }
        default:
            StepPage(title: t("installer.kit.incomplete_title"), message: t("installer.kit.\(report.status)", ["product": name])) {
                VStack(alignment: .leading, spacing: 0) {
                    Hairline()
                    kitRow(replace: true)
                    Hairline()
                    HStack(alignment: .top, spacing: Space.m) {
                        Image(systemName: "exclamationmark.triangle").font(.system(size: 16)).foregroundStyle(Palette.warning)
                        Text(t("installer.kit.incomplete_hint")).font(Typography.caption).foregroundStyle(Palette.sub)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.top, Space.xl)
                }
            }
        }
    }

    private var dropZone: some View {
        VStack(spacing: Space.l) {
            Image(systemName: "folder.badge.plus").font(.system(size: 30)).foregroundStyle(Palette.ink)
            Text(t("installer.kit.drop")).font(.system(size: 16, weight: .medium)).foregroundStyle(Palette.ink)
            Button { chooseKit() } label: { IconLabel(title: t("installer.kit.choose"), systemImage: "folder") }
                .buttonStyle(.primary)
        }
        .frame(maxWidth: .infinity)
        .frame(height: 210)
        .background(Palette.panel, in: RoundedRectangle(cornerRadius: Radius.l, style: .continuous))
        .overlay {
            RoundedRectangle(cornerRadius: Radius.l, style: .continuous)
                .strokeBorder(targeted ? Palette.active : Palette.line.opacity(0.6), style: StrokeStyle(lineWidth: targeted ? 2 : 1, dash: targeted ? [7, 4] : []))
        }
        .onDrop(of: [.fileURL], isTargeted: $targeted) { providers in
            guard let provider = providers.first else { return false }
            Task { @MainActor in
                if let url = await provider.droppedFileURL() {
                    model.installer.choose(url)
                }
            }
            return true
        }
    }

    private func kitRow(replace: Bool) -> some View {
        let url = model.installer.kitURL
        let isImage = ["iso", "dmg"].contains(url?.pathExtension.lowercased() ?? "")
        return HStack(spacing: Space.l) {
            Image(systemName: isImage ? "externaldrive" : "folder").font(.system(size: 18)).foregroundStyle(Palette.ink).frame(width: 28)
            VStack(alignment: .leading, spacing: Space.xs + 1) {
                Text(url?.lastPathComponent ?? "").font(.system(size: 16, weight: .semibold)).foregroundStyle(Palette.ink)
                Text(url.map { breadcrumb($0) } ?? "").font(Typography.caption).foregroundStyle(Palette.sub).lineLimit(1).truncationMode(.head)
            }
            Spacer()
            if replace {
                Button(t("installer.kit.replace")) { chooseKit() }.buttonStyle(.port(.secondary, .small))
            }
        }
        .frame(height: 90)
    }

    private func breadcrumb(_ url: URL) -> String {
        let folder = FileManager.default.displayName(atPath: url.deletingLastPathComponent().path)
        return "\(folder) / \(url.lastPathComponent)"
    }

    private func chooseKit() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = false
        panel.allowedContentTypes = [.folder, UTType(filenameExtension: "iso") ?? .diskImage, .diskImage]
        panel.message = t("installer.kit.panel")
        panel.prompt = t("action.choose")
        guard panel.runModal() == .OK, let url = panel.url else { return }
        model.installer.choose(url)
    }
}

struct DiskStep: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        let installer = model.installer
        let f = Formats(t: t)
        let product = installer.product?.name ?? "SOLIDWORKS"
        StepPage(title: t("installer.disk.title", ["product": product]),
                 message: t("installer.disk.message", ["size": f.gigabytes(installer.requiredBytes)])) {
            VStack(alignment: .leading, spacing: Space.m) {
                ForEach(installer.volumes) { volume in
                    VolumeRow(volume: volume, selected: volume.id == installer.volumeID, enough: installer.hasSpace(volume)) {
                        installer.volumeID = volume.id
                    }
                }
                if installer.volumes.isEmpty {
                    Text(t("installer.disk.none")).font(Typography.body).foregroundStyle(Palette.sub)
                }
                if let volume = installer.volume, !installer.hasSpace(volume) {
                    let other = installer.volumes.first { $0.id != volume.id && installer.hasSpace($0) }
                    HStack(alignment: .top, spacing: Space.m) {
                        Image(systemName: "exclamationmark.triangle").foregroundStyle(Palette.warning)
                        VStack(alignment: .leading, spacing: Space.xs) {
                            Text(t("installer.disk.short", ["disk": volume.name, "size": f.gigabytes(installer.requiredBytes - volume.available)]))
                                .font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                            Text(other.map { t("installer.disk.short_hint_other", ["disk": $0.name]) } ?? t("installer.disk.short_hint"))
                                .font(Typography.caption).foregroundStyle(Palette.sub)
                        }
                        Spacer()
                        Button(t("installer.disk.recheck")) { installer.loadVolumes() }.buttonStyle(.port(.secondary, .small))
                    }
                    .padding(.top, Space.s)
                } else if let volume = installer.volume {
                    VStack(alignment: .leading, spacing: Space.s) {
                        Text(t("installer.disk.folder")).font(Typography.caption).foregroundStyle(Palette.sub)
                        Label("\(volume.name) / Port / \(installer.folderName)", systemImage: "folder")
                            .font(Typography.label).foregroundStyle(Palette.ink)
                    }
                    .padding(.top, Space.m)
                }
            }
        }
        .onAppear { installer.loadVolumes() }
    }
}

struct VolumeRow: View {
    @Environment(Localizer.self) private var t
    let volume: Volume
    let selected: Bool
    let enough: Bool
    let action: () -> Void

    var body: some View {
        let f = Formats(t: t)
        Button(action: action) {
            HStack(spacing: Space.l) {
                Image(systemName: selected ? "largecircle.fill.circle" : "circle")
                    .font(.system(size: 16)).foregroundStyle(selected ? Palette.ink : Palette.sub)
                Image(systemName: volume.isInternal ? "internaldrive" : "externaldrive").font(.system(size: 16)).foregroundStyle(Palette.ink)
                VStack(alignment: .leading, spacing: Space.s) {
                    HStack {
                        Text(volume.name).font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                        Spacer()
                        Text(t("installer.disk.free", ["free": f.gigabytes(volume.available), "total": f.gigabytes(volume.total)]))
                            .font(Typography.caption).foregroundStyle(enough ? Palette.sub : Palette.warning)
                    }
                    GeometryReader { g in
                        ZStack(alignment: .leading) {
                            Capsule().fill(Palette.field)
                            Capsule().fill(enough ? Palette.sub.opacity(0.75) : Palette.warning).frame(width: g.size.width * volume.usedFraction)
                        }
                    }
                    .frame(height: 5)
                }
            }
            .padding(.horizontal, Space.l)
            .frame(height: 70)
            .background(selected ? Palette.panel : .clear, in: RoundedRectangle(cornerRadius: Radius.l, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Radius.l, style: .continuous).strokeBorder(selected ? Palette.line : .clear))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

struct ConfirmStep: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        let installer = model.installer
        let f = Formats(t: t)
        let product = installer.product?.name ?? "SOLIDWORKS"
        StepPage(title: t("installer.confirm.title"), message: t("installer.confirm.message", ["product": product])) {
            VStack(spacing: 0) {
                Hairline()
                row(t("installer.confirm.version"), "\(product) \(installer.versionLabel ?? "")")
                row(t("installer.confirm.kit"), installer.kitURL.map { "\(FileManager.default.displayName(atPath: $0.deletingLastPathComponent().path)) / \($0.lastPathComponent)" } ?? "")
                row(t("installer.confirm.disk"), installer.volume?.name ?? "")
                row(t("installer.confirm.folder"), "Port / \(installer.folderName)")
                row(t("installer.confirm.space"), t("installer.confirm.space_value", ["need": f.gigabytes(installer.requiredBytes), "free": f.gigabytes(installer.volume?.available ?? 0)]))
            }
        }
    }

    private func row(_ title: String, _ value: String) -> some View {
        VStack(spacing: 0) {
            HStack {
                Text(title).font(Typography.body).foregroundStyle(Palette.sub).frame(width: 142, alignment: .leading)
                Text(value).font(Typography.bodyStrong).foregroundStyle(Palette.ink).lineLimit(1).truncationMode(.middle)
                Spacer()
            }
            .frame(height: 44)
            Hairline()
        }
    }
}

struct InstallStep: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        let installer = model.installer
        let product = installer.product?.name ?? "SOLIDWORKS"
        switch installer.progress {
        case .waitingForWizard:
            StepPage(title: t("installer.wizard.title"), message: t("installer.wizard.message", ["product": product])) {
                VStack(alignment: .leading, spacing: Space.l) {
                    ForEach(1...3, id: \.self) { n in
                        HStack(spacing: Space.m) {
                            Text("\(n)").font(.system(size: 12, weight: .bold)).foregroundStyle(Palette.ink)
                                .frame(width: 24, height: 24).background(Palette.field, in: Circle())
                            Text(t("installer.wizard.step\(n)", ["product": product])).font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                        }
                    }
                    Text(t("installer.wizard.after")).font(Typography.caption).foregroundStyle(Palette.sub).padding(.top, Space.xl)
                }
                .padding(.top, Space.l)
            }
        case .failed(let code):
            StepPage(title: t("installer.failed.title"), message: t.first(["installer.failed.\(code)", "installer.failed.generic"], ["product": product])) {
                EmptyView()
            }
        default:
            StepPage(title: t("installer.installing.title", ["product": product]), message: t("installer.installing.message")) {
                VStack(alignment: .leading, spacing: 0) {
                    Hairline()
                    HStack(spacing: Space.l) {
                        Spinner(size: 18)
                        VStack(alignment: .leading, spacing: Space.xs + 1) {
                            Text("\(product) \(installer.versionLabel ?? "")").font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                            if case .installing(let stage) = installer.progress {
                                Text(t.first(["installer.stage.\(stage)", "installer.stage.generic"])).font(Typography.caption).foregroundStyle(Palette.sub)
                            }
                        }
                        Spacer()
                        if let started = installer.started {
                            TimelineView(.periodic(from: started, by: 15)) { context in
                                let minutes = Int(context.date.timeIntervalSince(started) / 60)
                                Text(minutes < 1 ? t("installer.just_started") : t("installer.elapsed", ["count": minutes]))
                                    .font(Typography.label).foregroundStyle(Palette.sub)
                            }
                        }
                    }
                    .frame(height: 90)
                    Hairline()
                    Text(t("installer.installing.next")).font(Typography.caption).foregroundStyle(Palette.sub).padding(.top, Space.xl)
                }
            }
        }
    }
}

struct VerifyStep: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        let installer = model.installer
        let product = installer.product?.name ?? "SOLIDWORKS"
        if case .finished(let program) = installer.progress {
            VStack(alignment: .leading, spacing: 0) {
                Image(systemName: "checkmark.circle").font(.system(size: 38, weight: .light)).foregroundStyle(Palette.success)
                    .padding(.top, Space.l)
                StepPage(title: t("installer.done.title", ["product": product]),
                         message: t("installer.done.message", ["version": program.versionLabel])) {
                    if model.engine.capabilities.prepares, program.product == "solidworks" {
                        VStack(alignment: .leading, spacing: 0) {
                            Hairline()
                            HStack {
                                VStack(alignment: .leading, spacing: Space.xs + 2) {
                                    Text(t("settings.quick_launch")).font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                                    Text(t("installer.done.prepare_hint")).font(Typography.caption).foregroundStyle(Palette.sub)
                                        .fixedSize(horizontal: false, vertical: true).frame(maxWidth: 260, alignment: .leading)
                                }
                                Spacer()
                                if installer.prepared {
                                    StatusLabel(text: t("prepare.done"), tone: .success)
                                } else if let fraction = installer.preparing {
                                    ProgressView(value: fraction).frame(width: 140)
                                } else {
                                    Button(t("settings.prepare")) { prepare(program) }.buttonStyle(.secondary)
                                }
                            }
                            .padding(.top, Space.xl)
                            if let failure = installer.prepareFailure {
                                Text(t("prepare.failed") + ": " + (t.optional("prepare.failed.\(failure)") ?? failure))
                                    .font(Typography.caption).foregroundStyle(Palette.sub)
                                    .fixedSize(horizontal: false, vertical: true).padding(.top, Space.s)
                            }
                        }
                    }
                }
            }
        } else {
            StepPage(title: t("installer.verify.title"), message: t("installer.verify.message", ["product": product])) {
                HStack(spacing: Space.m) {
                    Spinner()
                    Text(t("installer.verify.running")).font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                }
            }
        }
    }

    private func prepare(_ program: Program) {
        let installer = model.installer
        installer.preparing = 0
        installer.prepareFailure = nil
        Task {
            for await event in model.engine.prepare(program) {
                switch event {
                case .progress(let fraction): installer.preparing = fraction
                case .finished: installer.prepared = true
                case .failed(let reason): installer.prepareFailure = reason
                }
            }
            installer.preparing = nil
        }
    }
}
