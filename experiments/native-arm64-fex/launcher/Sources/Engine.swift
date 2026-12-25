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

/// The unit system SOLIDWORKS gives new documents (launch.py, NEW_UNITS).
enum NewUnits: String, CaseIterable, Identifiable {
    case template, mmgs, mks, cgs, ips
    var id: String { rawValue }
    var title: PanelKey {
        switch self { case .template: .unitsTemplate; case .mmgs: .unitsMMGS; case .mks: .unitsMKS; case .cgs: .unitsCGS; case .ips: .unitsIPS }
    }
    var arguments: [String] { self == .template ? [] : ["--new-units", rawValue] }
}

@MainActor
final class Engine: ObservableObject {
    static let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0"
    /// The project page (SWProjectURL, from release.json); none in a bare test build.
    static let projectURL = (Bundle.main.object(forInfoDictionaryKey: "SWProjectURL") as? String).flatMap(URL.init(string:))
    static let releaseURL = projectURL?.appendingPathComponent("releases")

    @Published var state: SessionState = .ready
    @Published var languageChoice: String { didSet { defaults.set(languageChoice, forKey: "launcherLanguage") } }
    @Published var swLanguage: String { didSet { defaults.set(swLanguage, forKey: "swLanguage") } }
    @Published var graphics: GraphicsPreset { didSet { defaults.set(graphics.rawValue, forKey: "graphics") } }
    @Published var smoothView: Bool { didSet { defaults.set(smoothView, forKey: "smoothView") } }
    @Published var newUnits: NewUnits { didSet { defaults.set(newUnits.rawValue, forKey: "newUnits") } }
    @Published var installedSWLanguages: [String] = []
    @Published var finderReady = false
    @Published var alert: String?
    @Published private(set) var lastExitStatus: Int32?
    private(set) var lastLog: URL?
    /// What launch.py has written about the start of the session (LaunchSteps in launcher_runtime.py).
    @Published private(set) var launchSteps = ""
    /// The bridge of the session has taken the documents this launcher had for it.
    @Published private(set) var documentsSent = false
    @Published var installingUpdate = false { didSet { blocked = installingUpdate || manager.work != nil } }
    @Published var notice: String?
    @Published private(set) var recents: [RecentFile] = []
    @Published private(set) var designTables: [DesignTable] = []
    /// Excel design tables, and whether changes made in SOLIDWORKS go into the workbook.
    @Published var tablesOn = true { didSet { if tablesOn != oldValue { saveTableSettings() } } }
    @Published var tablesUpdate = true { didSet { if tablesUpdate != oldValue { saveTableSettings() } } }
    /// An update, an installation or a move is under way: SOLIDWORKS does not start now.
    @Published var blocked = false
    private(set) lazy var manager = ProgramManager(engine: self)
    private(set) lazy var ansys = AnsysManager(engine: self)

    private let defaults = UserDefaults.standard
    private let files = FileManager.default
    private var process: Process?
    private var windowTimer: Timer?
    private var listRefresh: Task<Void, Never>?
    private var queued: [String] = []
    private var setupDocuments: [URL] = []
    private var forwarding: CADSession?
    var onRunning: (() -> Void)?
    var onEnded: ((Bool) -> Void)?

    let support = Engine.folder("Library/Application Support/SOLIDWORKS ARM64" + (Engine.testBuild ? " Test" : ""), test: "support")
    let logs = Engine.folder("Library/Logs/SOLIDWORKS-ARM64" + (Engine.testBuild ? "-Test" : ""), test: "logs")

    static var reviewBuild: Bool { reviewRoot != nil }
    /// "SOLIDWORKS 2025 Test" (build-app.py --test-build): it sits beside the installed launcher with its own
    /// settings, programs and logs, and leaves Finder alone.
    static let testBuild = Bundle.main.object(forInfoDictionaryKey: "SWTestBuild") as? Bool ?? false
    /// Finder's default app and Quick Look stay with the installed launcher in review and test builds.
    static var changesFinder: Bool { !reviewBuild && !testBuild }
    private static let reviewRoot = (Bundle.main.object(forInfoDictionaryKey: "SWLauncherReviewRoot") as? String)
        .flatMap { $0.hasPrefix("/") ? $0 : nil }

    /// A test copy of the launcher keeps its settings and logs in the folder SOLIDWORKS_LAUNCHER_TEST names.
    private static func folder(_ path: String, test: String) -> URL {
        if let root = reviewRoot ?? ProcessInfo.processInfo.environment["SOLIDWORKS_LAUNCHER_TEST"], root.hasPrefix("/") {
            return URL(fileURLWithPath: root).appendingPathComponent(test, isDirectory: true)
        }
        return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(path, isDirectory: true)
    }
    var userConfig: URL { support.appendingPathComponent("config.json") }
    var sessionConfig: URL { support.appendingPathComponent("session.json") }
    var usageFile: URL { support.appendingPathComponent("usage.json") }
    var stepsFile: URL { support.appendingPathComponent("launch-steps.jsonl") }
    var recentsFile: URL { support.appendingPathComponent("recents.json") }
    /// The engine keeps its Wine trees here, and beside it the menu icons and design-tables.
    var runtimeCache: URL { support.appendingPathComponent("runtime", isDirectory: true) }
    var tablesFolder: URL { support.appendingPathComponent("design-tables", isDirectory: true) }
    var engineDir: URL { Bundle.main.resourceURL!.appendingPathComponent("engine", isDirectory: true) }

    init() {
        languageChoice = defaults.string(forKey: "launcherLanguage") ?? "system"
        swLanguage = defaults.string(forKey: "swLanguage") ?? "auto"
        graphics = GraphicsPreset(rawValue: defaults.string(forKey: "graphics") ?? "") ?? .maximum
        smoothView = defaults.bool(forKey: "smoothView")
        newUnits = NewUnits(rawValue: defaults.string(forKey: "newUnits") ?? "") ?? .template
        let tables = readConfig()["design_tables"] as? [String: Any]
        tablesOn = tables?["enabled"] as? Bool ?? true
        tablesUpdate = tables?["update_table"] as? Bool ?? true
        refresh()
    }

    var language: UILanguage { UILanguage(rawValue: languageChoice) ?? .system }

    /// Installed SOLIDWORKS languages, plus the saved choice while the prefix has not been read yet.
    var swLanguageOptions: [String] {
        swLanguage == "auto" || installedSWLanguages.contains(swLanguage)
            ? installedSWLanguages : installedSWLanguages + [swLanguage]
    }

    func t(_ key: Key) -> String { strings[language]?[key] ?? strings[.english]![key]! }
    func t(_ key: PanelKey) -> String { panelText(key, language) }

    // MARK: Configuration

    /// config.json as it is, with every program in it.
    func readConfig() -> [String: Any] {
        guard let data = try? Data(contentsOf: userConfig) else { return [:] }
        return (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
    }

    func updateConfig(_ change: (inout [String: Any]) -> Void) throws {
        var config = readConfig()
        // A file that is there but cannot be read is not replaced by an empty one.
        if config.isEmpty, files.fileExists(atPath: userConfig.path) { throw LaunchError(t(.problemConfig)) }
        change(&config)
        try files.createDirectory(at: support, withIntermediateDirectories: true)
        let data = try JSONSerialization.data(withJSONObject: config, options: [.prettyPrinted, .sortedKeys])
        try data.write(to: userConfig, options: .atomic)
        try files.setAttributes([.posixPermissions: 0o600], ofItemAtPath: userConfig.path)
    }

    /// The configuration of the program in use.
    func loadConfig() -> [String: Any]? { ProgramConfig.session(readConfig()) }

    @Published private(set) var year = ProgramConfig.tested
    func refreshYear(_ config: [String: Any]) {
        let active = ProgramConfig.session(config)?["year"] as? Int ?? ProgramConfig.tested
        if active != year { year = active }
    }
    var productName: String { "SOLIDWORKS \(year)" }

    func refresh() {
        guard let config = loadConfig() else {
            if !isBusy { state = .setup }
            return
        }
        if state == .setup { state = .ready }
        refreshLists()
        // Off the main thread: a prefix in Documents or Desktop waits for the macOS privacy prompt.
        let lang = URL(fileURLWithPath: config["prefix"] as! String)
            .appendingPathComponent(config["program"] as? String ?? ProgramConfig.defaultProgram)
            .deletingLastPathComponent().appendingPathComponent("lang", isDirectory: true)
        Task.detached {
            let ready = await Engine.finderIntegrationReady()
            await MainActor.run { self.finderReady = ready }
        }
        Task.detached {
            // Unreadable (access not granted yet): keep the saved choice and show it as it is.
            guard let found = try? FileManager.default.contentsOfDirectory(atPath: lang.path) else { return }
            let languages = found.filter { name in
                var directory: ObjCBool = false
                return swLanguageNames[name] != nil && FileManager.default.fileExists(
                    atPath: lang.appendingPathComponent(name).path, isDirectory: &directory) && directory.boolValue
            }.sorted {
                ($0 == "english" ? "" : swLanguageNames[$0]!) < ($1 == "english" ? "" : swLanguageNames[$1]!)
            }
            await MainActor.run {
                guard self.loadConfig()?["prefix"] as? String == config["prefix"] as? String else { return }
                self.installedSWLanguages = languages
            }
        }
    }

    func saveRuntime(_ app: URL) throws {
        let app = app.resolvingSymlinksInPath()
        guard SetupRuntime.usable(app) else { throw LaunchError(t(.setupNeeded)) }
        try updateConfig { $0["runtime_app"] = app.path }
        manager.refresh()
    }

    func saveSetup(runtime: URL, prefix: URL) throws {
        let runtime = runtime.resolvingSymlinksInPath().path, prefix = prefix.resolvingSymlinksInPath().path
        try updateConfig { config in
            if config["prefix"] as? String != prefix {
                // What was recorded about another installation does not hold for this one.
                for key in ProgramConfig.own { config[key] = nil }
            }
            config["runtime_app"] = runtime
            config["prefix"] = prefix
            config["active_program"] = nil
        }
        installedSWLanguages = []
        refresh()
        manager.refresh(sizes: true)
        Task { await manager.scan() }
        if !setupDocuments.isEmpty {
            let urls = setupDocuments
            setupDocuments.removeAll()
            open(urls)
        }
    }

    /// The private config plus this bundle's engine: launch.py reads it.
    @discardableResult private func writeSessionConfig() throws -> [String: Any] {
        guard var config = loadConfig() else { throw LaunchError(t(.setupNeeded)) }
        let compat = engineDir.appendingPathComponent("compat")
        let sums = try JSONSerialization.jsonObject(with: Data(contentsOf: compat.appendingPathComponent("checksums.json"))) as? [String: String] ?? [:]
        config["overlay"] = engineDir.appendingPathComponent("overlay").path
        config["wbemprox.dll"] = compat.appendingPathComponent("wbemprox.dll").path
        config["msvcp140_atomic_wait.dll"] = compat.appendingPathComponent("msvcp140_atomic_wait.dll").path
        config["shutdown_helper"] = compat.appendingPathComponent("WpfShutdownProfiler.dll").path
        config["shutdown_helper_sha256"] = sums["WpfShutdownProfiler.dll"]
        // Wine's glu32 has no NURBS renderer (SOLIDWORKS stopped at an assert when an Equation Driven
        // Curve was selected); the engine's has Mesa GLU's. "glu32_nurbs": false in config.json keeps Wine's.
        config["glu32.dll"] = sums["glu32.dll"] != nil && config["glu32_nurbs"] as? Bool != false
            ? compat.appendingPathComponent("glu32.dll").path : nil
        config["cadnativeui_release"] = engineDir.appendingPathComponent("cadnativeui").path
        config["runtime_cache"] = runtimeCache.path
        config["usage_file"] = usageFile.path
        config["steps_file"] = stepsFile.path
        // What went wrong in a session is written down here (incidents.py). "incidents": false in config.json: nothing.
        config["incidents"] = config["incidents"] as? Bool == false ? nil : logs.appendingPathComponent("incidents", isDirectory: true).path
        config["print_jobs"] = support.appendingPathComponent("print-jobs", isDirectory: true).path
        if config["home_drive"] == nil { config["home_drive"] = "H" }
        if config["root_drive"] == nil { config["root_drive"] = "Z" }
        try files.createDirectory(at: support, withIntermediateDirectories: true)
        let data = try JSONSerialization.data(withJSONObject: config, options: [.prettyPrinted, .sortedKeys])
        try data.write(to: sessionConfig, options: .atomic)
        return config
    }

    /// A private log file in the folder the Logs button shows.
    func newLog(_ kind: String) throws -> (url: URL, handle: FileHandle) {
        try files.createDirectory(at: logs, withIntermediateDirectories: true)
        let stamp = ISO8601DateFormatter().string(from: Date()).replacingOccurrences(of: ":", with: "-")
        let log = logs.appendingPathComponent("\(kind)-\(stamp).log")
        files.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
        return (log, try FileHandle(forWritingTo: log))
    }

    // MARK: Recent documents and design tables

    /// The drives of a session, as windowsPath uses them.
    private func drives(_ config: [String: Any]) -> [String: URL] {
        var drives: [String: URL] = [:]
        let home = config["home_drive"] as? String ?? "H"
        if home.count == 1 { drives[home.uppercased()] = files.homeDirectoryForCurrentUser }
        let root = config["root_drive"] as? String ?? "Z"
        if root.count == 1, drives[root.uppercased()] == nil { drives[root.uppercased()] = URL(fileURLWithPath: "/") }
        if let workspace = config["local_workspace"] as? String {
            drives["W"] = URL(fileURLWithPath: (workspace as NSString).expandingTildeInPath)
        }
        return drives
    }

    /// Off the main thread: a prefix in Documents waits for the macOS privacy prompt.
    func refreshLists() {
        let raw = readConfig()
        let config = ProgramConfig.session(raw), drives = drives(raw), file = recentsFile, tables = tablesFolder
        let prefix = config?["prefix"] as? String, year = config?["year"] as? Int ?? ProgramConfig.tested
        if self.year != year { self.year = year }
        listRefresh?.cancel()
        listRefresh = Task.detached(priority: .utility) { [weak self] in
            guard !Task.isCancelled else { return }
            let found = RecentFiles.read(file).files(prefix: prefix, year: year, drives: drives)
            guard !Task.isCancelled else { return }
            let linked = DesignTable.read(tables, prefix: prefix, drives: drives)
            guard let self else { return }
            await MainActor.run {
                guard !Task.isCancelled else { return }
                if self.recents != found { self.recents = found }
                if self.designTables != linked { self.designTables = linked }
            }
        }
    }

    private func recordRecents(_ change: (inout RecentFiles) -> Void) {
        var recent = RecentFiles.read(recentsFile)
        change(&recent)
        recent.write(recentsFile)
        refreshLists()
    }

    func hideRecent(_ file: RecentFile) { recordRecents { $0.hide(file.url) } }

    /// The running session reads session.json again when it changes.
    private func saveTableSettings() {
        do {
            try updateConfig {
                var value = $0["design_tables"] as? [String: Any] ?? [:]  // keeps "live", which has no switch
                value["enabled"] = tablesOn
                value["update_table"] = tablesUpdate
                $0["design_tables"] = value
            }
            if isBusy { try writeSessionConfig() }
        } catch { alert = error.localizedDescription }
    }

    /// Asks the running session for the design table of the document in front, like the SOLIDWORKS command.
    func editDesignTable() {
        let requests = tablesFolder.appendingPathComponent("requests", isDirectory: true)
        do {
            try files.createDirectory(at: requests, withIntermediateDirectories: true)
            let name = UUID().uuidString
            let draft = requests.appendingPathComponent(name)
            try Data("table\n".utf8).write(to: draft)
            try files.moveItem(at: draft, to: requests.appendingPathComponent(name + ".request"))
            showSolidworks()
        } catch { alert = error.localizedDescription }
    }

    // MARK: Session

    /// Nothing runs, so that files of the installation can be changed.
    var readyToManage: Bool { !isBusy && !installingUpdate && liveSession == nil }

    var isBusy: Bool {
        switch state { case .starting, .running: true; default: false }
    }

    func launch(models: [String] = []) {
        guard !isBusy, !installingUpdate else { return }
        guard manager.work == nil else {
            alert = t(.problemWorking)
            return
        }
        if resumeSession() {
            queued += models
            forwardQueued()
            return
        }
        do {
            let config = try writeSessionConfig()
            for key in ["prefix", "runtime_app"] {
                if let path = config[key] as? String, !files.fileExists(atPath: path) {
                    throw LaunchError(t(.problemMissing) + "\n" + path)  // such as a disk that is not connected
                }
            }
            guard let python = Engine.python() else { throw LaunchError(t(.errorNoPython)) }
            let (log, handle) = try newLog("session")
            var arguments = Engine.engineArguments(engineDir.appendingPathComponent("launch.py").path,
                                                   ["--config", sessionConfig.path, "--graphics", graphics.rawValue])
            if smoothView && graphics != .compatible { arguments.append("--smooth-view") }
            arguments += newUnits.arguments
            let requestedLanguage = swLanguage
            if requestedLanguage == "auto" {
                arguments += ["--preferred-languages", Locale.preferredLanguages.joined(separator: ",")]
            } else {
                arguments += ["--sw-language", requestedLanguage]
            }
            let process = Process()
            process.executableURL = python
            // The guest command line can ignore a batch of model paths on cold start.
            // Route those documents through the same COM bridge used by a running session.
            process.arguments = arguments
            process.standardOutput = handle
            process.standardError = handle
            process.standardInput = FileHandle.nullDevice
            process.currentDirectoryURL = engineDir
            process.terminationHandler = { [weak self] finished in
                let status = finished.terminationStatus
                Task { @MainActor in self?.ended(status: status, log: log) }
            }
            try? files.removeItem(at: stepsFile)  // of the session before
            launchSteps = ""
            documentsSent = false
            try process.run()
            self.process = process
            queued += models
            lastExitStatus = nil
            state = .starting(Date())
            watchForWindow()
        } catch {
            state = .failed(error.localizedDescription)
        }
    }

    private func ended(status: Int32, log: URL) {
        windowTimer?.invalidate()
        process = nil
        forwarding = nil
        queued.removeAll()
        lastExitStatus = status == 0 ? nil : status
        lastLog = log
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

    var liveSession: CADSession? {
        guard let prefix = loadConfig()?["prefix"] as? String else { return nil }
        return CADSession.read(prefix: prefix)
    }

    /// A restarted launcher can reconnect to the supervisor of the configured prefix.
    @discardableResult func resumeSession() -> Bool {
        guard !isBusy, state != .setup, let session = liveSession else { return false }
        documentsSent = false
        readSteps()
        state = session.hasWindow ? .running : .starting(Date())
        watchForWindow()
        return true
    }

    private func readSteps() {
        let text = (try? String(contentsOf: stepsFile, encoding: .utf8)) ?? ""
        if text != launchSteps { launchSteps = text }
    }

    /// SOLIDWORKS is ready, or nobody can tell any more. A session without steps is one of an older launcher.
    private var startWatched: Bool { launchSteps.isEmpty || launchSteps.contains(#""step": "ready""#) }

    private func watchForWindow() {
        windowTimer?.invalidate()
        windowTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] timer in
            Task { @MainActor in
                guard let self else { timer.invalidate(); return }
                let session = self.liveSession
                self.readSteps()
                if self.process == nil && session == nil {
                    timer.invalidate()
                    self.forwarding = nil
                    self.queued.removeAll()
                    self.state = .ready
                    self.onEnded?(true)
                    return
                }
                if case .starting = self.state, session?.hasWindow == true {
                    self.state = .running
                    self.onRunning?()
                }
                // A window on another Space can be absent from the onscreen list
                // for the whole session. Delivery depends on the bridge, not focus.
                if let session { self.forwardQueued(session) }
                if self.process != nil && self.state == .running && self.startWatched { timer.invalidate() }
            }
        }
    }

    func showSolidworks() {
        if let pid = liveSession?.pid {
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
        let homeDrive = loadConfig()?["home_drive"] as? String ?? "H"
        if homeDrive.range(of: "^[A-Za-z]$", options: .regularExpression) != nil {
            roots.append((files.homeDirectoryForCurrentUser.resolvingSymlinksInPath().path, homeDrive.uppercased() + ":"))
        }
        // The rest of the Mac (external disks, shares, other folders) is the root drive, Z: by default.
        let rootDrive = loadConfig()?["root_drive"] as? String ?? "Z"
        if rootDrive.range(of: "^[A-Za-z]$", options: .regularExpression) != nil {
            roots.append(("", rootDrive.uppercased() + ":"))
        }
        for (root, drive) in roots where path == root || path.hasPrefix(root + "/") {
            let relative = path.dropFirst(root.count).replacingOccurrences(of: "/", with: "\\")
            return drive + (relative.isEmpty ? "\\" : relative)
        }
        return nil
    }

    func open(_ urls: [URL]) {
        guard !installingUpdate else {
            alert = t(.updateBusy)
            return
        }
        if state == .setup {
            setupDocuments += urls
            return
        }
        let paths = urls.compactMap(windowsPath).filter { !$0.contains("\n") && !$0.contains("\r") }
        if paths.count < urls.count { alert = t(.errorOutsideHome) }
        guard !paths.isEmpty else { return }
        let known = urls.filter { windowsPath($0) != nil }
        recordRecents { $0.record(known) }
        known.forEach(NSDocumentController.shared.noteNewRecentDocumentURL)  // the Dock and the Apple menu
        if !isBusy { resumeSession() }
        switch state {
        case .running, .starting:
            queued += paths
            forwardQueued()
        default:
            launch(models: paths)
        }
    }

    private func forwardQueued(_ observed: CADSession? = nil) {
        guard isBusy, forwarding == nil, !queued.isEmpty,
              let prefix = loadConfig()?["prefix"] as? String,
              let target = observed ?? CADSession.read(prefix: prefix),
              let python = Engine.python() else { return }
        let paths = queued
        queued.removeAll()
        forwarding = target
        let script = engineDir.appendingPathComponent("launch.py").path
        let config = sessionConfig.path
        Task {
            let status = await Task.detached {
                await target.deliverOpen(current: { CADSession.read(prefix: prefix) }) {
                    let relay = Process()
                    relay.executableURL = python
                    relay.arguments = Engine.engineArguments(script, ["--config", config, "--open-in-running"] + paths)
                    relay.standardOutput = FileHandle.nullDevice
                    relay.standardError = FileHandle.nullDevice
                    guard (try? relay.run()) != nil else { return Int32(1) }
                    relay.waitUntilExit()
                    return relay.terminationStatus
                }
            }.value
            guard forwarding == target else { return }
            forwarding = nil
            guard let status, liveSession == target else { return }
            if status == 0 {
                documentsSent = true
                // Receipt confirms a running COM host, not a successfully loaded document.
                // Keep the launcher accessible if there is no visible CAD window yet.
                if case .starting = state { state = .running }
                showSolidworks()
            } else {
                alert = t(.finderOpenFailed)
            }
            forwardQueued(target)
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
        guard Engine.changesFinder else { return }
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
        guard Engine.changesFinder else { return }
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
    nonisolated private static let pythonResolver = PythonResolver()

    nonisolated static func python() -> URL? {
        pythonResolver.find { findPython() }
    }

    private final class PythonResolver: @unchecked Sendable {
        private let lock = NSLock()
        private var value: URL?

        func find(_ lookup: () -> URL?) -> URL? {
            lock.lock()
            defer { lock.unlock() }
            if let value, FileManager.default.isExecutableFile(atPath: value.path) { return value }
            value = lookup()
            return value
        }
    }

    /// The arguments that start launch.py from the bundle. `-B` keeps Python from writing
    /// __pycache__ into Contents/Resources/engine: the code signature does not list such a
    /// file, so after the first launch `codesign --verify` of the installed app would fail.
    nonisolated static func engineArguments(_ script: String, _ rest: [String]) -> [String] {
        ["-E", "-s", "-B", script] + rest
    }

    nonisolated private static func findPython() -> URL? {
        var candidates = Bundle.main.resourceURL.map {
            [$0.appendingPathComponent("python/bin/python3.11").path]
        } ?? []
        candidates.append("/opt/homebrew/bin/python3")
        candidates += (11...16).reversed().map { "/opt/homebrew/opt/python@3.\($0)/bin/python3.\($0)" }
        candidates += ["/usr/local/bin/python3", "/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
                       "/usr/bin/python3"]
        for path in candidates where FileManager.default.isExecutableFile(atPath: path) {
            let answer = run(path, ["-I", "-B", "-c", "import platform,sys;print(sys.version_info>=(3,11) and platform.machine()=='arm64')"])
            if answer.hasPrefix("True") { return URL(fileURLWithPath: path) }
        }
        return nil
    }
}

struct LaunchError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}
