import Foundation

extension NSItemProvider {
    /// The file URL this provider carries from a Finder drop. Only the `Sendable` URL leaves the loader's
    /// callback: the provider and its `NSSecureCoding` item never cross actors, which every Swift 6
    /// compiler accepts (the async `loadItem` is rejected by older ones). `@Sendable`: it runs off the main actor.
    @MainActor func droppedFileURL() async -> URL? {
        await withCheckedContinuation { done in
            loadItem(forTypeIdentifier: "public.file-url", options: nil) { @Sendable item, _ in
                done.resume(returning: (item as? Data).flatMap { URL(dataRepresentation: $0, relativeTo: nil) })
            }
        }
    }
}
