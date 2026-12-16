import AppKit
import CryptoKit
import SwiftUI

/// Reads models and draws their pictures, one at a time: a large assembly takes a few hundred megabytes.
actor ModelReader {
    static let shared = ModelReader()
    private static let limit: UInt = 6_000_000  // triangles, as in the Quick Look preview
    private let files = FileManager.default
    private let folder = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("\(Bundle.main.bundleIdentifier ?? "org.swv3.arm64-fex")/models", isDirectory: true)

    func model(_ url: URL) -> SWStoredModel? {
        guard !Task.isCancelled, let model = SWStoredModel(url: url, triangleLimit: Self.limit), model.complete else { return nil }
        return model
    }

    /// The picture SOLIDWORKS stored: all there is of a drawing and of an old document.
    func storedPicture(_ url: URL) -> NSImage? {
        guard !Task.isCancelled, let image = SWCopyStoredPreview(url) else { return nil }
        let trimmed = SWCopyTrimmedImage(image)
        return NSImage(cgImage: trimmed, size: NSSize(width: trimmed.width, height: trimmed.height))
    }

    /// A small picture, kept in Caches until the document changes.
    func thumbnail(_ url: URL, width: Int, height: Int) -> NSImage? {
        guard !Task.isCancelled,
              let values = try? url.resourceValues(forKeys: [.contentModificationDateKey, .fileSizeKey]) else { return nil }
        let key = "1 \(url.path) \(values.contentModificationDate?.timeIntervalSince1970 ?? 0) \(values.fileSize ?? 0) \(width)x\(height)"
        let name = SHA256.hash(data: Data(key.utf8)).prefix(16).map { String(format: "%02x", $0) }.joined()
        let cached = folder.appendingPathComponent(name + ".png")
        if let image = NSImage(contentsOf: cached) { return image }
        if let image = storedPicture(url) { return image }
        guard let model = model(url), let drawn = SWCopyModelImage(model, CGSize(width: width, height: height)) else { return nil }
        try? files.createDirectory(at: folder, withIntermediateDirectories: true)
        try? NSBitmapImageRep(cgImage: drawn).representation(using: .png, properties: [:])?.write(to: cached, options: .atomic)
        trimCache()
        return NSImage(cgImage: drawn, size: NSSize(width: width, height: height))
    }

    private func trimCache() {
        guard let pictures = try? files.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.contentModificationDateKey]),
              pictures.count > 300 else { return }
        let dated = pictures.map { ($0, (try? $0.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? .distantPast) }
        for (picture, _) in dated.sorted(by: { $0.1 < $1.1 }).prefix(100) { try? files.removeItem(at: picture) }
    }
}

private struct ModelCanvas: NSViewRepresentable {
    let model: SWStoredModel
    let language: String

    func makeNSView(context: Context) -> SWModelView { SWModelView(frame: .zero) }

    func updateNSView(_ view: SWModelView, context: Context) {
        if view.model !== model { view.model = model }
        if view.languages != [language] { view.languages = [language] }
    }
}

/// A document to look at from all sides; the stored picture when it holds no model.
struct DocumentView: View {
    @ObservedObject var engine: Engine
    let file: RecentFile

    private enum Content {
        case loading, model(SWStoredModel), picture(NSImage), nothing
    }
    @State private var content = Content.loading

    var body: some View {
        ZStack {
            // The colours of the SOLIDWORKS view, on which its dark outlines are easy to see.
            LinearGradient(colors: [Color(red: 0.93, green: 0.95, blue: 0.97), Color(red: 0.70, green: 0.76, blue: 0.83)],
                           startPoint: .top, endPoint: .bottom)
            switch content {
            case .loading:
                ProgressView().controlSize(.small).colorScheme(.light)
            case .model(let model):
                ModelCanvas(model: model, language: engine.language.rawValue).environment(\.colorScheme, .light)
            case .picture(let image):
                Image(nsImage: image).resizable().interpolation(.high).scaledToFit()
                    .frame(maxWidth: image.size.width * 1.5, maxHeight: image.size.height * 1.5)
                    .clipShape(RoundedRectangle(cornerRadius: 6)).padding(24)
            case .nothing:
                VStack(spacing: 10) {
                    Image(nsImage: NSWorkspace.shared.icon(forFile: file.url.path)).resizable().frame(width: 72, height: 72)
                    Text(engine.t(.noPreview)).font(.system(size: 12)).foregroundStyle(.black.opacity(0.6))
                }
            }
        }
        .accessibilityLabel(file.url.lastPathComponent)
        .task(id: file.id) {
            content = .loading
            // Passing over the list quickly does not read every document on the way.
            try? await Task.sleep(for: .milliseconds(120))
            guard !Task.isCancelled else { return }
            let url = file.url
            let picture = await ModelReader.shared.storedPicture(url)
            guard !Task.isCancelled else { return }
            if let picture { content = .picture(picture) }
            if !file.isDrawing, let model = await ModelReader.shared.model(url) {
                if !Task.isCancelled { content = .model(model) }
            } else if picture == nil, !Task.isCancelled { content = .nothing }
        }
    }
}

struct DocumentThumbnail: View {
    let file: RecentFile
    @State private var image: NSImage?

    var body: some View {
        ZStack {
            LinearGradient(colors: [Color(red: 0.93, green: 0.95, blue: 0.97), Color(red: 0.76, green: 0.81, blue: 0.87)],
                           startPoint: .top, endPoint: .bottom)
            if let image {
                Image(nsImage: image).resizable().interpolation(.high).scaledToFit().padding(4)
            } else {
                Image(systemName: file.isDrawing ? "doc.richtext" : "cube")
                    .font(.system(size: 24, weight: .light)).foregroundStyle(.black.opacity(0.48))
            }
        }
        .task(id: file.id) { image = await ModelReader.shared.thumbnail(file.url, width: 264, height: 168) }
    }
}
