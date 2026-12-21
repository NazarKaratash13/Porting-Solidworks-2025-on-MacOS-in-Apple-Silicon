#if PORT_BACKEND
import Combine
import Foundation
import PortKit
import SWPortBackend

@MainActor
final class NativeEngine: PortEngine {
    let backend = PortBackend()
    private var launches: [UUID: AnyCancellable] = [:]
    nonisolated let kind = "python"
    nonisolated let capabilities = EngineCapabilities(prepares: false)

    nonisolated func launch(_ request: LaunchRequest) -> AsyncStream<LaunchEvent> {
        let (stream, events) = AsyncStream.makeStream(of: LaunchEvent.self)
        Task { @MainActor in
            if request.program.product == "ansys" {
                if let error = await backend.launchAnsys() {
                    events.yield(.failed(code: "handover_failed", detail: error))
                } else {
                    events.yield(.ready)
                }
                events.finish()
                return
            }
            if let reason = backend.launch(prefix: request.program.prefix, executable: request.program.executable,
                                           document: request.document, arguments: request.arguments) {
                events.yield(.failed(code: "handover_failed", detail: reason))
                events.finish()
                return
            }
            var active = false
            launches[request.id] = backend.states.sink { state in
                switch state {
                case .starting:
                    active = true
                case .running:
                    active = true
                    events.yield(.ready)
                case .idle:
                    if active {
                        events.yield(.exited)
                        events.finish()
                    }
                case .failed(let reason):
                    events.yield(.failed(code: "crashed", detail: reason))
                    events.finish()
                }
            }

        }
        events.onTermination = { [weak self] _ in
            Task { @MainActor in self?.launches[request.id] = nil }
        }
        return stream
    }

    func stop(_ request: UUID) async { backend.requestQuit() }
    func bringToFront(_ program: Program) async { backend.showSolidworks() }

    nonisolated func prepare(_ program: Program) -> AsyncStream<PrepareEvent> {
        AsyncStream { $0.finish() }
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
}
#endif
