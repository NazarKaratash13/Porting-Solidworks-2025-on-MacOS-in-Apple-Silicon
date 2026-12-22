import PortKit
import SwiftUI

/// The left column: title, search, list/gallery, type filter, sort, the documents, and "Choose file…".
struct FileBrowser: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @FocusState private var searchFocused: Bool
    @FocusState private var listFocused: Bool

    var body: some View {
        @Bindable var files = model.files
        VStack(spacing: 0) {
            header(files: files)
            filterBar(files: files)
            list
            Hairline()
            footer
        }
        .onReceive(NotificationCenter.default.publisher(for: .focusSearch)) { _ in searchFocused = true }
        .onAppear { listFocused = true }
    }

    private func header(files: FilesModel) -> some View {
        @Bindable var files = files
        return HStack(spacing: Space.m) {
            Text(files.query.isEmpty ? t("files.recent") : t("files.search_title"))
                .font(Typography.columnTitle).foregroundStyle(Palette.ink)
            Spacer(minLength: Space.s)
            HStack(spacing: Space.s) {
                Image(systemName: "magnifyingglass").foregroundStyle(Palette.sub).font(.system(size: 13))
                TextField(t("files.search_placeholder"), text: $files.query)
                    .textFieldStyle(.plain)
                    .font(.system(size: 14))
                    .focused($searchFocused)
                    .onKeyPress(.downArrow) { files.move(by: 1); return .handled }
                    .onKeyPress(.upArrow) { files.move(by: -1); return .handled }
                    .onSubmit { listFocused = true }
                    .onExitCommand { if files.query.isEmpty { listFocused = true } else { files.query = "" } }
                if !files.query.isEmpty {
                    Button { files.query = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(Palette.sub) }
                        .buttonStyle(.plain).help(t("files.search_clear"))
                }
            }
            .padding(.horizontal, Space.m - 2)
            .frame(width: 210, height: 34)
            .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Radius.m).strokeBorder(searchFocused ? Palette.active : .clear, lineWidth: 2))
            .help(t("files.find") + " · ⌘F")

            HStack(spacing: 0) {
                viewToggle(.list, "list.bullet", t("files.view_list"))
                viewToggle(.grid, "square.grid.2x2", t("files.view_grid"))
            }
            .padding(2)
            .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
        }
        .padding(.horizontal, Space.xl)
        .padding(.top, Space.xl)
        .padding(.bottom, Space.s)
    }

    private func viewToggle(_ mode: FilesModel.ViewMode, _ icon: String, _ help: String) -> some View {
        let on = model.files.viewMode == mode
        return Button {
            model.files.viewMode = mode
            model.update(["launcher": ["file_view": mode.rawValue]])
        } label: {
            Image(systemName: icon).font(.system(size: 13, weight: .medium))
                .foregroundStyle(on ? Palette.ink : Palette.sub)
                .frame(width: 33, height: 30)
                .background(on ? Palette.face : .clear, in: RoundedRectangle(cornerRadius: Radius.s, style: .continuous))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(help)
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private func filterBar(files: FilesModel) -> some View {
        HStack(spacing: Space.l + 2) {
            filterTab(nil, t("filter.all"))
            ForEach(files.kinds(products: model.products), id: \.self) { kind in
                filterTab(kind, t("filter.\(kind)"))
            }
            Spacer()
            Menu {
                Button { setSort(.modified) } label: { sortLabel(.modified) }
                Button { setSort(.name) } label: { sortLabel(.name) }
            } label: {
                HStack(spacing: Space.xs + 2) {
                    Image(systemName: "arrow.down").font(.system(size: 11, weight: .semibold))
                    Text(files.sort == .name ? t("sort.name") : t("sort.modified"))
                    Image(systemName: "chevron.down").font(.system(size: 9, weight: .bold))
                }
                .font(.system(size: 13.5, weight: .medium))
                .foregroundStyle(Palette.ink)
            }
            .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
        }
        .padding(.horizontal, Space.xl)
        .frame(height: 40)
    }

    private func setSort(_ sort: FilesModel.Sort) {
        model.files.sort = sort
        model.update(["launcher": ["file_sort": sort.rawValue]])
    }

    @ViewBuilder private func sortLabel(_ sort: FilesModel.Sort) -> some View {
        let title = sort == .name ? t("sort.name") : t("sort.modified")
        if model.files.sort == sort { Label(title, systemImage: "checkmark") } else { Text(title) }
    }

    private func filterTab(_ kind: String?, _ title: String) -> some View {
        let on = model.files.filter == kind
        return Button { model.files.filter = kind } label: {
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

    private var list: some View {
        let files = model.files
        let visible = files.visible
        let selected = files.selection?.id
        return ScrollViewReader { proxy in
            ScrollView {
                if files.viewMode == .list {
                    LazyVStack(spacing: 3) {
                        ForEach(visible) { entry in
                            FileRow(entry: entry, selected: entry.id == selected)
                                .id(entry.id)
                                .onTapGesture(count: 2) { files.select(entry.id); model.openSelected() }
                                .simultaneousGesture(TapGesture().onEnded { files.select(entry.id); listFocused = true })
                        }
                    }
                    .padding(.horizontal, Space.m)
                    .padding(.vertical, Space.xs)
                } else {
                    LazyVGrid(columns: Array(repeating: GridItem(.fixed(Metrics.fileTile.width), spacing: 7), count: 3), spacing: 7) {
                        ForEach(visible) { entry in
                            FileTile(entry: entry, selected: entry.id == selected)
                                .id(entry.id)
                                .onTapGesture(count: 2) { files.select(entry.id); model.openSelected() }
                                .simultaneousGesture(TapGesture().onEnded { files.select(entry.id); listFocused = true })
                        }
                    }
                    .padding(.horizontal, Space.l)
                    .padding(.vertical, Space.xs)
                }
            }
            .focusable()
            .focused($listFocused)
            .focusEffectDisabled()
            .onKeyPress(.downArrow) { files.move(by: files.viewMode == .grid ? 3 : 1); return .handled }
            .onKeyPress(.upArrow) { files.move(by: files.viewMode == .grid ? -3 : -1); return .handled }
            .onKeyPress(.rightArrow) { if files.viewMode == .grid { files.move(by: 1); return .handled }; return .ignored }
            .onKeyPress(.leftArrow) { if files.viewMode == .grid { files.move(by: -1); return .handled }; return .ignored }
            .onKeyPress(.return) { model.openSelected(); return .handled }
            .onKeyPress(.escape) {
                if model.versionMenuOpen { model.versionMenuOpen = false; return .handled }
                if !files.query.isEmpty || files.filter != nil { files.clearSearch(); return .handled }
                return .ignored
            }
            .onChange(of: selected) { _, id in
                if let id { withAnimation(Motion.quick) { proxy.scrollTo(id) } }
            }
            .accessibilityLabel(t("files.recent"))
        }
    }

    private var footer: some View {
        HStack(spacing: Space.m) {
            Button { model.chooseFile() } label: { IconLabel(title: t("files.choose"), systemImage: "folder") }
                .buttonStyle(.port(.secondary, .small))
            KeyCaps(keys: Shortcut.chooseFile.display)
            Spacer()
            Text(t("files.count", ["count": model.files.visible.count]))
                .font(.system(size: 13)).foregroundStyle(Palette.sub)
        }
        .padding(.horizontal, Space.xl)
        .frame(height: 56)
    }
}

struct FileRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry
    let selected: Bool
    @State private var hovering = false

    var body: some View {
        HStack(spacing: 0) {
            Thumbnail(entry: entry, size: .row)
                .frame(width: 45, height: 40)
                .padding(.horizontal, Space.l + 1)
            VStack(alignment: .leading, spacing: 4) {
                Text(entry.name)
                    .font(.system(size: 15, weight: selected ? .semibold : .medium))
                    .foregroundStyle(entry.exists ? Palette.ink : Palette.sub)
                    .lineLimit(1).truncationMode(.middle)
                HStack(spacing: Space.xs + 2) {
                    Text(entry.ext.uppercased())
                    Text("·")
                    Text(entry.folderName).lineLimit(1)
                    if !entry.exists { Image(systemName: "exclamationmark.triangle").foregroundStyle(Palette.warning) }
                }
                .font(Typography.caption).foregroundStyle(Palette.sub)
            }
            Spacer(minLength: Space.s)
            Text(Formats(t: t).listDate(entry.openedDate))
                .font(.system(size: 13)).foregroundStyle(Palette.sub)
                .padding(.trailing, Space.xl - 1)
        }
        .frame(height: Metrics.fileRowHeight)
        .background(selected ? Palette.selection : (hovering ? Palette.hover : .clear), in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
        .overlay(alignment: .leading) {
            if selected { RoundedRectangle(cornerRadius: 2).fill(Palette.active).frame(width: 3, height: 28) }
        }
        .contentShape(Rectangle())
        .onHover { hovering = $0 }
        .help("\(entry.name).\(entry.ext.uppercased()) · \(entry.parent)")
        .contextMenu { FileContextMenu(entry: entry) }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(selected ? [.isSelected, .isButton] : .isButton)
    }
}

struct FileTile: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry
    let selected: Bool
    @State private var hovering = false

    var body: some View {
        VStack(spacing: 0) {
            Thumbnail(entry: entry, size: .tile).frame(width: 125, height: 94).padding(.bottom, 7)
            Text(entry.name).font(.system(size: 13, weight: .medium)).foregroundStyle(Palette.ink)
                .lineLimit(1).truncationMode(.middle).frame(maxWidth: 153)
            Text("\(entry.ext.uppercased()) · \(Formats(t: t).listDate(entry.openedDate))")
                .font(.system(size: 12)).foregroundStyle(Palette.sub).padding(.top, 4)
        }
        .frame(width: Metrics.fileTile.width, height: Metrics.fileTile.height)
        .background(selected ? Palette.selection : (hovering ? Palette.hover : .clear), in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
        .overlay {
            if selected { RoundedRectangle(cornerRadius: Radius.m, style: .continuous).strokeBorder(Palette.active, lineWidth: 1.5) }
        }
        .contentShape(Rectangle())
        .onHover { hovering = $0 }
        .contextMenu { FileContextMenu(entry: entry) }
        .accessibilityElement(children: .combine)
    }
}

struct FileContextMenu: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry

    var body: some View {
        Button(t("action.open")) { model.files.select(entry.id); model.openSelected() }.disabled(!entry.exists)
        Button(t("action.reveal")) { SystemServices.reveal([entry.path]) }.disabled(!entry.exists)
        Button(t("action.copy_path")) {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(entry.path, forType: .string)
            model.show(notice: t("notice.copied"))
        }
        if entry.kind == "drawing" {
            Divider()
            Button(t("drawing.save_pdf")) { model.savePDF(of: entry) }.disabled(!entry.exists)
        }
        Divider()
        Button(t("files.remove_from_list")) { model.forget(entry) }
    }
}

/// The picture of a document from Quick Look, or its outline.
struct Thumbnail: View {
    @Environment(AppModel.self) private var model
    let entry: RecentEntry
    let size: ThumbnailStore.Size

    var body: some View {
        if let image = model.thumbnails.image(for: entry, size: size) {
            Image(nsImage: image).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
        } else {
            DocumentOutline(kind: entry.kind, size: size == .row ? 34 : (size == .tile ? 60 : 120))
                .opacity(entry.exists ? 1 : 0.5)
        }
    }
}
