import Foundation
import Testing
@testable import PortKit

/// Serialized: the core keeps its folders in one global setting.
@Suite(.serialized) struct CoreBridgeTests {
    @Test func versionAndCatalog() throws {
        #expect(!Core.version.isEmpty)
        let catalog = try CoreAPI.catalog()
        #expect(catalog.products.contains { $0.id == "solidworks" })
        let sw = try #require(catalog.products.first { $0.id == "solidworks" })
        #expect(sw.kind(ofExtension: "SLDASM") == "assembly")
    }

    @Test func errorsComeBackTyped() {
        #expect(throws: CoreFailure.self) { try Core.call("no.such.method", as: Bool.self) }
    }

    @Test func plurals() {
        #expect(CoreAPI.format("ru", "files.count", ["count": 3]) == "3 файла")
        #expect(CoreAPI.format("en", "files.count", ["count": 1]) == "1 file")
        #expect(CoreAPI.matchLanguage(["fi-FI"]) == "fi" || CoreAPI.matchLanguage(["fi-FI"]) == "en")
    }

    @Test func startProgress() {
        // As launch.py writes it (tests/test_launcher_runtime.py).
        let loading = CoreAPI.launchSteps("""
        {"ts": 1.5, "step": "session", "state": "started"}
        {"ts": 1.5, "step": "environment", "state": "running"}
        {"ts": 5.5, "step": "environment", "state": "ok"}
        {"ts": 5.5, "step": "start", "state": "running"}
        {"ts": 30, "st
        """)
        #expect(loading.map(\.step) == ["environment", "start"])
        #expect(loading.map(\.ts) == [1.5, 5.5])
        // The splash screen is a window too: it does not mean that SOLIDWORKS is ready.
        #expect(!StartProgress.isReady(loading, hasWindow: true))
        #expect(StartProgress.isReady(loading + [LaunchStep(step: "ready", state: "ok")], hasWindow: false))
        let unwatched = loading + [LaunchStep(step: "ready", state: "skipped")]
        #expect(StartProgress.isReady(unwatched, hasWindow: true) && !StartProgress.isReady(unwatched, hasWindow: false))
        #expect(StartProgress.isReady([], hasWindow: true) && !StartProgress.isReady([], hasWindow: false))
    }

    @Test func usualStartTime() {
        #expect(StartProgress.usual([]) == nil)
        #expect(StartProgress.usual([33, 95, 34]) == 34)
        #expect(!StartProgress.isSlow(60, usual: 34) && StartProgress.isSlow(68, usual: 34))
        #expect(!StartProgress.isSlow(69, usual: nil) && StartProgress.isSlow(70, usual: nil))
    }

    @Test func settingsRoundTrip() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("portkit-\(UUID())")
        try CoreAPI.configure(.init(data: dir.appendingPathComponent("data"), legacy: nil,
                                    logs: dir.appendingPathComponent("logs"), preview: true, home: nil))
        var s = try CoreAPI.updateSettings(["launcher": ["language": "de"]])
        #expect(s.launcher.language == "de")
        s = try CoreAPI.loadSettings()
        #expect(s.launcher.checkUpdates)
        try? FileManager.default.removeItem(at: dir)
    }

    /// A crash as the launcher sees it: SOLIDWORKS has left a file, the launcher copies, offers and restores it.
    @Test func recoveryAfterACrash() throws {
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent("portkit-\(UUID())")
        defer { try? fm.removeItem(at: dir) }
        let legacy = dir.appendingPathComponent("legacy")
        let prefix = dir.appendingPathComponent("prefix")
        let left = prefix.appendingPathComponent("drive_c/users/me/AppData/Local/Temp/SWBackupDirectory/swxauto")
        let documents = dir.appendingPathComponent("documents")
        for folder in [legacy, left, documents] { try fm.createDirectory(at: folder, withIntermediateDirectories: true) }
        try JSONSerialization.data(withJSONObject: ["prefix": prefix.path]).write(to: legacy.appendingPathComponent("config.json"))
        let file = left.appendingPathComponent("Авто-восстановление Выкл Propeller.SLDPRT.swar")
        try Data("geometry".utf8).write(to: file)
        try fm.setAttributes([.modificationDate: Date(timeIntervalSinceNow: -60)], ofItemAtPath: file.path)
        try CoreAPI.configure(.init(data: dir.appendingPathComponent("data"), legacy: legacy,
                                    logs: dir.appendingPathComponent("logs"), preview: true, home: nil))

        #expect(try CoreAPI.solidworksRunning() == false)
        let copied = try CoreAPI.snapshotAutorecover()
        #expect(copied.saved.count == 1 && copied.busy == 0 && copied.failed.isEmpty)
        let document = try #require(try CoreAPI.recoveryDocuments().first)
        #expect(document.document == "Propeller.SLDPRT" && document.leftOpen && document.copies.count == 1)
        let copy = try #require(document.copies.first)
        let path = try CoreAPI.restoreCopy(copy.path, document: document.document, to: documents.path, name: "Винт")
        #expect(path.hasSuffix("/Винт.SLDPRT"))
        #expect(try Data(contentsOf: URL(fileURLWithPath: path)) == Data("geometry".utf8))
        CoreAPI.dismissRecovery(document.offerIDs)
        #expect(try CoreAPI.recoveryDocuments().map(\.leftOpen) == [false])
        #expect(throws: CoreFailure.self) {
            try CoreAPI.restoreCopy(copy.path, document: document.document, to: left.path, name: nil)
        }
    }
}
