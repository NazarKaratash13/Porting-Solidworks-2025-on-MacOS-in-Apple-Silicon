import AppKit

/// A SOLIDWORKS found in a prefix by programs.py.
struct FoundProgram: Codable, Equatable {
    let year: Int
    let version: String
    let program: String
    /// Whether its Toolbox has models; only a scan tells.
    var toolbox: Bool?
}

/// An installed SOLIDWORKS: the setup at the top level of config.json, or one of its "programs".
struct InstalledProgram: Identifiable, Equatable {
    static let main = "main"
    let id: String
    let year: Int
    let version: String?
    let prefix: String
    let program: String

    var name: String { "SOLIDWORKS \(year)" }
    var folder: URL { URL(fileURLWithPath: prefix, isDirectory: true) }
    var executable: URL { folder.appendingPathComponent(program) }
}

/// config.json: the main setup stays at its top level, where earlier launchers and the MCP server read it.
/// Other versions are in "programs", and "active_program" names the one that opens documents.
enum ProgramConfig {
    static let years = 2019...2027
    static let tested = 2025
    static let defaultProgram = "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe"
    /// What belongs to one program. Everything else is common to all of them.
    static let own: Set<String> = ["prefix", "program", "year", "version", "product_name", "lock",
                                   "expected_sldworks_sha256", "original_sidecars"]

    private static func others(_ config: [String: Any]) -> [[String: Any]] {
        (config["programs"] as? [[String: Any]] ?? []).filter { $0["id"] is String && $0["prefix"] is String }
    }

    static func programs(_ config: [String: Any]) -> [InstalledProgram] {
        var entries = others(config)
        if config["prefix"] is String {
            entries.insert(config.merging(["id": InstalledProgram.main]) { $1 }, at: 0)
        }
        return entries.map {
            InstalledProgram(id: $0["id"] as! String, year: $0["year"] as? Int ?? tested, version: $0["version"] as? String,
                             prefix: $0["prefix"] as! String, program: $0["program"] as? String ?? defaultProgram)
        }
    }

    static func active(_ config: [String: Any]) -> String {
        let chosen = config["active_program"] as? String
        return others(config).contains { $0["id"] as? String == chosen } ? chosen! : InstalledProgram.main
    }

    /// The configuration of the program in use, as launch.py reads it.
    static func session(_ config: [String: Any]) -> [String: Any]? {
        let id = active(config)
        var session = config
        if let entry = others(config).first(where: { $0["id"] as? String == id }) {
            session = session.filter { !own.contains($0.key) }.merging(entry) { $1 }
        }
        for key in ["programs", "active_program", "id"] { session[key] = nil }
        return session["runtime_app"] is String && session["prefix"] is String ? session : nil
    }

    /// Adds an installed version; without a main setup it becomes one. Returns its id.
    static func add(_ found: FoundProgram, prefix: String, to config: inout [String: Any]) -> String {
        if let known = programs(config).first(where: { $0.prefix == prefix && $0.program == found.program }) {
            return known.id
        }
        let entry: [String: Any] = ["prefix": prefix, "program": found.program, "year": found.year, "version": found.version]
        guard config["prefix"] is String else {
            config.merge(entry) { $1 }
            return InstalledProgram.main
        }
        let taken = Set(programs(config).map(\.id))
        let name = "solidworks-\(found.year)"
        let id = ([name] + (2...99).map { "\(name)-\($0)" }).first { !taken.contains($0) }!
        config["programs"] = others(config) + [entry.merging(["id": id]) { $1 }]
        return id
    }

    static func remove(_ id: String, from config: inout [String: Any]) {
        config["programs"] = others(config).filter { $0["id"] as? String != id }
        if config["active_program"] as? String == id { config["active_program"] = nil }
    }
}

/// One line of the output of programs.py.
struct ToolMessage: Decodable {
    struct Scan: Decodable {
        let prefix: String
        let programs: [FoundProgram]
    }

    var stage: String?
    var bytes: Int64?
    var total: Int64?
    var finished: Bool?
    var error: String?
    var detail: String?
    var path: String?
    var left: String?
    var prefix: String?
    var service_pack: String?
    var count: Int?
    var programs: [FoundProgram]?
    var new: [FoundProgram]?
    var prefixes: [Scan]?

    var fraction: Double? { bytes.flatMap { bytes in total.map { Double(bytes) / Double(max($0, 1)) } } }
}

/// Only for display. Install and move operations still check actual disk capacity.
struct SizeRefresh {
    private var last: (paths: Set<String>, time: ContinuousClock.Instant)?

    mutating func begin(_ paths: Set<String>, force: Bool, now: ContinuousClock.Instant = .now) -> Bool {
        if !force, let last, last.paths == paths, now - last.time < .seconds(60) { return false }
        last = (paths, now)
        return true
    }
}

/// Installs, moves and switches the programs of the launcher.
@MainActor
final class ProgramManager: ObservableObject {
    enum Work: Equatable {
        case installing(Int, stage: String)
        case moving(String, stage: String, fraction: Double?)
        case toolbox(String, stage: String, fraction: Double?)
        case preparing(String, fraction: Double?)
    }

    @Published private(set) var programs: [InstalledProgram] = []
    @Published private(set) var active = InstalledProgram.main
    @Published private(set) var runtime: String?
    @Published private(set) var workspace: String?
    @Published private(set) var sizes: [String: Int64] = [:]
    @Published private(set) var missing: Set<String> = []
    /// Whether the Toolbox of a program has models, by the program's path.
    @Published private(set) var toolbox: [String: Bool] = [:]
    @Published private(set) var work: Work? { didSet { engine.blocked = work != nil || engine.installingUpdate } }

    private unowned let engine: Engine
    private var process: Process?
    private var sizing: Task<Void, Never>?
    private var sizeRefresh = SizeRefresh()
    private var scanInProgress = false

    init(engine: Engine) {
        self.engine = engine
        refresh()
    }

    var activeProgram: InstalledProgram? { programs.first { $0.id == active } }

    func refresh(sizes measure: Bool = false, reuseSizes: Bool = false) {
        let config = engine.readConfig()
        engine.refreshYear(config)
        programs = ProgramConfig.programs(config)
        active = ProgramConfig.active(config)
        runtime = config["runtime_app"] as? String
        workspace = (config["local_workspace"] as? String).map { ($0 as NSString).expandingTildeInPath }
        let paths = Set(programs.map(\.prefix) + [runtime, workspace].compactMap { $0 })
        Task.detached {
            let gone = Set(paths.filter { !FileManager.default.fileExists(atPath: $0) })
            await MainActor.run { self.missing = gone }
        }
        guard measure, work == nil, sizeRefresh.begin(paths, force: !reuseSizes) else { return }
        sizing?.cancel()
        sizing = Task {
            for path in paths.sorted() where !Task.isCancelled {
                let size = await Task.detached(priority: .utility) { () -> Int64? in
                    Engine.run("/usr/bin/du", ["-sk", path]).split(separator: "\t").first.flatMap { Int64($0) }.map { $0 * 1024 }
                }.value
                guard !Task.isCancelled else { return }
                if sizes[path] != size { sizes[path] = size }
            }
        }
    }

    /// Versions already installed in the known prefixes, which earlier launchers did not record.
    func scan() async {
        guard !scanInProgress, work == nil, !programs.isEmpty else { return }
        scanInProgress = true
        defer { scanInProgress = false }
        // The first Python lookup runs an interpreter. Do it off the main thread.
        _ = await Task.detached(priority: .utility) { Engine.python() }.value
        let known = programs
        guard !known.isEmpty, work == nil,
              let answer = await tool(["scan"] + Set(known.map(\.prefix)).sorted(), record: false),
              let found = answer.prefixes, work == nil, programs == known else { return }
        for scan in found {
            for program in scan.programs { toolbox[scan.prefix + "/" + program.program] = program.toolbox }
        }
        guard let main = known.first(where: { $0.id == InstalledProgram.main }),
              let match = found.first(where: { $0.prefix == main.prefix })?.programs.first(where: { $0.program == main.program }),
              main.year != match.year || main.version != match.version else { return }
        try? engine.updateConfig { config in
            config["year"] = match.year
            config["version"] = match.version
        }
        refresh()
    }

    func use(_ program: InstalledProgram) {
        guard !engine.isBusy, work == nil else { return }
        try? engine.updateConfig { $0["active_program"] = program.id == InstalledProgram.main ? nil : program.id }
        refresh()
        engine.refresh()
    }

    /// Takes a version off the list. Its files stay where they are.
    func remove(_ program: InstalledProgram) {
        guard program.id != InstalledProgram.main, work == nil, program.id != active || !engine.isBusy else { return }
        try? engine.updateConfig { ProgramConfig.remove(program.id, from: &$0) }
        refresh()
        engine.refresh()
    }

    /// Adds the versions found in a prefix that was set up elsewhere.
    func add(prefix: URL) async {
        let folder = prefix.resolvingSymlinksInPath()
        guard let answer = await tool(["scan", folder.path], record: false) else { return }
        add(answer.prefixes?.first?.programs ?? [], prefix: folder.path, none: .programNotFound)
    }

    private func add(_ found: [FoundProgram], prefix: String, none: PanelKey) {
        guard !found.isEmpty else {
            engine.alert = engine.t(none)
            return
        }
        do {
            try engine.updateConfig { config in
                for program in found { _ = ProgramConfig.add(program, prefix: prefix, to: &config) }
            }
        } catch { engine.alert = error.localizedDescription }
        refresh(sizes: true)
        engine.refresh()
    }

    // MARK: Installing

    /// Where a new version goes inside the folder the user chose: its own prefix.
    static func place(for year: Int, in folder: URL) -> URL {
        let names = ["SOLIDWORKS \(year)"] + (2...99).map { "SOLIDWORKS \(year) (\($0))" }
        return names.map { folder.appendingPathComponent($0, isDirectory: true) }
            .first { !FileManager.default.fileExists(atPath: $0.path) }
            ?? folder.appendingPathComponent("SOLIDWORKS \(year)-\(UUID().uuidString)", isDirectory: true)
    }

    /// Runs an installer the user downloaded from SOLIDWORKS in a prefix of its own (InstallWizard), and waits.
    /// The new installation's prefix, or nil after a problem the user has been told about or a cancel.
    func installAndWait(year: Int, installer: URL, prefix: URL, locale: String? = nil) async -> String? {
        guard engine.readyToManage, work == nil, !engine.ansys.busy else {
            engine.alert = engine.t(.problemWorking)
            return nil
        }
        work = .installing(year, stage: "prefix")
        return await install(year: year, installer: installer, prefix: prefix, locale: locale)
    }

    private func install(year: Int, installer: URL, prefix: URL, locale: String?) async -> String? {
        let arguments = ["install", "--config", engine.userConfig.path,
                         "--release", engine.engineDir.appendingPathComponent("cadnativeui").path,
                         "--cache", engine.runtimeCache.path, "--prefix", prefix.path, "--installer", installer.path,
                         "--kit-year", String(year), "--new-prefix"] + (locale.map { ["--locale", $0] } ?? [])
        let answer = await tool(arguments) { message in
            if let stage = message.stage { self.work = .installing(year, stage: stage) }
        }
        work = nil
        guard let answer, let path = answer.prefix else { return nil }
        add(answer.new ?? [], prefix: path, none: .installedNothing)
        return path
    }

    /// A program of the user's runs (`running`), so a second one is refused and `cancel()` stops it.
    var running: Bool { process != nil && work == nil }

    /// Runs a Windows program of the user's with the generic profile (programs.py run) and waits until it and
    /// what it started have quit. nil when it ended well, else the text to show.
    func runOther(prefix: URL, program: URL) async -> String? {
        guard process == nil, work == nil else { return engine.t(.problemWorking) }
        let arguments = ["run", "--config", engine.userConfig.path,
                         "--release", engine.engineDir.appendingPathComponent("cadnativeui").path,
                         "--cache", engine.runtimeCache.path,
                         "--overlay", engine.engineDir.appendingPathComponent("overlay").path,
                         "--prefix", prefix.path, program.path]
        let previous = engine.alert
        engine.alert = nil
        let answer = await tool(arguments)
        // tool() has put the reason into the alert; the new launcher shows it itself. A stop by the user
        // (cancel) leaves none.
        let reason = answer?.finished == true ? nil : engine.alert
        engine.alert = previous
        return reason
    }

    /// Unpacks the Toolbox models of an installation kit, which the user chose, for an installed version.
    func addToolbox(_ kit: URL, to program: InstalledProgram) async {
        guard engine.readyToManage, work == nil else { return }
        work = .toolbox(program.name, stage: "toolbox", fraction: nil)
        let answer = await tool(["toolbox", "--config", engine.userConfig.path,
                                 "--release", engine.engineDir.appendingPathComponent("cadnativeui").path,
                                 "--cache", engine.runtimeCache.path, "--prefix", program.prefix, kit.path]) { message in
            if let stage = message.stage { self.work = .toolbox(program.name, stage: stage, fraction: message.fraction) }
        }
        work = nil
        refresh(sizes: true)
        guard answer != nil else { return }
        await scan()
        engine.notice = engine.t(.toolboxAdded)
    }

    // MARK: Moving

    /// Moves a folder of the installation; programs.py also changes config.json.
    func move(_ path: String, to folder: URL, name: String) async {
        guard engine.readyToManage, work == nil else { return }
        work = .moving(path, stage: "copy", fraction: nil)
        let answer = await tool(["move", "--config", engine.userConfig.path, "--name", name, path, folder.path]) { message in
            guard let stage = message.stage else { return }
            self.work = .moving(path, stage: stage, fraction: message.fraction)
        }
        work = nil
        refresh(sizes: true)
        engine.refresh()
        if let left = answer?.left { engine.notice = engine.t(.moveLeft) + "\n" + left }
    }

    /// How a move, a return or a deletion ended.
    enum MoveEnd: Equatable, Sendable {
        case done(path: String?, left: String?), cancelled, failed(String)
    }

    /// A folder a move has left at its old place, and where its copy is (programs.py `move --keep-old`).
    struct KeptFolder: Equatable, Sendable {
        let old: String
        let current: String
    }

    var keptFolders: [KeptFolder] {
        (engine.readConfig()["moved"] as? [[String: Any]] ?? []).compactMap { record in
            guard let old = record["from"] as? String, let current = record["to"] as? String else { return nil }
            return KeptFolder(old: old, current: current)
        }
    }

    /// Moves a folder and leaves the old one when the files went to another disk.
    func moveKeeping(_ path: String, to folder: URL, name: String,
                     progress: @escaping (String, Double?) -> Void) async -> MoveEnd {
        await folderTool(["move", "--config", engine.userConfig.path, "--keep-old", "--name", name, path, folder.path],
                         path: path, progress: progress)
    }

    /// Returns to a kept folder; its copy is the one left over then.
    func restore(_ kept: KeptFolder) async -> MoveEnd {
        await folderTool(["restore", "--config", engine.userConfig.path, kept.old], path: kept.old) { _, _ in }
    }

    /// Deletes a kept folder, after the user has confirmed it.
    func discard(_ kept: KeptFolder) async -> MoveEnd {
        await folderTool(["discard", "--config", engine.userConfig.path, kept.old], path: kept.old) { _, _ in }
    }

    private func folderTool(_ arguments: [String], path: String,
                            progress: @escaping (String, Double?) -> Void) async -> MoveEnd {
        guard work == nil, !engine.installingUpdate, !engine.ansys.busy, process == nil else {
            return .failed(engine.t(.problemWorking))
        }
        guard engine.readyToManage else { return .failed(engine.t(.problemBusy)) }
        work = .moving(path, stage: "copy", fraction: nil)
        // tool() puts the reason into the alert; the new launcher shows it itself.
        let previous = engine.alert
        engine.alert = nil
        let answer = await tool(arguments) { message in
            guard let stage = message.stage else { return }
            self.work = .moving(path, stage: stage, fraction: message.fraction)
            progress(stage, message.fraction)
        }
        work = nil
        let reason = engine.alert
        engine.alert = previous
        refresh()
        engine.refresh()
        if let answer { return .done(path: answer.path, left: answer.left) }
        return reason.map { .failed($0) } ?? .cancelled
    }

    /// How `prepare` ended: how many .NET parts of the program it compiled.
    enum PrepareEnd: Equatable, Sendable {
        case done(Int), cancelled, failed(String)
    }

    /// Compiles the .NET parts of a program ahead of its next starts (programs.py prepare).
    func prepare(prefix: String, progress: @escaping (Double?) -> Void) async -> PrepareEnd {
        guard work == nil, !engine.installingUpdate, !engine.ansys.busy, process == nil else {
            return .failed(engine.t(.problemWorking))
        }
        guard engine.readyToManage else { return .failed(engine.t(.problemBusy)) }
        work = .preparing(prefix, fraction: nil)
        let previous = engine.alert
        engine.alert = nil
        let answer = await tool(["prepare", "--config", engine.userConfig.path,
                                 "--release", engine.engineDir.appendingPathComponent("cadnativeui").path,
                                 "--cache", engine.runtimeCache.path, "--prefix", prefix]) { message in
            guard message.stage != nil else { return }
            self.work = .preparing(prefix, fraction: message.fraction)
            progress(message.fraction)
        }
        work = nil
        let reason = engine.alert
        engine.alert = previous
        engine.refresh()
        if let answer { return .done(answer.count ?? 0) }
        return reason.map { .failed($0) } ?? .cancelled
    }

    /// Finishes a move that a power cut or a crash interrupted.
    func recover() async {
        guard engine.readConfig()["moving"] != nil else { return }
        _ = await tool(["recover", "--config", engine.userConfig.path])
        refresh()
        engine.refresh()
    }

    func cancel() { process?.terminate() }

    // MARK: programs.py

    static func text(for code: String) -> PanelKey {
        ["busy": .problemBusy, "verify": .problemVerify, "copy": .problemCopy, "missing": .problemMissing,
         "exists": .problemExists, "inside": .problemInside, "media": .problemInstallMedia, "webView": .problemWebView, "webViewPrerequisite": .problemWebViewPrerequisite, "place": .problemPlace, "disk": .problemDisk,
         "write": .problemWrite, "space": .problemSpace, "toolboxKit": .problemToolboxKit,
         "toolboxYear": .problemToolboxYear, "toolboxData": .problemToolboxData][code] ?? .problemFailed
    }

    /// The last message of the tool; nil after a problem, which the user has then been told.
    private func tool(_ arguments: [String], record: Bool = true, returnError: Bool = false, progress: ((ToolMessage) -> Void)? = nil) async -> ToolMessage? {
        guard let python = Engine.python() else {
            engine.alert = engine.t(.errorNoPython)
            return nil
        }
        let process = Process(), output = Pipe()
        process.executableURL = python
        process.arguments = Engine.engineArguments(engine.engineDir.appendingPathComponent("programs.py").path, arguments)
        process.currentDirectoryURL = engine.engineDir
        process.standardOutput = output
        process.standardInput = FileHandle.nullDevice
        process.standardError = record ? (try? engine.newLog("programs"))?.handle ?? FileHandle.nullDevice : FileHandle.nullDevice
        var last: ToolMessage?
        do {
            try process.run()
            if record { self.process = process }
            for try await line in output.fileHandleForReading.bytes.lines {
                guard let message = try? JSONDecoder().decode(ToolMessage.self, from: Data(line.utf8)) else { continue }
                last = message
                progress?(message)
            }
        } catch {
            engine.alert = error.localizedDescription
        }
        if record { self.process = nil }
        if last?.finished == true || returnError { return last }
        if record, last?.error != "cancelled" {
            let detail = last?.detail ?? ""
            engine.alert = engine.t(Self.text(for: last?.error ?? ""))
                + (detail.isEmpty ? "" : "\n\n" + (last?.error == "space"
                    ? ByteCountFormatter.string(fromByteCount: Int64(detail) ?? 0, countStyle: .file) : detail))
        }
        return nil
    }
}
