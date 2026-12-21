import AppKit

@MainActor
final class AnsysManager: ObservableObject {
    enum Operation: String { case status, inspect, probe, install, run }
    struct Result: Decodable {
        var installed: Bool?
        var available: Int64?
        var required: Int64?
        var probeRequired: Int64?
        var error: String?
    }

    @Published private(set) var archive: URL?
    @Published private(set) var inventory: Result?
    @Published private(set) var installed = false
    @Published private(set) var operation: Operation?
    @Published private(set) var error: String?
    @Published private(set) var finished: Operation?
    /// Languages of the guest (the installer and Workbench): launcher language id → Wine locale, native name.
    static let languages: [(id: String, locale: String, name: String)] = [
        ("en", "en_US", "English"), ("ru", "ru_RU", "Русский"), ("uk", "uk_UA", "Українська"), ("de", "de_DE", "Deutsch"),
        ("fr", "fr_FR", "Français"), ("es", "es_ES", "Español"), ("it", "it_IT", "Italiano"), ("pt-BR", "pt_BR", "Português (Brasil)"),
        ("pl", "pl_PL", "Polski"), ("fi", "fi_FI", "Suomi"), ("ja", "ja_JP", "日本語"), ("ko", "ko_KR", "한국어"),
        ("zh-Hans", "zh_CN", "简体中文"), ("zh-Hant", "zh_TW", "繁體中文"),
    ]
    static func locale(of id: String?) -> String? { languages.first { $0.id == id }?.locale }

    /// The language chosen next to the media (kept between launches); "" is the system's.
    @Published var language: String = UserDefaults.standard.string(forKey: "SWAnsysLanguage") ?? "" {
        didSet { UserDefaults.standard.set(language, forKey: "SWAnsysLanguage") }
    }
    /// The language of the launch in progress, from the program's settings; wins over `language`.
    var launchLanguage: String?
    private unowned let engine: Engine

    init(engine: Engine) { self.engine = engine }

    var root: URL { engine.support.appendingPathComponent("ansys-student-271", isDirectory: true) }
    var busy: Bool { operation != nil }
    var canInstall: Bool {
        guard let available = inventory?.available, let required = inventory?.required else { return false }
        return available >= required
    }
    var canProbe: Bool {
        guard let available = inventory?.available, let required = inventory?.probeRequired else { return false }
        return available >= required
    }

    func choose(_ url: URL) async {
        guard !busy else { return }
        archive = url
        inventory = nil
        if let result = await invoke(.inspect) { inventory = result }
    }

    func refresh() async {
        guard !busy else { return }
        if let result = await invoke(.status, present: false) { installed = result.installed == true }
    }

    func perform(_ action: Operation) async {
        guard !busy, !engine.installingUpdate else { return }
        guard (action == .probe && canProbe) || (action == .install && canInstall) || (action == .run && installed) else { return }
        if await invoke(action) != nil { finished = action }
        await refresh()
    }

    private func invoke(_ action: Operation, present: Bool = true) async -> Result? {
        guard !busy else { return nil }
        if present { error = nil; finished = nil }
        operation = action
        defer { operation = nil }
        let interpreter = await Task.detached(priority: .utility) { Engine.python() }.value
        guard let python = interpreter else {
            if present { error = engine.t(.errorNoPython) }
            return nil
        }
        let runner = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/AnsysRunner")
        var args = [action.rawValue, "--root", root.path, "--runner", runner.path]
        if let archive { args += ["--archive", archive.path] }
        if action == .probe || action == .install || action == .run,
           let locale = Self.locale(of: action == .run ? (launchLanguage ?? (language.isEmpty ? nil : language)) : (language.isEmpty ? nil : language)) {
            args += ["--locale", locale]
        }
        if action == .probe || action == .install || action == .run {
            guard let runtime = engine.readConfig()["runtime_app"] as? String else {
                error = engine.t(.setupNeeded)
                return nil
            }
            args += ["--runtime", (runtime as NSString).expandingTildeInPath]
        }
        if let limit = Bundle.main.object(forInfoDictionaryKey: "SWAnsysStorageLimit") as? NSNumber {
            args += ["--limit", limit.stringValue]
            for path in Bundle.main.object(forInfoDictionaryKey: "SWAnsysStorageRoots") as? [String] ?? [] {
                args += ["--budget-root", path]
            }
        }
        let arguments = Engine.engineArguments(engine.engineDir.appendingPathComponent("ansys_student.py").path, args)
        let log = root.appendingPathComponent("launcher.log")
        let result = await Task.detached(priority: .utility) { Self.call(python, arguments, log: log) }.value
        if let failure = result.error {
            if present { error = failure }
            return nil
        }
        return result
    }

    private nonisolated static func call(_ python: URL, _ arguments: [String], log: URL) -> Result {
        do {
            let files = FileManager.default
            try files.createDirectory(at: log.deletingLastPathComponent(), withIntermediateDirectories: true)
            if !files.fileExists(atPath: log.path) { files.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600]) }
            let diagnostics = try FileHandle(forWritingTo: log)
            defer { try? diagnostics.close() }
            try diagnostics.seekToEnd()
            let task = Process(), data = Pipe()
            task.executableURL = python
            task.arguments = arguments
            task.standardInput = FileHandle.nullDevice
            task.standardOutput = data
            task.standardError = diagnostics
            try task.run()
            let output = data.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            let decoded = try JSONDecoder().decode(Result.self, from: output)
            if task.terminationStatus != 0 && decoded.error == nil { return Result(error: "ANSYS process failed. See the log.") }
            return decoded
        } catch { return Result(error: error.localizedDescription) }
    }
}
