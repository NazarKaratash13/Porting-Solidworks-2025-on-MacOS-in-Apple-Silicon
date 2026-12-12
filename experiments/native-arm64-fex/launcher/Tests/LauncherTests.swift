import Darwin
import Foundation

@main
struct LauncherTests {
    static func main() async throws {
        precondition(ReleaseVersion("0.10.0")! > ReleaseVersion("0.6.10")!)
        precondition(ReleaseVersion("0.6.1-beta") == nil && ReleaseVersion("0.06.1") == nil)
        for language in UILanguage.allCases {
            precondition(SupportKey.allCases.allSatisfy { supportStrings[language]?[$0]?.isEmpty == false })
        }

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

        let report = LauncherReport.issue(version: "0.6.1", os: .init(majorVersion: 15, minorVersion: 1, patchVersion: 2), exitStatus: 3)
        let fields = URLComponents(url: report, resolvingAgainstBaseURL: false)?.queryItems
        precondition(report.host == "github.com" && report.path.hasSuffix("/issues/new"))
        let body = fields?.first(where: { $0.name == "body" })?.value ?? ""
        precondition(body.contains("Launcher: 0.6.1") && body.contains("exit status: 3"))
        precondition(!body.contains("/Users/") && !body.contains(".log"))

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
        print("PASS: launcher translations, update selection and integrity, and report draft")
    }
}
