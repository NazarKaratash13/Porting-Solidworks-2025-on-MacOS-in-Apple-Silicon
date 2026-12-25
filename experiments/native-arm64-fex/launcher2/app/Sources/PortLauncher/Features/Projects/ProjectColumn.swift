import PortKit
import SwiftUI

/// The left column of an open project: its files with "Save version", or its history.
struct ProjectColumn: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project

    var body: some View {
        @Bindable var projects = model.projects
        VStack(spacing: 0) {
            HStack(spacing: Space.s) {
                IconButton(systemImage: "chevron.left", help: t("projects.back"), size: 28) { projects.close() }
                    .keyboardShortcut("[", modifiers: .command)
                VStack(alignment: .leading, spacing: 3) {
                    Text(project.name).font(Typography.columnTitle).foregroundStyle(Palette.ink).lineLimit(1).truncationMode(.middle)
                    Text(project.path.split(separator: "/").suffix(3).joined(separator: " / "))
                        .font(Typography.caption).foregroundStyle(Palette.sub).lineLimit(1).truncationMode(.head).help(project.path)
                }
                Spacer(minLength: Space.s)
                IconButton(systemImage: "folder", help: t("action.reveal")) { SystemServices.reveal([project.path]) }
                IconButton(systemImage: "gearshape", help: t("projects.settings")) { model.modal = .projectSettings(project) }
            }
            .padding(.leading, Space.m).padding(.trailing, Space.xl).padding(.top, Space.l + 2)
            HStack(spacing: Space.l + 2) {
                ColumnTab(title: t("files.title"), on: projects.tab == .files) { projects.tab = .files }
                ColumnTab(title: t("projects.history"), on: projects.tab == .history) { projects.tab = .history }
                Spacer()
                if projects.tab == .history {
                    ColumnMenu(options: [ProjectsModel.Filter.all, .mine, .releases], selection: $projects.filter) { filter in
                        switch filter {
                        case .all: t("projects.filter.all")
                        case .mine: t("projects.filter.mine")
                        case .releases: t("projects.filter.releases")
                        }
                    }
                }
            }
            .padding(.horizontal, Space.xl).frame(height: 44)
            if let interrupted = projects.status?.interrupted { InterruptedBar(interrupted: interrupted) }
            switch projects.tab {
            case .files: ProjectFiles(project: project)
            case .history: ProjectHistory(project: project)
            }
        }
    }
}

/// A restore that a crash cut off.
private struct InterruptedBar: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let interrupted: InterruptedRestore

    var body: some View {
        HStack(spacing: Space.s) {
            StatusLabel(text: t("projects.interrupted"), tone: .warning)
            Spacer(minLength: Space.s)
            Button(t("projects.interrupted.undo")) { model.projects.settle(interrupted, finish: false) }.buttonStyle(.port(.secondary, .small))
            Button(t("projects.interrupted.finish")) { model.projects.settle(interrupted, finish: true) }.buttonStyle(.port(.strong, .small))
        }
        .disabled(model.projects.working != nil)
        .padding(.horizontal, Space.xl).padding(.vertical, Space.s)
        .background(Palette.field)
    }
}

// MARK: Files

private struct ProjectFiles: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @FocusState private var focused: Bool
    let project: Project

    var body: some View {
        let projects = model.projects
        let selected = projects.selectedFile?.id
        VStack(spacing: 0) {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(spacing: 3) {
                        ForEach(projects.files) { file in
                            ProjectFileRow(project: project, file: file, selected: file.id == selected)
                                .id(file.id)
                                .onTapGesture(count: 2) { open(file) }
                                .simultaneousGesture(TapGesture().onEnded { projects.fileID = file.id; focused = true })
                        }
                        if !projects.otherFiles.isEmpty {
                            Text(t("projects.more_files", ["count": projects.otherFiles.count]))
                                .font(Typography.caption).foregroundStyle(Palette.sub)
                                .help(projects.otherFiles.prefix(30).map(\.path).joined(separator: "\n"))
                                .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
                                .padding(.leading, 79)
                        }
                    }
                    .padding(.horizontal, Space.m).padding(.vertical, Space.xs)
                }
                .focusable().focused($focused).focusEffectDisabled()
                .onKeyPress(.downArrow) { projects.moveFile(by: 1); return .handled }
                .onKeyPress(.upArrow) { projects.moveFile(by: -1); return .handled }
                .onKeyPress(.return) {
                    if let file = projects.selectedFile { open(file) }
                    return .handled
                }
                .onKeyPress(.escape) { projects.close(); return .handled }
                .onChange(of: selected) { _, id in if let id { proxy.scrollTo(id) } }
                .accessibilityLabel(t("files.title"))
            }
            Hairline()
            SaveBar(project: project)
        }
        .onAppear { focused = true }
    }

    private func open(_ file: ProjectFile) {
        guard file.state != .deleted else { return }
        model.open(urls: [projects(file)])
    }

    private func projects(_ file: ProjectFile) -> URL { project.url.appendingPathComponent(file.path) }
}

private struct ProjectFileRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project
    let file: ProjectFile
    let selected: Bool

    var body: some View {
        let isMain = file.path == model.projects.status?.main
        HStack(spacing: 0) {
            Thumbnail(entry: model.projects.entry(file, in: project), size: .row)
                .frame(width: 45, height: 40).padding(.horizontal, Space.l + 1)
            VStack(alignment: .leading, spacing: 4) {
                Text(file.name).font(.system(size: 15, weight: selected ? .semibold : .medium))
                    .strikethrough(file.state == .deleted)
                    .foregroundStyle(file.state == .deleted ? Palette.sub : Palette.ink).lineLimit(1).truncationMode(.middle)
                Text([file.ext.uppercased(), isMain ? t("projects.main") : file.folder].filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(Typography.caption).foregroundStyle(Palette.sub).lineLimit(1)
            }
            Spacer(minLength: Space.s)
            VStack(alignment: .trailing, spacing: 4) {
                HStack(spacing: Space.xs + 2) {
                    if file.open {
                        Circle().fill(Palette.success).frame(width: 6, height: 6)
                            .help(t("projects.file_open")).accessibilityLabel(t("projects.file_open"))
                    }
                    if let date = file.modifiedDate {
                        Text(Formats(t: t).listDate(date)).font(.system(size: 13)).foregroundStyle(Palette.sub)
                    }
                }
                FileStateLabel(file: file)
            }
            .padding(.trailing, Space.l)
        }
        .frame(height: 54)
        .rowBackground(selected: selected)
        .help(file.path)
        .contextMenu {
            let url = project.url.appendingPathComponent(file.path)
            Button(t("action.open")) { model.open(urls: [url]) }.disabled(file.state == .deleted)
            Button(t("action.reveal")) { SystemServices.reveal([url.path]) }.disabled(file.state == .deleted)
            if file.kind == "assembly" || file.kind == "part" {
                Divider()
                Button(t("projects.make_main")) { model.projects.update(project, main: file.path) }.disabled(isMain || file.state == .deleted)
            }
        }
    }
}

/// "Changed", "New"…; nothing for a file that is as it was.
struct FileStateLabel: View {
    @Environment(Localizer.self) private var t
    let file: ProjectFile

    var body: some View {
        switch file.state {
        case .same: EmptyView()
        case .added: label(t("projects.state.added"), Palette.success)
        case .modified: label(t("projects.state.modified"), Palette.active)
        case .deleted: label(t("projects.state.deleted"), Palette.sub)
        case .renamed: label(t("projects.state.renamed"), Palette.sub).help(file.oldPath ?? "")
        }
    }

    private func label(_ text: String, _ color: Color) -> some View {
        Text(text).font(.system(size: 12.5, weight: .semibold)).foregroundStyle(color)
    }
}

/// "3 changes since version 12", the comment and "Save version".
private struct SaveBar: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project

    var body: some View {
        @Bindable var projects = model.projects
        let status = projects.status
        let saved = (status?.nextNumber ?? 1) - 1
        VStack(alignment: .leading, spacing: Space.s + 2) {
            if let status, status.changed == 0 {
                StatusLabel(text: saved > 0 ? t("projects.all_saved", ["number": saved]) : t("projects.no_versions"),
                            tone: saved > 0 ? .success : .neutral)
            } else if let status {
                Text(saved > 0 ? t("projects.changes_since", ["count": status.changed, "number": saved]) : t("projects.changes", ["count": status.changed]))
                    .font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                HStack(spacing: Space.m - 2) {
                    TextField(t("projects.comment_placeholder"), text: $projects.comment)
                        .textFieldStyle(.plain).font(Typography.body)
                        .padding(.horizontal, Space.m).frame(height: Metrics.controlHeight)
                        .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
                        .onSubmit { projects.save() }
                    Button { projects.save() } label: {
                        if projects.working == .saving {
                            HStack(spacing: Space.s) { Spinner(); SaveProgress(path: project.path) }
                        } else {
                            Text(t("projects.save"))
                        }
                    }
                    .buttonStyle(.port(.strong))
                    .disabled(!projects.canSave)
                    .help(t("projects.save") + " · " + Shortcut.saveVersion.display)
                }
                if !status.open.isEmpty {
                    let names = status.open.map { (($0 as NSString).lastPathComponent as NSString).deletingPathExtension }
                    Text(t("projects.open_hint", ["names": names.prefix(2).joined(separator: ", ") + (names.count > 2 ? "…" : "")]))
                        .font(Typography.small).foregroundStyle(Palette.sub).fixedSize(horizontal: false, vertical: true)
                }
            } else {
                Spinner()
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Space.xl).padding(.vertical, Space.l - 1)
    }
}

/// "Saving…" and, when it takes longer than a moment, how far it is.
struct SaveProgress: View {
    @Environment(Localizer.self) private var t
    let path: String
    @State private var fraction: Double?

    var body: some View {
        Text(fraction.map { t("projects.saving_percent", ["percent": Int($0 * 100)]) } ?? t("projects.saving"))
            .monospacedDigit()
            .task {
                let path = path
                while !Task.isCancelled {
                    do { try await Task.sleep(for: .milliseconds(500)) } catch { return }
                    fraction = await Task.detached { CoreAPI.saveProgress(path: path) }.value
                }
            }
    }
}

// MARK: History

private struct ProjectHistory: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @FocusState private var focused: Bool
    let project: Project

    enum Row: Identifiable {
        case now
        case day(Date)
        case version(ProjectVersion)
        case autos([ProjectVersion])

        var id: String {
            switch self {
            case .now: "now"
            case .day(let d): "day-\(d.timeIntervalSince1970)"
            case .version(let v): v.id
            case .autos(let a): "autos-\(a.first?.id ?? "")"
            }
        }
    }

    /// Days as headers; automatic versions between two others as one row until it is unfolded.
    private var rows: [Row] {
        let projects = model.projects
        var out: [Row] = projects.filter == .releases ? [] : [.now]
        var day: Date?
        var autos: [ProjectVersion] = []
        func flush() {
            guard let first = autos.first else { return }
            out.append(.autos(autos))
            if projects.unfolded.contains(first.id) { out += autos.map(Row.version) }
            autos = []
        }
        for v in projects.versions {
            switch projects.filter {
            case .all: break
            case .mine: if v.isPlainAuto { continue }
            case .releases: if v.release == nil { continue }
            }
            let start = Calendar.current.startOfDay(for: v.date)
            if v.isPlainAuto {
                // Those above the first header belong to "Now".
                if start != day && day != nil { flush(); out.append(.day(start)); day = start }
                autos.append(v)
                continue
            }
            flush()
            if start != day { out.append(.day(start)); day = start }
            out.append(.version(v))
        }
        flush()
        return out
    }

    var body: some View {
        let projects = model.projects
        let rows = rows
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 3) {
                    ForEach(rows) { row in
                        switch row {
                        case .now:
                            NowRow(selected: projects.versionID == nil)
                                .simultaneousGesture(TapGesture().onEnded { select(nil) })
                        case .day(let date):
                            Text(dayTitle(date)).font(.system(size: 12.5, weight: .semibold)).foregroundStyle(Palette.sub)
                                .padding(.leading, Space.l + 1).padding(.top, Space.m).padding(.bottom, Space.xs)
                                .accessibilityAddTraits(.isHeader)
                        case .version(let v):
                            VersionRow(project: project, version: v, selected: projects.versionID == v.id)
                                .simultaneousGesture(TapGesture().onEnded { select(v.id) })
                        case .autos(let group):
                            AutosRow(versions: group)
                        }
                    }
                }
                .padding(.horizontal, Space.m).padding(.vertical, Space.xs)
            }
            .focusable().focused($focused).focusEffectDisabled()
            .onKeyPress(.downArrow) { move(1, rows); return .handled }
            .onKeyPress(.upArrow) { move(-1, rows); return .handled }
            .onKeyPress(.escape) { projects.close(); return .handled }
            .onChange(of: projects.versionID) { _, id in proxy.scrollTo(id ?? "now") }
            .accessibilityLabel(t("projects.history"))
        }
        .onAppear { focused = true }
    }

    private func select(_ id: String?) {
        model.projects.versionID = id
        focused = true
    }

    private func move(_ step: Int, _ rows: [Row]) {
        let ids: [String?] = rows.compactMap { row in
            switch row {
            case .now: .some(nil)
            case .version(let v): .some(v.id)
            default: nil
            }
        }
        guard !ids.isEmpty else { return }
        let i = ids.firstIndex(of: model.projects.versionID) ?? 0
        model.projects.versionID = ids[min(max(i + step, 0), ids.count - 1)]
    }

    private func dayTitle(_ date: Date) -> String {
        if Calendar.current.isDateInToday(date) { return t("date.today") }
        if Calendar.current.isDateInYesterday(date) { return t("date.yesterday") }
        let year = Calendar.current.isDate(date, equalTo: .now, toGranularity: .year)
        let style = Date.FormatStyle.dateTime.day().month(.wide)
        return date.formatted((year ? style : style.year()).locale(t.locale))
    }
}

private struct NowRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let selected: Bool

    var body: some View {
        let status = model.projects.status
        let changed = status?.changed ?? 0
        HStack(spacing: 0) {
            VersionSymbol(name: "pencil.line").padding(.horizontal, Space.l + 1)
            VStack(alignment: .leading, spacing: 4) {
                Text(t("projects.now")).font(.system(size: 15, weight: selected ? .semibold : .medium)).foregroundStyle(Palette.ink)
                Text(changed > 0 ? t("projects.unsaved", ["count": changed]) : t("projects.nothing_unsaved"))
                    .font(Typography.caption).foregroundStyle(Palette.sub)
            }
            Spacer(minLength: Space.s)
            if changed > 0 {
                Button(t("projects.save_ellipsis")) { model.projects.tab = .files }.buttonStyle(.port(.strong, .small)).padding(.trailing, Space.l)
            } else if status != nil {
                Image(systemName: "checkmark").foregroundStyle(Palette.success).padding(.trailing, Space.xl)
            }
        }
        .frame(height: 54)
        .rowBackground(selected: selected)
    }
}

private struct VersionSymbol: View {
    let name: String
    var body: some View {
        Image(systemName: name).font(.system(size: 15, weight: .medium)).foregroundStyle(Palette.sub)
            .frame(width: 36, height: 36).background(Palette.field, in: Circle()).frame(width: 45)
    }
}

private struct VersionRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project
    let version: ProjectVersion
    let selected: Bool

    var body: some View {
        let projects = model.projects
        let title = projects.title(of: version)
        HStack(spacing: 0) {
            VersionSymbol(name: symbol).padding(.horizontal, Space.l + 1)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.system(size: 15, weight: selected ? .semibold : .medium)).foregroundStyle(Palette.ink).lineLimit(1)
                Text(line).font(Typography.caption).foregroundStyle(Palette.sub).lineLimit(1)
            }
            Spacer(minLength: Space.s)
            if version.release != nil {
                HStack(spacing: Space.xs) { Image(systemName: "flag"); Text(t("projects.release")) }
                    .font(.system(size: 12, weight: .semibold)).foregroundStyle(Palette.success)
                    .padding(.horizontal, Space.s).padding(.vertical, 3)
                    .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.s))
                    .padding(.trailing, Space.l)
            }
        }
        .frame(height: 54)
        .rowBackground(selected: selected)
        .help(title)
        .contextMenu { VersionActions(version: version) }
    }

    private var symbol: String {
        switch version.kind {
        case .auto: "clock"
        case .restored: "arrow.uturn.backward"
        default: "tray.full"
        }
    }

    private var line: String {
        let time = version.date.formatted(.dateTime.hour().minute().locale(t.locale))
        let files = t("files.count", ["count": version.changed])
        guard let number = version.number else { return time + " · " + files }
        return [t("projects.version", ["number": number]), time, files].joined(separator: " · ")
    }
}

private struct AutosRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let versions: [ProjectVersion]

    var body: some View {
        let id = versions.first?.id ?? ""
        let open = model.projects.unfolded.contains(id)
        Button {
            if open { model.projects.unfolded.remove(id) } else { model.projects.unfolded.insert(id) }
        } label: {
            HStack(spacing: Space.s) {
                Image(systemName: "clock").frame(width: 45).padding(.horizontal, Space.l + 1 - Space.xs)
                Text(t("projects.autos", ["count": versions.count]))
                Image(systemName: open ? "chevron.up" : "chevron.down").font(.system(size: 9, weight: .bold))
                Spacer()
            }
            .font(Typography.caption).foregroundStyle(Palette.sub).frame(height: 30).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

/// What can be done with a version; in the row's context menu and behind "…".
struct VersionActions: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let version: ProjectVersion

    var body: some View {
        let projects = model.projects
        Button(t("projects.restore")) { projects.askRestore(version) }
        Divider()
        Button(version.kind == .auto && version.comment.isEmpty ? t("projects.name_auto") : t("projects.edit_comment")) {
            model.modal = .versionComment(version)
        }
        if version.release == nil {
            Button(t("projects.mark_release")) { projects.change(.release(""), of: version) }
        } else {
            Button(t("projects.unmark_release")) { projects.change(.removeRelease, of: version) }
        }
        Divider()
        Button(t("projects.open_copy")) { Task { await projects.loadFiles(of: version); projects.openCopy(version) } }
        Button(t("projects.new_from_version")) { projects.newProject(from: version) }
        Button(t("projects.save_zip")) { projects.saveZip(version) }
    }
}
