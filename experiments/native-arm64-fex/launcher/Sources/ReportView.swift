import ScreenCaptureKit
import SwiftUI
import UniformTypeIdentifiers

/// A picture of one window, chosen in the picker of macOS. The launcher needs no permission to record the screen.
@MainActor
final class WindowCapture: NSObject, SCContentSharingPickerObserver {
    private var finish: ((Result<CGImage?, Error>) -> Void)?

    func capture(_ finish: @escaping (Result<CGImage?, Error>) -> Void) {
        end()
        self.finish = finish
        let picker = SCContentSharingPicker.shared
        var options = SCContentSharingPickerConfiguration()
        options.allowedPickerModes = [.singleWindow, .singleDisplay]
        picker.defaultConfiguration = options
        picker.add(self)
        picker.isActive = true
        picker.present()
    }

    private func end() {
        finish = nil
        SCContentSharingPicker.shared.remove(self)
        SCContentSharingPicker.shared.isActive = false
    }

    private func done(_ result: Result<CGImage?, Error>) {
        let finish = finish
        end()
        finish?(result)
    }

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didUpdateWith filter: SCContentFilter, for stream: SCStream?) {
        let options = SCStreamConfiguration()
        options.width = Int(filter.contentRect.width * CGFloat(filter.pointPixelScale))
        options.height = Int(filter.contentRect.height * CGFloat(filter.pointPixelScale))
        options.showsCursor = false
        SCScreenshotManager.captureImage(contentFilter: filter, configuration: options) { image, error in
            let result: Result<CGImage?, Error> = image.map { .success($0) } ?? .failure(error ?? CocoaError(.featureUnsupported))
            Task { @MainActor in self.done(result) }
        }
    }

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didCancelFor stream: SCStream?) {
        Task { @MainActor in self.done(.success(nil)) }
    }

    nonisolated func contentSharingPickerStartDidFailWithError(_ error: Error) {
        Task { @MainActor in self.done(.failure(error)) }
    }
}

struct ReportView: View {
    @ObservedObject var engine: Engine
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var picture: NSImage?
    @State private var log: String?
    @State private var withLog = true
    @State private var archive: URL?
    @State private var problem: String?
    @State private var capture = WindowCapture()

    private var facts: [String] {
        LauncherReport.facts(version: Engine.version, os: ProcessInfo.processInfo.operatingSystemVersion,
                             product: engine.productName + (engine.loadConfig()?["version"] as? String).map { " (\($0))" }.orEmpty,
                             exitStatus: engine.lastExitStatus)
            + ["Graphics: \(engine.graphics.rawValue)\(engine.smoothView ? ", smooth view" : "")", "Language: \(engine.swLanguage) / \(engine.language.rawValue)",
               "Units of new documents: \(engine.newUnits.rawValue)"]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(engine.t(.reportIssue)).font(.title2.bold())
            if let archive { finished(archive) } else { form }
        }
        .padding(24)
        .frame(width: 640)
        .task {
            let folder = engine.logs
            log = await Task.detached {
                LauncherReport.newestLog(in: folder).map { LauncherReport.redacted($0, names: LauncherReport.privateNames) }
            }.value
            withLog = log != nil
        }
    }

    @ViewBuilder private var form: some View {
        Text(engine.t(.reportNote)).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        VStack(alignment: .leading, spacing: 6) {
            Text(engine.t(.reportWhat)).font(.headline)
            TextEditor(text: $text)
                .font(.system(size: 13)).scrollContentBackground(.hidden).padding(7).frame(height: 96)
                .background(RoundedRectangle(cornerRadius: 8).fill(.black.opacity(0.25)))
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(.white.opacity(0.12)))
                .overlay(alignment: .topLeading) {
                    if text.isEmpty {
                        Text(engine.t(.reportPlaceholder)).font(.system(size: 13)).foregroundStyle(.tertiary)
                            .padding(.horizontal, 12).padding(.vertical, 8).allowsHitTesting(false)
                    }
                }
        }
        HStack(alignment: .top, spacing: 16) {
            VStack(alignment: .leading, spacing: 6) {
                Text(engine.t(.reportScreenshot)).font(.headline)
                screenshot
            }
            .frame(width: 270)
            VStack(alignment: .leading, spacing: 6) {
                Toggle(isOn: $withLog) { Text(engine.t(.reportLog)).font(.headline) }.disabled(log == nil)
                ScrollView {
                    Text(facts.joined(separator: "\n") + (withLog && log != nil ? "\n\n" + log! : ""))
                        .font(.system(size: 9.5, design: .monospaced)).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(8)
                }
                .frame(height: 168)
                .background(RoundedRectangle(cornerRadius: 8).fill(.black.opacity(0.25)))
                Text(engine.t(log == nil ? .reportNoLog : .reportLogNote)).font(.system(size: 11)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        if let problem { Text(problem).font(.caption).foregroundStyle(.red) }
        HStack {
            Spacer()
            Button(engine.t(.cancel)) { dismiss() }.keyboardShortcut(.cancelAction)
            Button(engine.t(.reportCreate), action: create).keyboardShortcut(.defaultAction)
                .disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && picture == nil)
        }
    }

    @ViewBuilder private var screenshot: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 8).fill(.black.opacity(0.25))
            if let picture {
                Image(nsImage: picture).resizable().scaledToFit().padding(4)
            } else {
                VStack(spacing: 8) {
                    Button(engine.t(.reportCapture), action: take)
                    Button(engine.t(.reportPicture), action: choose)
                }
            }
        }
        .frame(height: 168)
        .overlay(alignment: .topTrailing) {
            if picture != nil {
                Button { picture = nil } label: { Image(systemName: "xmark.circle.fill").imageScale(.large) }
                    .buttonStyle(.plain).padding(7).help(engine.t(.reportRemove)).accessibilityLabel(engine.t(.reportRemove))
            }
        }
        .onDrop(of: [.fileURL, .image], isTargeted: nil) { items in
            guard let item = items.first(where: { $0.canLoadObject(ofClass: NSImage.self) }) else { return false }
            _ = item.loadObject(ofClass: NSImage.self) { image, _ in
                Task { @MainActor in picture = image as? NSImage ?? picture }
            }
            return true
        }
        Text(engine.t(.reportScreenshotNote)).font(.system(size: 11)).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func take() {
        capture.capture { result in
            switch result {
            case .success(let image): if let image { picture = NSImage(cgImage: image, size: .zero) }
            case .failure(let error): problem = error.localizedDescription
            }
            NSApp.activate()
        }
    }

    private func choose() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.image]
        if panel.runModal() == .OK, let url = panel.url { picture = NSImage(contentsOf: url) }
    }

    private func create() {
        do {
            let png = picture?.tiffRepresentation.flatMap(NSBitmapImageRep.init(data:))?.representation(using: .png, properties: [:])
            archive = try LauncherReport.archive(text: text, facts: facts, log: withLog ? log : nil, picture: png,
                                                 in: engine.logs.appendingPathComponent("reports", isDirectory: true))
        } catch { problem = error.localizedDescription }
    }

    @ViewBuilder private func finished(_ archive: URL) -> some View {
        HStack(spacing: 16) {
            Image(nsImage: NSWorkspace.shared.icon(forFile: archive.path)).resizable().frame(width: 64, height: 64)
                .onDrag { NSItemProvider(contentsOf: archive) ?? NSItemProvider() }
            VStack(alignment: .leading, spacing: 5) {
                Text(archive.lastPathComponent).font(.headline).textSelection(.enabled)
                Text(engine.t(.reportCreated)).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
        HStack {
            Button(engine.t(.showInFinder)) { NSWorkspace.shared.activateFileViewerSelecting([archive]) }
            ShareLink(item: archive) { Text(engine.t(.reportShare)) }
            if let project = Engine.projectURL {
                Button(engine.t(.openGitHub)) {
                    NSWorkspace.shared.activateFileViewerSelecting([archive])
                    NSWorkspace.shared.open(LauncherReport.issue(text: text, facts: facts, project: project))
                }
            }
            Spacer()
            Button(engine.t(.ok)) { dismiss() }.keyboardShortcut(.defaultAction)
        }
    }
}

private extension Optional where Wrapped == String {
    var orEmpty: String { self ?? "" }
}
