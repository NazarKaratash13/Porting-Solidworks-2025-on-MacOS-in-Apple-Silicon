import Foundation
import Testing
@testable import PortKit

// The folders of the core are one setting for the whole process, so these tests run one after another.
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

    /// The Swift types against what the core really answers.
    @Test func projectRoundTrip() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("portkit-\(UUID())")
        defer { try? FileManager.default.removeItem(at: dir) }
        try CoreAPI.configure(.init(data: dir.appendingPathComponent("data"), legacy: nil,
                                    logs: dir.appendingPathComponent("logs"), preview: true, home: nil))
        let folder = dir.appendingPathComponent("Actuator")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let body = folder.appendingPathComponent("Body.SLDPRT")
        try Data("one".utf8).write(to: body)
        // An automatic version waits until a file has been still for a few seconds.
        try FileManager.default.setAttributes([.modificationDate: Date(timeIntervalSinceNow: -60)], ofItemAtPath: body.path)
        #expect(try CoreAPI.inspectProjectFolder(folder.path).documents == 1)

        let project = try CoreAPI.createProject(path: folder.path, name: "Actuator", comment: "Start", author: "Me")
        #expect(try CoreAPI.projects().map(\.id) == [project.id])
        #expect(try CoreAPI.projectStatus(project.id).changed == 0)
        #expect(try CoreAPI.autosaveProject(project.id, author: "Me") == false)

        try Data("two, longer".utf8).write(to: body)
        #expect(try CoreAPI.projectStatus(project.id).files.first?.state == .modified)
        let second = try CoreAPI.saveVersion(project.id, comment: "Longer", author: "Me")
        #expect(second.number == 2)
        let first = try #require(try CoreAPI.versions(project.id).last)
        let noted = try CoreAPI.change(.addNote("Too short"), of: first.id, in: project.id, author: "Me")
        #expect(noted.notes.map(\.text) == ["Too short"])
        #expect(try CoreAPI.versionFiles(project.id, version: first.id, againstNow: true).first?.state == .modified)

        let back = try CoreAPI.restoreVersion(first.id, of: project.id, paths: nil, author: "Me")
        #expect(back.kind == .restored && back.fromNumber == 1)
        #expect(try Data(contentsOf: body) == Data("one".utf8))
        #expect(try CoreAPI.updateProject(project.id, keepDays: 0).keepDays == nil)
        #expect(try CoreAPI.historySize(project.id) > 0)
        try CoreAPI.removeProject(project.id, forget: true)
        #expect(try CoreAPI.projects().isEmpty)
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
