import Foundation

// Projects: folders of documents with a history (core/port-core/src/projects).

public struct Project: Codable, Sendable, Identifiable, Hashable {
    public let id: String
    public let name: String
    public let path: String
    /// The launcher saves versions by itself.
    public let automatic: Bool
    /// Automatic versions older than this many days go; nil keeps them.
    public let keepDays: Int?
    /// The document that stands for the project, when the user chose one.
    public let main: String?
    /// The folder is there.
    public let available: Bool
    /// The number of versions saved by the user.
    public let versions: Int
    public let lastVersion: Double?

    public var url: URL { URL(fileURLWithPath: path, isDirectory: true) }

    enum CodingKeys: String, CodingKey {
        case id, name, path, automatic, main, available, versions
        case keepDays = "keep_days", lastVersion = "last_version"
    }

    public init(id: String, name: String, path: String, automatic: Bool = true, keepDays: Int? = 30, main: String? = nil,
                available: Bool = true, versions: Int, lastVersion: Double?) {
        self.id = id; self.name = name; self.path = path; self.automatic = automatic; self.keepDays = keepDays
        self.main = main; self.available = available; self.versions = versions; self.lastVersion = lastVersion
    }
}

public struct ProjectFile: Codable, Sendable, Identifiable, Hashable {
    public enum State: String, Codable, Sendable { case same, added, modified, deleted, renamed }

    /// Inside the project, with "/" between folders.
    public let path: String
    /// "part", "assembly"…; nil for files of other programs.
    public let kind: String?
    public let size: UInt64
    /// nil in a version, which keeps no file times.
    public let modified: Double?
    public let state: State
    public let oldPath: String?
    public let open: Bool

    public var id: String { path }
    public var fileName: String { (path as NSString).lastPathComponent }
    public var name: String { (fileName as NSString).deletingPathExtension }
    public var ext: String { (path as NSString).pathExtension }
    public var folder: String { (path as NSString).deletingLastPathComponent }
    public var modifiedDate: Date? { modified.map { Date(timeIntervalSince1970: $0) } }

    enum CodingKeys: String, CodingKey {
        case path, kind, size, modified, state, open
        case oldPath = "old_path"
    }

    public init(path: String, kind: String?, size: UInt64, modified: Double?, state: State = .same, oldPath: String? = nil, open: Bool = false) {
        self.path = path; self.kind = kind; self.size = size; self.modified = modified; self.state = state
        self.oldPath = oldPath; self.open = open
    }
}

/// A restore that a crash cut off. Restoring `version` finishes it, restoring `before` undoes it.
public struct InterruptedRestore: Codable, Sendable, Hashable {
    public let version: String
    public let paths: [String]?
    public let before: String
}

public struct ProjectStatus: Codable, Sendable, Hashable {
    public let files: [ProjectFile]
    public let changed: Int
    public let open: [String]
    /// Links and special files, which versions do not keep.
    public let skipped: [String]
    public let nextNumber: Int
    public let interrupted: InterruptedRestore?
    public let main: String?

    enum CodingKeys: String, CodingKey {
        case files, changed, open, skipped, interrupted, main
        case nextNumber = "next_number"
    }

    public init(files: [ProjectFile], changed: Int, open: [String] = [], nextNumber: Int, main: String?) {
        self.files = files; self.changed = changed; self.open = open; self.skipped = []
        self.nextNumber = nextNumber; self.interrupted = nil; self.main = main
    }
}

public struct VersionNote: Codable, Sendable, Identifiable, Hashable {
    public let id: String
    public let time: Double
    public let author: String
    public let text: String

    public init(id: String, time: Double, author: String, text: String) {
        self.id = id; self.time = time; self.author = author; self.text = text
    }
}

public struct ProjectVersion: Codable, Sendable, Identifiable, Hashable {
    public enum Kind: String, Codable, Sendable {
        case saved, auto, restored
        case beforeRestore = "before_restore"
    }

    public let id: String
    /// nil for an automatic version.
    public let number: Int?
    public let kind: Kind
    public let time: Double
    public let author: String
    public let comment: String
    public let notes: [VersionNote]
    /// The mark of a version that went to the workshop or a customer.
    public let release: String?
    /// The version a restore brought back: its number, or its time when it was automatic.
    public let fromNumber: Int?
    public let fromTime: Double?
    /// The first files it changed, documents first.
    public let names: [String]
    public let added: Int
    public let modified: Int
    public let deleted: Int
    public let renamed: Int

    public var date: Date { Date(timeIntervalSince1970: time) }
    public var changed: Int { added + modified + deleted + renamed }
    /// An automatic version nobody named: the history folds these up.
    public var isPlainAuto: Bool { kind == .auto && comment.isEmpty && release == nil && notes.isEmpty }

    enum CodingKeys: String, CodingKey {
        case id, number, kind, time, author, comment, notes, release, names, added, modified, deleted, renamed
        case fromNumber = "from_number", fromTime = "from_time"
    }

    public init(id: String, number: Int?, kind: Kind = .saved, time: Double, comment: String, notes: [VersionNote] = [],
                release: String? = nil, fromNumber: Int? = nil, names: [String] = [], added: Int = 0, modified: Int = 0) {
        self.id = id; self.number = number; self.kind = kind; self.time = time; self.author = ""; self.comment = comment
        self.notes = notes; self.release = release; self.fromNumber = fromNumber; self.fromTime = nil; self.names = names
        self.added = added; self.modified = modified; self.deleted = 0; self.renamed = 0
    }
}

/// What a folder would be as a project.
public struct ProjectInspection: Codable, Sendable, Hashable {
    public let path: String
    public let files: Int
    public let documents: Int
    public let bytes: UInt64
    /// A cloud service keeps this folder in step with other computers.
    public let cloud: Bool
}

public struct HistoryCleanup: Codable, Sendable {
    public let before: UInt64
    public let after: UInt64
    public let packed: Bool
}

/// A change to what the user wrote about a version.
public enum VersionChange: Sendable {
    case comment(String)
    case addNote(String)
    case removeNote(String)
    /// The mark's name; "" is a mark without one.
    case release(String)
    case removeRelease
}

/// *slow*, every method here: they read the folder of the project. Calls for one project wait for each other.
extension CoreAPI {
    public static func projects() throws -> [Project] { try Core.call("projects.list") }

    public static func inspectProjectFolder(_ path: String) throws -> ProjectInspection {
        try Core.call("projects.inspect", ["path": path])
    }

    /// Names of parts that the folder's assemblies use and the folder does not have.
    public static func partsOutside(_ path: String) throws -> [String] { try Core.call("projects.outside_parts", ["path": path]) }

    /// Makes a project of a folder (created when missing) and saves its files as version 1.
    public static func createProject(path: String, name: String, comment: String, author: String) throws -> Project {
        try Core.call("projects.create", ["path": path, "name": name, "comment": comment, "author": author])
    }

    /// Changes only what is given. `keepDays` 0 keeps automatic versions for ever.
    public static func updateProject(_ id: String, name: String? = nil, automatic: Bool? = nil, keepDays: Int? = nil,
                                     main: String? = nil, path: String? = nil) throws -> Project {
        var args: [String: Any] = ["project": id]
        if let name { args["name"] = name }
        if let automatic { args["automatic"] = automatic }
        if let keepDays { args["keep_days"] = keepDays }
        if let main { args["main"] = main }
        if let path { args["path"] = path }
        return try Core.call("projects.update", dictionary: args)
    }

    /// Never touches the folder. `forget` deletes the history too.
    public static func removeProject(_ id: String, forget: Bool) throws {
        _ = try Core.call("projects.remove", dictionary: ["project": id, "forget": forget], as: Bool.self)
    }

    public static func projectStatus(_ id: String) throws -> ProjectStatus { try Core.call("projects.status", ["project": id]) }

    public static func saveVersion(_ id: String, comment: String, author: String) throws -> ProjectVersion {
        try Core.call("projects.save", ["project": id, "comment": comment, "author": author])
    }

    /// Saves an automatic version if anything changed, and drops old ones. "file_busy": ask again later.
    /// Returns whether it saved one.
    public static func autosaveProject(_ id: String, author: String) throws -> Bool {
        // The core answers null when there was nothing to save.
        do {
            _ = try Core.call("projects.autosave", ["project": id, "author": author], as: ProjectVersion.self)
            return true
        } catch let failure as CoreFailure where failure.code == "empty_result" {
            return false
        }
    }

    /// Newest first; with `path`, only versions that changed this file.
    public static func versions(_ id: String, path: String? = nil) throws -> [ProjectVersion] {
        var args = ["project": id]
        if let path { args["path"] = path }
        return try Core.call("projects.versions", args)
    }

    /// The files of a version and what it changed against the one before, or against the folder as it is now.
    public static func versionFiles(_ id: String, version: String, againstNow: Bool = false) throws -> [ProjectFile] {
        var args = ["project": id, "version": version]
        if againstNow { args["against"] = "now" }
        return try Core.call("projects.version_files", args)
    }

    public static func change(_ change: VersionChange, of version: String, in id: String, author: String) throws -> ProjectVersion {
        var args: [String: Any] = ["project": id, "version": version, "author": author]
        switch change {
        case .comment(let text): args["comment"] = text
        case .addNote(let text): args["add_note"] = text
        case .removeNote(let note): args["remove_note"] = note
        case .release(let name): args["release"] = name
        case .removeRelease: args["remove_release"] = true
        }
        return try Core.call("projects.annotate", dictionary: args)
    }

    /// Brings back a whole version, or some of its files. "files_open": the message lists them, one a line.
    public static func restoreVersion(_ version: String, of id: String, paths: [String]?, author: String) throws -> ProjectVersion {
        var args: [String: Any] = ["project": id, "version": version, "author": author]
        if let paths { args["paths"] = paths }
        return try Core.call("projects.restore", dictionary: args)
    }

    /// One file of a version, unpacked for a look; returns its path in the launcher's cache.
    public static func versionFile(_ path: String, version: String, of id: String) throws -> String {
        try Core.call("projects.file", ["project": id, "version": version, "path": path])
    }

    /// Writes a version into a new folder.
    public static func exportVersion(_ version: String, of id: String, to folder: String) throws {
        _ = try Core.call("projects.export", ["project": id, "version": version, "to": folder], as: Bool.self)
    }

    /// 0 to 1 while the folder at `path` is being saved. Fast.
    public static func saveProgress(path: String) -> Double? { try? Core.call("projects.progress", ["path": path], as: Double.self) }

    public static func historySize(_ id: String) throws -> UInt64 { try Core.call("projects.history_size", ["project": id]) }

    /// Packs the history when enough has gathered.
    public static func compactHistory(_ id: String) throws { _ = try Core.call("projects.compact", ["project": id], as: HistoryCleanup.self) }

    /// Drops automatic versions nobody named and packs the whole history.
    public static func freeHistorySpace(_ id: String) throws -> HistoryCleanup {
        try Core.call("projects.free_space", ["project": id])
    }

    public static func projectsSolidworksRunning() -> Bool { (try? Core.call("projects.solidworks_running", as: Bool.self)) ?? true }
}
