import AppKit
import PDFKit
import UniformTypeIdentifiers

/// SOLIDWORKS exports into the isolated session. macOS prints the original PDF at its sheet size.
@MainActor
final class DrawingPrint {
    private struct Result: Decodable {
        let error: String?
    }

    private var running = false

    func run(engine: Engine, savePDF: Bool) async throws {
        guard !running else { return }
        guard engine.liveSession != nil else { throw PrintError.noSession }
        running = true
        defer { running = false }

        let files = FileManager.default
        let requests = engine.tablesFolder.appendingPathComponent("requests", isDirectory: true)
        let jobs = engine.support.appendingPathComponent("print-jobs", isDirectory: true)
        let token = UUID().uuidString.lowercased()
        let stem = jobs.appendingPathComponent("cad-print-" + token)
        let pdf = stem.appendingPathExtension("pdf")
        let answer = stem.appendingPathExtension("job.json")
        let request = requests.appendingPathComponent(token).appendingPathExtension("request")
        try files.createDirectory(at: requests, withIntermediateDirectories: true)
        defer {
            for path in [request, answer, pdf] { try? files.removeItem(at: path) }
        }
        let action = savePDF ? "export-pdf" : "print"
        try Data("\(action) \(token)\n".utf8).write(to: request, options: .atomic)

        let deadline = ContinuousClock.now.advanced(by: .seconds(120))
        while !files.fileExists(atPath: answer.path) {
            guard engine.liveSession != nil else { throw PrintError.noSession }
            guard ContinuousClock.now < deadline else { throw PrintError.timeout }
            try await Task.sleep(for: .milliseconds(300))
        }
        let result = try JSONDecoder().decode(Result.self, from: Data(contentsOf: answer))
        if let message = result.error { throw PrintError.exportFailed(message) }
        guard let document = PDFDocument(url: pdf), let page = document.page(at: 0) else {
            throw PrintError.invalidPDF
        }

        NSApp.activate()
        if savePDF {
            let panel = NSSavePanel()
            panel.allowedContentTypes = [.pdf]
            panel.nameFieldStringValue = "SOLIDWORKS.pdf"
            if panel.runModal() == .OK, let url = panel.url {
                try Data(contentsOf: pdf).write(to: url, options: .atomic)
            }
        } else {
            let bounds = page.bounds(for: .mediaBox)
            let landscape = bounds.width > bounds.height
            let info = NSPrintInfo(dictionary: [:])
            info.paperSize = NSSize(width: min(bounds.width, bounds.height),
                                    height: max(bounds.width, bounds.height))
            info.orientation = landscape ? .landscape : .portrait
            info.scalingFactor = 1
            info.leftMargin = 0
            info.rightMargin = 0
            info.topMargin = 0
            info.bottomMargin = 0
            guard let operation = document.printOperation(for: info, scalingMode: .pageScaleNone, autoRotate: false) else {
                throw PrintError.invalidPDF
            }
            operation.showsPrintPanel = true
            operation.run()
        }
    }

    enum PrintError: Error {
        case noSession, timeout, invalidPDF, exportFailed(String)

        func message(russian: Bool) -> String {
            switch self {
            case .noSession: russian ? "Откройте чертёж в SOLIDWORKS." : "Open a drawing in SOLIDWORKS."
            case .timeout: russian ? "SOLIDWORKS не закончил экспорт PDF." : "SOLIDWORKS did not finish exporting PDF."
            case .invalidPDF: russian ? "Не удалось открыть PDF чертежа." : "The drawing PDF could not be opened."
            case .exportFailed(let message): message
            }
        }
    }
}
