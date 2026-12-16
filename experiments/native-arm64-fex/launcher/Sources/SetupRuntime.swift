import AppKit
import CryptoKit

/// The signed vendor archive corresponding to this build's Wine patches.
struct SetupRuntime {
    let release: String
    let digest: String

    private struct Pin: Decodable {
        struct Wine: Decodable {
            let release: String
            let signed_zip_sha256: String
        }
        let metalsharp_wine: Wine
    }

    init(engine: URL) throws {
        let pin = try JSONDecoder().decode(Pin.self, from: Data(contentsOf: engine.appendingPathComponent("runtime.lock.json")))
        let wine = pin.metalsharp_wine
        guard wine.release == "v11.0", wine.signed_zip_sha256.count == 64 else {
            throw LaunchError("This launcher does not have a supported Wine download.")
        }
        release = wine.release
        digest = wine.signed_zip_sha256
    }

    var downloadURL: URL {
        URL(string: "https://github.com/metalsharp/MetalSharp-Wine/releases/download/\(release)/MetalSharp-Wine-11.0-arm64.zip")!
    }

    static let pythonDownload = URL(string: "https://www.python.org/downloads/macos/")!

    static func usable(_ app: URL) -> Bool {
        let files = FileManager.default
        return ["Contents/MacOS/wine", "Contents/MacOS/wineserver"].allSatisfy {
            files.isExecutableFile(atPath: app.appendingPathComponent($0).path)
        } && files.fileExists(atPath: app.appendingPathComponent("Contents/lib/wine/aarch64-unix/libarm64ecfex.so").path)
    }

    static func locate(configured: String?, support: URL) -> URL? {
        let files = FileManager.default
        let paths = [
            configured.map { URL(fileURLWithPath: ($0 as NSString).expandingTildeInPath) },
            support.appendingPathComponent("Prerequisites/MetalSharp-Wine.app"),
            URL(fileURLWithPath: "/Applications/MetalSharp-Wine.app"),
            files.homeDirectoryForCurrentUser.appendingPathComponent("Applications/MetalSharp-Wine.app"),
        ]
        return paths.compactMap { $0 }.first(where: usable)
    }

    func acquire(in support: URL, archive: URL? = nil) async throws -> URL {
        let files = FileManager.default
        let folder = support.appendingPathComponent("Prerequisites", isDirectory: true)
        try files.createDirectory(at: folder, withIntermediateDirectories: true)
        let destination = folder.appendingPathComponent("MetalSharp-Wine.app", isDirectory: true)
        if Self.usable(destination) { return destination }
        let volume = try folder.resourceValues(forKeys: [.volumeAvailableCapacityKey])
        if let room = volume.volumeAvailableCapacity, room < 6_000_000_000 {
            throw LaunchError("MetalSharp Wine needs 6 GB free for download and extraction.")
        }

        if let archive {
            return try await unpack(archive, beside: folder, to: destination)
        }

        let (temporary, response) = try await URLSession.shared.download(from: downloadURL)
        defer { try? files.removeItem(at: temporary) }
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              http.url?.scheme == "https" else { throw LaunchError("The Wine download failed.") }
        try Task.checkCancellation()
        // The URLSession download can be on a different volume. Keep the ZIP
        // open and release it as soon as the verified bundle is installed.
        return try await unpack(temporary, beside: folder, to: destination)
    }

    private func unpack(_ archive: URL, beside folder: URL, to destination: URL) async throws -> URL {
        let task = Task.detached(priority: .utility) {
            let files = FileManager.default
            guard try Self.sha256(archive) == digest else {
                throw LaunchError("This ZIP does not match the pinned MetalSharp Wine v11.0 ARM64 release.")
            }
            try Task.checkCancellation()
            let stage = folder.appendingPathComponent(".wine-\(UUID().uuidString)", isDirectory: true)
            try files.createDirectory(at: stage, withIntermediateDirectories: false)
            defer { try? files.removeItem(at: stage) }
            try Self.run("/usr/bin/ditto", ["-x", "-k", archive.path, stage.path])
            let apps = try files.contentsOfDirectory(at: stage, includingPropertiesForKeys: nil)
            guard let app = apps.first(where: { $0.pathExtension == "app" && Self.usable($0) }),
                  app.resolvingSymlinksInPath().deletingLastPathComponent().path == stage.resolvingSymlinksInPath().path else {
                throw LaunchError("The Wine ZIP did not contain the expected Apple Silicon bundle.")
            }
            try Self.run("/usr/bin/codesign", ["--verify", "--deep", "--strict", app.path])
            try Task.checkCancellation()
            try files.moveItem(at: app, to: destination)
            return destination
        }
        return try await withTaskCancellationHandler(operation: { try await task.value }, onCancel: { task.cancel() })
    }

    static func sha256(_ file: URL) throws -> String {
        let stream = try FileHandle(forReadingFrom: file)
        defer { try? stream.close() }
        var hash = SHA256()
        while let chunk = try stream.read(upToCount: 1024 * 1024), !chunk.isEmpty {
            try Task.checkCancellation()
            hash.update(data: chunk)
        }
        return hash.finalize().map { String(format: "%02x", $0) }.joined()
    }

    private static func run(_ executable: String, _ arguments: [String]) throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = arguments
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else {
            throw LaunchError("Wine preparation failed (\(URL(fileURLWithPath: executable).lastPathComponent), \(process.terminationStatus)).")
        }
    }
}
