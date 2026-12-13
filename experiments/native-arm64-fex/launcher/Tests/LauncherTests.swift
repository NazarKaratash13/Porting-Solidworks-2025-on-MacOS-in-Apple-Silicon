import Darwin
import Foundation

@main
struct LauncherTests {
    static func main() async throws {
        precondition(ReleaseVersion("0.10.0")! > ReleaseVersion("0.6.10")!)
        precondition(ReleaseVersion("0.6.1-beta") == nil && ReleaseVersion("0.06.1") == nil)
        for language in UILanguage.allCases {
            precondition(SupportKey.allCases.allSatisfy { supportStrings[language]?[$0]?.isEmpty == false })
            precondition(PanelKey.allCases.allSatisfy { !panelText($0, language).isEmpty })
        }
        programs()
        recents()
        try designTables()

        precondition(NewUnits.template.arguments.isEmpty && NewUnits.mmgs.arguments == ["--new-units", "mmgs"])

        // Python must not write bytecode into the signed bundle (it would break its seal).
        precondition(Engine.engineArguments("/engine/launch.py", ["--config", "c", "--open-in-running", "a b.sldprt"])
                     == ["-B", "/engine/launch.py", "--config", "c", "--open-in-running", "a b.sldprt"])

        let name = "SOLIDWORKS-2025-AppleSilicon-v0.6.1.dmg"
        let official = "https://github.com/\(UpdateRelease.repository)/releases/download/v0.6.1/\(name)"
        let hash = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        func fixture(url: String = official, hash: String = hash, preview: Bool = false) throws -> Data {
            try JSONSerialization.data(withJSONObject: [
                "tag_name": "v0.6.1", "draft": false, "prerelease": preview, "assets": [
                    ["name": name, "size": 3, "digest": "sha256:" + hash, "browser_download_url": url]
                ]
            ])
        }
        let release = try UpdateRelease.candidate(fixture(), current: "0.6.0")
        precondition(release?.version == "0.6.1")
        let same = try UpdateRelease.candidate(fixture(), current: "0.6.1")
        let preview = try UpdateRelease.candidate(fixture(preview: true), current: "0.6.0")
        precondition(same == nil && preview == nil)
        precondition((try? UpdateRelease.candidate(fixture(url: "https://example.org/" + name), current: "0.6.0")) == nil)
        precondition((try? UpdateRelease.candidate(fixture(hash: "invalid"), current: "0.6.0")) == nil)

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

        let file = dir.appendingPathComponent("payload")
        try Data("abc".utf8).write(to: file)
        try release!.verify(file)
        try Data("xyz".utf8).write(to: file)
        do {
            try release!.verify(file)
            preconditionFailure("An altered payload was accepted")
        } catch {}

        try reports(dir)

        // Optional integration exercise with the actual public asset and a disposable app copy.
        if let source = ProcessInfo.processInfo.environment["SW_LAUNCHER_E2E_APP"] {
            let installed = dir.appendingPathComponent("SOLIDWORKS 2025.app")
            try FileManager.default.copyItem(at: URL(fileURLWithPath: source), to: installed)
            let current = Bundle(url: installed)!.infoDictionary!["CFBundleShortVersionString"] as! String
            if let upstream = try await UpdateRelease.latest(current: current) {
                let staged = try await PreparedUpdate.prepare(upstream, installed: installed, current: current, support: dir)
                defer { staged.discard() }
                precondition(staged.app != nil)
                try staged.install()
                try PreparedUpdate.verifyApp(installed, version: upstream.version)
                try staged.swap()
                try PreparedUpdate.verifyApp(installed, version: current)
                print("Verified official update \(current) → \(upstream.version) and atomic rollback in a disposable bundle")
            } else {
                preconditionFailure("The integration exercise needs a bundle older than the public release")
            }
        }
        print("PASS: launcher translations, programs, recent files, design tables, updates and reports")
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
        let url = LauncherReport.issue(text: "Cannot save\nmore", facts: facts)
        let fields = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
        precondition(url.host == "github.com" && url.path.hasSuffix("/issues/new"))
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
}
