import AppKit
import PortKit
import SwiftUI

/// One of several answers, with an explanation.
private struct Choice: View {
    let title: String
    let detail: String
    let on: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(alignment: .top, spacing: Space.m) {
                Image(systemName: on ? "largecircle.fill.circle" : "circle").font(.system(size: 16)).foregroundStyle(on ? Palette.active : Palette.sub)
                VStack(alignment: .leading, spacing: Space.xs) {
                    Text(title).font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                    Text(detail).font(.system(size: 13)).foregroundStyle(Palette.sub).fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
            }
            .padding(Space.m + 1)
            .background(on ? Palette.selection : .clear, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Radius.m, style: .continuous).strokeBorder(on ? Palette.active : Palette.line))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}

/// A remark in a box: a check mark or a warning.
private struct Remark: View {
    let text: String
    var warning = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: Space.s + 2) {
            Image(systemName: warning ? "exclamationmark.triangle" : "checkmark").foregroundStyle(warning ? Palette.warning : Palette.success)
            Text(text).foregroundStyle(Palette.ink).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .font(.system(size: 13.5)).padding(Space.m)
        .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
    }
}

private struct Field: View {
    let title: String
    @Binding var text: String

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            Text(title).font(.system(size: 13)).foregroundStyle(Palette.sub)
            TextField("", text: $text).textFieldStyle(.plain).font(Typography.body).accessibilityLabel(title)
                .padding(.horizontal, Space.m).frame(height: Metrics.controlHeight)
                .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
        }
    }
}

// MARK: New project

struct NewProjectDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    /// A folder dropped on the window.
    let dropped: URL?
    @State private var empty = false
    @State private var folder: URL?
    @State private var parent = URL.documentsDirectory
    @State private var name = ""
    @State private var nameEdited = false
    @State private var found: ProjectInspection?
    @State private var outside: [String] = []
    @State private var problem: String?

    var body: some View {
        let creating = model.projects.working == .creating
        Dialog(title: t("projects.new_title"), width: 520) {
            VStack(alignment: .leading, spacing: Space.l) {
                VStack(spacing: Space.s) {
                    Choice(title: t("projects.new.folder"), detail: t("projects.new.folder.detail"), on: !empty) { empty = false; problem = nil }
                    Choice(title: t("projects.new.empty"), detail: t("projects.new.empty.detail"), on: empty) { empty = true; problem = nil }
                }
                VStack(alignment: .leading, spacing: Space.s) {
                    Text(empty ? t("projects.new.where") : t("projects.new.which")).font(.system(size: 13)).foregroundStyle(Palette.sub)
                    HStack(spacing: Space.s) {
                        HStack {
                            if let place = empty ? parent : folder { FolderPath(path: place.path) } else { Text("—").foregroundStyle(Palette.sub) }
                            Spacer(minLength: 0)
                        }
                        .padding(.horizontal, Space.m).frame(height: Metrics.controlHeight)
                        .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
                        Button(t("projects.new.choose")) { choose() }.buttonStyle(.secondary)
                    }
                }
                Field(title: t("projects.new.name"), text: Binding(get: { name }, set: { name = $0; nameEdited = true }))
                if let problem {
                    Remark(text: problem, warning: true)
                } else if !empty, let found {
                    Remark(text: t("projects.new.found", ["count": found.documents, "size": Formats(t: t).bytes(found.bytes)]))
                    if !outside.isEmpty {
                        Remark(text: t("projects.new.outside", ["count": outside.count]), warning: true)
                            .help(outside.prefix(40).joined(separator: "\n"))
                    }
                    if found.cloud { Remark(text: t("projects.new.cloud"), warning: true) }
                } else if !empty, folder != nil {
                    HStack(spacing: Space.s) { Spinner(); Text(t("projects.new.looking")).font(Typography.body).foregroundStyle(Palette.sub) }
                }
            }
            .disabled(creating)
        } footer: {
            Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary).disabled(creating)
            Button { create() } label: {
                if creating {
                    HStack(spacing: Space.s) { Spinner(); SaveProgress(path: target?.path ?? "") }
                } else {
                    Text(t("projects.new.create"))
                }
            }
            .buttonStyle(.primary).keyboardShortcut(.defaultAction)
            .disabled(!ready || creating)
        }
        .onAppear { if let dropped { use(dropped) } }
        .task(id: folder) { await look() }
    }

    private var cleanName: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }

    private var target: URL? {
        empty ? parent.appendingPathComponent(cleanName.replacingOccurrences(of: "/", with: "-"), isDirectory: true) : folder
    }

    private var ready: Bool {
        guard !cleanName.isEmpty, !cleanName.hasPrefix(".") else { return false }
        return empty || found != nil
    }

    private func choose() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        guard panel.runModal() == .OK, let url = panel.url else { return }
        if empty { parent = url } else { use(url) }
    }

    private func use(_ url: URL) {
        problem = nil
        found = nil
        outside = []
        folder = url
        if !nameEdited { name = url.lastPathComponent }
    }

    private func look() async {
        guard let folder else { return }
        do {
            let result = try await model.projects.inspect(folder.path)
            guard folder == self.folder else { return }
            found = result
            // Reads every assembly, so it may come later.
            let missing = await model.projects.partsOutside(folder.path)
            if folder == self.folder { outside = missing }
        } catch {
            if folder == self.folder { problem = model.projects.text(for: error) }
        }
    }

    private func create() {
        guard ready, let target else { return }
        if empty, FileManager.default.fileExists(atPath: target.path) {
            problem = t("error.folder_exists")
            return
        }
        Task { problem = await model.projects.create(path: target.path, name: cleanName) }
    }
}

// MARK: Going back

struct RestoreVersionDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let request: RestoreRequest
    /// What each file of the version is against the folder now: "deleted" is a file the version does not have.
    @State private var files: [ProjectFile]?
    @State private var some = false
    @State private var chosen: Set<String> = []

    var body: some View {
        let projects = model.projects
        let number = projects.title(ofNumber: request.version)
        let changes = files?.filter { $0.state != .same } ?? []
        let back = changes.filter { $0.state != .deleted }
        Dialog(title: t("projects.restore.title", ["version": number]),
               subtitle: projects.title(of: request.version) + " · " + Formats(t: t).longDate(request.version.date), width: 520) {
            VStack(alignment: .leading, spacing: Space.l) {
                if files == nil {
                    Spinner()
                } else if changes.isEmpty {
                    Remark(text: t("projects.restore.same"))
                } else {
                    VStack(spacing: Space.s) {
                        Choice(title: t("projects.restore.whole"), detail: whole(changes), on: !some) { some = false }
                        Choice(title: t("projects.restore.some"), detail: t("projects.restore.some.detail"), on: some) { some = true }
                    }
                    if some { list(back) }
                    Remark(text: keeps)
                }
            }
            .disabled(projects.working != nil)
        } footer: {
            Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary).disabled(projects.working != nil)
            Button { projects.restore(request, paths: some ? chosen.sorted() : nil) } label: {
                if projects.working == .restoring {
                    HStack(spacing: Space.s) { Spinner(); Text(t("projects.restoring")) }
                } else {
                    Text(t("projects.restore.action"))
                }
            }
            .buttonStyle(.primary)
            .disabled(projects.working != nil || changes.isEmpty || (some && chosen.isEmpty))
        }
        .task {
            let (id, version) = (request.project.id, request.version.id)
            chosen = Set(request.paths ?? [])
            some = request.paths != nil
            files = await Task.detached(priority: .userInitiated) { try? CoreAPI.versionFiles(id, version: version, againstNow: true) }.value ?? []
        }
    }

    /// "5 files go back to how they were. These disappear, they did not exist then: Plug."
    private func whole(_ changes: [ProjectFile]) -> String {
        let gone = changes.filter { $0.state == .deleted }
        var text = t("projects.restore.whole.detail", ["count": changes.count - gone.count])
        if !gone.isEmpty {
            let names = gone.prefix(4).map(\.name).joined(separator: ", ")
            text += " " + t("projects.restore.gone", ["count": gone.count, "names": names + (gone.count > 4 ? "…" : "")])
        }
        return text
    }

    private var keeps: String {
        let status = model.projects.status
        let next = status?.nextNumber ?? 1
        if let changed = status?.changed, changed > 0 { return t("projects.restore.keeps", ["count": changed, "number": next]) }
        return t("projects.restore.kept", ["number": next - 1])
    }

    private func list(_ files: [ProjectFile]) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: Space.s) {
                ForEach(files) { file in
                    Toggle(isOn: Binding(get: { chosen.contains(file.path) },
                                         set: { if $0 { chosen.insert(file.path) } else { chosen.remove(file.path) } })) {
                        Text(file.path).font(Typography.body).foregroundStyle(Palette.ink).lineLimit(1).truncationMode(.middle)
                    }
                    .toggleStyle(.checkbox)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, Space.m)
        }
        .frame(maxHeight: 160).fixedSize(horizontal: false, vertical: true)
    }
}

/// Files of the project are open in SOLIDWORKS: it would write its copy over the restored one.
struct CloseFilesDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let request: RestoreRequest

    var body: some View {
        let open = model.projects.statuses[request.project.id]?.open ?? []
        Dialog(title: t("projects.close_files.title"), subtitle: t("projects.close_files.message"), width: 520) {
            VStack(alignment: .leading, spacing: Space.l) {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.m) {
                        ForEach(open, id: \.self) { path in
                            HStack {
                                Text(path).foregroundStyle(Palette.ink).lineLimit(1).truncationMode(.middle)
                                Spacer()
                                Text(t("projects.close_files.open")).foregroundStyle(Palette.sub)
                            }
                            .font(Typography.body)
                        }
                    }
                    .padding(Space.m)
                }
                .frame(maxHeight: 180).fixedSize(horizontal: false, vertical: true)
                .overlay(RoundedRectangle(cornerRadius: Radius.m, style: .continuous).strokeBorder(Palette.line))
                Text(t("projects.close_files.then")).font(.system(size: 13)).foregroundStyle(Palette.sub)
            }
        } footer: {
            Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary)
            if let program = model.defaultProgram(of: "solidworks") {
                Button(t("projects.close_files.show")) { Task { await model.engine.bringToFront(program) } }.buttonStyle(.primary)
            }
        }
        .task {
            // Asks again every second. Going back itself waits for the user.
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(1)) } catch { return }
                if await model.projects.filesClosed(request.project), !Task.isCancelled {
                    model.modal = .restoreVersion(request)
                    return
                }
            }
        }
    }
}

// MARK: Comment, settings, removal

struct VersionCommentDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let version: ProjectVersion
    @State private var text = ""

    var body: some View {
        Dialog(title: t("projects.edit_comment"), subtitle: model.projects.title(ofNumber: version)) {
            TextField(t("projects.comment_placeholder"), text: $text, axis: .vertical)
                .textFieldStyle(.plain).font(Typography.body).lineLimit(3...6)
                .padding(Space.m)
                .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
        } footer: {
            Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary)
            Button(t("action.done")) {
                model.projects.change(.comment(text), of: version)
                model.modal = nil
            }
            .buttonStyle(.primary).keyboardShortcut(.defaultAction)
        }
        .onAppear { text = version.comment }
    }
}

struct ProjectSettingsDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project
    @State private var freeing = false

    /// The project with the settings as they are now: they change while the dialog is open.
    private var current: Project { model.projects.list.first { $0.id == project.id } ?? project }

    var body: some View {
        let projects = model.projects
        Dialog(title: t("projects.settings"), subtitle: project.name, width: 560) {
            VStack(spacing: 0) {
                SettingsRow(title: t("projects.settings.auto"), detail: t("projects.settings.auto.detail")) {
                    Toggle("", isOn: Binding(get: { current.automatic }, set: { projects.update(project, automatic: $0) }))
                        .toggleStyle(PortSwitchStyle()).accessibilityLabel(t("projects.settings.auto"))
                }
                SettingsRow(title: t("projects.settings.keep"), detail: t("projects.settings.keep.detail")) {
                    PortPicker(options: [7, 30, 90, 0], selection: Binding(get: { current.keepDays ?? 0 }, set: { projects.update(project, keepDays: $0) }),
                               title: { $0 == 0 ? t("projects.settings.keep.always") : t("projects.settings.keep.days", ["count": $0]) })
                }
                SettingsRow(title: t("projects.settings.size", ["size": Formats(t: t).bytes(projects.historySizes[project.id])]),
                            detail: t("projects.settings.size.detail")) {
                    if freeing {
                        Spinner()
                    } else {
                        Button(t("projects.settings.free")) { free(project) }.buttonStyle(.port(.secondary, .small))
                    }
                }
                SettingsRow(title: t("projects.remove"), detail: t("projects.settings.remove.detail"), showsDivider: false) {
                    Button(t("projects.settings.remove")) { model.modal = .removeProject(project) }.buttonStyle(.port(.secondary, .small)).disabled(freeing)
                }
            }
        } footer: {
            Button(t("action.done")) { model.modal = nil }.buttonStyle(.primary).keyboardShortcut(.defaultAction)
        }
    }

    private func free(_ project: Project) {
        // The label under the button says what goes; still, it cannot be undone.
        let alert = NSAlert()
        alert.messageText = t("projects.settings.free.title")
        alert.informativeText = t("projects.settings.free.message")
        alert.addButton(withTitle: t("projects.settings.free.action"))
        alert.addButton(withTitle: t("action.cancel"))
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        freeing = true
        Task {
            if let bytes = await model.projects.freeSpace(project) {
                model.show(notice: t("projects.settings.freed", ["size": Formats(t: t).bytes(bytes)]))
            }
            freeing = false
        }
    }
}

struct RemoveProjectDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project
    @State private var forget = false

    var body: some View {
        Dialog(title: t("projects.remove.title", ["name": project.name]), subtitle: t("projects.remove.message"), width: 520) {
            VStack(spacing: Space.s) {
                Choice(title: t("projects.remove.keep"), detail: t("projects.remove.keep.detail"), on: !forget) { forget = false }
                Choice(title: t("projects.remove.forget"), detail: t("projects.remove.forget.detail"), on: forget) { forget = true }
            }
        } footer: {
            Button(t("action.cancel")) { model.modal = nil }.buttonStyle(.secondary)
            Button(t("projects.remove.action")) { model.projects.remove(project, forget: forget) }
                .buttonStyle(.port(forget ? .destructive : .primary))
        }
    }
}
