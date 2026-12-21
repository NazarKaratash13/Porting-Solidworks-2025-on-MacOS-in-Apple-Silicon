import Foundation
import Testing
@testable import PortKit

@Suite struct CoreBridgeTests {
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
}
