import AppKit
import Observation
import PortKit
import QuickLookThumbnailing

/// Pictures of documents from Quick Look (the port's Quick Look extension renders SOLIDWORKS files without
/// starting SOLIDWORKS). Cached by path, revision and size; a changed file gets a new picture.
@MainActor
@Observable
final class ThumbnailStore {
    enum Size: CGFloat { case row = 48, tile = 128, inspector = 440, full = 1100 }

    @ObservationIgnored private var cache: [String: NSImage] = [:]
    @ObservationIgnored private var missing: Set<String> = []
    @ObservationIgnored private var pending: Set<String> = []
    /// Bumped when a picture arrives, so views asking for it re-render.
    private(set) var generation = 0

    private func key(_ entry: RecentEntry, _ size: Size) -> String { "\(entry.path)|\(entry.revision ?? "-")|\(Int(size.rawValue))" }

    /// The picture if it is ready; starts making it otherwise.
    func image(for entry: RecentEntry, size: Size) -> NSImage? {
        _ = generation
        let k = key(entry, size)
        if let image = cache[k] { return image }
        if missing.contains(k) || !entry.exists { return nil }
        // A smaller picture stands in while the larger one is made.
        let fallback = [Size.inspector, .tile, .row].lazy.filter { $0 != size }.compactMap { self.cache[self.key(entry, $0)] }.first
        request(entry, size, key: k)
        return fallback
    }

    func hasNoPicture(_ entry: RecentEntry) -> Bool {
        _ = generation
        return !entry.exists || missing.contains(key(entry, .row)) || missing.contains(key(entry, .inspector))
    }

    private func request(_ entry: RecentEntry, _ size: Size, key k: String) {
        guard !pending.contains(k) else { return }
        pending.insert(k)
        let scale = NSScreen.main?.backingScaleFactor ?? 2
        let request = QLThumbnailGenerator.Request(fileAt: entry.url, size: CGSize(width: size.rawValue, height: size.rawValue * 0.8),
                                                   scale: scale, representationTypes: .thumbnail)
        // Quick Look answers on a queue of its own. Without @Sendable, Swift 6 with an older SDK takes the closure
        // for one of the main actor, and the launcher dies at the first picture.
        QLThumbnailGenerator.shared.generateBestRepresentation(for: request) { @Sendable representation, _ in
            // Made here and handed over once; older SDKs do not know that NSImage is Sendable.
            nonisolated(unsafe) let image = representation?.nsImage
            Task { @MainActor in
                self.pending.remove(k)
                if let image {
                    if self.cache.count > 400 { self.cache.removeAll() }
                    self.cache[k] = image
                } else {
                    self.missing.insert(k)
                }
                self.generation &+= 1
            }
        }
    }

    func invalidate() {
        cache.removeAll()
        missing.removeAll()
        generation &+= 1
    }
}
