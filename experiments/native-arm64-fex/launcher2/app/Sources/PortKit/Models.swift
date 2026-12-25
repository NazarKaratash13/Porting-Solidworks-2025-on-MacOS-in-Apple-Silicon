import Foundation

// Data the core returns. Field names follow the core's JSON (snake_case through CodingKeys);
// keep them in step with the Rust structs named in each comment.

// MARK: Catalog (catalog.rs)

public struct Catalog: Codable, Sendable {
    public let format: Int
    public let products: [Product]
}

public struct Product: Codable, Sendable, Identifiable, Hashable {
    public let id: String
    public let name: String
    public let vendor: String
    public let glyph: String
    public let accent: String
    public let beta: Bool
    /// The set of fixes the product runs with: "solidworks", "ansys" or "generic" (docs/PROFILES.md).
    public let profile: String
    public let documents: [DocumentType]
    public let filters: [String]
    public let years: [Int]
    public let settings: [SettingSpec]
    public let integrations: [String]

    public func kind(ofExtension ext: String) -> String? {
        documents.first { $0.ext == ext.lowercased() }?.kind
    }
}

public struct DocumentType: Codable, Sendable, Hashable {
    public let ext: String
    public let kind: String
    public let uti: String
}

public struct SettingSpec: Codable, Sendable, Hashable, Identifiable {
    public let id: String
    public let kind: String
    public let options: [String]
    public let source: String?
    public let `default`: JSONValue
    public let arg: String?
    public let disabledWhen: [String: JSONValue]

    enum CodingKeys: String, CodingKey {
        case id, kind, options, source, `default`, arg
        case disabledWhen = "disabled_when"
    }

    public func isDisabled(by values: [String: JSONValue]) -> Bool {
        disabledWhen.contains { values[$0.key] == $0.value }
    }
}

// MARK: Programs (legacy.rs)

public struct Program: Codable, Sendable, Identifiable, Hashable {
    public let id: String
    public let product: String
    public let year: Int
    public let edition: String
    public let prefix: String?
    public let executable: String?
    /// "verified", "never_launched", "missing", "failed".
    public let status: String
    public let isDefault: Bool
    public let source: String
    public let legacyId: String?
    public let lastLaunch: Double?
    /// What the user called a program of their own (product "other"); nil for the catalog's products.
    public let name: String?

    enum CodingKeys: String, CodingKey {
        case id, product, year, edition, prefix, executable, status, source, name
        case isDefault = "is_default", legacyId = "legacy_id", lastLaunch = "last_launch"
    }

    public init(id: String, product: String, year: Int, edition: String, prefix: String? = nil, executable: String? = nil,
                status: String, isDefault: Bool, source: String = "port", legacyId: String? = nil, lastLaunch: Double? = nil,
                name: String? = nil) {
        self.id = id; self.product = product; self.year = year; self.edition = edition; self.prefix = prefix
        self.executable = executable; self.status = status; self.isDefault = isDefault; self.source = source
        self.legacyId = legacyId; self.lastLaunch = lastLaunch; self.name = name
    }

    /// The product id of programs the user added by hand (core: `CUSTOM_PRODUCT`).
    public static let customProduct = "other"
    public var isCustom: Bool { product == Program.customProduct }

    /// "2025 SP5"
    public var versionLabel: String { isCustom ? (name ?? id) : (edition.isEmpty ? "\(year)" : "\(year) \(edition)") }
}

public struct AvailableProduct: Codable, Sendable, Hashable {
    public let product: String
    public let year: Int
    public let beta: Bool
}

public struct ProgramList: Codable, Sendable {
    public var programs: [Program]
    public var available: [AvailableProduct]
    public var runtimeApp: String?
    public var workspace: String?
    public var homeDrive: String

    enum CodingKeys: String, CodingKey {
        case programs, available, workspace
        case runtimeApp = "runtime_app", homeDrive = "home_drive"
    }

    public init(programs: [Program] = [], available: [AvailableProduct] = [], runtimeApp: String? = nil,
                workspace: String? = nil, homeDrive: String = "H") {
        self.programs = programs; self.available = available; self.runtimeApp = runtimeApp
        self.workspace = workspace; self.homeDrive = homeDrive
    }
}

// MARK: PortSettings (settings.rs)

public struct LauncherSettings: Codable, Sendable, Equatable {
    public var language: String
    public var appearance: String
    public var checkUpdates: Bool
    public var channel: String
    public var finderIntegration: Bool
    /// Reports about crashes: "ask", "always", "never".
    public var reports: String?
    public var skippedVersion: String?
    public var feeds: [String]
    public var page: String
    public var focusProduct: String
    public var fileView: String
    public var fileSort: String
    public var migratedFrom: String?

    enum CodingKeys: String, CodingKey {
        case language, appearance, channel, feeds, page, reports
        case checkUpdates = "check_updates", finderIntegration = "finder_integration"
        case skippedVersion = "skipped_version", focusProduct = "focus_product"
        case fileView = "file_view", fileSort = "file_sort", migratedFrom = "migrated_from"
    }
}

public struct PortSettings: Codable, Sendable, Equatable {
    public var launcher: LauncherSettings
    public var programs: [String: [String: JSONValue]]
    public var defaultPrograms: [String: String]
    public var integrations: [String: [String: JSONValue]]

    enum CodingKeys: String, CodingKey {
        case launcher, programs, integrations
        case defaultPrograms = "default_programs"
    }

    public func integration(_ id: String, _ option: String, default value: Bool) -> Bool {
        integrations[id]?[option]?.bool ?? value
    }
}

// MARK: Incidents (incidents.rs)

public struct Incident: Codable, Sendable, Identifiable, Hashable {
    public let id: String
    /// "crash", "hang", "exit", "display", "helper-crash".
    public let kind: String
    public let time: String
    public let title: String
    /// "new", "sent", "dismissed".
    public let state: String
    /// The same defect was already reported from this version.
    public let known: Bool
}

/// A report ready to send: the file `body` goes to `url` with `auth` as X-Sentry-Auth.
public struct ReportEnvelope: Codable, Sendable {
    public let url: String
    public let auth: String
    public let body: String
}

// MARK: Recent documents (recents.rs)

public struct RecentEntry: Codable, Sendable, Identifiable, Hashable {
    public let path: String
    public let name: String
    public let ext: String
    public let product: String
    public let kind: String
    public let parent: String
    public let opened: Double
    public let exists: Bool
    public let size: UInt64?
    public let modified: Double?
    public let revision: String?

    public var id: String { path }
    public var url: URL { URL(fileURLWithPath: path) }
    public var folderName: String { (parent as NSString).lastPathComponent }
    public var openedDate: Date { Date(timeIntervalSince1970: opened) }
    public var modifiedDate: Date? { modified.map { Date(timeIntervalSince1970: $0) } }

    public init(path: String, name: String, ext: String, product: String, kind: String, parent: String, opened: Double,
                exists: Bool, size: UInt64?, modified: Double?, revision: String?) {
        self.path = path; self.name = name; self.ext = ext; self.product = product; self.kind = kind; self.parent = parent
        self.opened = opened; self.exists = exists; self.size = size; self.modified = modified; self.revision = revision
    }
}

// MARK: Recovery after a crash (autorecover.rs)

/// A copy of a document: an auto-recover or backup file of SOLIDWORKS, or the launcher's copy of one.
public struct RecoveryCopy: Codable, Sendable, Identifiable, Hashable {
    public let id: String
    public let path: String
    /// "autorecover", "backup", "vault" (the launcher's).
    public let source: String
    public let size: UInt64
    public let modified: Double
    public let newerThanOriginal: Bool

    public var date: Date { Date(timeIntervalSince1970: modified) }

    enum CodingKeys: String, CodingKey {
        case id, path, source, size, modified
        case newerThanOriginal = "newer_than_original"
    }

    public init(id: String, path: String, source: String, size: UInt64, modified: Double, newerThanOriginal: Bool) {
        self.id = id; self.path = path; self.source = source; self.size = size; self.modified = modified
        self.newerThanOriginal = newerThanOriginal
    }
}

public struct RecoveryDocument: Codable, Sendable, Identifiable, Hashable {
    /// "Propeller.SLDPRT"; empty when no file name says which document it is.
    public let document: String
    public let kind: String?
    public let program: String
    public let original: String?
    /// SOLIDWORKS left it unsaved and the user has not answered yet.
    public let leftOpen: Bool
    /// For `CoreAPI.dismissRecovery`.
    public let offerIDs: [String]
    /// Newest first.
    public let copies: [RecoveryCopy]

    public var id: String { isNamed ? "\(program)/\(document)" : (copies.first?.path ?? program) }
    public var isNamed: Bool { !document.isEmpty }

    enum CodingKeys: String, CodingKey {
        case document, kind, program, original, copies
        case leftOpen = "left_open", offerIDs = "offer_ids"
    }

    public init(document: String, kind: String?, program: String, original: String?, leftOpen: Bool, offerIDs: [String],
                copies: [RecoveryCopy]) {
        self.document = document; self.kind = kind; self.program = program; self.original = original
        self.leftOpen = leftOpen; self.offerIDs = offerIDs; self.copies = copies
    }
}

public struct AutorecoverSnapshot: Codable, Sendable {
    /// Copies added this time.
    public let saved: [String]
    /// Files still being written; the next round takes them.
    public let busy: Int
    /// Files that could not be copied, with the reason.
    public let failed: [String]
}

// MARK: Activity (activity.rs)

public struct ActivityGrid: Codable, Sendable {
    public struct Cell: Codable, Sendable, Hashable {
        public let date: String
        public let seconds: Double
        public let level: Int
        public let future: Bool
    }

    public struct MonthMark: Codable, Sendable, Hashable {
        public let column: Int
        public let month: Int
        public let year: Int
    }

    public let totalSeconds: Double
    public let last7DaysSeconds: Double
    public let last30DaysSeconds: Double
    public let activeDays: Int
    public let currentStreak: Int
    public let longestStreak: Int
    public let bestDay: String?
    public let columns: [[Cell]]
    public let months: [MonthMark]

    enum CodingKeys: String, CodingKey {
        case columns, months
        case totalSeconds = "total_seconds", last7DaysSeconds = "last_7_days_seconds"
        case last30DaysSeconds = "last_30_days_seconds", activeDays = "active_days"
        case currentStreak = "current_streak", longestStreak = "longest_streak", bestDay = "best_day"
    }
}

// MARK: Updates (updates.rs)

public struct UpdateArchive: Codable, Sendable, Hashable {
    public let url: String
    public let size: UInt64
    public let sha256: String

    public init(url: String, size: UInt64, sha256: String) {
        self.url = url; self.size = size; self.sha256 = sha256
    }
}

public struct UpdateComponent: Codable, Sendable, Hashable {
    public let id: String
    public let version: String
    public let archive: UpdateArchive
}

public struct Release: Codable, Sendable, Hashable {
    public let version: String
    public let newer: Bool
    public let prerelease: Bool
    public let archive: UpdateArchive
    public let notes: String?
    public let page: String?
    public let feeds: [String]
    public let published: String?
    public let components: [UpdateComponent]

    public init(version: String, newer: Bool, prerelease: Bool = false, archive: UpdateArchive, notes: String?,
                page: String? = nil, feeds: [String] = [], published: String? = nil, components: [UpdateComponent] = []) {
        self.version = version; self.newer = newer; self.prerelease = prerelease; self.archive = archive; self.notes = notes
        self.page = page; self.feeds = feeds; self.published = published; self.components = components
    }
}

public struct UpdateCheck: Encodable, Sendable {
    public var feed: String
    public var keys: [String]
    public var product: String
    public var currentVersion: String
    public var systemVersion: String
    public var installedComponents: [String: String]
    public var language: String
    public var acceptPrerelease: Bool

    enum CodingKeys: String, CodingKey {
        case feed, keys, product, language
        case currentVersion = "current_version", systemVersion = "system_version"
        case installedComponents = "installed_components", acceptPrerelease = "accept_prerelease"
    }

    public init(feed: String, keys: [String], product: String, currentVersion: String, systemVersion: String,
                installedComponents: [String: String] = [:], language: String, acceptPrerelease: Bool) {
        self.feed = feed; self.keys = keys; self.product = product; self.currentVersion = currentVersion
        self.systemVersion = systemVersion; self.installedComponents = installedComponents; self.language = language
        self.acceptPrerelease = acceptPrerelease
    }
}

// MARK: Migration (legacy.rs)

public struct MigrationPlan: Codable, Sendable {
    public let found: Bool
    public let folder: String?
    public let programs: Int
    public let recentFiles: Int
    public let activityDays: Int
    public let previousVersions: [String]
    public let settings: PortSettings
    public let notes: [String]

    enum CodingKeys: String, CodingKey {
        case found, folder, programs, settings, notes
        case recentFiles = "recent_files", activityDays = "activity_days", previousVersions = "previous_versions"
    }
}

// MARK: Installation kits (kit.rs)

public struct KitReport: Codable, Sendable, Hashable {
    public let path: String
    public let product: String?
    public let year: Int?
    public let edition: String?
    public let setup: String?
    public let requiredBytes: UInt64
    /// "complete", "no_setup", "unknown_product", "not_found".
    public let status: String

    enum CodingKeys: String, CodingKey {
        case path, product, year, edition, setup, status
        case requiredBytes = "required_bytes"
    }

    public init(path: String, product: String?, year: Int?, edition: String?, setup: String?, requiredBytes: UInt64, status: String) {
        self.path = path; self.product = product; self.year = year; self.edition = edition; self.setup = setup
        self.requiredBytes = requiredBytes; self.status = status
    }
}

// MARK: Launch log (launchlog.rs)

public struct LaunchStep: Codable, Sendable, Hashable, Identifiable {
    public var ts: Double
    public var step: String
    /// "running", "ok", "warning", "error", "skipped".
    public var state: String
    public var detail: String?
    public var code: String?

    public var id: String { step }

    public init(ts: Double = Date().timeIntervalSince1970, step: String, state: String, detail: String? = nil, code: String? = nil) {
        self.ts = ts; self.step = step; self.state = state; self.detail = detail; self.code = code
    }
}

// MARK: i18n

public struct LanguageInfo: Codable, Sendable, Hashable, Identifiable {
    public let id: String
    public let name: String
    public let english: String
    public let dir: String
    public let completeness: Double
}

/// A drawing saved as PDF without SOLIDWORKS.
public struct SavedDrawing: Codable, Sendable {
    public let path: String
    public let sheets: Int
    /// Things of the drawing that are missing from the PDF.
    public let skipped: Int
}
