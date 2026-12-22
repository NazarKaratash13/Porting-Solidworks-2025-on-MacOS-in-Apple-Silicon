import AppKit
import PortKit
import SwiftUI

@main
struct PortLauncherApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var model = AppModel(env: .current())

    var body: some Scene {
        Window("Launcher", id: "main") {
            MainWindow()
                .environment(model)
                .environment(model.t)
                .environment(\.locale, model.t.locale)
                .environment(\.layoutDirection, model.t.layoutDirection)
                .task {
                    delegate.model = model
                    await model.bootstrap()
                }
        }
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentMinSize)
        .defaultSize(Metrics.windowDefault)
        .commands { AppCommands(model: model) }

        Window("Installer", id: "installer") {
            installationContent
                .environment(model)
                .environment(model.t)
                .environment(\.locale, model.t.locale)
                .environment(\.layoutDirection, model.t.layoutDirection)
        }
        .windowStyle(.hiddenTitleBar)
        .windowResizability(.contentSize)
        .defaultSize(Metrics.installerSize)
    }
    @ViewBuilder
    private var installationContent: some View {
        #if PORT_BACKEND
        if let native = model.engine as? NativeEngine {
            if model.installerProduct == "ansys-student" {
                native.backend.ansysInstaller()
                    .onDisappear { model.reloadPrograms() }
            } else {
                native.backend.installer(trial: model.installerTrial, kit: model.installerKit) {
                    model.reloadPrograms()
                }
                .id("\(model.installerTrial)-\(model.installerRun)")
            }
        } else {
            InstallerWindow()
        }
        #else
        InstallerWindow()
        #endif
    }

}

/// Files opened from Finder or dropped on the Dock icon.
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    var model: AppModel? {
        didSet {
            drawingService.model = model
            guard let model, !queued.isEmpty else { return }
            model.open(urls: queued)
            queued = []
        }
    }
    private var queued: [URL] = []
    private let drawingService = DrawingService()

    func applicationDidFinishLaunching(_ notification: Notification) { drawingService.register() }

    func application(_ application: NSApplication, open urls: [URL]) {
        if let model { model.open(urls: urls) } else { queued += urls }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        #if PORT_BACKEND
        if let native = model?.engine as? NativeEngine { return !native.backend.isBusy }
        #endif
        return true
    }
}
