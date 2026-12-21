import AppKit
import CryptoKit
import Darwin
import Security

/// Launcher updates.
///
/// The launcher reads a signed feed file (update.json, update-tool.swift makes it) from the addresses in its
/// Info.plist, or from the newer ones an earlier signed feed named. It trusts the file only if one of the
/// Ed25519 keys in its Info.plist signed it; the feed then gives the version, the archive's address, size and
/// SHA-256 and the release notes. No repository, release or file name is in this code: a renamed repository
/// or a moved file needs only a new feed.
///
/// Installing changes the application bundle only. Settings (UserDefaults and the files in Application Support),
/// SOLIDWORKS prefixes and documents stay where they are; before the swap the settings are copied into
/// Application Support/…/Backups, and after it the replaced version is kept as a zip, so the launcher can go back.
struct ReleaseVersion: Comparable {
    let parts: [Int]

    init?(_ version: String) {
        let fields = version.split(separator: ".", omittingEmptySubsequences: false)
        let values = fields.compactMap { Int($0) }
        guard (3...4).contains(fields.count), values.count == fields.count,
              zip(fields, values).allSatisfy({ String($0.1) == $0.0 && $0.1 >= 0 }) else { return nil }
        parts = values.count == 3 ? values + [0] : values
    }

    static func < (lhs: Self, rhs: Self) -> Bool { lhs.parts.lexicographicallyPrecedes(rhs.parts) }
}

/// Where updates come from and whose signature they need (Info.plist, written by build-app.py from release.json).
struct UpdateSource {
    var feeds: [URL]
    var keys: [Curve25519.Signing.PublicKey]
    var product: String

    static var bundled: Self {
        let info = Bundle.main.infoDictionary ?? [:]
        return Self(feeds: (info["SWUpdateFeeds"] as? [String] ?? []).compactMap(URL.init(string:)),
                    keys: (info["SWUpdateKeys"] as? [String] ?? []).compactMap(key),
                    product: Bundle.main.bundleIdentifier ?? "")
    }

    static func key(_ text: String) -> Curve25519.Signing.PublicKey? {
        Data(base64Encoded: text).flatMap { try? Curve25519.Signing.PublicKey(rawRepresentation: $0) }
    }

    /// HTTPS anywhere (the signature, not the host, makes a file genuine), or HTTP to this Mac for tests.
    static func allowed(_ url: URL) -> Bool {
        guard let host = url.host, !host.isEmpty else { return false }
        return url.scheme == "https" || url.scheme == "http" && ["127.0.0.1", "localhost", "::1"].contains(host)
    }
}

enum UpdateFailure: Error {
    case invalidRelease, invalidDownload, invalidApp, command, changedInstallation, notWritable
}

struct UpdateRelease: Equatable {
    let version: String
    let archive: URL
    let size: Int
    let digest: String
    let notes: [String: String]
    let page: URL?
    /// Where later checks look first: a signed feed can move the feed, e.g. to a renamed repository.
    let feeds: [URL]

    private struct Feed: Decodable {
        let format: Int
        let payload: String
        let signature: String
    }

    private struct Payload: Decodable {
        struct Archive: Decodable {
            let url: URL
            let size: Int
            let sha256: String
        }
        let product: String
        let version: String
        let archive: Archive
        let minimum_system: String?
        let page: URL?
        let notes: [String: String]?
        let feeds: [URL]?
    }

    /// A feed file signed with one of `source.keys`, for this application and this macOS.
    static func read(_ data: Data, source: UpdateSource,
                     system: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) throws -> Self {
        guard let feed = try? JSONDecoder().decode(Feed.self, from: data), feed.format == 1,
              let payload = Data(base64Encoded: feed.payload), let signature = Data(base64Encoded: feed.signature),
              source.keys.contains(where: { $0.isValidSignature(signature, for: payload) }),
              let release = try? JSONDecoder().decode(Payload.self, from: payload),
              release.product == source.product, ReleaseVersion(release.version) != nil,
              UpdateSource.allowed(release.archive.url), (1...(1 << 30)).contains(release.archive.size),
              release.archive.sha256.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil
        else { throw UpdateFailure.invalidRelease }
        if let minimum = release.minimum_system {
            let parts = minimum.split(separator: ".").compactMap { Int($0) }
            let needed = OperatingSystemVersion(majorVersion: parts.first ?? 0, minorVersion: parts.dropFirst().first ?? 0,
                                                patchVersion: parts.dropFirst(2).first ?? 0)
            let running = [system.majorVersion, system.minorVersion, system.patchVersion]
            let wanted = [needed.majorVersion, needed.minorVersion, needed.patchVersion]
            if running.lexicographicallyPrecedes(wanted) { throw UpdateFailure.invalidRelease }
        }
        return Self(version: release.version, archive: release.archive.url, size: release.archive.size,
                    digest: release.archive.sha256, notes: release.notes ?? [:],
                    page: release.page.flatMap { UpdateSource.allowed($0) ? $0 : nil },
                    feeds: (release.feeds ?? []).filter(UpdateSource.allowed))
    }

    func isNewer(than current: String) -> Bool {
        guard let offered = ReleaseVersion(version), let installed = ReleaseVersion(current) else { return false }
        return offered > installed
    }

    /// The notes in `language` (as "pt-BR" or "pt"), else in English.
    func notes(_ language: String) -> String? {
        notes[language] ?? notes[String(language.prefix { $0 != "-" })] ?? notes["en"]
    }

    /// The first of `feeds` that answers with a genuine feed file.
    static func latest(_ source: UpdateSource, feeds: [URL]) async throws -> Self {
        var failure: Error = UpdateFailure.invalidRelease
        for feed in feeds where UpdateSource.allowed(feed) {
            do {
                let request = URLRequest(url: feed, cachePolicy: .reloadIgnoringLocalCacheData)
                let (data, response) = try await UpdateDownload.session.data(for: request)
                guard (response as? HTTPURLResponse)?.statusCode == 200, data.count < 1 << 20 else {
                    throw UpdateFailure.invalidRelease
                }
                return try read(data, source: source)
            } catch {
                failure = error
            }
        }
        throw failure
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

/// Feeds and archives may redirect (GitHub sends assets to its CDN), but only to HTTPS.
private final class UpdateDownload: NSObject, URLSessionTaskDelegate {
    static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 30
        config.timeoutIntervalForResource = 900
        return URLSession(configuration: config, delegate: UpdateDownload(), delegateQueue: nil)
    }()

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(request.url.map(UpdateSource.allowed) == true ? request : nil)
    }
}

/// Reports how much of a download has arrived.
private final class DownloadProgress: NSObject, URLSessionTaskDelegate {
    private let report: @Sendable (Double) -> Void
    private var observation: NSKeyValueObservation?

    init(_ report: @escaping @Sendable (Double) -> Void) { self.report = report }

    func urlSession(_ session: URLSession, didCreateTask task: URLSessionTask) {
        observation = task.progress.observe(\.fractionCompleted) { [report] progress, _ in report(progress.fractionCompleted) }
    }
}

/// A version unpacked and verified beside the installed application, on the same volume, ready to swap in.
struct PreparedUpdate {
    /// The new application; after `install()`, the one it replaced.
    let app: URL
    let directory: URL
    let installed: URL
    let installedVersion: String
    let version: String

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

    /// The application's version, if it is `product`, runs on arm64 and its whole signature is intact.
    @discardableResult
    static func verifyApp(_ app: URL, product: String, version: String? = nil) throws -> String {
        let data = try Data(contentsOf: app.appendingPathComponent("Contents/Info.plist"))
        let values = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
        guard values?["CFBundleIdentifier"] as? String == product,
              let found = values?["CFBundleShortVersionString"] as? String, ReleaseVersion(found) != nil,
              version == nil || found == version,
              Bundle(url: app)?.executableArchitectures?.contains(NSNumber(value: CPU_TYPE_ARM64)) == true else {
            throw UpdateFailure.invalidApp
        }
        var code: SecStaticCode?
        guard SecStaticCodeCreateWithPath(app as CFURL, [], &code) == errSecSuccess, let code,
              SecStaticCodeCheckValidity(code, SecCSFlags(rawValue: kSecCSCheckNestedCode | kSecCSStrictValidate),
                                         nil) == errSecSuccess else { throw UpdateFailure.invalidApp }
        return found
    }

    /// Downloads the release's archive and checks its size and SHA-256.
    static func download(_ release: UpdateRelease, progress: @escaping @Sendable (Double) -> Void) async throws -> URL {
        let (file, response) = try await UpdateDownload.session.download(from: release.archive,
                                                                         delegate: DownloadProgress(progress))
        do {
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw UpdateFailure.invalidDownload }
            try release.verify(file)
            return file
        } catch {
            try? FileManager.default.removeItem(at: file)
            throw error
        }
    }

    /// Unpacks `archive`, a zip of one application, into a new hidden folder beside `installed` and checks it.
    /// The new application takes the installed one's name, so a renamed or moved app stays as the user keeps it.
    static func unpack(_ archive: URL, installed: URL, current: String, product: String,
                       version: String?) throws -> Self {
        let files = FileManager.default
        let directory = installed.deletingLastPathComponent()
            .appendingPathComponent(".solidworks-update-\(UUID().uuidString)", isDirectory: true)
        do {
            try files.createDirectory(at: directory, withIntermediateDirectories: false)
        } catch {
            throw UpdateFailure.notWritable
        }
        do {
            let unpacked = directory.appendingPathComponent("unpacked", isDirectory: true)
            try run("/usr/bin/ditto", ["-x", "-k", archive.path, unpacked.path])
            let items = try files.contentsOfDirectory(at: unpacked, includingPropertiesForKeys: nil,
                                                      options: .skipsHiddenFiles)
            guard items.count == 1, let found = items.first, found.pathExtension == "app" else {
                throw UpdateFailure.invalidApp
            }
            let app = directory.appendingPathComponent(installed.lastPathComponent)
            try files.moveItem(at: found, to: app)
            try files.removeItem(at: unpacked)
            let version = try verifyApp(app, product: product, version: version)
            return Self(app: app, directory: directory, installed: installed, installedVersion: current, version: version)
        } catch {
            try? files.removeItem(at: directory)
            throw error
        }
    }

    func swap() throws {
        guard renameatx_np(AT_FDCWD, installed.path, AT_FDCWD, app.path, UInt32(RENAME_SWAP)) == 0
        else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
    }

    /// Swaps the new application in, if the installed one is still the version this update replaces.
    func install() throws {
        // The plist on disk: Bundle.main may still cache the previous application's version.
        let data = try Data(contentsOf: installed.appendingPathComponent("Contents/Info.plist"))
        let values = try PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
        guard values?["CFBundleShortVersionString"] as? String == installedVersion else {
            throw UpdateFailure.changedInstallation
        }
        try swap()
    }

    func discard() {
        try? FileManager.default.removeItem(at: directory)
    }

    /// Update folders an interrupted launcher left beside the application, once they are an hour old.
    static func removeLeftovers(beside installed: URL, product: String, now: Date = Date()) {
        let files = FileManager.default
        let parent = installed.deletingLastPathComponent()
        let items = (try? files.contentsOfDirectory(at: parent, includingPropertiesForKeys: [.creationDateKey])) ?? []
        for item in items where item.lastPathComponent.hasPrefix(".solidworks-update-") {
            guard let created = try? item.resourceValues(forKeys: [.creationDateKey]).creationDate,
                  now.timeIntervalSince(created) > 3600 else { continue }
            // Only folders that hold nothing but this application.
            let inside = (try? files.contentsOfDirectory(at: item, includingPropertiesForKeys: nil)) ?? []
            let ours = inside.allSatisfy { entry in
                entry.lastPathComponent == "unpacked"
                    || Bundle(url: entry)?.bundleIdentifier == product
            }
            if ours { try? files.removeItem(at: item) }
        }
    }
}

/// The version an update replaced, kept as a zip in Application Support (a zip, so Launch Services and
/// Quick Look do not see a second copy of the application).
struct PreviousVersion: Equatable {
    let version: String
    let archive: URL

    static func folder(_ support: URL) -> URL {
        support.appendingPathComponent("Updates/Previous", isDirectory: true)
    }

    static func find(_ support: URL) -> Self? {
        let items = (try? FileManager.default.contentsOfDirectory(at: folder(support), includingPropertiesForKeys: nil)) ?? []
        return items.compactMap { item -> Self? in
            let name = item.deletingPathExtension().lastPathComponent
            guard item.pathExtension == "zip", ReleaseVersion(name) != nil else { return nil }
            return Self(version: name, archive: item)
        }.max { ReleaseVersion($0.version)! < ReleaseVersion($1.version)! }
    }

    /// Keeps `app` as the one earlier version, replacing what was kept before.
    static func keep(_ app: URL, version: String, support: URL) throws {
        let files = FileManager.default
        let folder = folder(support)
        try files.createDirectory(at: folder, withIntermediateDirectories: true)
        let partial = folder.appendingPathComponent(".\(UUID().uuidString).zip")
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/ditto")
        process.arguments = ["-c", "-k", "--keepParent", app.path, partial.path]
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else {
            try? files.removeItem(at: partial)
            throw UpdateFailure.command
        }
        // By name: the listing may spell the folder differently (/private/var for /var).
        for item in (try? files.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        where item.lastPathComponent != partial.lastPathComponent {
            try? files.removeItem(at: item)
        }
        try files.moveItem(at: partial, to: folder.appendingPathComponent("\(version).zip"))
    }
}

/// Copies of the launcher's settings, made before each update.
enum SettingsBackup {
    static let files = ["config.json", "session.json", "usage.json", "recents.json"]

    @discardableResult
    static func save(support: URL, version: String, preferences: [String: Any]?, keep: Int = 5,
                     now: Date = Date()) throws -> URL {
        let manager = FileManager.default
        let backups = support.appendingPathComponent("Backups", isDirectory: true)
        try manager.createDirectory(at: backups, withIntermediateDirectories: true,
                                    attributes: [.posixPermissions: 0o700])
        let stamp = DateFormatter()
        stamp.locale = Locale(identifier: "en_US_POSIX")
        stamp.dateFormat = "yyyy-MM-dd HH.mm.ss"
        let folder = backups.appendingPathComponent("\(stamp.string(from: now)) v\(version)", isDirectory: true)
        try manager.createDirectory(at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        for name in files where manager.fileExists(atPath: support.appendingPathComponent(name).path) {
            try manager.copyItem(at: support.appendingPathComponent(name), to: folder.appendingPathComponent(name))
        }
        if let preferences, !preferences.isEmpty {
            let data = try PropertyListSerialization.data(fromPropertyList: preferences, format: .xml, options: 0)
            try data.write(to: folder.appendingPathComponent("preferences.plist"))
        }
        let all = ((try? manager.contentsOfDirectory(at: backups, includingPropertiesForKeys: nil,
                                                     options: .skipsHiddenFiles)) ?? [])
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
        for old in all.dropLast(keep) { try? manager.removeItem(at: old) }
        return folder
    }
}

/// What the launcher just updated from, so the new version can say what changed.
struct UpdateRecord: Codable, Equatable {
    let from: String
    let to: String
    let notes: [String: String]

    static func file(_ support: URL) -> URL { support.appendingPathComponent("Updates/installed.json") }

    func write(_ support: URL) throws {
        try FileManager.default.createDirectory(at: Self.file(support).deletingLastPathComponent(),
                                                withIntermediateDirectories: true)
        try JSONEncoder().encode(self).write(to: Self.file(support), options: .atomic)
    }

    static func remove(_ support: URL) { try? FileManager.default.removeItem(at: file(support)) }

    /// The record of the update to `version`, read once.
    static func take(_ support: URL, version: String) -> Self? {
        defer { remove(support) }
        guard let data = try? Data(contentsOf: file(support)),
              let record = try? JSONDecoder().decode(Self.self, from: data), record.to == version else { return nil }
        return record
    }
}

enum UpdateSheet: Identifiable {
    case offer(UpdateRelease)
    case installed(UpdateRecord)

    var id: String {
        switch self {
        case .offer(let release): "offer " + release.version
        case .installed(let record): "installed " + record.to
        }
    }
}

@MainActor
final class LauncherUpdates: ObservableObject {
    enum Phase: Equatable { case idle, downloading(Double), installing }

    /// A newer version than this one.
    @Published private(set) var release: UpdateRelease?
    @Published private(set) var checking = false
    @Published private(set) var phase = Phase.idle
    @Published private(set) var previous: PreviousVersion?
    @Published var sheet: UpdateSheet?
    @Published var automatic: Bool { didSet { defaults.set(automatic, forKey: "checkUpdatesAutomatically") } }

    private let defaults = UserDefaults.standard
    private let source = UpdateSource.bundled
    private var started = false

    init() {
        automatic = UserDefaults.standard.object(forKey: "checkUpdatesAutomatically") as? Bool ?? true
    }

    /// The release the user chose to skip is not announced again; a newer one is.
    var skipped: Bool { release != nil && release?.version == defaults.string(forKey: "skippedVersion") }

    private var feeds: [URL] {
        var seen = Set<URL>()
        let moved = (defaults.stringArray(forKey: "updateFeeds") ?? []).compactMap(URL.init(string:))
        return (moved + source.feeds).filter { seen.insert($0).inserted }
    }

    func schedule(engine: Engine) async {
        if !started {
            started = true
            if let record = UpdateRecord.take(engine.support, version: Engine.version) { sheet = .installed(record) }
            previous = PreviousVersion.find(engine.support)
            let installed = Bundle.main.bundleURL.resolvingSymlinksInPath()
            let product = source.product
            Task.detached(priority: .background) { PreparedUpdate.removeLeftovers(beside: installed, product: product) }
        }
        // The first window and a CAD launch never wait for the network.
        try? await Task.sleep(for: .seconds(4))
        while !Task.isCancelled {
            if automatic { await check(engine: engine, interactive: false) }
            try? await Task.sleep(for: .seconds(6 * 3600))
        }
    }

    func check(engine: Engine, interactive: Bool) async {
        guard !checking else { return }
        checking = true
        defer { checking = false }
        do {
            let found = try await UpdateRelease.latest(source, feeds: feeds)
            // A feed of this version or a later one may move the feed (a renamed repository, a new host).
            let older = ReleaseVersion(Engine.version).map { ReleaseVersion(found.version)! < $0 } ?? false
            if !found.feeds.isEmpty, !older {
                defaults.set(found.feeds.map(\.absoluteString), forKey: "updateFeeds")
            }
            release = found.isNewer(than: Engine.version) ? found : nil
            if interactive {
                if let release { sheet = .offer(release) } else { engine.notice = engine.t(.upToDate) }
            }
        } catch {
            if interactive { engine.alert = engine.t(.updateCheckFailed) }
        }
    }

    func skip() {
        if let release { defaults.set(release.version, forKey: "skippedVersion") }
        objectWillChange.send()
    }

    func install(engine: Engine) async {
        guard let release else { return }
        let product = source.product
        await apply(engine: engine, record: { UpdateRecord(from: $0, to: release.version, notes: release.notes) },
                    downloading: true) { installed, current, progress in
            let archive = try await PreparedUpdate.download(release, progress: progress)
            defer { try? FileManager.default.removeItem(at: archive) }
            return try PreparedUpdate.unpack(archive, installed: installed, current: current, product: product,
                                             version: release.version)
        }
    }

    func install(_ verifiedRelease: UpdateRelease, engine: Engine) async {
        release = verifiedRelease
        await install(engine: engine)
    }

    /// Puts the kept earlier version back; the current one is kept in its place, and not offered again.
    func goBack(engine: Engine) async {
        guard let previous = PreviousVersion.find(engine.support) else { return }
        let product = source.product
        await apply(engine: engine, record: { _ in nil }, downloading: false) { installed, current, _ in
            try PreparedUpdate.unpack(previous.archive, installed: installed, current: current, product: product,
                                      version: previous.version)
        }
    }

    private func apply(engine: Engine, record: (String) -> UpdateRecord?, downloading: Bool,
                       prepare: @escaping @Sendable (URL, String, @escaping @Sendable (Double) -> Void) async throws
                           -> PreparedUpdate) async {
        guard !engine.installingUpdate else { return }
        guard engine.readyToManage, engine.manager.work == nil, !engine.ansys.busy else {
            engine.alert = engine.t(.updateBusy)
            return
        }
        engine.installingUpdate = true
        phase = downloading ? .downloading(0) : .installing
        defer {
            engine.installingUpdate = false
            phase = .idle
        }
        let installed = Bundle.main.bundleURL.resolvingSymlinksInPath()
        let current = Engine.version
        let support = engine.support
        let report: @Sendable (Double) -> Void = { [weak self] fraction in
            Task { @MainActor in
                if case .downloading = self?.phase { self?.phase = .downloading(fraction) }
            }
        }
        do {
            let prepared = try await Task.detached(priority: .utility) { try await prepare(installed, current, report) }.value
            phase = .installing
            var keepFolder = false
            defer { if !keepFolder { prepared.discard() } }
            guard engine.isBusy == false, engine.liveSession == nil, engine.manager.work == nil, !engine.ansys.busy else {
                engine.alert = engine.t(.updateBusy)
                return
            }
            try SettingsBackup.save(support: support, version: current,
                                    preferences: defaults.persistentDomain(forName: source.product))
            let note = record(current)
            try note?.write(support)
            do {
                try CADSession.whileIdle(config: engine.loadConfig()) { try prepared.install() }
            } catch {
                UpdateRecord.remove(support)
                if let error = error as? POSIXError, error.code == .EWOULDBLOCK {
                    engine.alert = engine.t(.updateBusy)
                    return
                }
                throw error
            }
            // The replaced version is now at prepared.app. Keep it before the new launcher starts.
            try? await Task.detached(priority: .userInitiated) {
                try PreviousVersion.keep(prepared.app, version: current, support: support)
            }.value
            let options = NSWorkspace.OpenConfiguration()
            options.createsNewApplicationInstance = true
            // A test copy reopens as a test copy: same folders, no Finder registration.
            options.arguments = CommandLine.arguments.dropFirst().filter { $0 == "--no-finder-registration" }
            if let test = ProcessInfo.processInfo.environment["SOLIDWORKS_LAUNCHER_TEST"] {
                options.environment = ["SOLIDWORKS_LAUNCHER_TEST": test]
            }
            do {
                _ = try await NSWorkspace.shared.openApplication(at: installed, configuration: options)
            } catch {
                // The new version did not start: put this one back.
                do { try prepared.swap() } catch { keepFolder = true }
                UpdateRecord.remove(support)
                throw error
            }
            if note == nil { defaults.set(current, forKey: "skippedVersion") }
            // terminate does not return, so the deferred clean-up would not run.
            keepFolder = true
            prepared.discard()
            NSApp.terminate(nil)
        } catch UpdateFailure.notWritable {
            engine.alert = engine.t(.updateMove)
            if let page = release?.page ?? Engine.releaseURL { NSWorkspace.shared.open(page) }
        } catch UpdateFailure.invalidDownload, UpdateFailure.invalidApp, UpdateFailure.invalidRelease {
            engine.alert = engine.t(.updateInvalid)
        } catch {
            engine.alert = engine.t(.updateInstallFailed)
        }
        previous = PreviousVersion.find(support)
    }
}
