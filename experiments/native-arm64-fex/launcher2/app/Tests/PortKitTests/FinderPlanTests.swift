import Foundation
import Testing
@testable import PortKit

@Suite struct FinderPlanTests {
    @Test func separatesColdEventsAndDrainsOnlyOnce() {
        let part = URL(fileURLWithPath: "/tmp/A.sldprt")
        let kit = URL(fileURLWithPath: "/tmp/kit.iso")
        var inbox = FinderOpenInbox()
        #expect(inbox.receive([]) == nil)
        #expect(inbox.receive([kit]) == nil)
        #expect(inbox.receive([part]) == nil)
        #expect(inbox.becomeReady() == [[kit], [part]])
        #expect(inbox.becomeReady().isEmpty)
        #expect(inbox.receive([part]) == [part])
    }

    @Test func exactOrderedLocalURLsAndDocumentPrecedence() throws {
        let part = URL(fileURLWithPath: "/tmp/A B.SLDPRT")
        let asm = URL(fileURLWithPath: "/tmp/B.sLdAsM")
        let dir = URL(fileURLWithPath: "/tmp/kit", isDirectory: true)
        let web = try #require(URL(string: "https://example.invalid/B.sldasm"))
        let product: (String) -> String? = { ["sldprt", "sldasm"].contains($0) ? "solidworks" : nil }
        let plan = FinderOpenPlan([dir, part, web, asm, part], product: product)
        #expect(plan.documents.map(\.url) == [part, asm])
        #expect(plan.documents.map(\.product) == ["solidworks", "solidworks"])
        #expect(plan.kit == nil)
        #expect(FinderOpenPlan([dir], product: product).kit == dir)
        #expect(FinderOpenPlan([web], product: product).kit == nil)
        #expect(FinderOpenPlan([part], product: { _ in nil }).kit == nil)
    }

    @Test func kitBySetupProgramOnly() {
        let setup = URL(fileURLWithPath: "/tmp/kit/Setup.EXE")
        #expect(FinderOpenPlan([setup], product: { _ in nil }).kit == setup)
        #expect(FinderOpenPlan([URL(fileURLWithPath: "/tmp/kit/other.exe")], product: { _ in nil }).kit == nil)
    }

    @Test func linkAndItsTargetAreOneDocument() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("finder-plan-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let part = folder.appendingPathComponent("A.SLDPRT")
        let link = folder.appendingPathComponent("link.SLDPRT")
        try Data().write(to: part)
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: part)
        let plan = FinderOpenPlan([link, part], product: { _ in "solidworks" })
        #expect(plan.documents.map(\.url) == [part.resolvingSymlinksInPath()])
    }
}
