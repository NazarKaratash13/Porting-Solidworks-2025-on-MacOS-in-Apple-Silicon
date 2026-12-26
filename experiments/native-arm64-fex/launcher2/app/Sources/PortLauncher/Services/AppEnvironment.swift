import AppKit
import PortKit

/// Facts about this copy of the launcher, read once at start: version, folders, update source, preview mode.
struct AppEnvironment: Sendable {
    /// A preview build reads the 0.7.x data but never changes it, and simulates the engine.
    let isPreview: Bool
    let bundleID: String
    let appVersion: String
    let build: String
    let coreVersion: String
    let dataFolder: URL
    let legacyFolder: URL?
    let logsFolder: URL
    let home: URL
    let updateFeeds: [String]
    let updateKeys: [String]
    /// The product id a feed must name (the bundle id of the production launcher).
    let updateProduct: String
    let repository: String?
    /// Where failure reports go (a Sentry DSN); nil: this copy sends none.
    let reportDSN: String?
    /// The 0.7.x launcher, if installed (for the "hand over to installed app" engine and migration notes).
    let legacyApp: URL?
    /// `--snapshot DIR`: render every screen to PNG files and quit (visual checks without screen recording).
    let snapshotFolder: URL?
    let arguments: [String]

    static let legacyDefaultsDomain = "org.swv3.arm64-fex"

    static func current() -> AppEnvironment {
        let info = Bundle.main.infoDictionary ?? [:]
        let args = ProcessInfo.processInfo.arguments
        let env = ProcessInfo.processInfo.environment
        let fm = FileManager.default
        let home = fm.homeDirectoryForCurrentUser
        let preview = (info["PortPreview"] as? Bool ?? true) || args.contains("--preview")
        let support = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let library = fm.urls(for: .libraryDirectory, in: .userDomainMask)[0]
        let legacy = support.appendingPathComponent("SOLIDWORKS ARM64", isDirectory: true)

        let testBuild = info["SWTestBuild"] as? Bool ?? false
        let testRoot = (info["SWLauncherReviewRoot"] as? String ?? env["SOLIDWORKS_LAUNCHER_TEST"])
            .flatMap { $0.hasPrefix("/") ? URL(fileURLWithPath: $0, isDirectory: true) : nil }
        var data: URL
        var logs: URL
        if let test = env["PORT_LAUNCHER_HOME"], !test.isEmpty {
            // Tests: everything in one folder.
            data = URL(fileURLWithPath: test).appendingPathComponent("data", isDirectory: true)
            logs = URL(fileURLWithPath: test).appendingPathComponent("logs", isDirectory: true)
        } else if let root = testRoot, testBuild {
            data = root.appendingPathComponent("support", isDirectory: true)
            logs = root.appendingPathComponent("logs", isDirectory: true)
        } else if testBuild {
            data = support.appendingPathComponent("SOLIDWORKS ARM64 Test", isDirectory: true)
            logs = library.appendingPathComponent("Logs/SOLIDWORKS-ARM64-Test", isDirectory: true)
        } else if preview {
            data = support.appendingPathComponent("Port Launcher Preview", isDirectory: true)
            logs = library.appendingPathComponent("Logs/Port Launcher Preview", isDirectory: true)
        } else {
            // Production shares the folder with the engine and with 0.7.x (recents.json keeps its format).
            data = legacy
            logs = library.appendingPathComponent("Logs/SOLIDWORKS-ARM64", isDirectory: true)
        }
        let snapshot = args.firstIndex(of: "--snapshot").flatMap { i in args.indices.contains(i + 1) ? URL(fileURLWithPath: args[i + 1]) : nil }
        let legacyApp = NSWorkspace.shared.urlForApplication(withBundleIdentifier: legacyDefaultsDomain)
            .flatMap { $0 == Bundle.main.bundleURL ? nil : $0 }
        return AppEnvironment(
            isPreview: preview,
            bundleID: Bundle.main.bundleIdentifier ?? "org.port.launcher.dev",
            appVersion: info["CFBundleShortVersionString"] as? String ?? "0.8.0",
            build: info["CFBundleVersion"] as? String ?? "dev",
            coreVersion: Core.version,
            dataFolder: data,
            legacyFolder: {
                let source = testBuild ? data : legacy
                return fm.fileExists(atPath: source.path) ? source : nil
            }(),
            logsFolder: logs,
            home: home,
            updateFeeds: testBuild ? [] : (info["SWUpdateFeeds"] as? [String] ?? info["PortUpdateFeeds"] as? [String] ?? []),
            updateKeys: testBuild ? [] : (info["SWUpdateKeys"] as? [String] ?? info["PortUpdateKeys"] as? [String] ?? []),
            updateProduct: info["PortUpdateProduct"] as? String ?? legacyDefaultsDomain,
            repository: info["PortRepository"] as? String,
            reportDSN: preview || testBuild ? nil : (info["PortReportDSN"] as? String).flatMap { $0.isEmpty ? nil : $0 },
            legacyApp: legacyApp,
            snapshotFolder: snapshot,
            arguments: args
        )
    }

    var roots: CoreAPI.Roots {
        CoreAPI.Roots(data: dataFolder, legacy: legacyFolder, logs: logsFolder, preview: isPreview, home: home)
    }

    /// Self-update replaces the app bundle: only a signed production build in a writable folder may do it.
    var canSelfUpdate: Bool { !isPreview && !updateKeys.isEmpty }
}
