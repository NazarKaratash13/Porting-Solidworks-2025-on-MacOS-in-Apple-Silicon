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
        var notice = ""
        var problems: [String] = []
        for drawing in drawings {
            let result = await Task.detached(priority: .userInitiated) {
                Result { try CoreAPI.saveDrawingPDF(drawing, to: output, fonts: fonts) }
            }.value
            switch result {
            case .success(let pdf):
                saved.append(pdf.path)
                let name = URL(fileURLWithPath: pdf.path).lastPathComponent
                if pdf.skipped > 0 {
                    problems.append(t("drawing.saved_incomplete", ["name": name]))
                } else {
                    notice = t("drawing.saved", ["name": name])
                }
            case .failure(let error):
                problems.append(drawing.lastPathComponent + ": " + t.error(error))
            }
        }
        // A notice in the window would stay behind Finder, which comes to the front with the results.
        if !problems.isEmpty { warn(about: problems) }
        if !saved.isEmpty { SystemServices.reveal(saved) }
        if problems.isEmpty, !notice.isEmpty { show(notice: notice) }
    }

    /// Waits for the person: an incomplete drawing must not go unnoticed.
    private func warn(about problems: [String]) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = problems[0]
        // Of many drawings only the first ones, so that the alert fits the screen.
        alert.informativeText = problems.dropFirst().prefix(10).joined(separator: "\n\n")
            + (problems.count > 11 ? "\n\n… +\(problems.count - 11)" : "")
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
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
            Task {
                await model.savePDFs(of: drawings)
                await quitAfterService(model)
            }
        }
    }
    private var queued: [URL] = []

    func register() {
        let services = Bundle.main.object(forInfoDictionaryKey: "NSServices") as? [[String: Any]]
        guard let port = services?.first?["NSPortName"] as? String else { return }
        NSRegisterServicesProvider(self, NSServiceProviderName(port))
        // Finder may keep an old list of services after an installation or update: have it read again, once a version.
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? ""
        let key = "servicesListedForVersion"
        guard UserDefaults.standard.string(forKey: key) != version else { return }
        NSUpdateDynamicServices()
        UserDefaults.standard.set(version, forKey: key)
    }

    /// The launcher was started only for the service: nobody asked for its window. It stays when it has something
    /// to ask or to do, or when the person has turned to it meanwhile.
    private func quitAfterService(_ model: AppModel) async {
        // The start of the launcher must not be cut off in the middle; Finder gets its request in the same time.
        for _ in 0..<100 where !model.hasStarted { try? await Task.sleep(for: .milliseconds(100)) }
        try? await Task.sleep(for: .seconds(1))
        guard model.hasStarted, model.modal == nil, !model.engineIsBusy, !NSApp.isActive else { return }
        NSApp.terminate(nil)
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
