import PortKit
import SwiftUI

/// A file of the open project: picture, facts, the versions that changed it, "Open".
struct ProjectFileInspector: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project
    let file: ProjectFile

    var body: some View {
        let f = Formats(t: t)
        let entry = model.projects.entry(file, in: project)
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: Space.s) {
                Text(file.name).font(Typography.inspectorTitle).foregroundStyle(Palette.ink).lineLimit(2)
                if file.state == .same { FolderPath(path: entry.parent) } else { FileStateLabel(file: file) }
            }
            .padding(.top, Space.xl + Space.xs)
            DocumentPreview(entry: entry, size: .inspector)
                .frame(maxWidth: .infinity, maxHeight: .infinity).padding(.vertical, Space.l)
            Hairline()
            HStack(alignment: .top, spacing: Space.xxl) {
                Fact(title: t("inspector.type"), value: t("kind.\(file.kind ?? "part")"))
                Fact(title: t("inspector.size"), value: f.bytes(file.size))
                Fact(title: t("inspector.modified"), value: file.modifiedDate.map(f.longDate) ?? "—")
                Spacer(minLength: 0)
            }
            .padding(.vertical, Space.l)
            if !model.projects.fileVersions.isEmpty {
                Hairline()
                VStack(alignment: .leading, spacing: Space.s) {
                    Text(t("projects.file_versions")).font(.system(size: 13)).foregroundStyle(Palette.sub)
                    HStack(spacing: Space.s) {
                        ForEach(model.projects.fileVersions.prefix(10)) { v in
                            Button("\(v.number ?? 0)") {
                                model.projects.tab = .history
                                model.projects.versionID = v.id
                            }
                            .buttonStyle(.port(.secondary, .small))
                            .help(model.projects.title(of: v) + " · " + f.longDate(v.date))
                        }
                    }
                }
                .padding(.vertical, Space.m)
            }
            HStack {
                Button { SystemServices.reveal([entry.path]) } label: { IconLabel(title: t("action.reveal"), systemImage: "folder") }
                    .buttonStyle(.port(.secondary, .large))
                Spacer()
                if let program = model.program(for: entry) {
                    Button { model.open(urls: [entry.url]) } label: { Text(t("files.open_in", ["version": program.versionLabel])) }
                        .buttonStyle(.port(.primary, .large))
                }
            }
            .disabled(file.state == .deleted)
            .padding(.top, Space.s).padding(.bottom, Space.xxl)
        }
        .padding(.horizontal, Space.xxl)
        .task(id: "\(file.path)|\(model.projects.versions.first?.id ?? "")") { await model.projects.loadFileVersions() }
    }
}

/// "Now" in the history: the folder as it is.
struct NowInspector: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project

    var body: some View {
        let changed = model.projects.status?.files.filter { $0.state != .same } ?? []
        VStack(alignment: .leading, spacing: 0) {
            Text(t("projects.now")).font(Typography.inspectorTitle).foregroundStyle(Palette.ink).padding(.top, Space.xl + Space.xs)
            Group {
                if let entry = model.projects.mainEntry(of: project) { DocumentPreview(entry: entry, size: .inspector) } else { Color.clear }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity).padding(.vertical, Space.l)
            Hairline()
            ChangedFiles(title: changed.isEmpty ? t("projects.nothing_unsaved") : t("projects.unsaved", ["count": changed.count]), files: changed)
                .padding(.top, Space.m).padding(.bottom, Space.xxl)
        }
        .padding(.horizontal, Space.xxl)
    }
}

/// The files a version changed: three, and the rest on demand.
struct ChangedFiles: View {
    @Environment(Localizer.self) private var t
    let title: String
    let files: [ProjectFile]
    @State private var all = false

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            Text(title).font(.system(size: 13)).foregroundStyle(Palette.sub)
            ScrollView {
                VStack(spacing: Space.s) {
                    ForEach(all ? files : Array(files.prefix(3))) { file in
                        HStack(spacing: Space.m) {
                            DocumentOutline(kind: file.kind ?? "part", size: 22)
                            Text(file.name).foregroundStyle(Palette.ink) + Text(" " + file.ext.uppercased()).foregroundStyle(Palette.sub)
                            Spacer(minLength: Space.s)
                            FileStateLabel(file: file)
                        }
                        .font(Typography.body).lineLimit(1).help(file.path)
                    }
                }
            }
            .frame(maxHeight: all ? 150 : nil).fixedSize(horizontal: false, vertical: true)
            if files.count > 3 && !all {
                Button(t("projects.more_files", ["count": files.count - 3])) { all = true }
                    .buttonStyle(.plain).font(Typography.caption).foregroundStyle(Palette.active)
            }
        }
    }
}

/// A version: what it looked like, what it changed, notes, and the way back to it.
struct VersionInspector: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project
    let version: ProjectVersion
    @State private var note = ""

    var body: some View {
        let projects = model.projects
        let files = projects.versionFiles[version.id]
        let main = projects.mainFile(of: version)
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: Space.s) {
                    Text(projects.title(of: version)).font(Typography.inspectorTitle).foregroundStyle(Palette.ink)
                        .lineLimit(3).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                    Text(projects.title(ofNumber: version) + " · " + Formats(t: t).longDate(version.date))
                        .font(.system(size: 13)).foregroundStyle(Palette.sub)
                }
                Spacer()
                Menu { VersionActions(version: version) } label: {
                    Image(systemName: "ellipsis").font(.system(size: 16)).foregroundStyle(Palette.ink)
                        .frame(width: 32, height: 32).contentShape(Rectangle())
                }
                .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
                .help(t("projects.more_actions"))
            }
            .padding(.top, Space.xl + Space.xs)

            Group {
                if let main, let entry = projects.unpacked[version.id + "|" + main.path] {
                    DocumentPreview(entry: entry, size: .inspector)
                } else {
                    DocumentOutline(kind: main?.kind ?? "assembly", size: 120)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity).padding(.vertical, Space.l)
            .task(id: main?.path) { if let main { await projects.unpack(main, of: version) } }

            Hairline()
            let changed = files?.filter { $0.state != .same } ?? []
            ChangedFiles(title: t("projects.changed_in_version", ["count": version.changed]), files: changed).padding(.vertical, Space.m)
            Hairline()
            notes.padding(.vertical, Space.m)
            HStack {
                Button { projects.openCopy(version) } label: { IconLabel(title: t("projects.open_copy"), systemImage: "folder") }
                    .buttonStyle(.port(.secondary, .large))
                Spacer()
                if let before = projects.beforeRestore(version) {
                    Button { projects.askRestore(before) } label: { IconLabel(title: t("projects.undo_restore"), systemImage: "arrow.uturn.backward") }
                        .buttonStyle(.port(.strong, .large))
                } else {
                    Button { projects.askRestore(version) } label: { IconLabel(title: t("projects.restore"), systemImage: "arrow.uturn.backward") }
                        .buttonStyle(.port(.strong, .large))
                }
            }
            .disabled(projects.working != nil)
            .padding(.top, Space.xs).padding(.bottom, Space.xl)
        }
        .padding(.horizontal, Space.xxl)
        .task { await projects.loadFiles(of: version) }
    }

    private var notes: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            Text(t("projects.notes")).font(.system(size: 13)).foregroundStyle(Palette.sub)
            if !version.notes.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: Space.s) {
                        ForEach(version.notes) { n in
                            VStack(alignment: .leading, spacing: 3) {
                                Text(n.text).font(Typography.body).foregroundStyle(Palette.ink).textSelection(.enabled)
                                    .fixedSize(horizontal: false, vertical: true)
                                Text(Formats(t: t).longDate(Date(timeIntervalSince1970: n.time))).font(Typography.small).foregroundStyle(Palette.sub)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .contextMenu { Button(t("projects.delete_note")) { model.projects.change(.removeNote(n.id), of: version) } }
                        }
                    }
                }
                .frame(maxHeight: 90).fixedSize(horizontal: false, vertical: true)
            }
            TextField(t("projects.note_placeholder"), text: $note)
                .textFieldStyle(.plain).font(Typography.body)
                .padding(.horizontal, Space.m).frame(height: 33)
                .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
                .onSubmit {
                    let text = note.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !text.isEmpty else { return }
                    model.projects.change(.addNote(text), of: version)
                    note = ""
                }
        }
    }
}
