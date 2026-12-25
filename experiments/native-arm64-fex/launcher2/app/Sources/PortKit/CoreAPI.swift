import Foundation

/// Typed wrappers of the core's methods (one per line of core/port-core/src/api.rs).
/// Methods marked *slow* touch many files: call them off the main actor.
public enum CoreAPI {
    public struct Roots: Encodable, Sendable {
        public var data: String
        public var legacy: String?
        public var logs: String
        public var preview: Bool
        public var home: String?

        public init(data: URL, legacy: URL?, logs: URL, preview: Bool, home: URL?) {
            self.data = data.path
            self.legacy = legacy?.path
            self.logs = logs.path
            self.preview = preview
            self.home = home?.path
        }
    }

    public static func configure(_ roots: Roots) throws {
        _ = try Core.call("core.configure", roots, as: Bool.self)
    }

    public static func catalog() throws -> Catalog { try Core.call("catalog.products") }

    // MARK: Localization

    public static func languages() throws -> [LanguageInfo] { try Core.call("i18n.languages") }

    public static func matchLanguage(_ preferred: [String]) -> String {
        (try? Core.call("i18n.match", ["preferred": preferred], as: String.self)) ?? "en"
    }

    public static func table(_ language: String) throws -> [String: String] {
        try Core.call("i18n.table", ["lang": language])
    }

    public static func format(_ language: String, _ key: String, _ args: [String: Any]) -> String {
        (try? Core.call("i18n.format", dictionary: ["lang": language, "key": key, "args": args], as: String.self)) ?? key
    }

    // MARK: PortSettings

    public static func loadSettings() throws -> PortSettings { try Core.call("settings.load") }

    /// Merges `patch` (JSON merge patch) into the saved settings and returns them.
    public static func updateSettings(_ patch: [String: Any]) throws -> PortSettings {
        try Core.call("settings.update", dictionary: ["patch": patch])
    }

    public static func engineArguments(program: String, product: String) throws -> [String] {
        try Core.call("settings.engine_args", ["program": program, "product": product])
    }

    // MARK: Programs

    public static func programs() throws -> ProgramList { try Core.call("programs.list") }

    /// Adds a Windows program of the user's (run with the generic profile in `prefix`) and returns it.
    public static func addCustomProgram(name: String, executable: String, prefix: String) throws -> Program {
        try Core.call("programs.add_custom", ["name": name, "executable": executable, "prefix": prefix])
    }

    public static func removeCustomProgram(_ program: String) throws {
        let _: Bool = try Core.call("programs.remove_custom", ["program": program])
    }

    /// The programs the user added and the recent documents follow a folder of the port that has moved.
    public static func programsMoved(from: String, to: String) throws {
        let _: Bool = try Core.call("programs.moved", ["from": from, "to": to])
    }

    public static func installedLanguages(program: String) -> [String] {
        (try? Core.call("programs.languages", ["program": program], as: [String].self)) ?? []
    }

    public static func recordLaunch(program: String, ok: Bool, code: String?) {
        var args: [String: Any] = ["program": program, "ok": ok]
        if let code { args["code"] = code }
        _ = try? Core.call("programs.record_launch", dictionary: args, as: Bool.self)
    }

    // MARK: Migration

    public static func migrationPlan(defaults: [String: Any]) throws -> MigrationPlan {
        try Core.call("migration.plan", dictionary: ["defaults": defaults])
    }

    public static func applyMigration(defaults: [String: Any], from version: String) throws -> MigrationPlan {
        try Core.call("migration.apply", dictionary: ["defaults": defaults, "from": version])
    }

    // MARK: Recent documents (slow: stats every file)

    public static func recents(limit: Int = 40) throws -> [RecentEntry] {
        try Core.call("recents.list", ["limit": limit])
    }

    public static func recordRecent(_ paths: [String]) {
        _ = try? Core.call("recents.record", ["paths": paths], as: Bool.self)
    }

    public static func hideRecent(_ path: String) {
        _ = try? Core.call("recents.hide", ["path": path], as: Bool.self)
    }

    // MARK: Launch log

    /// The steps in the engine's record of a start, the latest report of each.
    public static func launchSteps(_ text: String) -> [LaunchStep] {
        struct Summary: Codable, Sendable { let steps: [LaunchStep] }
        return (try? Core.call("launchlog.summarize", ["text": text], as: Summary.self))?.steps ?? []
    }

    // MARK: Recovery after a crash (slow: reads the folders of SOLIDWORKS and copies files)

    /// Copies the auto-recover files of SOLIDWORKS to the launcher's folder.
    public static func snapshotAutorecover() throws -> AutorecoverSnapshot { try Core.call("autorecover.snapshot") }

    /// Whether any SOLIDWORKS program runs now, not only the selected one (the supervisor's marker in each prefix).
    public static func solidworksRunning() throws -> Bool { try Core.call("autorecover.running") }

    /// The documents that have copies, the newest first.
    public static func recoveryDocuments() throws -> [RecoveryDocument] { try Core.call("autorecover.documents") }

    /// Saves a copy as a new document in `folder` and returns its path; never overwrites a file.
    /// `name`: without extension; nil lets the core name it.
    public static func restoreCopy(_ path: String, document: String, to folder: String, name: String?) throws -> String {
        var args = ["path": path, "document": document, "folder": folder]
        if let name { args["name"] = name }
        return try Core.call("autorecover.restore", args)
    }

    /// Stops offering these files; the copies stay.
    public static func dismissRecovery(_ ids: [String]) {
        guard !ids.isEmpty else { return }
        _ = try? Core.call("autorecover.dismiss", ["ids": ids], as: Bool.self)
    }

    // MARK: Activity

    public static func activity(product: String, today: String, weeks: Int = 53, firstWeekday: Int) throws -> ActivityGrid {
        try Core.call("activity.grid", dictionary: ["product": product, "today": today, "weeks": weeks, "first_weekday": firstWeekday])
    }

    // MARK: Updates

    public static func checkUpdate(_ request: UpdateCheck) throws -> Release { try Core.call("updates.check", request) }

    /// *slow*: hashes the file.
    public static func verifyDownload(path: String, sha256: String, size: UInt64) throws {
        _ = try Core.call("updates.verify_file", dictionary: ["path": path, "sha256": sha256, "size": size], as: Bool.self)
    }

    public static func previousVersions() -> [String] { (try? Core.call("updates.previous")) ?? [] }

    // MARK: Drawings

    /// *slow*: saves every sheet of a drawing as a page of one PDF, without SOLIDWORKS. Without `output` the file
    /// goes beside the drawing under a free name. `fonts`: folders with the fonts of the program.
    public static func saveDrawingPDF(_ drawing: URL, to output: URL?, fonts: [URL]) throws -> SavedDrawing {
        var args: [String: Any] = ["input": drawing.path, "fonts": fonts.map(\.path)]
        if let output { args["output"] = output.path }
        return try Core.call("drawing.save_pdf", dictionary: args)
    }

    // MARK: Files

    /// *slow*: looks through the folder.
    public static func inspectKit(path: String) throws -> KitReport { try Core.call("kit.inspect", ["path": path]) }

    /// *slow*: walks the whole folder (a Wine runtime takes about a second).
    public static func diskUsage(path: String) -> UInt64 {
        (try? Core.call("fs.disk_usage", ["path": path], as: UInt64.self)) ?? 0
    }

    public static func redact(_ text: String, names: [String]) -> String {
        (try? Core.call("report.redact", dictionary: ["text": text, "names": names], as: String.self)) ?? ""
    }

    // MARK: Incidents

    /// What went wrong in earlier sessions, the newest first.
    public static func incidents() -> [Incident] { (try? Core.call("incidents.list", as: [Incident].self)) ?? [] }

    /// `state`: "new", "sent" or "dismissed".
    public static func markIncident(_ id: String, _ state: String) {
        _ = try? Core.call("incidents.mark", ["id": id, "state": state], as: Bool.self)
    }

    /// Everything a report of this incident holds, as it would be sent.
    public static func previewIncident(_ id: String, names: [String]) -> String {
        (try? Core.call("incidents.preview", dictionary: ["id": id, "names": names], as: String.self)) ?? ""
    }

    /// *slow*: builds a report, redacted, without sending it. Without `incident` it holds only the user's words.
    public static func report(incident: String?, comment: String, picture: URL?, names: [String], language: String,
                              version: String, dsn: String) throws -> ReportEnvelope {
        var args: [String: Any] = ["comment": comment, "names": names, "language": language, "version": version, "dsn": dsn]
        if let incident { args["id"] = incident }
        if let picture { args["picture"] = picture.path }
        return try Core.call("incidents.report", dictionary: args)
    }
}
