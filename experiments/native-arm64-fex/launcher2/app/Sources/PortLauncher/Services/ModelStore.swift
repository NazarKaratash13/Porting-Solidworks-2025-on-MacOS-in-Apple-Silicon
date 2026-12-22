#if PORT_BACKEND
import AppKit
import Observation
import PortKit
import SceneKit
import SWQuickLook

/// A model read from a document with the scene that shows it. The mesh never changes once it is read, and
/// the scene is built before a view gets it, so both may be handed from the reader to the main actor.
struct LoadedModel: @unchecked Sendable {
    let model: SWStoredModel
    let scene: SCNScene
}

/// Reads documents one at a time and off the main thread: a large assembly takes seconds and a few hundred
/// megabytes, and going through the list quickly must not start several of them.
private actor ModelReader {
    /// More triangles than this are too much for a look at a file (the same limit as in Quick Look).
    private static let limit: UInt = 6_000_000

    func load(_ url: URL) -> LoadedModel? {
        guard !Task.isCancelled else { return nil }
        return autoreleasepool {
            guard let model = SWStoredModel(url: url, triangleLimit: Self.limit), model.complete, !Task.isCancelled else { return nil }
            return LoadedModel(model: model, scene: SWSceneWithModel(model, true))
        }
    }
}

/// The 3D model of the selected document. It keeps one model, the last one, which the inspector and the
/// large preview take turns to show; the memory of the one before is freed with it.
@MainActor
@Observable
final class ModelStore {
    /// Time to pass a document by with the arrow keys without reading it.
    private static let settle: Duration = .milliseconds(120)
    /// How long the model stays in memory after the user went to another app (SOLIDWORKS needs the memory).
    private static let keepInBackground: Duration = .seconds(30)

    @ObservationIgnored private let reader = ModelReader()
    @ObservationIgnored private var release: Task<Void, Never>?
    private(set) var loaded: LoadedModel?
    private(set) var loadedKey: String?
    /// The document whose model is being read.
    private(set) var loadingKey: String?
    /// Goes up when the views must ask for their model again.
    private(set) var generation = 0

    static func key(_ entry: RecentEntry) -> String { "\(entry.path)|\(entry.revision ?? "-")" }

    init() {
        let center = NotificationCenter.default
        center.addObserver(forName: NSApplication.didResignActiveNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.releaseLater() }
        }
        center.addObserver(forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.wake() }
        }
    }

    func model(for entry: RecentEntry) -> LoadedModel? {
        loadedKey == Self.key(entry) ? loaded : nil
    }

    func isLoading(_ entry: RecentEntry) -> Bool { loadingKey == Self.key(entry) }

    /// Reads the model of a document unless it is the one in memory. Cancelled when the selection moves on.
    func load(_ entry: RecentEntry) async {
        let key = Self.key(entry)
        guard loadedKey != key else { return }
        loaded = nil
        loadedKey = nil
        guard entry.exists, entry.kind == "part" || entry.kind == "assembly" else { return }
        do { try await Task.sleep(for: Self.settle) } catch { return }
        loadingKey = key
        let result = await reader.load(entry.url)
        if loadingKey == key { loadingKey = nil }
        guard !Task.isCancelled else { return }
        // Also without a model: nil is the answer for a document that stores no mesh.
        loaded = result
        loadedKey = key
    }

    private func releaseLater() {
        release?.cancel()
        release = Task { [weak self] in
            do { try await Task.sleep(for: Self.keepInBackground) } catch { return }
            self?.loaded = nil
            self?.loadedKey = nil
        }
    }

    private func wake() {
        release?.cancel()
        release = nil
        if loadedKey == nil { generation &+= 1 }
    }
}
#endif
