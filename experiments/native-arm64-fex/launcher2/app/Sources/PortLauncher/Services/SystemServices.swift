import AppKit
import PortKit
import UniformTypeIdentifiers

/// A disk the installer can put a program on.
struct Volume: Identifiable, Hashable, Sendable {
    let url: URL
    let name: String
    let total: Int64
    let available: Int64
    let isInternal: Bool
    var id: URL { url }
    var usedFraction: Double { total > 0 ? Double(total - available) / Double(total) : 0 }
}

enum SystemServices {
    /// Local, writable disks that keep symbolic links (a Wine prefix needs them; exFAT/FAT drives are left out).
    static func volumes() -> [Volume] {
        let keys: [URLResourceKey] = [.volumeNameKey, .volumeTotalCapacityKey, .volumeAvailableCapacityForImportantUsageKey,
                                      .volumeIsInternalKey, .volumeIsLocalKey, .volumeIsReadOnlyKey, .volumeSupportsSymbolicLinksKey,
                                      .volumeIsBrowsableKey]
        let urls = FileManager.default.mountedVolumeURLs(includingResourceValuesForKeys: keys, options: [.skipHiddenVolumes]) ?? []
        return urls.compactMap { url in
            guard let v = try? url.resourceValues(forKeys: Set(keys)),
                  v.volumeIsLocal == true, v.volumeIsReadOnly != true, v.volumeSupportsSymbolicLinks == true,
                  v.volumeIsBrowsable != false else { return nil }
            if url.path.hasPrefix("/System/Volumes") { return nil }
            return Volume(url: url, name: v.volumeName ?? url.lastPathComponent, total: Int64(v.volumeTotalCapacity ?? 0),
                          available: v.volumeAvailableCapacityForImportantUsage ?? 0, isInternal: v.volumeIsInternal ?? (url.path == "/"))
        }
        .sorted { ($0.isInternal ? 0 : 1, $0.name) < ($1.isInternal ? 0 : 1, $1.name) }
    }

    /// The app Finder opens files of this extension with.
    static func defaultApp(forExtension ext: String) -> URL? {
        guard let type = UTType(filenameExtension: ext) else { return nil }
        return NSWorkspace.shared.urlForApplication(toOpen: type)
    }

    static func reveal(_ paths: [String]) {
        NSWorkspace.shared.activateFileViewerSelecting(paths.map { URL(fileURLWithPath: $0) })
    }

    static func isInstalled(bundleID: String) -> Bool {
        NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleID) != nil
    }

    /// The 0.7.x preferences, read without changing them.
    static func legacyDefaults() -> [String: Any] {
        guard let all = UserDefaults(suiteName: AppEnvironment.legacyDefaultsDomain)?.persistentDomain(forName: AppEnvironment.legacyDefaultsDomain) else { return [:] }
        let wanted = ["launcherLanguage", "graphics", "newUnits", "swLanguage", "smoothView", "skippedVersion", "updateFeeds", "page"]
        return all.filter { wanted.contains($0.key) && JSONSerialization.isValidJSONObject([$0.key: $0.value]) }
    }

    /// Re-registers the app and makes it the default opener of the extensions; resets Quick Look's cache.
    static func repairFinder(app: URL, extensions: [String]) async {
        let lsregister = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
        _ = try? await run(lsregister, ["-f", app.path])
        for ext in extensions {
            guard let type = UTType(filenameExtension: ext) else { continue }
            try? await NSWorkspace.shared.setDefaultApplication(at: app, toOpen: type)
        }
        _ = try? await run("/usr/bin/qlmanage", ["-r", "cache"])
    }

    /// Mounts an ISO read-only and without a Finder icon; returns the mount point.
    static func mount(image: URL) async throws -> URL {
        let output = try await run("/usr/bin/hdiutil", ["attach", image.path, "-readonly", "-nobrowse", "-plist"])
        guard let plist = try PropertyListSerialization.propertyList(from: output, format: nil) as? [String: Any],
              let entities = plist["system-entities"] as? [[String: Any]],
              let point = entities.compactMap({ $0["mount-point"] as? String }).first else {
            throw CoreFailure(code: "kit_mount_failed", message: image.lastPathComponent)
        }
        return URL(fileURLWithPath: point)
    }

    static func unmount(_ point: URL) async {
        _ = try? await run("/usr/bin/hdiutil", ["detach", point.path, "-quiet"])
    }

    static func run(_ tool: String, _ arguments: [String]) async throws -> Data {
        try await withCheckedThrowingContinuation { continuation in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: tool)
            process.arguments = arguments
            let pipe = Pipe()
            process.standardOutput = pipe
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { p in
                let data = pipe.fileHandleForReading.readDataToEndOfFile()
                if p.terminationStatus == 0 { continuation.resume(returning: data) }
                else { continuation.resume(throwing: CoreFailure(code: "tool_failed", message: "\(tool) \(p.terminationStatus)")) }
            }
            do { try process.run() } catch { continuation.resume(throwing: error) }
        }
    }
}
