#if PORT_BACKEND
import AppKit
import Observation
import PortKit
import PDFKit
import SceneKit
import SWQuickLook

/// What a document shows: a model with its scene, or the sheets of a drawing. It is complete before a view
/// gets it and only one view has it at a time, so the reader may hand it to the main actor.
enum LoadedDocument: @unchecked Sendable {
    case model(SWStoredModel, SCNScene)
    /// `incomplete`: the file holds objects that are missing on the sheets.
    case drawing(PDFDocument, incomplete: Bool)
}

/// Reads documents one at a time and off the main thread: a large assembly takes seconds and a few hundred
/// megabytes, and going through the list quickly must not start several of them.
private actor DocumentReader {
    /// More triangles than this are too much for a look at a file (the same limit as in Quick Look).
    private static let limit: UInt = 8_000_000

    func load(_ url: URL, drawing: Bool, fonts: URL?) -> LoadedDocument? {
        guard !Task.isCancelled else { return nil }
        return autoreleasepool {
            if drawing {
                if let fonts { SWDrawingAddFonts(fonts) }
                var incomplete: ObjCBool = false
                guard let data = SWDrawingPDF(url, 0, &incomplete), let sheets = PDFDocument(data: data), sheets.pageCount > 0 else { return nil }
                return .drawing(sheets, incomplete: incomplete.boolValue)
            }
            guard let model = SWStoredModel(url: url, triangleLimit: Self.limit), model.complete, !Task.isCancelled else { return nil }
            return .model(model, SWSceneWithModel(model, true))
        }
    }
}

/// The model or the sheets of the selected document. It keeps one document, the last one, which the
/// inspector and the large preview take turns to show; the memory of the one before is freed with it.
@MainActor
@Observable
final class DocumentStore {
    /// Time to pass a document by with the arrow keys without reading it.
    private static let settle: Duration = .milliseconds(120)
    /// How long the document stays in memory after the user went to another app (SOLIDWORKS needs the memory).
    private static let keepInBackground: Duration = .seconds(30)

    @ObservationIgnored private let reader = DocumentReader()
    @ObservationIgnored private var release: Task<Void, Never>?
    private(set) var loaded: LoadedDocument?
    private(set) var loadedKey: String?
    /// The document being read.
    private(set) var loadingKey: String?
    /// Goes up when the views must ask for their document again.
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

    func document(for entry: RecentEntry) -> LoadedDocument? {
        loadedKey == Self.key(entry) ? loaded : nil
    }

    func isLoading(_ entry: RecentEntry) -> Bool { loadingKey == Self.key(entry) }

    private static let shown: Set<String> = ["part", "assembly", "drawing"]

    /// Reads a document unless it is the one in memory. Cancelled when the selection moves on.
    /// `fonts`: the Windows fonts of the program, for the text of a drawing.
    func load(_ entry: RecentEntry, fonts: URL?) async {
        let key = Self.key(entry)
        guard loadedKey != key else { return }
        loaded = nil
        loadedKey = nil
        guard entry.exists, Self.shown.contains(entry.kind) else { return }
        do { try await Task.sleep(for: Self.settle) } catch { return }
        loadingKey = key
        let result = await reader.load(entry.url, drawing: entry.kind == "drawing", fonts: fonts)
        if loadingKey == key { loadingKey = nil }
        guard !Task.isCancelled else { return }
        // Also without a result: nil is the answer for a document that stores nothing to draw.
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
