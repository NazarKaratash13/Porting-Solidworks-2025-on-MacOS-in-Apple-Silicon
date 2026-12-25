import AppKit
import PortKit
import SwiftUI

/// The main window: top bar, the current page, dialogs, notices; accepts dropped documents and kits.
struct MainWindow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @Environment(\.openWindow) private var openWindow
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var dropTargeted = false

    var body: some View {
        VStack(spacing: 0) {
            if !model.largePreview {
                TopBar()
                Hairline()
                if let session = model.launches.strip {
                    LaunchStrip(session: session)
                        .transition(reduceMotion ? .identity : .move(edge: .top).combined(with: .opacity))
                        .zIndex(-1)  // slides out from under the top bar
                }
            }
            ZStack {
                page
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                if model.largePreview, let entry = model.files.selection {
                    LargePreview(entry: entry).transition(.opacity)
                }
            }
        }
        .background(Palette.paper)
        .ignoresSafeArea(.container, edges: .top)
        .overlay { modalLayer }
        .overlay(alignment: .bottom) { noticeLayer }
        .overlay { if dropTargeted { dropHighlight } }
        .frame(minWidth: Metrics.windowMinimum.width, minHeight: Metrics.windowMinimum.height)
        .background(WindowConfigurator())
        .onDrop(of: [.fileURL], isTargeted: $dropTargeted) { providers in
            Task { @MainActor in
                var urls: [URL] = []
                for p in providers {
                    if let url = await p.droppedFileURL() { urls.append(url) }
                }
                if model.page == .files, model.projects.section == .projects, urls.count == 1, urls[0].hasDirectoryPath {
                    model.modal = .newProject(urls[0])
                } else {
                    model.open(urls: urls)
                }
            }
            return true
        }
        .onReceive(NotificationCenter.default.publisher(for: .openInstaller)) { _ in openWindow(id: "installer") }
        .task(id: model.env.snapshotFolder) {
            if let folder = model.env.snapshotFolder { await SnapshotRunner(model: model, folder: folder).run() }
        }
        .onChange(of: model.modal?.id) { _, id in if id == nil { model.recovery.dialogClosed() } }
        .animation(Motion.standard, value: model.largePreview)
        .animation(reduceMotion ? nil : Motion.standard, value: model.launches.strip?.id)
    }

    @ViewBuilder private var page: some View {
        switch model.page {
        case .files: FilesPage()
        case .programs: ProgramsPage()
        case .integrations: IntegrationsPage()
        case .settings: SettingsPage()
        case .log: LaunchLogPage()
        case .shortcuts: ShortcutsPage()
        }
    }

    @ViewBuilder private var modalLayer: some View {
        if let modal = model.modal {
            ZStack {
                Palette.scrim.ignoresSafeArea()
                    .onTapGesture { if model.projects.working == nil { model.modal = nil } }
                ModalView(modal: modal)
                    .transition(.scale(scale: 0.97).combined(with: .opacity))
            }
            .onExitCommand { if model.projects.working == nil { model.modal = nil } }
            .transition(.opacity)
        }
    }

    @ViewBuilder private var noticeLayer: some View {
        if let notice = model.notice {
            Text(notice)
                .font(Typography.label)
                .foregroundStyle(Palette.ink)
                .padding(.horizontal, Space.l)
                .padding(.vertical, Space.s + 2)
                .background(Palette.surface, in: Capsule())
                .overlay(Capsule().strokeBorder(Palette.line))
                .shadow(color: .black.opacity(0.18), radius: 12, y: 4)
                .padding(.bottom, Space.xl)
                .transition(.move(edge: .bottom).combined(with: .opacity))
        }
    }

    private var dropHighlight: some View {
        RoundedRectangle(cornerRadius: Radius.xl)
            .strokeBorder(Palette.active, style: StrokeStyle(lineWidth: 2.5, dash: [8, 5]))
            .padding(Space.s)
            .allowsHitTesting(false)
    }
}

/// Window details SwiftUI does not cover. An empty unified toolbar makes the title bar as tall as the top bar,
/// so macOS centers the traffic lights in it on every system version; the content runs underneath.
struct WindowConfigurator: NSViewRepresentable {
    var autosaveName = "PortLauncher.main"

    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        DispatchQueue.main.async {
            guard let window = view.window else { return }
            window.titlebarAppearsTransparent = true
            window.titleVisibility = .hidden
            window.styleMask.insert(.fullSizeContentView)
            if window.toolbar == nil {
                let toolbar = NSToolbar(identifier: "PortLauncher.toolbar")
                toolbar.allowsUserCustomization = false
                window.toolbar = toolbar
            }
            window.toolbarStyle = .unified
            window.isMovableByWindowBackground = false
            window.setFrameAutosaveName(autosaveName)
            window.tabbingMode = .disallowed
        }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {}
}

/// A transparent area that moves the window when dragged and zooms it on double click (the top bar).
struct WindowDragArea: NSViewRepresentable {
    final class DragView: NSView {
        override var mouseDownCanMoveWindow: Bool { true }
        override func mouseDown(with event: NSEvent) {
            if event.clickCount == 2 { window?.performZoom(nil) } else { window?.performDrag(with: event) }
        }
    }
    func makeNSView(context: Context) -> NSView { DragView() }
    func updateNSView(_ nsView: NSView, context: Context) {}
}
