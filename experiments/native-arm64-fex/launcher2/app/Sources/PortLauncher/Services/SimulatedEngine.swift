import AppKit
import Foundation
import PortKit

/// The engine of preview builds: realistic steps and timings, nothing is started or installed.
/// `SimulatedEngine.Scenario` lets the developer menu show failures.
final class SimulatedEngine: PortEngine, @unchecked Sendable {
    enum Scenario: String, CaseIterable, Sendable { case success, timeout, crash }

    let kind = "simulated"
    var capabilities: EngineCapabilities { EngineCapabilities(launches: true, installs: true, movesFiles: true, repairsFinder: false, prepares: true) }

    private let lock = NSLock()
    private var _scenario: Scenario = .success
    private var cancelled: Set<UUID> = []
    private var wizardContinuation: CheckedContinuation<Void, Never>?
    private var moving: Task<Void, Never>?
    private var kept: [KeptFolder] = []

    var scenario: Scenario {
        get { lock.withLock { _scenario } }
        set { lock.withLock { _scenario = newValue } }
    }

    private func isCancelled(_ id: UUID) -> Bool { lock.withLock { cancelled.contains(id) } }

    func launch(_ request: LaunchRequest) -> AsyncStream<LaunchEvent> {
        let scenario = self.scenario
        return AsyncStream { continuation in
            let task = Task {
                func step(_ name: String, _ state: String, _ detail: String? = nil, code: String? = nil, after seconds: Double) async -> Bool {
                    try? await Task.sleep(for: .milliseconds(Int(seconds * 1000)))
                    if Task.isCancelled || self.isCancelled(request.id) { return false }
                    continuation.yield(.step(LaunchStep(step: name, state: state, detail: detail, code: code)))
                    return true
                }
                guard await step("file_check", "running", after: 0.05) else { return continuation.finish() }
                guard await step("file_check", "ok", request.document == nil ? nil : "file_available", after: 0.35) else { return continuation.finish() }
                guard await step("environment", "ok", "ready", after: 0.5) else { return continuation.finish() }
                guard await step("start", "ok", "process_started", after: 0.6) else { return continuation.finish() }
                guard await step("wait_window", "running", "60s", after: 0.2) else { return continuation.finish() }
                switch scenario {
                case .success:
                    guard await step("wait_window", "ok", after: 1.6) else { return continuation.finish() }
                    if request.document != nil {
                        guard await step("open_document", "ok", after: 0.5) else { return continuation.finish() }
                    }
                    guard await step("ready", "ok", after: 0.1) else { return continuation.finish() }
                    continuation.yield(.ready)
                case .timeout:
                    guard await step("wait_window", "error", "timeout", code: "timeout", after: 2.4) else { return continuation.finish() }
                    continuation.yield(.failed(code: "timeout", detail: nil))
                case .crash:
                    guard await step("wait_window", "error", "ADL library not found", code: "crashed", after: 1.4) else { return continuation.finish() }
                    continuation.yield(.failed(code: "crashed", detail: "ADL library not found!"))
                }
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    func stop(_ request: UUID) async {
        _ = lock.withLock { cancelled.insert(request) }
    }

    func bringToFront(_ program: Program) async {}

    func prepare(_ program: Program) -> AsyncStream<PrepareEvent> {
        AsyncStream { continuation in
            let task = Task {
                for stage in ["caches", "fonts", "check"] {
                    try? await Task.sleep(for: .seconds(1.1))
                    if Task.isCancelled { return continuation.finish() }
                    continuation.yield(.progress(stage))
                }
                continuation.yield(.finished)
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    func install(_ plan: InstallPlan) -> AsyncStream<InstallEvent> {
        AsyncStream { continuation in
            let task = Task {
                continuation.yield(.waitingForWizard)
                await withCheckedContinuation { c in self.lock.withLock { self.wizardContinuation = c } }
                if Task.isCancelled { return continuation.finish() }
                for stage in ["core", "addins", "toolbox"] {
                    continuation.yield(.installing(stage: stage))
                    try? await Task.sleep(for: .seconds(2.2))
                    if Task.isCancelled { return continuation.finish() }
                }
                continuation.yield(.verifying)
                try? await Task.sleep(for: .seconds(2.0))
                let program = Program(id: "\(plan.product).preview-\(plan.kit.year ?? 0)", product: plan.product,
                                      year: plan.kit.year ?? 2025, edition: plan.kit.edition ?? "", status: "verified",
                                      isDefault: false, source: "port")
                continuation.yield(.finished(program))
                continuation.finish()
            }
            continuation.onTermination = { _ in
                task.cancel()
                self.lock.withLock { self.wizardContinuation?.resume(); self.wizardContinuation = nil }
            }
        }
    }

    /// In the simulation "showing the wizard" is the user finishing it.
    func showInstallerWizard() async {
        lock.withLock { wizardContinuation?.resume(); wizardContinuation = nil }
    }

    func cancelInstall() async {
        lock.withLock { wizardContinuation?.resume(); wizardContinuation = nil }
    }

    /// Shows the steps of a move to another disk; no file is touched.
    func move(_ items: [MoveItem], to folder: URL) -> AsyncStream<MoveEvent> {
        AsyncStream { continuation in
            let task = Task {
                defer { continuation.finish() }
                for item in items {
                    for stage in ["copy", "verify"] {
                        for step in 1...20 {
                            try? await Task.sleep(for: .milliseconds(80))
                            if Task.isCancelled {
                                continuation.yield(.cancelled)
                                return
                            }
                            continuation.yield(.progress(path: item.path, stage: stage, fraction: Double(step) / 20))
                        }
                    }
                    let target = folder.appendingPathComponent(item.name).path
                    self.lock.withLock { self.kept.append(KeptFolder(old: item.path, current: target)) }
                    continuation.yield(.moved(from: item.path, to: target, kept: true))
                }
                continuation.yield(.finished)
            }
            lock.withLock { moving = task }
        }
    }

    func cancelMove() async { lock.withLock { moving?.cancel() } }
    func keptFolders() async -> [KeptFolder] { lock.withLock { kept } }
    func restore(_ kept: KeptFolder) async -> String? { forget(kept) }
    func discard(_ kept: KeptFolder) async -> String? { forget(kept) }

    private func forget(_ folder: KeptFolder) -> String? {
        lock.withLock { kept.removeAll { $0 == folder } }
        return nil
    }
}

/// Hands documents to the installed 0.7.x launcher ("SOLIDWORKS 2025.app"), which starts the real engine.
/// Useful to try the new interface with real SOLIDWORKS before the engine is connected; progress is not
/// visible from here, so the session reports "handed over".
final class LegacyAppEngine: PortEngine, @unchecked Sendable {
    let kind = "legacy-app"
    let app: URL
    init(app: URL) { self.app = app }

    var capabilities: EngineCapabilities { EngineCapabilities(launches: true, installs: false, movesFiles: false, repairsFinder: false, prepares: false) }

    func launch(_ request: LaunchRequest) -> AsyncStream<LaunchEvent> {
        let app = self.app
        return AsyncStream { continuation in
            Task { @MainActor in
                continuation.yield(.step(LaunchStep(step: "file_check", state: "ok")))
                let config = NSWorkspace.OpenConfiguration()
                config.activates = true
                do {
                    if let doc = request.document {
                        try await NSWorkspace.shared.open([doc], withApplicationAt: app, configuration: config)
                    } else {
                        try await NSWorkspace.shared.openApplication(at: app, configuration: config)
                    }
                    continuation.yield(.step(LaunchStep(step: "start", state: "ok", detail: "handed_over")))
                    continuation.yield(.step(LaunchStep(step: "ready", state: "ok")))
                    continuation.yield(.ready)
                } catch {
                    continuation.yield(.step(LaunchStep(step: "start", state: "error", code: "handover_failed")))
                    continuation.yield(.failed(code: "handover_failed", detail: error.localizedDescription))
                }
                continuation.finish()
            }
        }
    }

    func stop(_ request: UUID) async {}
    func bringToFront(_ program: Program) async {
        await MainActor.run { _ = NSWorkspace.shared.open(app) }
    }
    func prepare(_ program: Program) -> AsyncStream<PrepareEvent> { AsyncStream { $0.yield(.failed("unsupported")); $0.finish() } }
    func install(_ plan: InstallPlan) -> AsyncStream<InstallEvent> { AsyncStream { $0.yield(.failed(code: "unsupported")); $0.finish() } }
    func showInstallerWizard() async {}
    func cancelInstall() async {}
}
