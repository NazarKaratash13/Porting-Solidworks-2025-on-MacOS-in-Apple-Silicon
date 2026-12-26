import AppKit
import Foundation
import PortKit
import Testing
@testable import PortLauncher

// CoreAPI.configure is process-global. This isolated integration is run in its own filtered
// process by quality.yml; ordinary CoreBridgeTests may safely configure different temp roots.
@Suite(.enabled(if: ProcessInfo.processInfo.environment["PORT_TEST_FINDER_ENTRY"] == "1"))
@MainActor struct FinderEntryTests {
    @Test func coldAndWarmFinderEventsBypassFilteredRecents() async throws {
        let app = NSApplication.shared
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("finder-entry-" + UUID().uuidString)
        let legacy = root.appendingPathComponent("legacy")
        try FileManager.default.createDirectory(at: legacy, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let config: [String: Any] = ["prefix": legacy.path, "year": 2025, "version": "33.5"]
        try JSONSerialization.data(withJSONObject: config).write(to: legacy.appendingPathComponent("config.json"))
        let env = AppEnvironment(isPreview: true, bundleID: "test.finder", appVersion: "test", build: "test", coreVersion: Core.version,
            dataFolder: root.appendingPathComponent("data"), legacyFolder: legacy, logsFolder: root.appendingPathComponent("logs"),
            home: root, updateFeeds: [], updateKeys: [], updateProduct: "test", repository: nil, reportDSN: nil, legacyApp: nil,
            snapshotFolder: nil, arguments: ["--simulate"])
        let model = AppModel(env: env)
        // No migration from real NSUserDefaults; no updates or live SOLIDWORKS. Only temp roots.
        model.update(["launcher": ["migrated_from": "none", "check_updates": false]])
        let delegate = AppDelegate()
        let part = root.appendingPathComponent("Деталь с пробелами.SLDPRT")
        let asm = root.appendingPathComponent("Сборка.SLDASM")
        let drawing = root.appendingPathComponent("drawing.SLDDRW")
        let visible = root.appendingPathComponent("OnlyVisible.SLDPRT")
        for url in [part, asm, drawing, visible] { try Data().write(to: url) }
        CoreAPI.recordRecent([visible.path])
        model.files.query = "OnlyVisible"

        delegate.application(app, open: [part, asm])  // before SwiftUI attached its model
        delegate.model = model
        delegate.application(app, open: [drawing])   // model attached; bootstrap hasn't run
        #expect(model.installerRun == 0)
        #expect(model.launches.sessions.isEmpty)
        await model.bootstrap()
        #expect(model.launches.sessions.compactMap(\.document) == [part, asm, drawing])
        #expect(model.files.selection?.name == "OnlyVisible")
        #expect(model.installerRun == 0)

        let warm = root.appendingPathComponent("warm.PRTDOT")
        try Data().write(to: warm)
        delegate.application(app, open: [warm, warm])
        #expect(model.launches.sessions.compactMap(\.document) == [part, asm, drawing, warm])
        let unknown = root.appendingPathComponent("notes.txt")
        try Data().write(to: unknown)
        delegate.application(app, open: [unknown])
        #expect(model.installerRun == 0)
        let iso = root.appendingPathComponent("kit.ISO")
        delegate.application(app, open: [iso])
        #expect(model.installerRun == 1)
        #expect(model.installerKit == iso)
        let setup = root.appendingPathComponent("setup.exe")
        delegate.application(app, open: [setup])
        #expect(model.installerRun == 2)
        #expect(model.installerKit == setup)
        await model.bootstrap() // reattaching a view must not replay old events
        #expect(model.launches.sessions.count == 4)
        for session in model.launches.sessions { model.launches.stop(session) }
    }
}
