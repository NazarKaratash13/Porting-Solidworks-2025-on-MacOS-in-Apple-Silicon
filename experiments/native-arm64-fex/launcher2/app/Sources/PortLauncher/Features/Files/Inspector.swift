import PortKit
import SwiftUI

/// The selected document: name, folder, picture, facts and what can be done with it now.
struct Inspector: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry

    var body: some View {
        let f = Formats(t: t)
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: Space.s) {
                    Text(entry.name).font(Typography.inspectorTitle).foregroundStyle(Palette.ink)
                        .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: Space.s) {
                        Image(systemName: "folder").font(.system(size: 12))
                        Text(breadcrumb).lineLimit(1).truncationMode(.head)
                    }
                    .font(.system(size: 13)).foregroundStyle(Palette.sub)
                    .help(entry.parent)
                }
                Spacer()
                if entry.exists {
                    IconButton(systemImage: "arrow.up.left.and.arrow.down.right", help: t("files.enlarge") + " · " + t("key.space")) {
                        model.largePreview = true
                    }
                }
            }
            .padding(.top, Space.xl + Space.xs)

            ZStack(alignment: .bottomLeading) {
                Thumbnail(entry: entry, size: .inspector)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .padding(.vertical, Space.l)
                    .contentShape(Rectangle())
                    .onTapGesture(count: 2) { if entry.exists { model.largePreview = true } }
                if entry.kind != "drawing" && entry.exists { AxisTriad().padding(.bottom, Space.l) }
            }

            Hairline()
            HStack(alignment: .top, spacing: 0) {
                fact(t("inspector.type"), t("kind.\(entry.kind)")).frame(width: 154, alignment: .leading)
                fact(t("inspector.size"), f.bytes(entry.size)).frame(width: 100, alignment: .leading)
                fact(t("inspector.modified"), entry.modifiedDate.map(f.longDate) ?? "—")
                Spacer(minLength: 0)
            }
            .padding(.vertical, Space.l + 2)

            LaunchStatusBar(entry: entry)
                .frame(height: 42)
                .padding(.top, Space.l)
                .padding(.bottom, Space.xxl)
        }
        .padding(.horizontal, Space.xxl)
    }

    /// "Projects / Motor": the last two folders.
    private var breadcrumb: String {
        let parts = entry.parent.split(separator: "/").suffix(2)
        return parts.joined(separator: " / ")
    }

    private func fact(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: Space.s) {
            Text(title).font(.system(size: 13)).foregroundStyle(Palette.sub)
            Text(value).font(.system(size: 15, weight: .semibold)).foregroundStyle(Palette.ink).lineLimit(1)
        }
    }
}

/// The bottom of the inspector: open (with the version menu), progress, the result or a problem.
struct LaunchStatusBar: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry

    var body: some View {
        let session = model.launches.session(for: entry.path)
        HStack(spacing: Space.m) {
            if !entry.exists {
                problem(t("files.missing.title"), t("files.missing.message"))
                Spacer()
                Button(t("files.remove_from_list")) { model.forget(entry) }.buttonStyle(.secondary)
                Button(t("files.locate")) { model.relocate(entry) }.buttonStyle(.primary)
            } else if let session, session.state == .launching {
                Spinner()
                Text(t("launch.opening_in", ["version": session.program.versionLabel])).font(Typography.label).foregroundStyle(Palette.ink)
                Spacer()
                Button(t("action.stop")) { model.launches.stop(session) }.buttonStyle(.secondary)
            } else if let session, case .failed(let code, _) = session.state {
                problem(t.first(["launch.failed.\(code)", "launch.failed.generic"]),
                        t.first(["launch.failed.\(code).detail", "launch.failed.generic.detail"]))
                Spacer()
                Button(t("launch.open_log")) { model.go(.log) }.buttonStyle(.secondary)
                Button { model.launches.retry(session) } label: { IconLabel(title: t("action.retry"), systemImage: "arrow.clockwise") }
                    .buttonStyle(.primary)
            } else if let session, session.state == .ready {
                StatusLabel(text: t("launch.opened_in", ["version": session.program.versionLabel]), tone: .success)
                Spacer()
                Button(t("action.reveal")) { SystemServices.reveal([entry.path]) }.buttonStyle(.secondary)
                Button(t("launch.show_window")) { model.launches.bringToFront(session) }.buttonStyle(.primary)
            } else {
                Button { SystemServices.reveal([entry.path]) } label: { IconLabel(title: t("action.reveal"), systemImage: "folder") }
                    .buttonStyle(.secondary)
                    .help(t("action.reveal") + " · ⇧⌘R")
                Spacer(minLength: Space.s)
                OpenSplitButton(entry: entry)
            }
        }
    }

    private func problem(_ title: String, _ detail: String) -> some View {
        HStack(alignment: .top, spacing: Space.s + 2) {
            Image(systemName: "exclamationmark.triangle").foregroundStyle(Palette.warning).font(.system(size: 15, weight: .semibold))
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(Typography.bodyStrong).foregroundStyle(Palette.ink)
                Text(detail).font(Typography.small).foregroundStyle(Palette.sub).lineLimit(1)
            }
        }
    }
}

/// "Open in 2025 SP5 ⏎ | ⌄": opens with the default program; the arrow picks another version.
struct OpenSplitButton: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry

    var body: some View {
        let program = model.program(for: entry)
        HStack(spacing: 0) {
            Button { model.openSelected() } label: {
                HStack(spacing: Space.m) {
                    Text(program.map { t("files.open_in", ["version": $0.versionLabel]) } ?? t("files.no_program"))
                    Image(systemName: "return").font(.system(size: 12, weight: .semibold)).opacity(0.85)
                }
                .padding(.horizontal, Space.xl)
                .frame(minWidth: 200, maxHeight: .infinity)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(program == nil)
            .help(t("files.open_help"))
            Rectangle().fill(.white.opacity(0.35)).frame(width: 1, height: 22)
            Button { model.versionMenuOpen.toggle() } label: {
                Image(systemName: "chevron.down").font(.system(size: 12, weight: .bold))
                    .frame(width: 44).frame(maxHeight: .infinity).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help(t("files.choose_version"))
            .popover(isPresented: Binding(get: { model.versionMenuOpen }, set: { model.versionMenuOpen = $0 }), arrowEdge: .top) {
                VersionMenu(product: entry.product)
            }
        }
        .font(Typography.button)
        .foregroundStyle(.white)
        .frame(height: 42)
        .background(Palette.accent, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
        .fixedSize(horizontal: true, vertical: false)
    }
}

/// The versions that can open a document, with their state; and the way to manage programs.
struct VersionMenu: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let product: String

    var body: some View {
        VStack(alignment: .leading, spacing: Space.xs) {
            Text(t("version_menu.title", ["product": model.product(product)?.name ?? ""]))
                .font(.system(size: 12.5, weight: .medium)).foregroundStyle(Palette.sub)
                .padding(.horizontal, Space.m).padding(.top, Space.s).padding(.bottom, Space.xs)
            ForEach(model.programs(of: product)) { program in
                Button {
                    model.setDefault(program)
                    model.versionMenuOpen = false
                } label: {
                    HStack(spacing: Space.s) {
                        Image(systemName: "checkmark").opacity(program.isDefault ? 1 : 0).font(.system(size: 12, weight: .bold))
                        Text(program.versionLabel).font(.system(size: 14, weight: .semibold))
                        Spacer(minLength: Space.xl)
                        Text(t("program.status.\(program.status)")).font(.system(size: 12.5)).foregroundStyle(Palette.sub)
                    }
                    .padding(.horizontal, Space.m)
                    .frame(height: 38)
                    .contentShape(Rectangle())
                }
                .buttonStyle(MenuRowStyle())
            }
            Hairline().padding(.vertical, Space.xs)
            Button {
                model.versionMenuOpen = false
                model.go(.programs)
            } label: {
                HStack(spacing: Space.s) {
                    Image(systemName: "square.stack.3d.up").font(.system(size: 12))
                    Text(t("version_menu.manage")).font(.system(size: 13.5, weight: .medium))
                    Spacer()
                }
                .padding(.horizontal, Space.m).frame(height: 36).contentShape(Rectangle())
            }
            .buttonStyle(MenuRowStyle())
        }
        .padding(Space.s)
        .frame(width: 320)
        .foregroundStyle(Palette.ink)
    }
}

struct MenuRowStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        Row(configuration: configuration)
    }
    private struct Row: View {
        let configuration: Configuration
        @State private var hovering = false
        var body: some View {
            configuration.label
                .background(hovering || configuration.isPressed ? Palette.hover : .clear, in: RoundedRectangle(cornerRadius: Radius.s))
                .onHover { hovering = $0 }
        }
    }
}

/// The document over the whole window (Space or the enlarge button).
struct LargePreview: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry

    var body: some View {
        VStack(spacing: 0) {
            ZStack {
                WindowDragArea()
                HStack {
                    Color.clear.frame(width: Metrics.trafficLightsInset - Space.xl)
                    Button { model.largePreview = false } label: { IconLabel(title: t("files.back"), systemImage: "chevron.left") }
                        .buttonStyle(.port(.secondary, .small))
                    Spacer()
                    IconButton(systemImage: "arrow.down.right.and.arrow.up.left", help: t("files.collapse")) { model.largePreview = false }
                }
                .padding(.horizontal, Space.xl)
                Text(entry.name).font(.system(size: 15, weight: .semibold)).foregroundStyle(Palette.ink)
            }
            .frame(height: Metrics.topBarHeight)
            ZStack(alignment: .bottomLeading) {
                Thumbnail(entry: entry, size: .full)
                    .padding(Space.xxl)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                if entry.kind != "drawing" { AxisTriad().padding(Space.xxl) }
            }
            Hairline()
            HStack {
                Text(entry.parent.split(separator: "/").suffix(2).joined(separator: " / ")).foregroundStyle(Palette.sub)
                Spacer()
                Text("\(entry.ext.uppercased()) · \(Formats(t: t).bytes(entry.size))").foregroundStyle(Palette.sub)
                Spacer()
                if let program = model.program(for: entry) {
                    Button { model.largePreview = false; model.openSelected() } label: {
                        IconLabel(title: t("files.open_in", ["version": program.versionLabel]), systemImage: "return")
                    }
                    .buttonStyle(.primary)
                }
            }
            .font(.system(size: 13.5))
            .padding(.horizontal, Space.xxl)
            .frame(height: 72)
        }
        .background(Palette.panel)
        .onExitCommand { model.largePreview = false }
    }
}
