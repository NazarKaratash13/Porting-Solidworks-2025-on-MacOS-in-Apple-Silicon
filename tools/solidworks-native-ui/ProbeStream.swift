import Foundation
import Darwin

struct ProbeError: LocalizedError, Sendable {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

struct ProbeConfig: Sendable {
    let runtime: URL
    let prefix: URL
    let probe: URL

    var root: URL { prefix.deletingLastPathComponent() }

    private static func canonical(_ input: String) throws -> URL {
        guard let resolved = realpath(input, nil) else { throw ProbeError("Could not resolve the local path.") }
        defer { free(resolved) }
        return URL(fileURLWithPath: String(cString: resolved))
    }

    init(runtime: String, prefix: String, probe: URL) throws {
        self.runtime = try Self.canonical(runtime)
        self.prefix = try Self.canonical(prefix)
        self.probe = try Self.canonical(probe.path)
        let files = FileManager.default
        guard files.isExecutableFile(atPath: self.runtime.appendingPathComponent("lib/wine/x86_64-unix/wine").path),
              files.isReadableFile(atPath: self.probe.path),
              files.fileExists(atPath: self.prefix.appendingPathComponent("drive_c/sw-v3-native-ui-lab").path),
              self.prefix.appendingPathComponent("dosdevices/z:").resolvingSymlinksInPath().path == "/" else {
            throw ProbeError("Supply a Wine runtime and a disposable prefix with the native UI lab marker.")
        }
    }

    func workspacePath(_ input: URL, existing: Bool) throws -> String {
        let file: URL
        if existing {
            file = try Self.canonical(input.path)
        } else {
            let parent = try Self.canonical(input.deletingLastPathComponent().path)
            file = parent.appendingPathComponent(input.lastPathComponent)
            var metadata = stat()
            guard lstat(file.path, &metadata) == -1, errno == ENOENT else {
                throw ProbeError("Choose a new SLDPRT destination.")
            }
        }
        let path = file.path
        guard path.hasPrefix(root.path + "/"),
              ["sldprt", "sldasm", "slddrw"].contains(file.pathExtension.lowercased()),
              !path.contains(":"), !path.contains("\\"), path.unicodeScalars.allSatisfy({$0.value >= 32}) else {
            throw ProbeError("Choose a SOLIDWORKS file inside the laboratory directory.")
        }
        return "Z:" + path.replacingOccurrences(of: "/", with: "\\")
    }
}

struct TreeNode: Decodable, Equatable, Sendable {
    let text: String?
    let object_type: Int?
    let children: [TreeNode]
}
struct ModelTree: Decodable, Equatable, Sendable { let nodes: [TreeNode] }
struct OriginalSelection: Decodable, Equatable, Sendable {
    struct Item: Decodable, Equatable, Sendable { let name: String?; let type: Int? }
    let items: [Item]
}
struct OriginalCommand: Decodable, Equatable, Sendable { let ui_active: Bool? }
struct OriginalGeometry: Decodable, Equatable, Sendable { let volume_m3: Double }
struct OriginalDimension: Decodable, Equatable, Sendable { let metres: Double? }
struct ProbeReply: Decodable, Sendable {
    let ok: Bool
    let error: String?
    let title: String?
    let path: String?
    let feature_tree: ModelTree?
    let selection: OriginalSelection?
    let running_command: OriginalCommand?
    let geometry: OriginalGeometry?
    let verified_dimension: OriginalDimension?
    let saved: String?
}
struct ProbeEvent: Decodable, Sendable {
    let kind: String
    let mask: Int?
    let sequence: Int?
}

final class ProbeStream: @unchecked Sendable {
    typealias Handler = @Sendable (Result<ProbeReply, ProbeError>) -> Void
    private struct Request { let data: Data; let completion: Handler }
    private let queue = DispatchQueue(label: "local.swv3.native.probe")
    private let config: ProbeConfig
    private let event: @Sendable (ProbeEvent) -> Void
    private let failure: @Sendable (ProbeError) -> Void
    private let input = Pipe()
    private let output = Pipe()
    private let process = Process()
    private var active: Request?
    private var pending: [Request] = []
    private var timeout: DispatchWorkItem?
    private var buffer = Data()
    private var ready = false
    private var stopped = false

    init(_ config: ProbeConfig, event: @escaping @Sendable (ProbeEvent) -> Void,
         failure: @escaping @Sendable (ProbeError) -> Void) {
        self.config = config
        self.event = event
        self.failure = failure
    }

    func start() {
        queue.async { [self] in
            self.process.executableURL = self.config.runtime.appendingPathComponent("lib/wine/x86_64-unix/wine")
            self.process.currentDirectoryURL = self.config.prefix.appendingPathComponent("drive_c")
            self.process.arguments = ["Z:" + self.config.probe.path.replacingOccurrences(of: "/", with: "\\"),
                                      "live-session"]
            var environment = ProcessInfo.processInfo.environment
            environment["WINEPREFIX"] = self.config.prefix.path
            environment["CX_ROOT"] = self.config.runtime.path
            environment["WINEDEBUG"] = "-all"
            environment["SWV3_NATIVE_UI_LAB"] = "1"
            self.process.environment = environment
            self.process.standardInput = self.input
            self.process.standardOutput = self.output
            self.process.standardError = FileHandle.standardError
            self.output.fileHandleForReading.readabilityHandler = { [weak self] handle in
                let data = handle.availableData
                if data.isEmpty { handle.readabilityHandler = nil }
                guard let self else { return }
                self.queue.async {
                    if data.isEmpty { self.finish(ProbeError("The SOLIDWORKS connection closed.")) }
                    else { self.receive(data) }
                }
            }
            do {
                try self.process.run()
                self.armTimeout()
            } catch {
                self.finish(ProbeError(error.localizedDescription))
            }
        }
    }

    func request(_ fields: [String], completion: @escaping Handler) {
        queue.async {
            guard !self.stopped, self.pending.count < 24,
                  fields.allSatisfy({ !$0.isEmpty && $0.unicodeScalars.allSatisfy { $0.value >= 32 } }) else {
                completion(.failure(ProbeError("The bridge is unavailable or the request is invalid.")))
                return
            }
            let encoded = Data((fields.joined(separator: "\t") + "\n").utf8)
            guard encoded.count <= 4096 else {
                completion(.failure(ProbeError("The requested paths exceed the laboratory protocol limit.")))
                return
            }
            self.pending.append(Request(data: encoded, completion: completion))
            self.advance()
        }
    }

    func stop() { queue.async { self.finish(nil) } }

    private func advance() {
        guard ready, active == nil, !pending.isEmpty else { return }
        active = pending.removeFirst()
        guard let active else { return }
        do {
            try input.fileHandleForWriting.write(contentsOf: active.data)
            armTimeout()
        } catch {
            finish(ProbeError(error.localizedDescription))
        }
    }

    private func armTimeout() {
        timeout?.cancel()
        let timer = DispatchWorkItem { [weak self] in
            self?.finish(ProbeError("SOLIDWORKS stopped responding. The last command outcome is unknown. It was not retried."))
        }
        timeout = timer
        queue.asyncAfter(deadline: .now() + 40, execute: timer)
    }

    private func receive(_ data: Data) {
        guard !stopped else { return }
        buffer.append(data)
        guard buffer.count <= 16_000_000 else { finish(ProbeError("Probe response exceeded its limit.")); return }
        while let end = buffer.firstIndex(of: 10) {
            let line = Data(buffer[..<end])
            buffer.removeSubrange(...end)
            guard let tab = line.firstIndex(of: 9) else { continue }
            let prefix = String(decoding: line[..<tab], as: UTF8.self)
            let payload = line[line.index(after: tab)...]
            do {
                if prefix == "SWV3-EVENT/1" {
                    let message = try JSONDecoder().decode(ProbeEvent.self, from: payload)
                    if message.kind == "ready" {
                        ready = true
                        timeout?.cancel()
                        advance()
                    }
                    event(message)
                } else if prefix == "SWV3-IPC/1" {
                    let reply = try JSONDecoder().decode(ProbeReply.self, from: payload)
                    guard let request = active else {
                        finish(ProbeError(reply.error ?? "The Probe replied before a request was sent."))
                        return
                    }
                    timeout?.cancel()
                    active = nil
                    request.completion(reply.ok ? .success(reply) : .failure(ProbeError(reply.error ?? "SOLIDWORKS rejected the operation.")))
                    advance()
                }
            } catch {
                finish(ProbeError("Invalid response from Probe. The last command was not retried."))
                return
            }
        }
    }

    private func finish(_ reason: ProbeError?) {
        guard !stopped else { return }
        stopped = true
        timeout?.cancel()
        output.fileHandleForReading.readabilityHandler = nil
        try? input.fileHandleForWriting.close()
        if process.isRunning { process.terminate() }
        let problem = reason ?? ProbeError("The laboratory session was closed.")
        active?.completion(.failure(problem))
        pending.forEach { $0.completion(.failure(problem)) }
        active = nil
        pending.removeAll()
        if let reason { failure(reason) }
    }
}
