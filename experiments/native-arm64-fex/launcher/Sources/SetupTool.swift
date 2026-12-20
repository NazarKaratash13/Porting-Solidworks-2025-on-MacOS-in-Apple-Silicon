import Foundation

/// One JSON line of Contents/Helpers/sw-setup (../sw-setup, Rust): progress has a stage, the last line
/// has finished or an error code with its detail.
struct SetupMessage: Decodable, Equatable {
    var stage: String?
    var bytes: Int64?
    var total: Int64?
    var finished: Bool?
    var error: String?
    var detail: String?
    var rehearsal: Bool?
    // media
    var path: String?
    var service_pack: String?
    var prerequisites: [String]?
    // space
    var free: Int64?
    var ok: Bool?
    // journal
    var step: String?
    var completed: [String]?
    var year: Int?
    var media: String?
    var folder: String?
    var prefix: String?
    var attempt: String?
    var stale: [String]?
    var dry_run: Bool?

    var fraction: Double? { bytes.flatMap { bytes in total.map { Double(bytes) / Double(max($0, 1)) } } }

    static func parse(_ line: String) -> SetupMessage? {
        try? JSONDecoder().decode(SetupMessage.self, from: Data(line.utf8))
    }
}

/// Runs sw-setup one command at a time; cancel() stops the running one, as the launcher stops programs.py.
@MainActor
final class SetupTool {
    /// SOLIDWORKS_SW_SETUP points the launcher's tests at a cargo build.
    static var executable: URL {
        if let path = ProcessInfo.processInfo.environment["SOLIDWORKS_SW_SETUP"], path.hasPrefix("/") {
            return URL(fileURLWithPath: path)
        }
        return Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/sw-setup")
    }
    private var process: Process?

    /// The last line: a finished answer or a problem. Nil when the helper could not run or was cancelled.
    func run(_ arguments: [String], progress: ((SetupMessage) -> Void)? = nil) async -> SetupMessage? {
        let process = Process(), output = Pipe()
        process.executableURL = Self.executable
        process.arguments = arguments
        process.standardOutput = output
        process.standardInput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        var last: SetupMessage?
        do {
            try process.run()
            self.process = process
            for try await line in output.fileHandleForReading.bytes.lines {
                guard let message = SetupMessage.parse(line) else { continue }
                last = message
                if message.finished == nil && message.error == nil { progress?(message) }
            }
        } catch {
            last = SetupMessage(error: "helper", detail: error.localizedDescription)
        }
        process.waitUntilExit()
        if self.process === process { self.process = nil }
        return process.terminationReason == .uncaughtSignal ? nil : last
    }

    func cancel() { process?.terminate() }
}
