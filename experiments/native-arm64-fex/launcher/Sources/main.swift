import AppKit
import Combine
import SwiftUI
import UniformTypeIdentifiers

private let menuTitles: [UILanguage: (about: String, open: String, hide: String, quit: String, window: String, file: String)] = [
    .english: ("About SOLIDWORKS 2025", "Open…", "Hide", "Quit", "Window", "File"),
    .russian: ("О SOLIDWORKS 2025", "Открыть…", "Скрыть", "Завершить", "Окно", "Файл"),
    .ukrainian: ("Про SOLIDWORKS 2025", "Відкрити…", "Сховати", "Завершити", "Вікно", "Файл"),
    .chinese: ("关于 SOLIDWORKS 2025", "打开…", "隐藏", "退出", "窗口", "文件"),
    .german: ("Über SOLIDWORKS 2025", "Öffnen …", "Ausblenden", "Beenden", "Fenster", "Ablage"),
    .french: ("À propos de SOLIDWORKS 2025", "Ouvrir…", "Masquer", "Quitter", "Fenêtre", "Fichier"),
    .spanish: ("Acerca de SOLIDWORKS 2025", "Abrir…", "Ocultar", "Salir", "Ventana", "Archivo"),
    .japanese: ("SOLIDWORKS 2025 について", "開く…", "隠す", "終了", "ウインドウ", "ファイル"),
    .portuguese: ("Sobre o SOLIDWORKS 2025", "Abrir…", "Ocultar", "Encerrar", "Janela", "Arquivo"),
]

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let engine = Engine()
    var window: NSWindow!
    private var pending: [URL] = []
    private var launched = false
    private var observation: Any?

    func applicationWillFinishLaunching(_ notification: Notification) {
        buildMenu()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        window = NSWindow(contentRect: NSRect(origin: .zero, size: LauncherView.size),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isMovableByWindowBackground = true
        window.title = "SOLIDWORKS 2025"
        window.delegate = self
        window.contentView = NSHostingView(rootView: LauncherView(engine: engine, ansys: engine.ansys) { [weak self] in self?.openDocument(nil) })
        window.contentMinSize = LauncherView.smallest
        window.center()
        window.setFrameAutosaveName("Launcher pages")  // the earlier launcher's window had one size

        engine.onRunning = { [weak self] in
            self?.window.orderOut(nil)
            NSApp.setActivationPolicy(.accessory)
        }
        engine.onEnded = { [weak self] success in
            NSApp.setActivationPolicy(.regular)
            if !success {
                self?.window.makeKeyAndOrderFront(nil)
                NSApp.activate()
            }
        }
        // Menu titles follow the launcher language.
        observation = engine.$languageChoice.dropFirst().sink { [weak self] _ in
            DispatchQueue.main.async { self?.buildMenu() }
        }
        // A session left by an earlier launcher keeps running: show it rather than start another.
        engine.resumeSession()
        Task { await engine.manager.recover() }
        if !CommandLine.arguments.contains("--no-finder-registration") {
            engine.configureFinderOnFirstRun()
        }
        launched = true
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
        if !pending.isEmpty {
            engine.open(pending)
            pending.removeAll()
        } else if CommandLine.arguments.contains("--launch"), engine.state == .ready {
            // open -a "SOLIDWORKS 2025" --args --launch (automation, the MCP server): start at once.
            engine.launch()
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        if launched {
            engine.open(urls)
        } else {
            pending += urls
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
        return false
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        !engine.isBusy && !engine.blocked && !engine.ansys.busy
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard engine.manager.work != nil || engine.ansys.busy else { return .terminateNow }
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        engine.alert = engine.t(.problemWorking)
        return .terminateCancel
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        engine.refreshLists()
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if engine.isBusy || engine.blocked || engine.ansys.busy {
            // The session continues; the launcher stays for documents opened in Finder.
            window.orderOut(nil)
            if engine.isBusy { NSApp.setActivationPolicy(.accessory) }
            return false
        }
        return true
    }

    @objc func openDocument(_ sender: Any?) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.allowedContentTypes = documentExtensions.compactMap { UTType(filenameExtension: $0) }
        if panel.runModal() == .OK { engine.open(panel.urls) }
    }

    @objc func showAbout(_ sender: Any?) {
        NSApp.orderFrontStandardAboutPanel(options: [
            .applicationName: "SOLIDWORKS 2025 for Apple Silicon",
            .credits: NSAttributedString(string: "Independent compatibility launcher. SOLIDWORKS is a trademark of Dassault Systèmes; install and license it separately."),
        ])
    }

    private func buildMenu() {
        let titles = menuTitles[engine.language] ?? menuTitles[.english]!
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: titles.about, action: #selector(showAbout(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: titles.hide, action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: titles.quit, action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)
        let fileItem = NSMenuItem()
        let fileMenu = NSMenu(title: titles.file)
        fileMenu.addItem(withTitle: titles.open, action: #selector(openDocument(_:)), keyEquivalent: "o")
        fileItem.submenu = fileMenu
        main.addItem(fileItem)
        // Let the active text editor validate and perform the standard shortcuts.
        let editItem = NSMenuItem()
        let edit = NSMenu(title: engine.t(.editMenu))
        edit.addItem(withTitle: engine.t(.editCut), action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: engine.t(.editCopy), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: engine.t(.editPaste), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(.separator())
        edit.addItem(withTitle: engine.t(.editSelectAll), action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)
        let windowItem = NSMenuItem()
        let windowMenu = NSMenu(title: titles.window)
        windowMenu.addItem(withTitle: "SOLIDWORKS 2025", action: #selector(NSWindow.makeKeyAndOrderFront(_:)), keyEquivalent: "")
        windowItem.submenu = windowMenu
        main.addItem(windowItem)
        NSApp.mainMenu = main
        NSApp.windowsMenu = windowMenu
    }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    let delegate = AppDelegate()
    app.delegate = delegate
    app.setActivationPolicy(.regular)
    withExtendedLifetime(delegate) { app.run() }
}
