import AppKit

@MainActor
@main
final class NativeWorkbench: NSObject, NSApplicationDelegate {
    static let title = "SOLIDWORKS 2025 V3"
    private var workbench: Workbench?

    static func main() {
        if CommandLine.arguments.contains("--surface-check") { exit(SWRunSurfaceProbe()) }
        signal(SIGPIPE, SIG_IGN)
        let app = NSApplication.shared
        let delegate = NativeWorkbench()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let args = CommandLine.arguments
        func value(_ option: String) -> String? {
            args.firstIndex(of: option).flatMap { $0 + 1 < args.count ? args[$0 + 1] : nil }
        }
        do {
            guard let runtime = value("--runtime"), let prefix = value("--prefix"),
                  let probe = Bundle.main.url(forResource: "probe", withExtension: "exe") else {
                throw ProbeError("Launch this experimental wrapper with --runtime and --prefix for a running laboratory session.")
            }
            let controller = Workbench(config: try ProbeConfig(runtime: runtime, prefix: prefix, probe: probe))
            workbench = controller
            NSApp.mainMenu = menu(controller)
            controller.showWindow(nil)
            NSApp.activate()
        } catch {
            let alert = NSAlert()
            alert.messageText = Self.title
            alert.informativeText = error.localizedDescription
            alert.runModal()
            NSApp.terminate(nil)
        }
    }

    func applicationWillTerminate(_ notification: Notification) { workbench?.disconnect() }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    @objc private func showAbout() {
        NSApp.orderFrontStandardAboutPanel(options: [
            .applicationName: Self.title,
            .credits: NSAttributedString(string: "Unofficial experimental macOS wrapper for licensed SOLIDWORKS.")
        ])
    }

    // AppKit menu lifecycle and document/file actions adapted from the archived workbench.
    private func menu(_ controller: Workbench) -> NSMenu {
        let bar = NSMenu()
        let app = NSMenu(title: Self.title)
        let file = NSMenu(title: "File")
        let edit = NSMenu(title: "Edit")
        let model = NSMenu(title: "Model")
        let window = NSMenu(title: "Window")
        func action(_ title: String, _ selector: Selector, _ menu: NSMenu, _ key: String = "",
                    target: AnyObject? = nil) {
            menu.addItem(withTitle: title, action: selector, keyEquivalent: key).target = target
        }
        action("About " + Self.title, #selector(showAbout), app, target: self)
        app.addItem(.separator())
        action("Quit " + Self.title, #selector(NSApplication.terminate(_:)), app, "q")
        action("Open…", #selector(Workbench.openFile(_:)), file, "o", target: controller)
        action("Change Depth and Save Copy…", #selector(Workbench.changeDepth(_:)), file, target: controller)
        action("Close", #selector(NSWindow.performClose(_:)), file, "w")
        action("Cut", #selector(NSText.cut(_:)), edit, "x")
        action("Copy", #selector(NSText.copy(_:)), edit, "c")
        action("Paste", #selector(NSText.paste(_:)), edit, "v")
        action("Select All", #selector(NSText.selectAll(_:)), edit, "a")
        action("Rebuild", #selector(Workbench.rebuildPart(_:)), model, "b", target: controller)
        action("Minimize", #selector(NSWindow.performMiniaturize(_:)), window, "m")
        action("Zoom", #selector(NSWindow.performZoom(_:)), window)
        NSApp.windowsMenu = window
        for submenu in [app, file, edit, model, window] {
            let item = NSMenuItem()
            item.submenu = submenu
            bar.addItem(item)
        }
        return bar
    }
}
