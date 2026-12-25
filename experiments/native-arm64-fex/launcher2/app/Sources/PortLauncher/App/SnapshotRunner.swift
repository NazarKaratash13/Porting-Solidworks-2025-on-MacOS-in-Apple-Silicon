import AppKit
import PortKit
import SwiftUI

/// `--snapshot DIR`: walks through the screens and writes each window as PNG (light and dark), then quits.
/// Lets a developer or CI look at every screen without clicking and without screen-recording permission.
@MainActor
struct SnapshotRunner {
    let model: AppModel
    let folder: URL

    struct Shot {
        let name: String
        let prepare: @MainActor (AppModel) -> Void
    }

    static let shots: [Shot] = [
        Shot(name: "files") { $0.go(.files) },
        Shot(name: "files-grid") { $0.files.viewMode = .grid },
        Shot(name: "files-search-empty") { $0.files.viewMode = .list; $0.files.query = "zzzz" },
        Shot(name: "version-menu") { $0.files.query = ""; $0.versionMenuOpen = true },
        Shot(name: "large-preview") { $0.versionMenuOpen = false; $0.largePreview = true },
        Shot(name: "programs") { $0.largePreview = false; $0.go(.programs) },
        Shot(name: "integrations") { $0.go(.integrations) },
        Shot(name: "settings") { $0.go(.settings) },
        Shot(name: "log") { $0.go(.log) },
        Shot(name: "shortcuts") { $0.go(.shortcuts) },
        Shot(name: "loading") {
            $0.go(.files)
            $0.launches.showExample([LaunchStep(step: "environment", state: "ok"), LaunchStep(step: "start", state: "running")], elapsed: 18)
        },
        Shot(name: "loading-slow") { $0.launches.showExample([LaunchStep(step: "start", state: "running")], elapsed: 80) },
        Shot(name: "loading-ready") { $0.launches.showExample([LaunchStep(step: "ready", state: "ok")], state: .ready, elapsed: 34) },
        Shot(name: "loading-failed") {
            $0.launches.showExample([LaunchStep(step: "start", state: "error", code: "crashed")],
                                    state: .failed(code: "crashed", detail: nil), elapsed: 12)
        },
        Shot(name: "activity") { $0.launches.clearExample(); $0.go(.files); $0.modal = .activity(product: "solidworks") },
        Shot(name: "update") { $0.modal = nil; $0.updates.simulateAvailable() },
        Shot(name: "launch-without-file") { $0.modal = .launchWithoutFile },
        Shot(name: "report") { $0.modal = .report },
        Shot(name: "recovery") { $0.recovery.showExample() },
        Shot(name: "welcome") { m in
            m.modal = (try? CoreAPI.migrationPlan(defaults: SystemServices.legacyDefaults())).map { .welcome($0) }
        },
        Shot(name: "projects") { $0.modal = nil; $0.projects.showExample(); $0.go(.files) },
        Shot(name: "projects-missing") { $0.projects.selectionID = "c" },
        Shot(name: "project-files") { m in m.projects.open(m.projects.list[0], file: "Body.SLDPRT") },
        Shot(name: "project-history") { $0.projects.tab = .history; $0.projects.versionID = "v11" },
        Shot(name: "project-settings") { m in m.modal = .projectSettings(m.projects.list[0]) },
        Shot(name: "project-new") { $0.modal = .newProject(nil) },
        Shot(name: "project-restore") { m in
            m.modal = .restoreVersion(RestoreRequest(project: m.projects.list[0], version: m.projects.versions[6], paths: nil))
        },
        Shot(name: "project-open-files") { m in
            m.modal = .closeFiles(RestoreRequest(project: m.projects.list[0], version: m.projects.versions[6], paths: nil))
        },
        Shot(name: "end") { $0.modal = nil; $0.projects.close(); $0.projects.section = .recent },
    ]

    func run() async {
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try? await Task.sleep(for: .seconds(2.5))
        let only = ProcessInfo.processInfo.environment["PORT_SNAPSHOT_ONLY"].map { Set($0.split(separator: ",").map(String.init)) }
        let languages = ProcessInfo.processInfo.environment["PORT_SNAPSHOT_LANGS"]?.split(separator: ",").map(String.init) ?? [model.t.language]
        for language in languages {
            model.t.set(language)
            for appearance in ["dark", "light"] {
                NSApp.appearance = NSAppearance(named: appearance == "dark" ? .darkAqua : .aqua)
                for shot in Self.shots {
                    shot.prepare(model)
                    if shot.name == "end" || (only.map { !$0.contains(shot.name) } ?? false) { continue }
                    try? await Task.sleep(for: .seconds(shot.name == "files" ? 2.0 : 0.9))
                    capture("\(language)-\(appearance)-\(shot.name)")
                }
            }
        }
        NSApp.terminate(nil)
    }

    private func capture(_ name: String) {
        guard let window = NSApp.windows.first(where: { $0.isVisible && $0.identifier?.rawValue.contains("main") == true }) ?? NSApp.mainWindow,
              let view = window.contentView?.superview ?? window.contentView else { return }
        let bounds = view.bounds
        guard let rep = view.bitmapImageRepForCachingDisplay(in: bounds) else { return }
        view.cacheDisplay(in: bounds, to: rep)
        // Popovers are separate windows: draw them on top where they are.
        let image = NSImage(size: bounds.size)
        image.addRepresentation(rep)
        if let data = rep.representation(using: .png, properties: [:]) {
            try? data.write(to: folder.appendingPathComponent(name + ".png"))
        }
    }
}
