import PortKit
import SwiftUI

/// "Recent | Projects": the title of the left column of the Files page.
struct FilesSectionTitle: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        HStack(spacing: Space.l) {
            title(.recent, t("files.recent"))
            title(.projects, t("projects.title"))
        }
        .fixedSize()
    }

    private func title(_ section: ProjectsModel.Section, _ text: String) -> some View {
        let on = model.projects.section == section
        return Button { model.projects.section = section } label: {
            Text(text).font(Typography.columnTitle).foregroundStyle(on ? Palette.ink : Palette.sub.opacity(0.7))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}

/// The search field of the left column.
struct ColumnSearch: View {
    @Environment(Localizer.self) private var t
    let placeholder: String
    @Binding var text: String

    var body: some View {
        HStack(spacing: Space.s) {
            Image(systemName: "magnifyingglass").foregroundStyle(Palette.sub).font(.system(size: 13))
            TextField(placeholder, text: $text).textFieldStyle(.plain).font(Typography.body)
                .onExitCommand { text = "" }
            if !text.isEmpty {
                Button { text = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(Palette.sub) }
                    .buttonStyle(.plain).help(t("files.search_clear"))
            }
        }
        .padding(.horizontal, Space.m - 2)
        .frame(minWidth: 120, idealWidth: 190, maxWidth: 190)
        .frame(height: 34)
        .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
    }
}

/// An underlined tab of the left column.
struct ColumnTab: View {
    let title: String
    let on: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 14, weight: on ? .semibold : .regular))
                .foregroundStyle(on ? Palette.ink : Palette.sub)
                .padding(.vertical, Space.s)
                .overlay(alignment: .bottom) {
                    if on { Rectangle().fill(Palette.ink).frame(height: 2).offset(y: 2) }
                }
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}

/// A choice at the right end of the tabs: its value and an arrow.
struct ColumnMenu<Value: Hashable>: View {
    let options: [Value]
    @Binding var selection: Value
    let title: (Value) -> String

    var body: some View {
        Menu {
            ForEach(options, id: \.self) { option in
                Button { selection = option } label: {
                    if option == selection { Label(title(option), systemImage: "checkmark") } else { Text(title(option)) }
                }
            }
        } label: {
            HStack(spacing: Space.xs + 2) {
                Text(title(selection))
                Image(systemName: "chevron.down").font(.system(size: 9, weight: .bold))
            }
            .font(.system(size: 13.5, weight: .medium)).foregroundStyle(Palette.ink)
        }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
    }
}

/// The background of a selected or hovered row.
struct RowBackground: ViewModifier {
    let selected: Bool
    @State private var hovering = false

    func body(content: Content) -> some View {
        content
            .background(selected ? Palette.selection : (hovering ? Palette.hover : .clear),
                        in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
            .overlay(alignment: .leading) {
                if selected { RoundedRectangle(cornerRadius: 2).fill(Palette.active).frame(width: 3, height: 28) }
            }
            .contentShape(Rectangle())
            .onHover { hovering = $0 }
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(selected ? [.isSelected, .isButton] : .isButton)
    }
}

extension View {
    func rowBackground(selected: Bool) -> some View { modifier(RowBackground(selected: selected)) }
}

/// A fact with its name above ("Size", "6.1 MB").
struct Fact: View {
    let title: String
    let value: String

    var body: some View {
        VStack(alignment: .leading, spacing: Space.s) {
            Text(title).font(.system(size: 13)).foregroundStyle(Palette.sub)
            Text(value).font(.system(size: 15, weight: .semibold)).foregroundStyle(Palette.ink).lineLimit(1)
        }
    }
}

/// The Files page while projects are chosen: the list, or the open project.
struct ProjectsPage: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        HStack(spacing: 0) {
            Group {
                if let project = model.projects.current { ProjectColumn(project: project) } else { ProjectsList() }
            }
            .frame(width: Metrics.fileColumn)
            Hairline(vertical: true)
            detail
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Palette.panel)
        }
        .task { await model.projects.reload() }
        // Files change in SOLIDWORKS while the launcher is behind it.
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            Task { await model.projects.reload() }
        }
    }

    @ViewBuilder private var detail: some View {
        let projects = model.projects
        if let project = projects.current {
            switch projects.tab {
            case .files:
                if let file = projects.selectedFile { ProjectFileInspector(project: project, file: file) } else { EmptyProject(project: project) }
            case .history:
                if let version = projects.selectedVersion { VersionInspector(project: project, version: version).id(version.id) } else { NowInspector(project: project) }
            }
        } else if let project = projects.selection {
            if project.available { ProjectInspector(project: project) } else { MissingFolder(project: project) }
        } else {
            Text(projects.list.isEmpty ? "" : "—").foregroundStyle(Palette.sub)
        }
    }
}

// MARK: List

struct ProjectsList: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @FocusState private var focused: Bool

    var body: some View {
        @Bindable var projects = model.projects
        VStack(spacing: 0) {
            HStack(spacing: Space.m) {
                FilesSectionTitle()
                Spacer(minLength: Space.s)
                if !projects.list.isEmpty { ColumnSearch(placeholder: t("projects.search"), text: $projects.query) }
            }
            .frame(height: 34)
            .padding(.horizontal, Space.xl).padding(.top, Space.xl).padding(.bottom, Space.s)
            if projects.loaded && projects.list.isEmpty {
                first
            } else {
                HStack(spacing: Space.l + 2) {
                    ColumnTab(title: t("filter.all"), on: !projects.onlyChanged) { projects.onlyChanged = false }
                    ColumnTab(title: t("projects.filter_changed"), on: projects.onlyChanged) { projects.onlyChanged = true }
                    Spacer()
                    ColumnMenu(options: [ProjectsModel.Sort.modified, .name], selection: $projects.sort) {
                        $0 == .name ? t("sort.name") : t("sort.modified")
                    }
                }
                .padding(.horizontal, Space.xl).frame(height: 40)
                rows
                Hairline()
                footer
            }
        }
        .onAppear { focused = true }
    }

    private var rows: some View {
        let projects = model.projects
        let selected = projects.selection?.id
        return ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(spacing: 3) {
                    ForEach(projects.visible) { project in
                        ProjectRow(project: project, selected: project.id == selected)
                            .id(project.id)
                            .onTapGesture(count: 2) { projects.open(project) }
                            .simultaneousGesture(TapGesture().onEnded { projects.selectionID = project.id; focused = true })
                    }
                }
                .padding(.horizontal, Space.m).padding(.vertical, Space.xs)
            }
            .focusable().focused($focused).focusEffectDisabled()
            .onKeyPress(.downArrow) { projects.move(by: 1); return .handled }
            .onKeyPress(.upArrow) { projects.move(by: -1); return .handled }
            .onKeyPress(.return) {
                if let p = projects.selection { projects.open(p) }
                return .handled
            }
            .onChange(of: selected) { _, id in if let id { proxy.scrollTo(id) } }
            .accessibilityLabel(t("projects.title"))
        }
    }

    private var footer: some View {
        HStack(spacing: Space.m) {
            Button { model.modal = .newProject(nil) } label: { IconLabel(title: t("projects.new"), systemImage: "plus") }
                .buttonStyle(.port(.secondary, .small))
            KeyCaps(keys: Shortcut.newProject.display)
            Spacer()
        }
        .padding(.horizontal, Space.xl).frame(height: 56)
    }

    private var first: some View {
        EmptyState(picture: { DocumentOutline(kind: "assembly", size: 96) }, title: t("projects.first.title"), message: t("projects.first.message")) {
            Button { model.modal = .newProject(nil) } label: { IconLabel(title: t("projects.new"), systemImage: "folder") }
                .buttonStyle(.primary)
        }
    }
}

struct ProjectRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project
    let selected: Bool

    var body: some View {
        let status = model.projects.statuses[project.id]
        HStack(spacing: 0) {
            Group {
                if !project.available {
                    Image(systemName: "exclamationmark.triangle").font(.system(size: 20)).foregroundStyle(Palette.warning)
                } else if let entry = model.projects.mainEntry(of: project) {
                    Thumbnail(entry: entry, size: .row)
                } else {
                    DocumentOutline(kind: "assembly", size: 34)
                }
            }
            .frame(width: 45, height: 40).padding(.horizontal, Space.l + 1)
            VStack(alignment: .leading, spacing: 4) {
                Text(project.name).font(.system(size: 15, weight: selected ? .semibold : .medium))
                    .foregroundStyle(Palette.ink).lineLimit(1).truncationMode(.middle)
                Text(line(status)).font(Typography.caption).foregroundStyle(Palette.sub).lineLimit(1)
            }
            Spacer(minLength: Space.s)
            VStack(alignment: .trailing, spacing: 4) {
                Text(Formats(t: t).listDate(Date(timeIntervalSince1970: model.projects.lastChange(project))))
                    .font(.system(size: 13)).foregroundStyle(Palette.sub)
                if let status, status.changed > 0 {
                    Text(t("projects.changes", ["count": status.changed])).font(.system(size: 12.5, weight: .semibold)).foregroundStyle(Palette.active)
                }
            }
            .padding(.trailing, Space.l)
        }
        .frame(height: 60)
        .rowBackground(selected: selected)
        .help(project.path)
        .contextMenu {
            Button(t("projects.open")) { model.projects.open(project) }.disabled(!project.available)
            Button(t("action.reveal")) { SystemServices.reveal([project.path]) }.disabled(!project.available)
            Divider()
            Button(t("projects.settings")) { model.modal = .projectSettings(project) }
        }
    }

    private func line(_ status: ProjectStatus?) -> String {
        if !project.available { return t("projects.missing.title") }
        let version = status.map { $0.nextNumber - 1 } ?? project.versions
        let first = version > 0 ? t("projects.version", ["number": version]) : t("projects.no_versions")
        guard let status else { return first }
        return first + " · " + t("files.count", ["count": status.files.filter { $0.state != .deleted }.count])
    }
}

/// The selected project: its main document, the last comment, facts.
struct ProjectInspector: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project

    var body: some View {
        let projects = model.projects
        let status = projects.statuses[project.id]
        let f = Formats(t: t)
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: Space.s) {
                Text(project.name).font(Typography.inspectorTitle).foregroundStyle(Palette.ink).lineLimit(2)
                FolderPath(path: (project.path as NSString).deletingLastPathComponent)
            }
            .padding(.top, Space.xl + Space.xs)
            Group {
                if let entry = projects.mainEntry(of: project) {
                    DocumentPreview(entry: entry, size: .inspector)
                } else {
                    DocumentOutline(kind: "assembly", size: 120)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity).padding(.vertical, Space.l)
            if let latest = projects.latest[project.id] {
                HStack(spacing: Space.s) {
                    Image(systemName: "text.bubble").foregroundStyle(Palette.sub)
                    Text(projects.title(of: latest)).foregroundStyle(Palette.ink).lineLimit(1)
                    Text("· " + f.listDate(latest.date)).foregroundStyle(Palette.sub).fixedSize()
                }
                .font(Typography.body).padding(.bottom, Space.l)
            }
            Hairline()
            HStack(alignment: .top, spacing: Space.xxl) {
                Fact(title: t("projects.fact.files"), value: status.map { "\($0.files.filter { $0.state != .deleted }.count)" } ?? "—")
                Fact(title: t("projects.fact.versions"), value: "\(project.versions)")
                Fact(title: t("inspector.modified"), value: f.longDate(Date(timeIntervalSince1970: projects.lastChange(project))))
                Fact(title: t("projects.history"), value: f.bytes(projects.historySizes[project.id]))
                Spacer(minLength: 0)
            }
            .padding(.vertical, Space.l + 2)
            HStack {
                Button { SystemServices.reveal([project.path]) } label: { IconLabel(title: t("action.reveal"), systemImage: "folder") }
                    .buttonStyle(.port(.secondary, .large))
                Spacer()
                Button { projects.open(project) } label: { Text(t("projects.open")) }
                    .buttonStyle(.port(.strong, .large))
            }
            .padding(.top, Space.s).padding(.bottom, Space.xxl)
        }
        .padding(.horizontal, Space.xxl)
    }
}

/// "Documents / Projects": the last folders of a path.
struct FolderPath: View {
    let path: String

    var body: some View {
        HStack(spacing: Space.s) {
            Image(systemName: "folder").font(.system(size: 12))
            Text(path.split(separator: "/").suffix(3).joined(separator: " / ")).lineLimit(1).truncationMode(.head)
        }
        .font(.system(size: 13)).foregroundStyle(Palette.sub).help(path)
    }
}

struct MissingFolder: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let project: Project

    var body: some View {
        EmptyState(picture: {
            Image(systemName: "exclamationmark.triangle").font(.system(size: 40)).foregroundStyle(Palette.warning)
        }, title: t("projects.missing.title"), message: t("projects.missing.message", ["path": project.path])) {
            Button { model.projects.locate(project) } label: { IconLabel(title: t("projects.locate"), systemImage: "folder") }
                .buttonStyle(.port(.strong))
            Button(t("projects.recreate")) { model.projects.recreate(project) }.buttonStyle(.secondary)
                .disabled(project.lastVersion == nil)
            Button(t("projects.remove")) { model.modal = .removeProject(project) }.buttonStyle(.plainText)
        }
    }
}

struct EmptyProject: View {
    @Environment(Localizer.self) private var t
    let project: Project

    var body: some View {
        EmptyState(picture: { DocumentOutline(kind: "part", size: 96) }, title: t("projects.empty.title"), message: t("projects.empty.message")) {
            Button { SystemServices.reveal([project.path]) } label: { IconLabel(title: t("action.reveal"), systemImage: "folder") }
                .buttonStyle(.secondary)
        }
    }
}
