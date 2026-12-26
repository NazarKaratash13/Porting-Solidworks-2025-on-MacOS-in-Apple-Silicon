#if PORT_BACKEND
import Combine
import Foundation
import PortKit
import SWPortBackend

/// The engine of the released app: the 0.7.x process supervisor and installer (SWPortBackend). It starts
/// each kind of program its own way: SOLIDWORKS through launch.py, ANSYS Student through its runner, and
/// any other Windows program of the user's through `sw-setup programs run` with the generic profile.
@MainActor
final class NativeEngine: PortEngine {
    /// How long a program that is not SOLIDWORKS must run before the launcher calls it started.
    private static let startedAfter: Duration = .seconds(6)

    let backend = PortBackend()
    private var launches: [UUID: AnyCancellable] = [:]
    private var products: [UUID: String] = [:]
    private var activity: AnyCancellable?
    nonisolated let kind = "python"
    /// `prepare` works, but SOLIDWORKS started no faster after it (33.8 s against 33.7, 25 December 2026), so the
    /// launcher does not offer it.
    nonisolated let capabilities = EngineCapabilities(movesFiles: true, prepares: false)

    func launch(_ request: LaunchRequest) -> AsyncStream<LaunchEvent> {
        let (stream, events) = AsyncStream.makeStream(of: LaunchEvent.self)
        products[request.id] = request.program.product
        switch request.program.product {
        case "ansys-student":
            Task {
                let arguments = request.arguments
                let language = arguments.firstIndex(of: "--ansys-language").flatMap { arguments.indices.contains($0 + 1) ? arguments[$0 + 1] : nil }
                await supervise(events) { await self.backend.launchAnsys(language: language) }
            }
        case Program.customProduct:
            Task {
                guard let prefix = request.program.prefix, let executable = request.program.executable else {
                    events.yield(.failed(code: "handover_failed", detail: nil))
                    events.finish()
                    return
                }
                await supervise(events) { await self.backend.launchOther(prefix: prefix, executable: executable) }
            }
        default:
            // launch() is already on the main actor. Enter the existing supervisor queue in the
            // order Finder delivered the files, before recents work or an unrelated actor task.
            launchSolidworks(request, events)
        }
        events.onTermination = { [weak self] _ in
            Task { @MainActor in
                self?.launches[request.id] = nil
                self?.products[request.id] = nil
            }
        }
        return stream
    }

    /// A program that runs until it quits: started once it has run a few seconds without failing, then
    /// exited, or failed with what the tool says.
    private func supervise(_ events: AsyncStream<LaunchEvent>.Continuation, run: @escaping () async -> String?) async {
        let started = Task {
            try? await Task.sleep(for: Self.startedAfter)
            if !Task.isCancelled { events.yield(.ready) }
        }
        let failure = await run()
        started.cancel()
        if let failure {
            events.yield(.failed(code: "handover_failed", detail: failure))
        } else {
            events.yield(.exited)
        }
        events.finish()
    }

    private func launchSolidworks(_ request: LaunchRequest, _ events: AsyncStream<LaunchEvent>.Continuation) {
        if let reason = backend.launch(prefix: request.program.prefix, executable: request.program.executable,
                                       document: request.document, arguments: request.arguments) {
            events.yield(.failed(code: "handover_failed", detail: reason))
            events.finish()
            return
        }
        var active = false
        // Once SOLIDWORKS is ready, a failure is a quit of a running program, not a failed start.
        var running = false
        var told: [LaunchStep] = []
        launches[request.id] = backend.states.combineLatest(backend.progress).sink { state, progress in
            switch state {
            case .starting, .running:
                active = true
                guard !running else { return }
                let steps = CoreAPI.launchSteps(progress.steps)
                running = StartProgress.isReady(steps, hasWindow: state == .running)
                // A document for a SOLIDWORKS that was ready before: its start is not part of this launch.
                if !(running && told.isEmpty) {
                    var now = steps.isEmpty ? [LaunchStep(step: "environment", state: "running")] : steps
                    if request.document != nil && progress.documentsSent && !told.contains(where: { $0.step == "document_sent" }) {
                        now.append(LaunchStep(step: "document_sent", state: "ok"))
                    }
                    for step in now where !told.contains(where: { $0.step == step.step && $0.state == step.state }) {
                        told.removeAll { $0.step == step.step }
                        told.append(step)
                        events.yield(.step(step))
                    }
                }
                if running { events.yield(.ready) }
            case .idle:
                if active {
                    events.yield(.exited)
                    events.finish()
                }
            case .failed(let reason):
                events.yield(.failed(code: running ? "stopped" : "crashed", detail: reason))
                events.finish()
            }
        }
    }

    func stop(_ request: UUID) async {
        switch products[request] {
        case Program.customProduct: backend.stopOther()
        case "ansys-student": break
        default: backend.requestQuit()
        }
    }

    func bringToFront(_ program: Program) async {
        if program.product == "solidworks" { backend.showSolidworks() }
    }

    func solidworksActivity() async -> AsyncStream<Bool> {
        let (stream, values) = AsyncStream.makeStream(of: Bool.self)
        activity = backend.states
            .map { $0 == .starting || $0 == .running }
            .removeDuplicates()
            .sink { values.yield($0) }
        return stream
    }

    nonisolated func prepare(_ program: Program) -> AsyncStream<PrepareEvent> {
        let (stream, events) = AsyncStream.makeStream(of: PrepareEvent.self)
        guard program.product == "solidworks", let prefix = program.prefix else {
            events.yield(.failed("unsupported"))
            events.finish()
            return stream
        }
        // The window that shows it was closed: stop after the part being compiled.
        events.onTermination = { reason in
            if case .cancelled = reason { Task { @MainActor in self.backend.cancelPrepare() } }
        }
        Task { @MainActor in
            defer { events.finish() }
            switch await backend.prepare(prefix: prefix, progress: { events.yield(.progress($0 ?? 0)) }) {
            case .done(let count): events.yield(.finished(count))
            case .cancelled: break
            case .failed(let reason): events.yield(.failed(reason))
            }
        }
        return stream
    }

    // The production installer is the PR #9 wizard presented in the launcher window.
    nonisolated func install(_ plan: InstallPlan) -> AsyncStream<InstallEvent> {
        AsyncStream {
            $0.yield(.failed(code: "installer_unavailable"))
            $0.finish()
        }
    }

    func showInstallerWizard() async {}
    func cancelInstall() async {}

    // MARK: Moving

    nonisolated func move(_ items: [MoveItem], to folder: URL) -> AsyncStream<MoveEvent> {
        let (stream, events) = AsyncStream.makeStream(of: MoveEvent.self)
        Task { @MainActor in
            defer { events.finish() }
            for item in items {
                let end = await backend.move(item.path, to: folder, name: item.name) { stage, fraction in
                    events.yield(.progress(path: item.path, stage: stage, fraction: fraction))
                }
                switch end {
                case .done(let path, let left):
                    events.yield(.moved(from: item.path, to: path ?? folder.appendingPathComponent(item.name).path, kept: left != nil))
                case .cancelled:
                    events.yield(.cancelled)
                    return
                case .failed(let reason):
                    events.yield(.failed(reason))
                    return
                }
            }
            events.yield(.finished)
        }
        return stream
    }

    func cancelMove() async { backend.cancelMove() }

    func keptFolders() async -> [KeptFolder] { backend.keptFolders.map { KeptFolder(old: $0.old, current: $0.current) } }

    func restore(_ kept: KeptFolder) async -> String? { Self.reason(await backend.restoreFolder(old: kept.old)) }

    func discard(_ kept: KeptFolder) async -> String? {
        let end = await backend.discardFolder(old: kept.old)
        if case .done(_, let left?) = end { return left }
        return Self.reason(end)
    }

    private static func reason(_ end: PortBackend.MoveEnd) -> String? {
        if case .failed(let reason) = end { return reason }
        return nil
    }
}
#endif
