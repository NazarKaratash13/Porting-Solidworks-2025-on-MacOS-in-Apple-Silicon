import Foundation

/// A problem report: a ZIP file the user makes, reads and sends. The launcher itself sends nothing.
enum LauncherReport {
    /// A GitHub issue to review and post. It is public, so it only has what the user wrote and the environment.
    /// A new issue on the project page, filled in.
    static func issue(text: String = "", facts: [String], project: URL) -> URL {
        var url = URLComponents(url: project.appendingPathComponent("issues/new"), resolvingAgainstBaseURL: false)!
        let title = text.split(separator: "\n").first.map { String($0.prefix(80)) } ?? "SOLIDWORKS launcher issue"
        let body = """
        ### What happened

        \(text.isEmpty ? "1." : String(text.prefix(3000)))

        ### Environment

        \(facts.map { "- " + $0 }.joined(separator: "\n"))

        <!-- Drag the report ZIP file here. Anyone can read it: check its contents first. -->
        """
        url.queryItems = [.init(name: "title", value: title), .init(name: "body", value: body)]
        return url.url!
    }

    static func facts(version: String, os: OperatingSystemVersion, product: String, exitStatus: Int32?) -> [String] {
        var facts = ["Launcher: \(version)", "macOS: \(os.majorVersion).\(os.minorVersion).\(os.patchVersion)",
                     "Mac: \(system("machdep.cpu.brand_string") ?? "arm64"), \(ProcessInfo.processInfo.physicalMemory >> 30) GB",
                     "Program: \(product)"]
        if let exitStatus { facts.append("Last SOLIDWORKS exit status: \(exitStatus)") }
        return facts
    }

    private static func system(_ name: String) -> String? {
        var size = 0
        guard sysctlbyname(name, nil, &size, nil, 0) == 0, size > 1 else { return nil }
        var value = [CChar](repeating: 0, count: size)
        return sysctlbyname(name, &value, &size, nil, 0) == 0 ? String(cString: value) : nil
    }

    /// The end of the newest session log, where the reason of a failure is.
    static func newestLog(in folder: URL, lines: Int = 600) -> String? {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
        guard let name = names.filter({ $0.hasPrefix("session-") && $0.hasSuffix(".log") }).max(),
              let data = try? Data(contentsOf: folder.appendingPathComponent(name)) else { return nil }
        let text = String(decoding: data.suffix(400_000), as: UTF8.self)
        return name + "\n\n" + text.split(separator: "\n", omittingEmptySubsequences: false).suffix(lines).joined(separator: "\n")
    }

    private static let documents = "sld\\w{3}|prtdot|asmdot|drwdot|xls\\w?|csv|step|stp|iges|igs|x_t|x_b|stl|3mf|dxf|dwg|pdf|docx?|pptx?|txt|png|jpe?g|zip"

    /// Names of documents, folders, people and computers, addresses and serial numbers do not go into a report.
    static func redacted(_ text: String, names: [String: String]) -> String {
        var text = text
        func replace(_ pattern: String, _ template: String) {
            text = text.replacingOccurrences(of: pattern, with: template, options: .regularExpression)
        }
        // Paths of the user, up to the quotation mark or the end of the line: names may contain spaces.
        replace("(?i)(/Users|/Volumes)/[^\"'\\n]*?\\.(\(documents))\\b", "~/<file>.$2")
        replace("(/Users|/Volumes)/[^\"'\\n]*", "~/<path>")
        replace("(?i)\\b(?!C:)([A-Z]):\\\\[^\"'\\n]*?\\.(\(documents))\\b", "$1:\\\\<file>.$2")
        replace("(?i)\\b(?!C:)([A-Z]):\\\\[^\"'\\n]*", "$1:\\\\<path>")
        replace("(?i)\\bC:(\\\\{1,2})users\\\\[^\"'\\n]*", "C:$1users$1<path>")
        // Documents named without a path, or anywhere on drive C:.
        replace("(?i)(^|[\"':\\\\/])[^\"':\\\\/\\n]*\\.(sld(?:prt|asm|drw|lfp|ftp|blk)|prtdot|asmdot|drwdot|xlsx|xlsm|step|stp)\\b", "$1<file>.$2")
        replace("[\\w.+-]+@[\\w-]+\\.[\\w.-]+", "<email>")
        for (name, placeholder) in names.sorted(by: { $0.key.count > $1.key.count }) where name.count > 2 {
            replace("(?i)(?<![\\w])" + NSRegularExpression.escapedPattern(for: name) + "(?![\\w])", placeholder)
        }
        replace("\\b\\d{4}(?:[ -]?\\d{4}){3}(?:[ -]?[A-Z0-9]{4}){0,2}\\b", "<number>")
        replace("\\b(?!127\\.0\\.0\\.1\\b)\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}\\b", "<address>")
        return text
    }

    /// The names of this account and this Mac.
    static var privateNames: [String: String] {
        var names = [NSUserName(): "<user>", NSFullUserName(): "<user>"]
        for part in NSFullUserName().split(separator: " ") { names[String(part)] = "<user>" }
        if let host = Host.current().localizedName { names[host] = "<computer>" }
        names[ProcessInfo.processInfo.hostName] = "<computer>"
        names[""] = nil
        return names
    }

    /// Writes the ZIP file. `picture` is PNG data, `log` is already redacted.
    static func archive(text: String, facts: [String], log: String?, picture: Data?, in folder: URL) throws -> URL {
        let files = FileManager.default
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.dateFormat = "yyyy-MM-dd HH.mm.ss"
        let name = "SOLIDWORKS report " + format.string(from: Date())
        let stage = files.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let contents = stage.appendingPathComponent(name, isDirectory: true)
        try files.createDirectory(at: contents, withIntermediateDirectories: true)
        defer { try? files.removeItem(at: stage) }
        try Data((text + "\n\n" + facts.joined(separator: "\n") + "\n").utf8).write(to: contents.appendingPathComponent("report.txt"))
        if let log { try Data(log.utf8).write(to: contents.appendingPathComponent("session.log")) }
        if let picture { try picture.write(to: contents.appendingPathComponent("screenshot.png")) }
        try files.createDirectory(at: folder, withIntermediateDirectories: true)
        let archive = folder.appendingPathComponent(name + ".zip")
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/ditto")
        process.arguments = ["-c", "-k", "--norsrc", "--keepParent", contents.path, archive.path]
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw CocoaError(.fileWriteUnknown) }
        return archive
    }
}
