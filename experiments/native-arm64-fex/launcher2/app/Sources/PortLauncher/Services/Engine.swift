import Foundation
import PortKit

// The engine is everything that runs Windows programs: Wine + FEX, the prefixes, launch.py and programs.py of
// 0.7.x, the graphics overlay. The launcher talks to it only through `PortEngine`, so the UI is the same for
// the simulated engine of the preview, the 0.7.x Python engine and the next port layer. See docs/INTEGRATION.md.

struct LaunchRequest: Sendable {
    let id = UUID()
    let program: Program
    let document: URL?
    /// From the program's settings (catalog `arg` fields), e.g. `--graphics maximum --new-units mmgs`.
    let arguments: [String]
}

enum LaunchEvent: Sendable {
    /// Progress of a step (steps and states of launchlog.rs).
    case step(LaunchStep)
    /// The program's window (and the document) is up.
    case ready
    case failed(code: String, detail: String?)
    /// The program quit.
    case exited
}

enum PrepareEvent: Sendable {
    case progress(String)
    case finished
    case failed(String)
}

struct InstallPlan: Sendable {
    let product: String
    let kit: KitReport
    let volume: URL
    let folderName: String
}

enum InstallEvent: Sendable {
    /// The vendor's wizard is open and needs the user (license, components).
    case waitingForWizard
    case installing(stage: String)
    case verifying
    case finished(Program)
    case failed(code: String)
}

/// What an engine can do; the UI hides or explains what it cannot.
struct EngineCapabilities: Sendable {
    var launches = true
    var installs = true
    var movesFiles = false
    var repairsFinder = false
    var prepares = true
}

protocol PortEngine: Sendable {
    /// "simulated", "legacy-app", "python".
    var kind: String { get }
    var capabilities: EngineCapabilities { get }

    func launch(_ request: LaunchRequest) -> AsyncStream<LaunchEvent>
    func stop(_ request: UUID) async
    func bringToFront(_ program: Program) async
    /// Whether SOLIDWORKS runs: the state now, then every change, also of a session this launcher did not start.
    func solidworksActivity() async -> AsyncStream<Bool>
    func prepare(_ program: Program) -> AsyncStream<PrepareEvent>
    func install(_ plan: InstallPlan) -> AsyncStream<InstallEvent>
    func showInstallerWizard() async
    func cancelInstall() async
}

extension PortEngine {
    /// An engine that does not see SOLIDWORKS.
    func solidworksActivity() async -> AsyncStream<Bool> { AsyncStream { $0.finish() } }
}
