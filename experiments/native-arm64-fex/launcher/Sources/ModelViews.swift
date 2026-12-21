import AppKit
#if canImport(SWQuickLook)
import SWQuickLook
#endif
import CryptoKit
import SwiftUI

/// Reads models and draws their pictures, one at a time: a large assembly takes a few hundred megabytes.
actor ModelReader {
    static let shared = ModelReader()
    private static let limit: UInt = 6_000_000  // triangles, as in the Quick Look preview
    private let files = FileManager.default
    private let folder = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("\(Bundle.main.bundleIdentifier ?? "org.swv3.arm64-fex")/models", isDirectory: true)

    // The filmstrip and the large preview share the embedded image. Keep only
    // small meshes around for back-and-forth navigation. NSCache can evict both.
    private let pictures: NSCache<NSString, NSImage> = {
        let cache = NSCache<NSString, NSImage>()
        cache.totalCostLimit = 16 * 1024 * 1024
        cache.countLimit = 40
        return cache
    }()
    private let models: NSCache<NSString, SWStoredModel> = {
        let cache = NSCache<NSString, SWStoredModel>()
        cache.totalCostLimit = 24 * 1024 * 1024
        cache.countLimit = 3
        return cache
    }()

    private func key(_ url: URL) -> NSString? {
        PreviewRevision(url).map { "\($0.key) \(url.path)" as NSString }
    }

    func model(_ url: URL) -> SWStoredModel? {
        guard !Task.isCancelled else { return nil }
        let stamp = key(url)
        if let stamp, let cached = models.object(forKey: stamp) { return cached }
        guard let model = SWStoredModel(url: url, triangleLimit: Self.limit), model.complete, !Task.isCancelled else { return nil }
        if let stamp, model.triangles <= 100_000, model.parts.count < 1000 {
            let cost = model.parts.reduce(0) { total, part in
                let mesh = part.mesh
                return total + mesh.positions.count + mesh.normals.count + mesh.indices.count
                    + mesh.faces.count + mesh.edges.count
            }
            if cost <= models.totalCostLimit { models.setObject(model, forKey: stamp, cost: cost) }
        }
        return model
    }

    /// The picture SOLIDWORKS stored: all there is of a drawing and of an old document.
    func storedPicture(_ url: URL) -> NSImage? {
        guard !Task.isCancelled else { return nil }
        let stamp = key(url)
        if let stamp, let cached = pictures.object(forKey: stamp) { return cached }
        guard let image = SWCopyStoredPreview(url), !Task.isCancelled else { return nil }
        let trimmed = SWCopyTrimmedImage(image)
        let result = NSImage(cgImage: trimmed, size: NSSize(width: trimmed.width, height: trimmed.height))
        let cost = max(image.bytesPerRow * image.height, trimmed.bytesPerRow * trimmed.height)
        if let stamp, cost <= pictures.totalCostLimit { pictures.setObject(result, forKey: stamp, cost: cost) }
        return result
    }

    /// A small picture, kept in Caches until the document changes.
    func thumbnail(_ url: URL, width: Int, height: Int) -> NSImage? {
        guard !Task.isCancelled else { return nil }
        if let image = storedPicture(url) { return image }
        guard let stamp = key(url) else { return nil }
        let key = "2 \(stamp) \(width)x\(height)"
        let name = SHA256.hash(data: Data(key.utf8)).prefix(16).map { String(format: "%02x", $0) }.joined()
        let cached = folder.appendingPathComponent(name + ".png")
        if let image = NSImage(contentsOf: cached) { return image }
        guard let model = model(url), !Task.isCancelled,
              let drawn = SWCopyModelImage(model, CGSize(width: width, height: height)), !Task.isCancelled else { return nil }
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

/// A quiet drafting grid behind the mesh, drawn only when the viewport changes.
private struct DrawingSurface: View {
    var body: some View {
        LinearGradient(colors: [Color(red: 0.965, green: 0.973, blue: 0.987),
                                Color(red: 0.77, green: 0.815, blue: 0.875)],
                       startPoint: .top, endPoint: .bottom)
            .overlay {
                Canvas { context, size in
                    var dots = Path()
                    for x in stride(from: CGFloat(12), to: size.width, by: 24) {
                        for y in stride(from: CGFloat(12), to: size.height, by: 24) {
                            dots.addRect(CGRect(x: x, y: y, width: 1.5, height: 1.5))
                        }
                    }
                    context.fill(dots, with: .color(.black.opacity(0.13)))
                }
                .allowsHitTesting(false)
            }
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
            DrawingSurface()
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
        .task(id: file.previewID, priority: .userInitiated) {
            content = .loading
            let url = file.url
            let picture = await ModelReader.shared.storedPicture(url)
            guard !Task.isCancelled else { return }
            if let picture { content = .picture(picture) }
            // Show the saved image immediately. Only defer costly large meshes
            // while the user is moving through the filmstrip.
            if !file.isDrawing, (file.revision?.size ?? Int.max) > 2_000_000 {
                do { try await Task.sleep(for: .milliseconds(90)) } catch { return }
            }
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
            Color.white
            if let image {
                Image(nsImage: image).resizable().interpolation(.high).scaledToFit().padding(4)
            } else {
                Image(systemName: file.isDrawing ? "doc.richtext" : "cube")
                    .font(.system(size: 24, weight: .light)).foregroundStyle(.black.opacity(0.48))
            }
        }
        .task(id: file.previewID, priority: .utility) {
            image = nil
            let result = await ModelReader.shared.thumbnail(file.url, width: 112, height: 112)
            if !Task.isCancelled { image = result }
        }
    }
}
