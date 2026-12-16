import AppKit
import Darwin

/// Published by the supervisor while it holds this prefix's launch lock.
struct CADSession: Decodable, Equatable {
    let owner: pid_t
    let pid: pid_t
    let started: TimeInterval

    static func read(prefix: String) -> Self? {
        let marker = URL(fileURLWithPath: prefix, isDirectory: true)
            .appendingPathComponent(".swv3-fex-session.json")
        guard let data = try? Data(contentsOf: marker),
              let session = try? JSONDecoder().decode(Self.self, from: data),
              session.isLive else { return nil }
        return session
    }

    var isLive: Bool {
        guard owner > 1, pid > 1 else { return false }
        var process = proc_bsdinfo()
        let size = Int32(MemoryLayout<proc_bsdinfo>.size)
        guard proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &process, size) == size,
              process.pbi_ppid == UInt32(owner), process.pbi_uid == getuid() else { return false }
        // Check the birth time as well, so an abandoned marker cannot identify a reused PID.
        let birth = Double(process.pbi_start_tvsec) + Double(process.pbi_start_tvusec) / 1_000_000
        return abs(started - birth) < 10
    }

    var hasWindow: Bool {
        guard let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                                       kCGNullWindowID) as? [[String: Any]] else { return false }
        return windows.contains { window in
            guard window[kCGWindowOwnerPID as String] as? pid_t == pid,
                  window[kCGWindowLayer as String] as? Int == 0,
                  let bounds = window[kCGWindowBounds as String] as? [String: Any],
                  let width = bounds["Width"] as? Double, let height = bounds["Height"] as? Double else { return false }
            return width >= 400 && height >= 250
        }
    }

    /// The bridge registers its message window after attaching to the COM frame.
    /// Its explicit "not ready" response is safe to retry. An ambiguous timeout
    /// might already have delivered WM_COPYDATA, so never retry other errors.
    func deliverOpen(current: () -> CADSession?, send: () -> Int32,
                     retryDelay: Duration = .seconds(2), timeout: Duration = .seconds(120)) async -> Int32? {
        let deadline = ContinuousClock.now.advanced(by: timeout)
        while ContinuousClock.now < deadline {
            guard !Task.isCancelled, current() == self else { return nil }
            let status = send()
            guard status == 5 else { return status }
            do { try await Task.sleep(for: retryDelay) } catch { return nil }
        }
        return 5
    }

    /// Use the same lock as launch.py to close the gap between the last check and replacement.
    static func whileIdle<T>(config: [String: Any]?, _ action: () throws -> T) throws -> T {
        guard let prefix = config?["prefix"] as? String else { return try action() }
        let configuredLock = (config?["lock"] as? String).map { ($0 as NSString).expandingTildeInPath }
        let lock = configuredLock
            ?? URL(fileURLWithPath: prefix, isDirectory: true).appendingPathComponent(".swv3-fex.lock").path
        let fd = Darwin.open(lock, O_RDWR | O_CREAT | O_NOFOLLOW, 0o600)
        if fd < 0, errno == ENOENT, !FileManager.default.fileExists(atPath: prefix) { return try action() }
        guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        defer { close(fd) }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
        return try action()
    }

}
