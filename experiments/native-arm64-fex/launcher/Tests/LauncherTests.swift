import AppKit
import CryptoKit
import Darwin
import Foundation

@main
struct LauncherTests {
    static func main() async throws {
        precondition(ReleaseVersion("0.10.0")! > ReleaseVersion("0.6.10")!)
        precondition(ReleaseVersion("0.7.5.29")! > ReleaseVersion("0.7.5")!)
        precondition(ReleaseVersion("0.7.5.29")! < ReleaseVersion("0.7.6")!)
        precondition(ReleaseVersion("0.7.5.0") == ReleaseVersion("0.7.5"))
        precondition(ReleaseVersion("0.6.1-beta") == nil && ReleaseVersion("0.06.1") == nil)
        precondition(ReleaseVersion("0.7.5.029") == nil && ReleaseVersion("0.7.5.29.1") == nil)
        for language in UILanguage.allCases {
            precondition(SupportKey.allCases.allSatisfy { supportStrings[language]?[$0]?.isEmpty == false })
            precondition(PanelKey.allCases.allSatisfy { !panelText($0, language).isEmpty })
        }
        // Every switcher and ANSYS text has all languages, with the same placeholders as English.
        for key in WorkspaceKey.allCases {
            let texts = workspaceStrings[key] ?? []
            precondition(texts.count == UILanguage.allCases.count && texts.allSatisfy { !$0.isEmpty }, "\(key)")
            let placeholders = texts[0].components(separatedBy: "%@").count
            precondition(texts.allSatisfy { $0.components(separatedBy: "%@").count == placeholders }, "\(key)")
        }
        programs()
        recents()
        try previewRevisions()
        try launcherIcons()
        sizeRefresh()
        await documentDelivery()
        try designTables()
        await installWizardHelper()

        precondition(NewUnits.template.arguments.isEmpty && NewUnits.mmgs.arguments == ["--new-units", "mmgs"])

        // Python must not write bytecode into the signed bundle (it would break its seal).
        precondition(Engine.engineArguments("/engine/launch.py", ["--config", "c", "--open-in-running", "a b.sldprt"])
                     == ["-E", "-s", "-B", "/engine/launch.py", "--config", "c", "--open-in-running", "a b.sldprt"])

        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: dir) }
        let lock = dir.appendingPathComponent(".swv3-fex.lock")
        let holder = Darwin.open(lock.path, O_RDWR | O_CREAT, 0o600)
        precondition(holder >= 0 && flock(holder, LOCK_EX) == 0)
        do {
            try CADSession.whileIdle(config: ["prefix": dir.path]) {
                preconditionFailure("An active prefix must prevent replacement")
            }
        } catch let error as POSIXError {
            precondition(error.code == .EWOULDBLOCK)
        }
        close(holder)
        let idle = try CADSession.whileIdle(config: ["prefix": dir.path]) { true }
        precondition(idle)

        try reports(dir)

        try await updates(dir)
        print("PASS: launcher translations, programs, recent files, design tables, updates and reports")
    }

    static let product = "org.swv3.arm64-fex"

    /// precondition with an argument that is evaluated first, so it may throw.
    static func expect(_ condition: Bool, _ message: String = "") { precondition(condition, message) }

    static func run(_ tool: String, _ arguments: String...) throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: tool)
        process.arguments = arguments
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        precondition(process.terminationStatus == 0, "\(tool) \(arguments)")
    }

    /// A small signed application bundle: this test program as its arm64 executable.
    static func fakeApp(_ app: URL, version: String, product: String = product) throws -> URL {
        let files = FileManager.default
        let contents = app.appendingPathComponent("Contents")
        try files.createDirectory(at: contents.appendingPathComponent("MacOS"), withIntermediateDirectories: true)
        try files.createDirectory(at: contents.appendingPathComponent("Resources"), withIntermediateDirectories: true)
        try files.copyItem(at: URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath(),
                           to: contents.appendingPathComponent("MacOS/SOLIDWORKS"))
        try PropertyListSerialization.data(fromPropertyList: [
            "CFBundleIdentifier": product, "CFBundleExecutable": "SOLIDWORKS", "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": version,
        ], format: .xml, options: 0).write(to: contents.appendingPathComponent("Info.plist"))
        try Data("data".utf8).write(to: contents.appendingPathComponent("Resources/file.txt"))
        try run("/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", app.path)
        return app
    }

    static func updates(_ dir: URL) async throws {
        let files = FileManager.default

        // The feed: genuine only with a trusted signature, for this product, with a sound archive.
        let key = Curve25519.Signing.PrivateKey()
        let source = UpdateSource(feeds: [], keys: [UpdateSource.key(key.publicKey.rawRepresentation.base64EncodedString())!],
                                  product: product)
        let abc = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        func payload(_ change: (inout [String: Any]) -> Void = { _ in }) -> Data {
            var object: [String: Any] = [
                "product": product, "version": "0.7.1", "minimum_system": "14.0",
                "archive": ["url": "https://example.org/any/name.zip", "size": 3, "sha256": abc],
                "notes": ["en": "Fixes", "ru": "Исправления"], "page": "https://example.org/page",
                "feeds": ["https://example.org/renamed/update.json", "ftp://example.org/update.json"],
            ]
            change(&object)
            return try! JSONSerialization.data(withJSONObject: object)
        }
        func feed(_ payload: Data, signer: Curve25519.Signing.PrivateKey = key, alter: Bool = false) -> Data {
            let signature = try! signer.signature(for: payload)
            let sent = alter ? payload + Data(" ".utf8) : payload
            return try! JSONSerialization.data(withJSONObject: ["format": 1, "payload": sent.base64EncodedString(),
                                                                "signature": signature.base64EncodedString()])
        }
        let release = try UpdateRelease.read(feed(payload()), source: source)
        precondition(release.version == "0.7.1" && release.size == 3 && release.archive.host == "example.org")
        precondition(release.isNewer(than: "0.7.0") && !release.isNewer(than: "0.7.1") && !release.isNewer(than: "0.10.0"))
        let stable = try UpdateRelease.read(feed(payload { $0["version"] = "0.7.5" }), source: source)
        precondition(!stable.isNewer(than: "0.7.5.29") && !stable.isNewer(than: "unknown"))
        let preview = try UpdateRelease.read(feed(payload { $0["version"] = "0.7.5.29" }), source: source)
        precondition(preview.isNewer(than: "0.7.5") && !preview.isNewer(than: "0.7.6"))
        precondition(release.feeds == [URL(string: "https://example.org/renamed/update.json")!])
        precondition(release.notes("ru") == "Исправления" && release.notes("ru-RU") == "Исправления" && release.notes("pt-BR") == "Fixes")
        func refused(_ data: Data, source: UpdateSource = source,
                     system: OperatingSystemVersion = ProcessInfo.processInfo.operatingSystemVersion) -> Bool {
            (try? UpdateRelease.read(data, source: source, system: system)) == nil
        }
        precondition(refused(feed(payload(), alter: true)))
        precondition(refused(feed(payload(), signer: Curve25519.Signing.PrivateKey())))
        precondition(refused(feed(payload()), source: UpdateSource(feeds: [], keys: [], product: product)))
        precondition(refused(feed(payload { $0["product"] = "org.example.other" })))
        precondition(refused(feed(payload { $0["version"] = "0.7.1-beta" })))
        precondition(refused(feed(payload { $0["archive"] = ["url": "http://example.org/a.zip", "size": 3, "sha256": abc] })))
        precondition(refused(feed(payload { $0["archive"] = ["url": "https://example.org/a.zip", "size": 3, "sha256": "ABC"] })))
        precondition(refused(feed(payload()), system: .init(majorVersion: 13, minorVersion: 6, patchVersion: 0)))
        precondition(refused(Data("{}".utf8)))
        precondition(UpdateSource.allowed(URL(string: "http://127.0.0.1:8000/update.json")!))
        precondition(!UpdateSource.allowed(URL(string: "http://example.org/update.json")!))

        let file = dir.appendingPathComponent("payload")
        try Data("abc".utf8).write(to: file)
        try release.verify(file)
        try Data("xyz".utf8).write(to: file)
        precondition((try? release.verify(file)) == nil, "An altered payload was accepted")

        // An application in a zip: unpacked beside the installed one, under the installed name, then swapped in.
        let apps = dir.appendingPathComponent("Applications", isDirectory: true)
        try files.createDirectory(at: apps, withIntermediateDirectories: false)
        let installed = try fakeApp(apps.appendingPathComponent("My SOLIDWORKS.app"), version: "0.7.0")
        let built = try fakeApp(dir.appendingPathComponent("build/SOLIDWORKS 2025.app"), version: "0.7.1")
        let archive = dir.appendingPathComponent("any-name.zip")
        try run("/usr/bin/ditto", "-c", "-k", "--keepParent", built.path, archive.path)
        for (wanted, version) in [(product, "0.7.2"), ("org.example.other", "0.7.1")] {
            precondition((try? PreparedUpdate.unpack(archive, installed: installed, current: "0.7.0", product: wanted,
                                                     version: version)) == nil)
        }
        try expect(files.contentsOfDirectory(atPath: apps.path) == ["My SOLIDWORKS.app"], "A refused update left files")
        let update = try PreparedUpdate.unpack(archive, installed: installed, current: "0.7.0", product: product, version: "0.7.1")
        precondition(update.app.lastPathComponent == "My SOLIDWORKS.app" && update.version == "0.7.1")
        let stale = try PreparedUpdate.unpack(archive, installed: installed, current: "0.6.9", product: product, version: "0.7.1")
        do {
            try stale.install()
            preconditionFailure("An update for another installed version was installed")
        } catch UpdateFailure.changedInstallation {}
        stale.discard()
        try update.install()
        try expect(PreparedUpdate.verifyApp(installed, product: product) == "0.7.1")

        // The replaced version is kept as one zip, and going back swaps it in the same way.
        let support = dir.appendingPathComponent("support", isDirectory: true)
        try PreviousVersion.keep(update.app, version: "0.7.0", support: support)
        update.discard()
        precondition(PreviousVersion.find(support)?.version == "0.7.0")
        let back = try PreparedUpdate.unpack(PreviousVersion.find(support)!.archive, installed: installed, current: "0.7.1",
                                             product: product, version: "0.7.0")
        try back.install()
        try expect(PreparedUpdate.verifyApp(installed, product: product) == "0.7.0")
        try PreviousVersion.keep(back.app, version: "0.7.1", support: support)
        back.discard()
        precondition(PreviousVersion.find(support)?.version == "0.7.1")
        try expect(files.contentsOfDirectory(atPath: PreviousVersion.folder(support).path) == ["0.7.1.zip"])
        try expect(files.contentsOfDirectory(atPath: apps.path) == ["My SOLIDWORKS.app"])

        // A bundle changed after signing is refused.
        try Data("changed".utf8).write(to: built.appendingPathComponent("Contents/Resources/file.txt"))
        precondition((try? PreparedUpdate.verifyApp(built, product: product)) == nil, "An altered app was accepted")

        // Settings are copied before each update; the newest five copies stay.
        try Data(#"{"prefix": "/p"}"#.utf8).write(to: support.appendingPathComponent("config.json"))
        for index in 0..<7 {
            try SettingsBackup.save(support: support, version: "0.7.\(index)", preferences: ["graphics": "maximum"],
                                    now: Date(timeIntervalSince1970: 1_800_000_000 + Double(index)))
        }
        let backups = try files.contentsOfDirectory(atPath: support.appendingPathComponent("Backups").path).sorted()
        precondition(backups.count == 5 && backups.first!.hasSuffix(" v0.7.2") && backups.last!.hasSuffix(" v0.7.6"))
        let newest = support.appendingPathComponent("Backups/" + backups.last!)
        try expect(Data(contentsOf: newest.appendingPathComponent("config.json")) == Data(#"{"prefix": "/p"}"#.utf8))
        let saved = try PropertyListSerialization.propertyList(from: Data(contentsOf: newest.appendingPathComponent("preferences.plist")),
                                                               format: nil) as? [String: Any]
        precondition(saved?["graphics"] as? String == "maximum")

        // The new version reads what it was updated from once.
        try UpdateRecord(from: "0.7.0", to: "0.7.1", notes: ["en": "Fixes"]).write(support)
        precondition(UpdateRecord.take(support, version: "0.7.2") == nil && UpdateRecord.take(support, version: "0.7.1") == nil)
        try UpdateRecord(from: "0.7.0", to: "0.7.1", notes: ["en": "Fixes"]).write(support)
        precondition(UpdateRecord.take(support, version: "0.7.1")?.from == "0.7.0" && UpdateRecord.take(support, version: "0.7.1") == nil)

        // Folders of an interrupted update are removed once old, and only when they hold this app alone.
        let leftover = apps.appendingPathComponent(".solidworks-update-old", isDirectory: true)
        let foreign = apps.appendingPathComponent(".solidworks-update-foreign", isDirectory: true)
        _ = try fakeApp(leftover.appendingPathComponent("SOLIDWORKS 2025.app"), version: "0.7.0")
        _ = try fakeApp(foreign.appendingPathComponent("Other.app"), version: "1.0.0", product: "org.example.other")
        for folder in [leftover, foreign] {
            try files.setAttributes([.creationDate: Date().addingTimeInterval(-7200)], ofItemAtPath: folder.path)
        }
        PreparedUpdate.removeLeftovers(beside: installed, product: product, now: Date())
        precondition(!files.fileExists(atPath: leftover.path) && files.fileExists(atPath: foreign.path))
        let fresh = apps.appendingPathComponent(".solidworks-update-fresh", isDirectory: true)
        _ = try fakeApp(fresh.appendingPathComponent("SOLIDWORKS 2025.app"), version: "0.7.0")
        PreparedUpdate.removeLeftovers(beside: installed, product: product)
        precondition(files.fileExists(atPath: fresh.path), "An update under way lost its folder")

        // Optional end to end: a feed (local server or the published one), a disposable copy of an older app.
        let environment = ProcessInfo.processInfo.environment
        if let address = environment["SW_LAUNCHER_UPDATE_FEED"], let trusted = environment["SW_LAUNCHER_UPDATE_KEY"],
           let source = environment["SW_LAUNCHER_E2E_APP"] {
            let e2e = dir.appendingPathComponent("e2e", isDirectory: true)
            try files.createDirectory(at: e2e, withIntermediateDirectories: false)
            let app = e2e.appendingPathComponent("SOLIDWORKS 2025.app")
            try run("/usr/bin/ditto", source, app.path)
            let current = try PreparedUpdate.verifyApp(app, product: product)
            let feeds = [URL(string: address)!]
            let release = try await UpdateRelease.latest(UpdateSource(feeds: feeds, keys: [UpdateSource.key(trusted)!],
                                                                      product: product), feeds: feeds)
            precondition(release.isNewer(than: current), "The feed offers \(release.version), not newer than \(current)")
            final class Seen: @unchecked Sendable { var last = 0.0 }
            let seen = Seen()
            let downloaded = try await PreparedUpdate.download(release) { seen.last = $0 }
            defer { try? files.removeItem(at: downloaded) }
            let staged = try PreparedUpdate.unpack(downloaded, installed: app, current: current, product: product,
                                                   version: release.version)
            defer { staged.discard() }
            try staged.install()
            try expect(PreparedUpdate.verifyApp(app, product: product) == release.version)
            try staged.swap()
            try expect(PreparedUpdate.verifyApp(app, product: product) == current)
            print("Verified the update \(current) → \(release.version) from \(address) (progress \(Int(seen.last * 100))%) and the swap back")
        }
    }

    static func programs() {
        // The main setup stays at the top level, where earlier launchers and the MCP server read it.
        var config: [String: Any] = ["prefix": "/main", "runtime_app": "/wine.app", "lock": "/main.lock", "home_drive": "H",
                                     "expected_sldworks_sha256": "aa", "original_sidecars": ["opengl32.dll": "bb"]]
        precondition(ProgramConfig.active(config) == InstalledProgram.main)
        precondition(ProgramConfig.programs(config).map(\.year) == [2025])
        let older = FoundProgram(year: 2022, version: "30.5", program: "drive_c/Program Files/SOLIDWORKS Corp/SOLIDWORKS/SLDWORKS.exe")
        let id = ProgramConfig.add(older, prefix: "/older", to: &config)
        precondition(id == "solidworks-2022" && ProgramConfig.add(older, prefix: "/older", to: &config) == id)
        precondition(ProgramConfig.add(older, prefix: "/other", to: &config) == "solidworks-2022-2")
        precondition(config["prefix"] as? String == "/main" && ProgramConfig.programs(config).count == 3)

        // A session of another version has nothing of the main one but the common settings.
        config["active_program"] = id
        let session = ProgramConfig.session(config)!
        precondition(session["prefix"] as? String == "/older" && session["year"] as? Int == 2022)
        precondition(session["runtime_app"] as? String == "/wine.app" && session["home_drive"] as? String == "H")
        for key in ["lock", "expected_sldworks_sha256", "original_sidecars", "programs", "active_program", "id"] {
            precondition(session[key] == nil, key)
        }
        ProgramConfig.remove(id, from: &config)
        precondition(ProgramConfig.active(config) == InstalledProgram.main && ProgramConfig.programs(config).count == 2)
        precondition(ProgramConfig.session(config)?["lock"] as? String == "/main.lock")
        config["active_program"] = "unknown"
        precondition(ProgramConfig.session(config)?["prefix"] as? String == "/main")

        // The first version found becomes the main setup.
        var empty: [String: Any] = ["runtime_app": "/wine.app"]
        precondition(ProgramConfig.session(empty) == nil)
        precondition(ProgramConfig.add(older, prefix: "/older", to: &empty) == InstalledProgram.main)
        precondition(ProgramConfig.session(empty)?["program"] as? String == older.program)
    }

    static func recents() {
        let registry = #"""
        [Software\\SolidWorks\\SOLIDWORKS 2024\\Recent File List] 1765500000
        #time=1dc6a0000000000
        "File1"="W:\\old.SLDPRT"

        [Software\\SolidWorks\\SOLIDWORKS 2025\\Recent File List] 1765500000
        #time=1dc6a0000000000
        "File2"="H:\\a \"b\".SLDASM"
        "File1"="W:\\\x0414\x0435\x0442\x0430\x043b\x044c.SLDPRT"
        "File3"=""
        "Max"=dword:00000010

        [Software\\Other]
        "File4"="W:\\no.SLDPRT"
        """#.replacingOccurrences(of: "\\\\", with: "\\\\")
        let found = RecentFiles.solidworksList(registry, year: 2025)
        precondition(found.paths == ["W:\\Деталь.SLDPRT", "H:\\a \"b\".SLDASM"], "\(found.paths)")
        precondition(found.changed > Date(timeIntervalSince1970: 1_700_000_000) && found.changed < Date(timeIntervalSince1970: 1_900_000_000))
        precondition(RecentFiles.solidworksList(registry, year: 2023).paths.isEmpty)
        let crlf = registry.replacingOccurrences(of: "\n", with: "\r\n")
        precondition(RecentFiles.solidworksList(Data(crlf.utf8), year: 2025).paths == found.paths)
        let adjacent = registry.replacingOccurrences(of: "\n\n[", with: "\n[")
        precondition(RecentFiles.solidworksList(Data(adjacent.utf8), year: 2025).paths == found.paths)

        let prefix = URL(fileURLWithPath: "/prefix"), drives = ["W": URL(fileURLWithPath: "/work")]
        precondition(RecentFiles.url(of: "w:\\a\\b.SLDPRT", prefix: prefix, drives: drives)?.path == "/work/a/b.SLDPRT")
        precondition(RecentFiles.url(of: "C:\\x.SLDPRT", prefix: prefix, drives: drives)?.path == "/prefix/drive_c/x.SLDPRT")
        precondition(RecentFiles.url(of: "Q:\\x.SLDPRT", prefix: prefix, drives: drives) == nil)
        precondition(RecentFiles.url(of: "\\\\server\\x.SLDPRT", prefix: prefix, drives: drives) == nil)

        // Opened later through the launcher: first. Hidden: gone until it is opened again.
        let time = Date(timeIntervalSince1970: 1_800_000_000)
        var files = RecentFiles()
        func url(_ name: String) -> URL { URL(fileURLWithPath: "/work/\(name).SLDPRT") }
        files.record([url("late")], at: time.addingTimeInterval(60))
        files.record([url("early")], at: time.addingTimeInterval(-600))
        let list = [url("one"), url("two"), url("late")]
        precondition(files.merged(with: list, changed: time).map(\.name) == ["late", "one", "two", "early"])
        files.hide(url("one"), at: time.addingTimeInterval(10))
        precondition(files.merged(with: list, changed: time).map(\.name) == ["late", "two", "early"])
        files.record([url("one")], at: time.addingTimeInterval(90))
        precondition(files.merged(with: list, changed: time).map(\.name) == ["one", "late", "two", "early"])
    }

    static func previewRevisions() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        let url = folder.appendingPathComponent("Вал.SLDPRT")
        let other = folder.appendingPathComponent("Bearing.SLDASM")
        try Data([1]).write(to: url)
        try Data([2]).write(to: other)
        var history = RecentFiles()
        history.record([url, other])
        func recent() -> [RecentFile] { history.files(prefix: nil, year: 2025, drives: [:]) }
        let files = recent()
        let part = files.first { $0.kind == "sldprt" }!
        precondition(part.revision?.size == 1 && recent() == files)
        var selection = RecentSelection(id: part.id)
        selection.query = "  вАл "
        precondition(selection.matches(files) == [part])
        selection.query = ".sldasm"
        precondition(selection.current(in: selection.matches(files))?.name == "Bearing")
        selection.query = "absent"
        precondition(selection.current(in: selection.matches(files)) == nil)
        selection.query = ""
        precondition(selection.current(in: selection.matches(files)) == part)
        // Same name, same length, same mtime, new file. Selection survives but content must change.
        let date = try FileManager.default.attributesOfItem(atPath: url.path)[.modificationDate] as! Date
        try Data([3]).write(to: url, options: .atomic)
        try FileManager.default.setAttributes([.modificationDate: date], ofItemAtPath: url.path)
        let replaced = selection.current(in: recent())!
        precondition(replaced.id == part.id && replaced.previewID != part.previewID)
        try Data([4, 5]).write(to: url)
        precondition(selection.current(in: recent())?.previewID != replaced.previewID)
        try FileManager.default.removeItem(at: url)
        precondition(selection.current(in: recent())?.name == "Bearing")
    }

    static func documentDelivery() async {
        let target = CADSession(owner: 2, pid: 3, started: 100)
        let replacement = CADSession(owner: 2, pid: 3, started: 200)
        var sends = 0
        // No visible window is required. Only the bridge-not-ready result may retry.
        let accepted = await target.deliverOpen(current: { target }, send: {
            sends += 1
            return sends == 1 ? 5 : 0
        }, retryDelay: .zero)
        precondition(accepted == 0 && sends == 2)
        sends = 0
        let uncertain = await target.deliverOpen(current: { target }, send: {
            sends += 1
            return 6
        }, retryDelay: .zero)
        precondition(uncertain == 6 && sends == 1)
        sends = 0
        let stale = await target.deliverOpen(current: { sends == 0 ? target : replacement }, send: {
            sends += 1
            return 5
        }, retryDelay: .zero)
        precondition(stale == nil && sends == 1)
        let ended = await target.deliverOpen(current: { nil }, send: { preconditionFailure("Missing session") })
        precondition(ended == nil)
        let expired = await target.deliverOpen(current: { target }, send: { preconditionFailure("Timeout") }, timeout: .zero)
        precondition(expired == 5)
    }

    static func sizeRefresh() {
        var refresh = SizeRefresh()
        let start = ContinuousClock.now
        precondition(refresh.begin(["/a"], force: false, now: start))
        precondition(!refresh.begin(["/a"], force: false, now: start + .seconds(59)))
        precondition(refresh.begin(["/a"], force: false, now: start + .seconds(60)))
        precondition(refresh.begin(["/b"], force: false, now: start + .seconds(61)))
        precondition(refresh.begin(["/b"], force: true, now: start + .seconds(62)))
    }

    /// A valid AX label alone doesn't guarantee an icon-only button is visible.
    @MainActor static func launcherIcons() throws {
        let sources = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Sources")
        var symbols = Set<String>()
        for file in ["Views.swift", "RecentView.swift", "Workspace.swift"] {
            let code = try String(contentsOf: sources.appendingPathComponent(file), encoding: .utf8)
            for match in code.matches(of: #/(?:systemName|systemImage|symbol|icon): "([a-z0-9.]+)"/#) {
                symbols.insert(String(match.1))
            }
        }
        precondition(symbols.contains("magnifyingglass"))
        for symbol in symbols {
            precondition(NSImage(systemSymbolName: symbol, accessibilityDescription: nil) != nil,
                         "Missing launcher symbol \(symbol)")
        }
    }

    static func designTables() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: dir) }
        precondition(DesignTable.read(dir, prefix: nil, drives: [:]).isEmpty)
        let book = dir.appendingPathComponent("part.xlsx"), model = dir.appendingPathComponent("part.SLDPRT")
        try Data().write(to: book)
        try Data().write(to: model)
        let links = [["model": "W:\\part.SLDPRT", "workbook": book.path], ["model": "W:\\gone.SLDPRT", "workbook": "/nowhere.xlsx"]]
        try JSONSerialization.data(withJSONObject: links).write(to: dir.appendingPathComponent("links.json"))
        try JSONSerialization.data(withJSONObject: [["workbook": book.path, "text": "ok"]]).write(to: dir.appendingPathComponent("status.json"))
        let tables = DesignTable.read(dir, prefix: nil, drives: ["W": dir])
        precondition(tables.count == 1 && tables[0].modelName == "part.SLDPRT" && tables[0].message == "ok" && tables[0].model != nil)
    }

    static func reports(_ dir: URL) throws {
        let facts = LauncherReport.facts(version: "0.7.0", os: .init(majorVersion: 15, minorVersion: 1, patchVersion: 2),
                                         product: "SOLIDWORKS 2025", exitStatus: 3)
        let url = LauncherReport.issue(text: "Cannot save\nmore", facts: facts,
                                       project: URL(string: "https://github.com/owner/renamed-repository")!)
        let fields = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
        precondition(url.host == "github.com" && url.path == "/owner/renamed-repository/issues/new")
        precondition(fields?.first(where: { $0.name == "title" })?.value == "Cannot save")
        let body = fields?.first(where: { $0.name == "body" })?.value ?? ""
        precondition(body.contains("Launcher: 0.7.0") && body.contains("exit status: 3"))
        precondition(!body.contains("/Users/") && !body.contains(".log"))

        let log = """
        {"prefix": "/Users/jane/Secret Project/prefix", "lock": "/Volumes/ACME/l.lock"}
        opening /Users/jane/Secret Project/Gear box.SLDPRT now
        argument 'H:\\Secret Project\\Gear box.sldasm' title [Gear box.SLDPRT *]
        C:\\users\\jane\\AppData\\x.tmp
        C:\\Program Files\\SOLIDWORKS\\sldappu.dll kept
        Jane Doe on Janes-Mac, jane@example.com, 10.1.2.3 and 127.0.0.1
        serial 9000 1234 5678 9012 3456 AB12
        0024:err:module:import_dll Library x.dll not found
        """
        let clean = LauncherReport.redacted(log, names: ["jane": "<user>", "Jane Doe": "<user>", "Janes-Mac": "<computer>"])
        for secret in ["jane", "Jane", "Secret", "Gear", "ACME", "example.com", "10.1.2.3", "9012"] {
            precondition(!clean.contains(secret), "\(secret) in:\n\(clean)")
        }
        for kept in ["sldappu.dll kept", "err:module:import_dll Library x.dll not found", "127.0.0.1", ".SLDPRT"] {
            precondition(clean.contains(kept), "no \(kept) in:\n\(clean)")
        }

        for (name, text) in [("session-1.log", "old"), ("session-2.log", "a\nb\nc"), ("programs-9.log", "other")] {
            try Data(text.utf8).write(to: dir.appendingPathComponent(name))
        }
        precondition(LauncherReport.newestLog(in: dir, lines: 2) == "session-2.log\n\nb\nc")
        let archive = try LauncherReport.archive(text: "x", facts: facts, log: "log", picture: Data([1]), in: dir.appendingPathComponent("reports"))
        let names = Engine.run("/usr/bin/unzip", ["-Z1", archive.path])
        precondition(["report.txt", "session.log", "screenshot.png"].allSatisfy(names.contains), names)
    }

    /// The trial path of the install wizard through SetupTool and the real sw-setup: a placeholder kit,
    /// the journal from version to finish, rehearsed steps, an error stage and a cancelled step.
    @MainActor static func installWizardHelper() async {
        precondition(SetupMessage.parse(#"{"stage":"toolbox","bytes":2,"total":8}"#)?.fraction == 0.25)
        precondition(SetupMessage.parse("not json") == nil)
        let tool = SetupTool()
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("wizard-" + UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let journal = dir.appendingPathComponent("trial-journal.json").path
        let kit = await tool.run(["sample-kit", dir.path])
        precondition(kit?.service_pack == "5" && kit?.prerequisites == ["webview2", "vc"], "\(String(describing: kit))")
        let checked = await tool.run(["media", kit!.path!])
        precondition(checked?.finished == true)
        for (step, extra) in [("version", ["--year", "2025"]), ("media", ["--media", dir.path]), ("place", ["--folder", dir.path])] {
            let recorded = await tool.run(["journal", "record", journal, step, "--dry-run"] + extra)
            precondition(recorded?.finished == true, step)
        }
        let r1 = await tool.run(["journal", "show", journal])
        precondition(r1?.step == "install")
        var stages: [String] = []
        let done = await tool.run(["rehearse", "install", "--pace-ms", "0"]) { stages.append($0.stage ?? "") }
        precondition(done?.finished == true && stages == ["components", "prefix", "webView", "installer"], "\(stages)")
        let r2 = await tool.run(["rehearse", "install", "--pace-ms", "0", "--fail-at", "webView"])
        precondition(r2?.error == "failed")
        let r3 = await tool.run(["space", dir.path, "--free", "1"])
        precondition(r3?.ok == false)
        // Cancelling stops the helper and gives no answer; the journal is where it was.
        Task { @MainActor in try? await Task.sleep(for: .milliseconds(300)); tool.cancel() }
        let r4 = await tool.run(["rehearse", "install", "--pace-ms", "5000"])
        precondition(r4 == nil)
        let r5 = await tool.run(["journal", "show", journal])
        precondition(r5?.step == "install")
        let r6 = await tool.run(["journal", "record", journal, "install", "--dry-run", "--prefix", "/rehearsal/p"])
        precondition(r6?.step == "finish")
        let r7 = await tool.run(["journal", "record", journal, "finish", "--dry-run"])
        precondition(r7?.step == "done")
    }
}
