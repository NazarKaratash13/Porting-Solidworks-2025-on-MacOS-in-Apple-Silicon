import AppKit
import CryptoKit
import Darwin
import Security

struct ReleaseVersion: Comparable {
    let parts: [Int]

    init?(_ version: String) {
        let fields = version.split(separator: ".", omittingEmptySubsequences: false)
        let values = fields.compactMap { Int($0) }
        guard fields.count == 3, values.count == 3,
              zip(fields, values).allSatisfy({ String($0.1) == $0.0 && $0.1 >= 0 }) else { return nil }
        parts = values
    }

    static func < (lhs: Self, rhs: Self) -> Bool { lhs.parts.lexicographicallyPrecedes(rhs.parts) }
}

struct UpdateRelease {
    let version: String
    let asset: URL
    let digest: String
    let size: Int

    static let repository = "NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon"
    static let feed = URL(string: "https://api.github.com/repos/\(repository)/releases/latest")!

    private struct Release: Decodable {
        let tag_name: String
        let draft: Bool
        let prerelease: Bool
        let assets: [Asset]
    }

    private struct Asset: Decodable {
        let name: String
        let size: Int
        let digest: String?
        let browser_download_url: URL
    }

    static func candidate(_ data: Data, current: String) throws -> Self? {
        let release = try JSONDecoder().decode(Release.self, from: data)
        guard !release.draft, !release.prerelease, release.tag_name.hasPrefix("v"),
              let installed = ReleaseVersion(current),
              let version = ReleaseVersion(String(release.tag_name.dropFirst())),
              version > installed else { return nil }

        let name = "SOLIDWORKS-2025-AppleSilicon-\(release.tag_name).dmg"
        let official = URL(string: "https://github.com/\(repository)/releases/download/\(release.tag_name)/\(name)")!
        guard let asset = release.assets.first(where: { $0.name == name }),
              asset.browser_download_url == official, (1...512 * 1_048_576).contains(asset.size),
              let checksum = asset.digest, checksum.range(of: "^sha256:[a-f0-9]{64}$", options: .regularExpression) != nil
        else { throw UpdateFailure.invalidRelease }
        return Self(version: String(release.tag_name.dropFirst()), asset: official,
                    digest: String(checksum.dropFirst(7)), size: asset.size)
    }

    static func latest(current: String) async throws -> Self? {
        var request = URLRequest(url: feed)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        let (data, response) = try await UpdateDownload.session.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              http.url == feed else { throw UpdateFailure.invalidRelease }
        return try candidate(data, current: current)
    }

    func verify(_ file: URL) throws {
        guard try file.resourceValues(forKeys: [.fileSizeKey]).fileSize == size else {
            throw UpdateFailure.invalidDownload
        }
        let handle = try FileHandle(forReadingFrom: file)
        defer { try? handle.close() }
        var hash = SHA256()
        while let block = try handle.read(upToCount: 1_048_576), !block.isEmpty { hash.update(data: block) }
        let actual = hash.finalize().map { String(format: "%02x", $0) }.joined()
        guard actual == digest else { throw UpdateFailure.invalidDownload }
    }
}

private enum UpdateFailure: Error {
    case invalidRelease, invalidDownload, invalidApp, command, changedInstallation
}

/// GitHub redirects asset downloads to its own CDN. Reject redirects elsewhere and cleartext URLs.
private final class UpdateDownload: NSObject, URLSessionTaskDelegate {
    static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 30
        config.timeoutIntervalForResource = 300
        return URLSession(configuration: config, delegate: UpdateDownload(), delegateQueue: nil)
    }()

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        let hosts = ["github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"]
        guard task.originalRequest?.url?.host == "github.com", request.url?.scheme == "https",
              let host = request.url?.host, hosts.contains(host) else {
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }
}

struct PreparedUpdate {
    let app: URL?
    let diskImage: URL
    let directory: URL?
    let installed: URL
    let installedVersion: String

    private static let bundleID = "org.swv3.arm64-fex"

    private static func run(_ command: String, _ arguments: [String]) throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: command)
        process.arguments = arguments
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw UpdateFailure.command }
    }

    static func verifyApp(_ app: URL, version: String) throws {
        let plist = app.appendingPathComponent("Contents/Info.plist")
        let data = try Data(contentsOf: plist)
        let values = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
        guard values?["CFBundleIdentifier"] as? String == bundleID,
              values?["CFBundleShortVersionString"] as? String == version,
              Bundle(url: app)?.executableArchitectures?.contains(NSNumber(value: CPU_TYPE_ARM64)) == true else {
            throw UpdateFailure.invalidApp
        }
        var code: SecStaticCode?
        guard SecStaticCodeCreateWithPath(app as CFURL, [], &code) == errSecSuccess, let code,
              SecStaticCodeCheckValidity(code, SecCSFlags(rawValue: kSecCSCheckNestedCode | kSecCSStrictValidate),
                                         nil) == errSecSuccess else { throw UpdateFailure.invalidApp }
    }

    static func prepare(_ release: UpdateRelease, installed: URL, current: String,
                        support: URL) async throws -> Self {
        let (temporary, response) = try await UpdateDownload.session.download(from: release.asset)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw UpdateFailure.invalidDownload }
        try release.verify(temporary)

        let files = FileManager.default
        let cache = support.appendingPathComponent("Updates", isDirectory: true)
        try files.createDirectory(at: cache, withIntermediateDirectories: true)
        let image = cache.appendingPathComponent(release.asset.lastPathComponent)
        let staging = cache.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try files.createDirectory(at: staging, withIntermediateDirectories: false)
        defer { try? files.removeItem(at: staging) }
        let stagedImage = staging.appendingPathComponent(image.lastPathComponent)
        try files.moveItem(at: temporary, to: stagedImage)
        let volume = staging.appendingPathComponent("volume", isDirectory: true)
        try files.createDirectory(at: volume, withIntermediateDirectories: false)
        try run("/usr/bin/hdiutil", ["attach", "-readonly", "-nobrowse", "-noautoopen",
                                    "-mountpoint", volume.path, stagedImage.path])
        defer { try? run("/usr/bin/hdiutil", ["detach", volume.path]) }
        let app = volume.appendingPathComponent("SOLIDWORKS 2025.app")
        try verifyApp(app, version: release.version)
        if files.fileExists(atPath: image.path) {
            _ = try files.replaceItemAt(image, withItemAt: stagedImage)
        } else {
            try files.moveItem(at: stagedImage, to: image)
        }
        let parent = installed.deletingLastPathComponent()
        let directory = parent.appendingPathComponent(".solidworks-update-\(UUID().uuidString)", isDirectory: true)
        do {
            try files.createDirectory(at: directory, withIntermediateDirectories: false)
        } catch {
            // A non-writable Applications directory can still use the verified DMG normally.
            return .init(app: nil, diskImage: image, directory: nil, installed: installed, installedVersion: current)
        }
        do {
            let copy = directory.appendingPathComponent(installed.lastPathComponent)
            try run("/usr/bin/ditto", [app.path, copy.path])
            try verifyApp(copy, version: release.version)
            return .init(app: copy, diskImage: image, directory: directory,
                         installed: installed, installedVersion: current)
        } catch {
            try? files.removeItem(at: directory)
            throw error
        }
    }

    func swap() throws {
        guard let app else { return }
        guard renameatx_np(AT_FDCWD, installed.path, AT_FDCWD, app.path, UInt32(RENAME_SWAP)) == 0
        else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
    }

    func install() throws {
        // Use the plist on disk. Bundle.main may still cache the previous application's version.
        let plist = installed.appendingPathComponent("Contents/Info.plist")
        let data = try Data(contentsOf: plist)
        let values = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
        guard values?["CFBundleShortVersionString"] as? String == installedVersion else {
            throw UpdateFailure.changedInstallation
        }
        try swap()
    }

    func discard() {
        if let directory { try? FileManager.default.removeItem(at: directory) }
    }
}

@MainActor
final class LauncherUpdates: ObservableObject {
    @Published private(set) var release: UpdateRelease?
    @Published private(set) var checking = false

    func schedule(engine: Engine) async {
        // The first window and the existing CAD launch never wait for the network.
        try? await Task.sleep(for: .seconds(4))
        while !Task.isCancelled {
            await check(engine: engine, interactive: false)
            try? await Task.sleep(for: .seconds(6 * 3600))
        }
    }

    func check(engine: Engine, interactive: Bool) async {
        guard !checking else { return }
        checking = true
        defer { checking = false }
        do {
            release = try await UpdateRelease.latest(current: Engine.version)
            if interactive && release == nil { engine.notice = engine.t(.upToDate) }
        } catch {
            if interactive { engine.alert = engine.t(.updateCheckFailed) }
        }
    }

    func install(engine: Engine) async {
        guard let release, !engine.installingUpdate else { return }
        guard !engine.isBusy, engine.liveSession == nil else {
            engine.alert = engine.t(.updateBusy)
            return
        }
        engine.installingUpdate = true
        defer { engine.installingUpdate = false }
        let installed = Bundle.main.bundleURL.resolvingSymlinksInPath()
        let support = engine.support
        let current = Engine.version
        do {
            let prepared = try await Task.detached(priority: .utility) {
                try await PreparedUpdate.prepare(release, installed: installed, current: current, support: support)
            }.value
            var preserveBackup = false
            defer { if !preserveBackup { prepared.discard() } }
            guard !engine.isBusy, engine.liveSession == nil else {
                engine.alert = engine.t(.updateBusy)
                return
            }
            if prepared.app == nil {
                if !NSWorkspace.shared.open(prepared.diskImage) { engine.alert = engine.t(.updateInstallFailed) }
                return
            }
            do {
                try CADSession.whileIdle(config: engine.loadConfig()) { try prepared.install() }
            } catch let error as POSIXError where error.code == .EWOULDBLOCK {
                engine.alert = engine.t(.updateBusy)
                return
            } catch let error as POSIXError where [.EPERM, .EACCES, .EROFS, .ENOTSUP].contains(error.code) {
                if !NSWorkspace.shared.open(prepared.diskImage) { engine.alert = engine.t(.updateInstallFailed) }
                return
            }
            let options = NSWorkspace.OpenConfiguration()
            options.createsNewApplicationInstance = true
            do {
                _ = try await NSWorkspace.shared.openApplication(at: installed, configuration: options)
            } catch {
                do { try prepared.swap() } catch { preserveBackup = true }
                throw error
            }
            prepared.discard()
            try? FileManager.default.removeItem(at: prepared.diskImage)
            NSApp.terminate(nil)
        } catch {
            engine.alert = engine.t(.updateInstallFailed)
        }
    }
}
