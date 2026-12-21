import Darwin
import Foundation

#if !arch(arm64)
#error("Build this host client for arm64 macOS.")
#endif

private struct IPCError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

private func windowsPath(_ path: String) throws -> String {
    guard path.hasPrefix("/"), !path.contains("\\"), !path.contains(":"),
          path.unicodeScalars.allSatisfy({ $0.value >= 32 }) else {
        throw IPCError("Expected an absolute macOS path without control characters, colons or backslashes.")
    }
    let canonical: String
    if let resolved = realpath(path, nil) {
        defer { free(resolved) }
        canonical = String(cString: resolved)
    } else {
        let resolutionError = errno
        var info = stat()
        let url = URL(fileURLWithPath: path)
        let parent = url.deletingLastPathComponent().path
        guard resolutionError == ENOENT, lstat(path, &info) == -1, errno == ENOENT,
              let resolvedParent = realpath(parent, nil) else {
            throw IPCError("Cannot resolve the path or the existing parent directory: \(path)")
        }
        defer { free(resolvedParent) }
        canonical = (String(cString: resolvedParent) as NSString).appendingPathComponent(url.lastPathComponent)
    }
    return "Z:" + canonical.replacingOccurrences(of: "/", with: "\\")
}

private final class Reply: @unchecked Sendable {
    private(set) var data = Data()
    private(set) var exceededLimit = false
    let finished = DispatchSemaphore(value: 0)

    func receive(_ input: FileHandle) {
        defer { finished.signal() }
        while let chunk = try? input.read(upToCount: 65_536), !chunk.isEmpty {
            if data.count + chunk.count > 16 * 1024 * 1024 { exceededLimit = true }
            if !exceededLimit { data.append(chunk) }
        }
    }
}

private func run(_ arguments: [String]) throws -> Int32 {
    guard arguments.count >= 4 else {
        throw IPCError("Usage: sw-live RUNTIME PREFIX PROBE session|snapshot|scan|edit-fixture|reopen [arguments]")
    }
    let runtime = URL(fileURLWithPath: arguments[0], isDirectory: true)
    let prefix = URL(fileURLWithPath: arguments[1], isDirectory: true)
    let probe = URL(fileURLWithPath: arguments[2])
    let loader = runtime.appendingPathComponent("lib/wine/x86_64-unix/wine")
    let files = FileManager.default
    guard files.isExecutableFile(atPath: loader.path), files.isReadableFile(atPath: probe.path),
          files.fileExists(atPath: prefix.appendingPathComponent("system.reg").path),
          prefix.appendingPathComponent("dosdevices/z:").resolvingSymlinksInPath().path == "/" else {
        throw IPCError("The Wine loader, existing prefix with Z: mapped to /, and compiled Probe must be supplied.")
    }

    var fields = Array(arguments.dropFirst(3))
    switch (fields[0], fields.count) {
    case ("session", 1), ("ping", 1), ("command-state", 1), ("selection-state", 1), ("snapshot", 1), ("snapshot", 2), ("scan", 1), ("scan-ax", 1), ("scan-events", 2), ("visibility", 1): break
    case ("edit-fixture", 5):
        fields[1] = try windowsPath(fields[1])
        fields[2] = try windowsPath(fields[2])
    case ("select-feature", 3), ("rebuild", 2), ("lab-tree-redraw", 2), ("lab-headless-open", 2), ("open", 2), ("reopen", 2), ("reopen", 3), ("lab-visibility", 3): fields[1] = try windowsPath(fields[1])
    default: throw IPCError("Expected session, ping, command-state, selection-state, select-feature PATH NAME, rebuild PATH, snapshot [DIMENSION], scan, scan-ax, scan-events MS, visibility, lab-visibility INPUT PROPERTY, lab-tree-redraw PATH, lab-headless-open PATH, open PATH, edit-fixture INPUT OUTPUT DIMENSION METRES, or reopen PATH [DIMENSION].")
    }
    guard fields.allSatisfy({ !$0.isEmpty && $0.unicodeScalars.allSatisfy { $0.value >= 32 } }) else {
        throw IPCError("IPC fields must be nonempty and must not contain control characters.")
    }
    let request = Data((fields.joined(separator: "\t") + "\n").utf8)
    guard request.count <= 16_000 else { throw IPCError("IPC request exceeds 16,000 bytes.") }

    let child = Process()
    child.executableURL = loader
    let persistent = fields[0] == "session"
    child.arguments = [try windowsPath(probe.path), persistent ? "live-session" : "live-ipc"]
    child.currentDirectoryURL = prefix.appendingPathComponent("drive_c", isDirectory: true)
    var environment = ProcessInfo.processInfo.environment
    environment["WINEPREFIX"] = prefix.path
    environment["CX_ROOT"] = runtime.path
    environment["WINEDEBUG"] = "-all"
    child.environment = environment
    if persistent {
        child.standardInput = FileHandle.standardInput
        child.standardOutput = FileHandle.standardOutput
        child.standardError = FileHandle.standardError
        try child.run()
        child.waitUntilExit()
        return child.terminationStatus
    }
    let input = Pipe(), output = Pipe()
    child.standardInput = input
    child.standardOutput = output
    child.standardError = FileHandle.standardError
    let exited = DispatchSemaphore(value: 0)
    child.terminationHandler = { _ in exited.signal() }
    let reply = Reply()
    signal(SIGPIPE, SIG_IGN)
    try child.run()
    DispatchQueue.global(qos: .userInitiated).async { reply.receive(output.fileHandleForReading) }
    do {
        try input.fileHandleForWriting.write(contentsOf: request)
        try input.fileHandleForWriting.close()
    } catch {
        try? input.fileHandleForWriting.close()
        if child.isRunning { child.terminate() }
        throw error
    }

    let deadline = DispatchTime.now() + 30
    if exited.wait(timeout: deadline) == .timedOut {
        if child.isRunning { child.terminate() }
        if exited.wait(timeout: .now() + 1) == .timedOut && child.isRunning {
            kill(child.processIdentifier, SIGKILL)
        }
        throw IPCError("The Probe request timed out after 30 seconds. SOLIDWORKS may still be processing it.")
    }
    guard reply.finished.wait(timeout: deadline) == .success, !reply.exceededLimit else {
        throw IPCError("The Probe reply did not finish or exceeded 16 MiB.")
    }
    let marker = "SWV3-IPC/1\t"
    let lines = reply.data.split(separator: 10).map { bytes in
        String(decoding: bytes.last == 13 ? bytes.dropLast() : bytes, as: UTF8.self)
    }
    let frames = lines.filter { $0.hasPrefix(marker) }
    for line in lines where !line.hasPrefix(marker) { fputs("\(line)\n", stderr) }
    guard frames.count == 1,
          let report = try JSONSerialization.jsonObject(with: Data(frames[0].dropFirst(marker.count).utf8)) as? [String: Any],
          let ok = report["ok"] as? Bool else {
        throw IPCError("Expected one JSON response from Probe, exit status \(child.terminationStatus).")
    }
    let rendered = try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
    try FileHandle.standardOutput.write(contentsOf: rendered)
    try FileHandle.standardOutput.write(contentsOf: Data([10]))
    return ok && child.terminationStatus == 0 ? 0 : 1
}

do {
    exit(try run(Array(CommandLine.arguments.dropFirst())))
} catch {
    fputs("sw-live: \(error.localizedDescription)\n", stderr)
    exit(2)
}
