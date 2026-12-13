import Foundation

struct RecentFile: Identifiable, Equatable {
    let url: URL
    let date: Date
    var id: String { url.path }
    var name: String { url.deletingPathExtension().lastPathComponent }
    var kind: String { url.pathExtension.lowercased() }
    var isDrawing: Bool { kind == "slddrw" || kind == "drwdot" }
}

/// The documents opened lately: those that came through the launcher or Finder (recents.json) and the list
/// SOLIDWORKS keeps in the registry of its prefix.
struct RecentFiles: Codable, Equatable {
    var opened: [String: Date] = [:]
    var hidden: [String: Date] = [:]

    static let limit = 40

    static func read(_ file: URL) -> Self {
        (try? Data(contentsOf: file)).flatMap { try? JSONDecoder().decode(Self.self, from: $0) } ?? Self()
    }

    func write(_ file: URL) {
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? JSONEncoder().encode(self).write(to: file, options: .atomic)
    }

    mutating func record(_ urls: [URL], at date: Date = Date()) {
        for url in urls { opened[url.resolvingSymlinksInPath().path] = date }
        let kept = opened.sorted { $0.value > $1.value }.prefix(4 * Self.limit)
        opened = Dictionary(uniqueKeysWithValues: Array(kept))
    }

    mutating func hide(_ url: URL, at date: Date = Date()) {
        opened[url.path] = nil
        hidden[url.path] = date
    }

    /// Newest first. SOLIDWORKS's list is in order but only has the time of its last change, so its files
    /// follow each other from there; one opened through the launcher since then comes before them.
    func merged(with list: [URL], changed: Date) -> [RecentFile] {
        var dates = opened
        var time = changed
        for url in list {
            let own = opened[url.path]
            if let own, own > changed { continue }
            time = min(time.addingTimeInterval(-1), own ?? .distantFuture)
            dates[url.path] = time
        }
        return dates.filter { path, date in hidden[path].map { date > $0 } ?? true }
            .sorted { $0.value == $1.value ? $0.key < $1.key : $0.value > $1.value }
            .map { RecentFile(url: URL(fileURLWithPath: $0.key), date: $0.value) }
    }

    /// What is still there, without waiting for a disk that is not connected.
    func files(prefix: String?, year: Int, drives: [String: URL]) -> [RecentFile] {
        var list: [URL] = [], changed = Date.distantPast
        if let prefix {
            let folder = URL(fileURLWithPath: prefix, isDirectory: true)
            if let text = try? String(decoding: Data(contentsOf: folder.appendingPathComponent("user.reg")), as: UTF8.self) {
                let found = Self.solidworksList(text, year: year)
                changed = found.changed
                list = found.paths.compactMap { Self.url(of: $0, prefix: folder, drives: drives) }
            }
        }
        return Array(merged(with: list, changed: changed)
            .filter { documentExtensions.contains($0.kind) && FileManager.default.fileExists(atPath: $0.url.path) }
            .prefix(Self.limit))
    }

    /// File1, File2… of "Recent File List" in the text of Wine's user.reg.
    static func solidworksList(_ text: String, year: Int) -> (paths: [String], changed: Date) {
        let head = "[Software\\\\SolidWorks\\\\SOLIDWORKS \(year)\\\\Recent File List]"
        guard let start = text.range(of: head) else { return ([], .distantPast) }
        var files: [Int: String] = [:], changed = Date.distantPast
        for line in text[start.upperBound...].split(separator: "\n", omittingEmptySubsequences: false).dropFirst() {
            if line.isEmpty || line.hasPrefix("[") { break }
            if line.hasPrefix("#time="), let ticks = UInt64(line.dropFirst(6), radix: 16) {
                changed = Date(timeIntervalSince1970: Double(ticks) / 1e7 - 11_644_473_600)  // a Windows FILETIME
            }
            let parts = line.components(separatedBy: "\"=\"")
            guard parts.count == 2, parts[0].hasPrefix("\"File"), let number = Int(parts[0].dropFirst(5)),
                  parts[1].hasSuffix("\"") else { continue }
            let path = unescaped(String(parts[1].dropLast()))
            if !path.isEmpty { files[number] = path }
        }
        return (files.sorted { $0.key < $1.key }.map(\.value), changed)
    }

    /// Wine writes \\, \" and \x followed by up to four hexadecimal digits of a UTF-16 unit.
    static func unescaped(_ text: String) -> String {
        var units: [UInt16] = []
        var rest = Substring(text)
        while let first = rest.first {
            rest.removeFirst()
            guard first == "\\", let next = rest.first else {
                units += Array(String(first).utf16)
                continue
            }
            rest.removeFirst()
            if next == "x" {
                let digits = rest.prefix(4).prefix { $0.isHexDigit }
                rest.removeFirst(digits.count)
                if let unit = UInt16(digits, radix: 16) { units.append(unit) }
            } else {
                units += Array(String(next).utf16)
            }
        }
        return String(decoding: units, as: UTF16.self)
    }

    /// The Mac file of a Windows path: C: is in the prefix, the others are drives of the session.
    static func url(of path: String, prefix: URL, drives: [String: URL]) -> URL? {
        guard path.count > 3, path.dropFirst().hasPrefix(":\\") else { return nil }
        let letter = path.prefix(1).uppercased()
        guard let root = letter == "C" ? prefix.appendingPathComponent("drive_c", isDirectory: true) : drives[letter] else { return nil }
        return path.dropFirst(3).split(separator: "\\").reduce(root) { $0.appendingPathComponent(String($1)) }
            .resolvingSymlinksInPath()
    }
}

/// The Excel design tables the engine knows (design_tables.py).
struct DesignTable: Identifiable, Equatable {
    let workbook: URL
    let model: URL?
    let modelName: String
    let message: String?
    var id: String { workbook.path }

    private struct Link: Decodable { let model: String; let workbook: String }
    private struct Status: Decodable { let workbook: String; let text: String }

    static func read(_ folder: URL, prefix: String?, drives: [String: URL]) -> [Self] {
        func load<T: Decodable>(_ name: String, _ type: [T].Type) -> [T] {
            (try? Data(contentsOf: folder.appendingPathComponent(name))).flatMap { try? JSONDecoder().decode(type, from: $0) } ?? []
        }
        let messages = Dictionary(load("status.json", [Status].self).map { ($0.workbook, $0.text) }) { $1 }
        return load("links.json", [Link].self).reversed().compactMap { link in
            guard FileManager.default.fileExists(atPath: link.workbook) else { return nil }
            let model = RecentFiles.url(of: link.model, prefix: URL(fileURLWithPath: prefix ?? "/"), drives: drives)
            return Self(workbook: URL(fileURLWithPath: link.workbook),
                        model: model.flatMap { FileManager.default.fileExists(atPath: $0.path) ? $0 : nil },
                        modelName: link.model.components(separatedBy: "\\").last ?? link.model,
                        message: messages[link.workbook])
        }
    }
}
