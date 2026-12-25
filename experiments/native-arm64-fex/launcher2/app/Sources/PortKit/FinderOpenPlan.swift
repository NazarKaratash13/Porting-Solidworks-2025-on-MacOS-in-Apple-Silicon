import Foundation

/// Preserve each Finder delivery (a document batch or a kit), including those received during startup.
/// Main-actor caller; taking the batches removes them, so reattachment cannot replay them.
public struct FinderOpenInbox {
    private var ready = false
    private var pending: [[URL]] = []
    public init() {}

    public mutating func receive(_ urls: [URL]) -> [URL]? {
        guard !urls.isEmpty else { return nil }
        if ready { return urls }
        pending.append(urls)
        return nil
    }

    public mutating func becomeReady() -> [[URL]] {
        ready = true
        let result = pending
        pending.removeAll()
        return result
    }
}

public struct FinderOpenPlan {
    public struct Document: Equatable {
        public let url: URL
        public let product: String
    }
    public private(set) var documents: [Document] = []
    public private(set) var kit: URL?

    /// Document identity comes only from the event, never from the currently visible recent-files row.
    /// As before, a mixed document/kit delivery opens documents rather than opening an installer.
    public init(_ urls: [URL], product: (String) -> String?) {
        var seen = Set<URL>()
        for url in urls where url.isFileURL {
            let ext = url.pathExtension.lowercased()
            if url.hasDirectoryPath {
                if kit == nil { kit = url }
            } else if let id = product(ext) {
                // The recent-files list keeps real paths; a launch under another path would not show in its row.
                let file = url.resolvingSymlinksInPath()
                if seen.insert(file).inserted {
                    documents.append(Document(url: file, product: id))
                }
            } else if kit == nil {
                // The wizard also takes the kit by its top-level setup.exe.
                if ext == "iso" || url.lastPathComponent.lowercased() == "setup.exe" ||
                    (try? url.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) == true {
                    kit = url
                }
            }
        }
        if !documents.isEmpty { kit = nil }
    }
}
