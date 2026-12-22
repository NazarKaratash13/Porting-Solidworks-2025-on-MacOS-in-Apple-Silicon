import Foundation
import Observation
import PortKit

/// Launches through the engine and remembers each one's steps for the status bar and the launch log.
@MainActor
@Observable
final class LaunchController {
    enum State: Equatable {
        case launching
        case ready
        case failed(code: String, detail: String?)
        case stopped
    }

    struct Session: Identifiable {
        let id: UUID
        let program: Program
        let document: URL?
        let started: Date
        var steps: [LaunchStep] = []
        var state: State = .launching
    }

    weak var model: AppModel?
    private(set) var sessions: [Session] = []
    @ObservationIgnored private var tasks: [UUID: Task<Void, Never>] = [:]

    /// The latest session, shown in the launch log.
    var last: Session? { sessions.last }

    /// The latest session of a document (or of "no document" when nil).
    func session(for document: String?) -> Session? {
        sessions.last { $0.document?.path == document }
    }

    var isRunningAny: Bool { sessions.contains { $0.state == .launching } }

    func start(program: Program, document: URL?) {
        guard let model else { return }
        // One launch per document at a time.
        if let s = session(for: document?.path), s.state == .launching { return }
        let args = (try? CoreAPI.engineArguments(program: program.id, product: program.product)) ?? []
        let request = LaunchRequest(program: program, document: document, arguments: args)
        sessions.append(Session(id: request.id, program: program, document: document, started: .now))
        if sessions.count > 20 { sessions.removeFirst(sessions.count - 20) }
        let stream = model.engine.launch(request)
        tasks[request.id] = Task { [weak self] in
            for await event in stream {
                self?.handle(event, in: request.id)
            }
            self?.tasks[request.id] = nil
        }
    }

    private func handle(_ event: LaunchEvent, in id: UUID) {
        guard let i = sessions.firstIndex(where: { $0.id == id }) else { return }
        switch event {
        case .step(let step):
            if let j = sessions[i].steps.firstIndex(where: { $0.step == step.step }) {
                let first = sessions[i].steps[j].ts
                sessions[i].steps[j] = step
                sessions[i].steps[j].ts = min(first, step.ts)
            } else {
                sessions[i].steps.append(step)
            }
        case .ready:
            sessions[i].state = .ready
            CoreAPI.recordLaunch(program: sessions[i].program.id, ok: true, code: nil)
            model?.reloadPrograms()
        case .failed(let code, let detail):
            sessions[i].state = .failed(code: code, detail: detail)
            model?.incidents.check()
            CoreAPI.recordLaunch(program: sessions[i].program.id, ok: false, code: code)
            // A launch without a file has no document row to show the failure in: say it where the user looks.
            if sessions[i].document == nil, let model {
                let reason = model.t.first(["launch.failed.\(code)", "launch.failed.generic"])
                let more = (detail ?? "").split(separator: "\n").first.map { ": " + String($0.prefix(140)) } ?? ""
                model.show(notice: "\(model.title(of: sessions[i].program)) — \(reason)\(more)")
            }
        case .exited:
            model?.incidents.check()
            if case .failed = sessions[i].state { break }
            sessions[i].state = .stopped
        }
    }

    func stop(_ session: Session) {
        guard let model else { return }
        tasks[session.id]?.cancel()
        tasks[session.id] = nil
        if let i = sessions.firstIndex(where: { $0.id == session.id }) { sessions[i].state = .stopped }
        if session.program.product != "ansys-student" { Task { await model.engine.stop(session.id) } }
    }

    func retry(_ session: Session) {
        start(program: session.program, document: session.document)
    }

    func bringToFront(_ session: Session) {
        guard let model else { return }
        Task { await model.engine.bringToFront(session.program) }
    }
}
