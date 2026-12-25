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
        /// How long this program usually takes to start, when it has been measured.
        var usual: Double?

        func isDone(_ step: String) -> Bool { steps.contains { $0.step == step && $0.state == "ok" } }
        func has(_ step: String) -> Bool { steps.contains { $0.step == step } }
    }

    weak var model: AppModel?
    private(set) var sessions: [Session] = []
    /// The launch in the strip under the top bar: one that is loading, and its result for a while.
    private var stripID: UUID?
    @ObservationIgnored private var tasks: [UUID: Task<Void, Never>] = [:]
    @ObservationIgnored private var times = UserDefaults.standard.dictionary(forKey: LaunchController.timesKey) as? [String: [Double]] ?? [:]
    private static let timesKey = "launchSeconds"
    /// How long the strip says that the program is ready.
    private static let readyShown: Duration = .seconds(4)

    /// The latest session, shown in the launch log.
    var last: Session? { sessions.last }

    /// The latest session of a document (or of "no document" when nil).
    func session(for document: String?) -> Session? {
        sessions.last { $0.document?.path == document }
    }

    /// Only launches whose engine reports steps are in the strip: SOLIDWORKS that was not running.
    var strip: Session? { sessions.first { $0.id == stripID } }
    var isLoading: Bool { strip?.state == .launching }

    func dismissStrip() { stripID = nil }

    func start(program: Program, document: URL?) {
        guard let model else { return }
        // One launch per document at a time.
        if let s = session(for: document?.path), s.state == .launching { return }
        let args = (try? CoreAPI.engineArguments(program: program.id, product: program.product)) ?? []
        let request = LaunchRequest(program: program, document: document, arguments: args)
        sessions.append(Session(id: request.id, program: program, document: document, started: .now,
                                usual: StartProgress.usual(times[program.id] ?? [])))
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
            // Several documents for one start: the first of them stays in the strip.
            if !isLoading { stripID = id }
        case .ready:
            sessions[i].state = .ready
            closeSteps(of: i, as: "skipped")
            remember(sessions[i])
            if stripID == id {
                Task { [weak self] in
                    try? await Task.sleep(for: Self.readyShown)
                    if self?.stripID == id, self?.sessions.first(where: { $0.id == id })?.state != .launching { self?.stripID = nil }
                }
            }
            CoreAPI.recordLaunch(program: sessions[i].program.id, ok: true, code: nil)
            model?.reloadPrograms()
        case .failed(let code, let detail):
            sessions[i].state = .failed(code: code, detail: detail)
            closeSteps(of: i, as: "error", code: code)
            // A program that was ready and quit later is not a failed start any more, but the user should know.
            if !sessions[i].steps.isEmpty { stripID = id }
            model?.incidents.check()
            CoreAPI.recordLaunch(program: sessions[i].program.id, ok: false, code: code)
            // A launch without a file and without the strip has no place for the failure: say it where the user looks.
            if sessions[i].document == nil, stripID != id, let model {
                let reason = model.t.first(["launch.failed.\(code)", "launch.failed.generic"])
                let more = (detail ?? "").split(separator: "\n").first.map { ": " + String($0.prefix(140)) } ?? ""
                model.show(notice: "\(model.title(of: sessions[i].program)) — \(reason)\(more)")
            }
        case .exited:
            model?.incidents.check()
            if case .failed = sessions[i].state { break }
            sessions[i].state = .stopped
            closeSteps(of: i, as: "skipped")
            if stripID == id { stripID = nil }
        }
    }

    /// No step stays "running" once the launch is over.
    private func closeSteps(of index: Int, as state: String, code: String? = nil) {
        for j in sessions[index].steps.indices where sessions[index].steps[j].state == "running" {
            sessions[index].steps[j].state = state
            sessions[index].steps[j].code = code
        }
    }

    /// The time from the click until SOLIDWORKS said it was ready. A launch that joined a start already under way
    /// (its first step is older than the launch) does not count.
    private func remember(_ session: Session) {
        guard let ready = session.steps.first(where: { $0.step == "ready" && $0.state == "ok" }),
              let first = session.steps.map(\.ts).min(), first >= session.started.timeIntervalSince1970 else { return }
        let seconds = ready.ts - session.started.timeIntervalSince1970
        times[session.program.id] = Array(((times[session.program.id] ?? []) + [seconds]).suffix(StartProgress.remembered))
        UserDefaults.standard.set(times, forKey: Self.timesKey)
    }

    /// The strip in a state, for the snapshots of the screens.
    func showExample(_ steps: [LaunchStep], state: State = .launching, elapsed: Double, document: URL? = nil) {
        guard let program = model?.defaultProgram(of: "solidworks") ?? model?.programList.programs.first else { return }
        let session = Session(id: UUID(), program: program, document: document, started: .now - elapsed,
                              steps: steps, state: state, usual: 34)
        sessions = [session]
        stripID = session.id
    }

    func clearExample() {
        sessions = []
        stripID = nil
    }

    func stop(_ session: Session) {
        guard let model else { return }
        tasks[session.id]?.cancel()
        tasks[session.id] = nil
        if let i = sessions.firstIndex(where: { $0.id == session.id }) {
            sessions[i].state = .stopped
            closeSteps(of: i, as: "skipped")
        }
        if stripID == session.id { stripID = nil }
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
