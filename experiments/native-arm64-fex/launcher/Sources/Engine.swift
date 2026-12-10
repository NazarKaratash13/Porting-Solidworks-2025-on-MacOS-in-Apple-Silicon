import AppKit
import CoreGraphics
import UniformTypeIdentifiers

/// SOLIDWORKS documents: Finder previews them and opens them here.
let documentExtensions = ["sldprt", "sldasm", "slddrw", "prtdot", "asmdot", "drwdot",
                          "sldlfp", "sldftp", "sldblk", "slddrt"]

enum SessionState: Equatable {
    case setup, ready, starting(Date), running, failed(String)
}

enum GraphicsPreset: String, CaseIterable, Identifiable {
    case maximum, balanced, compatible
    var id: String { rawValue }
    var title: Key {
        switch self { case .maximum: .graphicsMaximum; case .balanced: .graphicsBalanced; case .compatible: .graphicsCompatible }
    }
    var note: Key {
        switch self { case .maximum: .graphicsMaximumNote; case .balanced: .graphicsBalancedNote; case .compatible: .graphicsCompatibleNote }
    }
}

@MainActor
final class Engine: ObservableObject {
    static let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0"
    static let releaseURL = URL(string: "https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/releases")!

    @Published var state: SessionState = .ready
    @Published var languageChoice: String { didSet { defaults.set(languageChoice, forKey: "launcherLanguage") } }
    @Published var swLanguage: String { didSet { defaults.set(swLanguage, forKey: "swLanguage") } }
    @Published var graphics: GraphicsPreset { didSet { defaults.set(graphics.rawValue, forKey: "graphics") } }
    @Published var installedSWLanguages: [String] = []
    @Published var finderReady = false
    @Published var alert: String?

    private let defaults = UserDefaults.standard
    private let files = FileManager.default
    private var process: Process?
    private var windowTimer: Timer?
    private var queued: [String] = []
    var onRunning: (() -> Void)?
    var onEnded: ((Bool) -> Void)?

    let support = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/SOLIDWORKS ARM64", isDirectory: true)
    let logs = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Logs/SOLIDWORKS-ARM64", isDirectory: true)
    var userConfig: URL { support.appendingPathComponent("config.json") }
    var sessionConfig: URL { support.appendingPathComponent("session.json") }
    var engineDir: URL { Bundle.main.resourceURL!.appendingPathComponent("engine", isDirectory: true) }

    init() {
        languageChoice = defaults.string(forKey: "launcherLanguage") ?? "system"
        swLanguage = defaults.string(forKey: "swLanguage") ?? "auto"
        graphics = GraphicsPreset(rawValue: defaults.string(forKey: "graphics") ?? "") ?? .maximum
        refresh()
    }

    var language: UILanguage { UILanguage(rawValue: languageChoice) ?? .system }

    /// Installed SOLIDWORKS languages, plus the saved choice while the prefix has not been read yet.
    var swLanguageOptions: [String] {
        swLanguage == "auto" || installedSWLanguages.contains(swLanguage)
            ? installedSWLanguages : installedSWLanguages + [swLanguage]
    }

    func t(_ key: Key) -> String { strings[language]?[key] ?? strings[.english]![key]! }

    // MARK: Configuration

    func loadConfig() -> [String: Any]? {
        guard let data = try? Data(contentsOf: userConfig),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              object["runtime_app"] is String, object["prefix"] is String else { return nil }
        return object
    }

    func refresh() {
        guard let config = loadConfig() else {
            if !isBusy { state = .setup }
            return
        }
        if state == .setup { state = .ready }
        // Off the main thread: a prefix in Documents or Desktop waits for the macOS privacy prompt.
        let lang = URL(fileURLWithPath: config["prefix"] as! String)
            .appendingPathComponent("drive_c/Program Files/SOLIDWORKS/lang", isDirectory: true)
        Task.detached {
            let ready = await Engine.finderIntegrationReady()
            await MainActor.run { self.finderReady = ready }
        }
        Task.detached {
            // Unreadable (access not granted yet): keep the saved choice and show it as it is.
            guard let found = try? FileManager.default.contentsOfDirectory(atPath: lang.path) else { return }
            let languages = found.filter { swLanguageNames[$0] != nil }.sorted {
                ($0 == "english" ? "" : swLanguageNames[$0]!) < ($1 == "english" ? "" : swLanguageNames[$1]!)
            }
            await MainActor.run {
                self.installedSWLanguages = languages
                if self.swLanguage != "auto", !languages.contains(self.swLanguage) { self.swLanguage = "auto" }
            }
        }
    }

    func saveSetup(runtime: URL, prefix: URL) throws {
        try files.createDirectory(at: support, withIntermediateDirectories: true)
        var config = loadConfig() ?? [:]
        config["runtime_app"] = runtime.resolvingSymlinksInPath().path
        config["prefix"] = prefix.path
        let data = try JSONSerialization.data(withJSONObject: config, options: [.prettyPrinted, .sortedKeys])
        try data.write(to: userConfig, options: .atomic)
        refresh()
    }

    /// The private config plus this bundle's engine: launch.py reads it.
    private func writeSessionConfig() throws {
        guard var config = loadConfig() else { throw LaunchError(t(.setupNeeded)) }
        let compat = engineDir.appendingPathComponent("compat")
        let sums = try JSONSerialization.jsonObject(with: Data(contentsOf: compat.appendingPathComponent("checksums.json"))) as? [String: String] ?? [:]
        config["overlay"] = engineDir.appendingPathComponent("overlay").path
        config["wbemprox.dll"] = compat.appendingPathComponent("wbemprox.dll").path
        config["msvcp140_atomic_wait.dll"] = compat.appendingPathComponent("msvcp140_atomic_wait.dll").path
        config["shutdown_helper"] = compat.appendingPathComponent("WpfShutdownProfiler.dll").path
        config["shutdown_helper_sha256"] = sums["WpfShutdownProfiler.dll"]
        config["cadnativeui_release"] = engineDir.appendingPathComponent("cadnativeui").path
        config["runtime_cache"] = support.appendingPathComponent("runtime").path
        if config["home_drive"] == nil { config["home_drive"] = "H" }
        try files.createDirectory(at: support, withIntermediateDirectories: true)
        let data = try JSONSerialization.data(withJSONObject: config, options: [.prettyPrinted, .sortedKeys])
        try data.write(to: sessionConfig, options: .atomic)
    }

    // MARK: Session

    var isBusy: Bool {
        switch state { case .starting, .running: true; default: false }
    }

    func launch(models: [String] = []) {
        guard !isBusy else { return }
        do {
            try writeSessionConfig()
            guard let python = Engine.python() else { throw LaunchError(t(.errorNoPython)) }
            try files.createDirectory(at: logs, withIntermediateDirectories: true)
            let stamp = ISO8601DateFormatter().string(from: Date()).replacingOccurrences(of: ":", with: "-")
            let log = logs.appendingPathComponent("session-\(stamp).log")
            files.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
            let handle = try FileHandle(forWritingTo: log)
            var arguments = [engineDir.appendingPathComponent("launch.py").path, "--config", sessionConfig.path,
                             "--graphics", graphics.rawValue]
            if swLanguage != "auto" { arguments += ["--sw-language", swLanguage] }
            let process = Process()
            process.executableURL = python
            process.arguments = arguments + models
            process.standardOutput = handle
            process.standardError = handle
            process.standardInput = FileHandle.nullDevice
            process.currentDirectoryURL = engineDir
            process.terminationHandler = { [weak self] finished in
                let status = finished.terminationStatus
                Task { @MainActor in self?.ended(status: status, log: log) }
            }
            try process.run()
            self.process = process
            state = .starting(Date())
            watchForWindow()
        } catch {
            state = .failed(error.localizedDescription)
        }
    }

    private func ended(status: Int32, log: URL) {
        windowTimer?.invalidate()
        process = nil
        queued.removeAll()
        if status == 0 {
            state = .ready
            onEnded?(true)
        } else {
            let tail = (try? String(contentsOf: log, encoding: .utf8))?
                .split(separator: "\n").suffix(3).joined(separator: "\n") ?? ""
            state = .failed(t(.errorExited) + (tail.isEmpty ? "" : "\n\n" + tail))
            onEnded?(false)
        }
        refresh()
    }

    /// SOLIDWORKS's own windows (its splash, then the frame) belong to the Wine process.
    private func watchForWindow() {
        windowTimer?.invalidate()
        windowTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] timer in
            Task { @MainActor in
                guard let self else { timer.invalidate(); return }
                guard case .starting = self.state else { timer.invalidate(); return }
                if Engine.solidworksWindowOwner() != nil {
                    timer.invalidate()
                    self.state = .running
                    self.onRunning?()
                    if !self.queued.isEmpty {
                        let paths = self.queued
                        self.queued.removeAll()
                        self.forward(paths)
                    }
                }
            }
        }
    }

    static func solidworksWindowOwner() -> pid_t? {
        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]] else { return nil }
        for window in list {
            guard let owner = window[kCGWindowOwnerName as String] as? String, owner.contains("Wine"),
                  (window[kCGWindowLayer as String] as? Int) == 0,
                  let bounds = window[kCGWindowBounds as String] as? [String: Any],
                  let width = bounds["Width"] as? Double, let height = bounds["Height"] as? Double,
                  width >= 400, height >= 250,
                  let pid = window[kCGWindowOwnerPID as String] as? pid_t else { continue }
            return pid
        }
        return nil
    }

    func showSolidworks() {
        if let pid = Engine.solidworksWindowOwner() {
            NSRunningApplication(processIdentifier: pid)?.activate()
        }
    }

    // MARK: Documents from Finder

    /// Windows path of a Mac file: the session maps the home folder as H: (and the workspace as W:).
    func windowsPath(_ url: URL) -> String? {
        let path = url.resolvingSymlinksInPath().path
        var roots: [(String, String)] = []
        if let workspace = loadConfig()?["local_workspace"] as? String {
            roots.append((URL(fileURLWithPath: workspace).resolvingSymlinksInPath().path, "W:"))
        }
        roots.append((files.homeDirectoryForCurrentUser.resolvingSymlinksInPath().path, "H:"))
        for (root, drive) in roots where path == root || path.hasPrefix(root + "/") {
            let relative = path.dropFirst(root.count).replacingOccurrences(of: "/", with: "\\")
            return drive + (relative.isEmpty ? "\\" : relative)
        }
        return nil
    }

    func open(_ urls: [URL]) {
        let paths = urls.compactMap(windowsPath)
        if paths.count < urls.count { alert = t(.errorOutsideHome) }
        guard !paths.isEmpty else { return }
        switch state {
        case .running: forward(paths)
        case .starting: queued += paths
        case .setup: break
        default: launch(models: paths)
        }
    }

    /// The running session's bridge opens them (launch.py --open-in-running).
    private func forward(_ paths: [String]) {
        guard let python = Engine.python() else { return }
        let script = engineDir.appendingPathComponent("launch.py").path
        let config = sessionConfig.path
        Task.detached {
            for attempt in 0..<20 {
                let process = Process()
                process.executableURL = python
                process.arguments = [script, "--config", config, "--open-in-running"] + paths
                process.standardOutput = FileHandle.nullDevice
                process.standardError = FileHandle.nullDevice
                guard (try? process.run()) != nil else { return }
                process.waitUntilExit()
                if process.terminationStatus == 0 { break }
                // The bridge attaches once SOLIDWORKS registers its automation object.
                try? await Task.sleep(nanoseconds: UInt64(attempt < 5 ? 2 : 5) * 1_000_000_000)
            }
            await MainActor.run { self.showSolidworks() }
        }
    }

    // MARK: Finder integration

    var plugIns: [URL] {
        ["SOLIDWORKSThumbnail.appex", "SOLIDWORKSPreview.appex"].map {
            Bundle.main.builtInPlugInsURL!.appendingPathComponent($0)
        }
    }

    /// Our declared type for an extension and the one Finder resolves the extension to: another app
    /// (Shapr3D, a viewer) may declare its own type for .sldprt and friends and win. Types left behind
    /// by apps that are gone are not used by Finder, and claiming them would only ask the user again.
    nonisolated static func finderTypes(for ext: String) -> [UTType] {
        var types = [UTType("com.solidworks." + ext)].compactMap { $0 }
        if let preferred = UTType(filenameExtension: ext), !preferred.isDynamic, !types.contains(preferred) {
            types.append(preferred)
        }
        return types
    }

    func contentTypes() -> [UTType] { documentExtensions.flatMap { Engine.finderTypes(for: $0) } }

    /// The default app is recorded by bundle identifier, so any copy of this app counts.
    nonisolated static func isThisApp(_ url: URL?) -> Bool {
        guard let url else { return false }
        return Bundle(url: url)?.bundleIdentifier == Bundle.main.bundleIdentifier
    }

    nonisolated static func finderIntegrationReady() async -> Bool {
        for ext in ["sldprt", "sldasm", "slddrw"] {
            for type in finderTypes(for: ext) where !isThisApp(NSWorkspace.shared.urlForApplication(toOpen: type)) {
                return false
            }
        }
        let listing = Engine.run("/usr/bin/pluginkit", ["-m", "-i", "\(Bundle.main.bundleIdentifier!).quicklook.thumbnail"])
        return listing.contains("+") || listing.contains(Bundle.main.bundleIdentifier!)
    }

    /// Registers the app and its Quick Look extensions and makes it the default for SOLIDWORKS documents.
    func repairFinder() async {
        let app = Bundle.main.bundleURL
        _ = Engine.run("/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister",
                       ["-f", app.path])
        for plugIn in plugIns {
            _ = Engine.run("/usr/bin/pluginkit", ["-a", plugIn.path])
            if let id = Bundle(url: plugIn)?.bundleIdentifier {
                _ = Engine.run("/usr/bin/pluginkit", ["-e", "use", "-i", id])
            }
        }
        for type in contentTypes() where !Engine.isThisApp(NSWorkspace.shared.urlForApplication(toOpen: type)) {
            try? await NSWorkspace.shared.setDefaultApplication(at: app, toOpen: type)
        }
        _ = Engine.run("/usr/bin/qlmanage", ["-r", "cache"])
        defaults.set(Engine.version, forKey: "finderConfiguredVersion")
        finderReady = await Engine.finderIntegrationReady()
    }

    func configureFinderOnFirstRun() {
        Task {
            if defaults.string(forKey: "finderConfiguredVersion") != Engine.version {
                await repairFinder()
            } else if !(await Engine.finderIntegrationReady()) {
                await repairFinder()
            }
        }
    }

    // MARK: Helpers

    nonisolated static func run(_ tool: String, _ arguments: [String]) -> String {
        let process = Process()
        let pipe = Pipe()
        process.executableURL = URL(fileURLWithPath: tool)
        process.arguments = arguments
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        guard (try? process.run()) != nil else { return "" }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return String(decoding: data, as: UTF8.self)
    }

    /// A native arm64 Python 3.11 or later, which launch.py requires (looked up once).
    nonisolated static func python() -> URL? { pythonPath }

    nonisolated static let pythonPath: URL? = findPython()

    nonisolated private static func findPython() -> URL? {
        var candidates = ["/opt/homebrew/bin/python3"]
        candidates += (11...16).reversed().map { "/opt/homebrew/opt/python@3.\($0)/bin/python3.\($0)" }
        candidates += ["/usr/local/bin/python3", "/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
                       "/usr/bin/python3"]
        for path in candidates where FileManager.default.isExecutableFile(atPath: path) {
            let answer = run(path, ["-c", "import platform,sys;print(sys.version_info>=(3,11) and platform.machine()=='arm64')"])
            if answer.hasPrefix("True") { return URL(fileURLWithPath: path) }
        }
        return nil
    }
}

struct LaunchError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}
