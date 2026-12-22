import AppKit
import PortKit
import UniformTypeIdentifiers

/// Drawings as PDF without starting SOLIDWORKS: from the list of documents and from Finder's right click.
extension AppModel {
    /// The fonts of the installed program, for the text of a drawing.
    private var drawingFonts: [URL] {
        guard let prefix = defaultProgram(of: "solidworks")?.prefix else { return [] }
        return [URL(fileURLWithPath: prefix).appendingPathComponent("drive_c/windows/Fonts", isDirectory: true)]
    }

    /// Asks where to save; beside the drawing by default.
    func savePDF(of entry: RecentEntry) {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.pdf]
        panel.directoryURL = entry.url.deletingLastPathComponent()
        panel.nameFieldStringValue = entry.url.deletingPathExtension().lastPathComponent + ".pdf"
        guard panel.runModal() == .OK, let output = panel.url else { return }
        Task { await savePDFs(of: [entry.url], to: output) }
    }

    /// Without `output` each PDF goes beside its drawing. Shows the results in Finder.
    func savePDFs(of drawings: [URL], to output: URL? = nil) async {
        if programList.programs.isEmpty { reloadPrograms() }
        let fonts = drawingFonts
        var saved: [String] = []
        var message = ""
        var incomplete = false
        for drawing in drawings {
            let result = await Task.detached(priority: .userInitiated) {
                Result { try CoreAPI.saveDrawingPDF(drawing, to: output, fonts: fonts) }
            }.value
            switch result {
            case .success(let pdf):
                saved.append(pdf.path)
                let name = URL(fileURLWithPath: pdf.path).lastPathComponent
                // Of several drawings the notice names the one that needs a look.
                if pdf.skipped > 0 {
                    incomplete = true
                    message = t("drawing.saved_incomplete", ["name": name])
                } else if !incomplete {
                    message = t("drawing.saved", ["name": name])
                }
            case .failure(let error):
                incomplete = true
                message = drawing.lastPathComponent + ": " + t.error(error)
            }
        }
        if !saved.isEmpty { SystemServices.reveal(saved) }
        if !message.isEmpty { show(notice: message) }
    }
}

/// "Save Drawing as PDF" in Finder's right click: a macOS service that Info.plist declares (launcher/build-app.py).
/// macOS starts the launcher when it is not running.
@MainActor
final class DrawingService: NSObject {
    var model: AppModel? {
        didSet {
            guard let model, !queued.isEmpty else { return }
            let drawings = queued
            queued = []
            Task { await model.savePDFs(of: drawings) }
        }
    }
    private var queued: [URL] = []

    func register() {
        let services = Bundle.main.object(forInfoDictionaryKey: "NSServices") as? [[String: Any]]
        guard let port = services?.first?["NSPortName"] as? String else { return }
        NSRegisterServicesProvider(self, NSServiceProviderName(port))
    }

    /// The selector is the service's NSMessage.
    @objc func saveDrawingPDF(_ pasteboard: NSPasteboard, userData: String, error: AutoreleasingUnsafeMutablePointer<NSString>) {
        let files = pasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] ?? []
        let drawings = files.filter { $0.pathExtension.lowercased() == "slddrw" }
        guard !drawings.isEmpty else { return }
        // Finder waits for the answer: the work goes on after it.
        if let model { Task { await model.savePDFs(of: drawings) } } else { queued += drawings }
    }
}
