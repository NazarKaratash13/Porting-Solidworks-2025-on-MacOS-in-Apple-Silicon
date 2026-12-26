import AppKit
import Combine
import SwiftUI

/// The SwiftUI launcher shares the existing process supervisor and installer.
@MainActor
public final class PortBackend {
    public enum State: Equatable, Sendable {
        case idle, starting, running, failed(String)
    }

    private let engine = Engine()
    private let printing = DrawingPrint()
    private let updates = LauncherUpdates()
    private let windowCapture = WindowCapture()

    public init() {}

    public var isBusy: Bool { engine.isBusy || engine.blocked || engine.ansys.busy }

    public var states: AnyPublisher<State, Never> {
        engine.$state.map { state in
            switch state {
            case .setup, .ready: .idle
            case .starting: .starting
            case .running: .running
            case .failed(let reason): .failed(reason)
            }
        }
        .removeDuplicates()
        .eraseToAnyPublisher()
    }

    /// The steps of the start as launch.py wrote them, and whether the documents have reached SOLIDWORKS.
    public var progress: AnyPublisher<(steps: String, documentsSent: Bool), Never> {
        engine.$launchSteps.combineLatest(engine.$documentsSent)
            .map { (steps: $0, documentsSent: $1) }
            .eraseToAnyPublisher()
    }

    public func restore() async {
        engine.resumeSession()
        if Engine.changesFinder { engine.configureFinderOnFirstRun() }
        await engine.manager.recover()
    }

    public func setLanguage(_ language: String) {
        engine.languageChoice = language == "auto" ? "system" : language
    }

    public func setExcel(openTables: Bool, updateWorkbook: Bool) {
        engine.tablesOn = openTables
        engine.tablesUpdate = updateWorkbook
    }

    public func installer(trial: Bool, kit: URL?, refresh: @escaping () -> Void) -> some View {
        PortInstallation(engine: engine, trial: trial, kit: kit, refresh: refresh)
    }

    public func ansysInstaller() -> some View {
        AnsysWorkspace(engine: engine, manager: engine.ansys, programs: engine.manager)
            .padding(24)
            .frame(width: 720, height: 600)
            .task { await self.engine.ansys.refresh() }
    }

    /// `language` is a launcher language id from the program's settings (nil: the one chosen in the installer
    /// view, else the system's).
    public func launchAnsys(language: String? = nil) async -> String? {
        await engine.ansys.refresh()
        guard engine.ansys.installed else { return engine.t(.ansysNotInstalled) }
        engine.ansys.launchLanguage = language
        await engine.ansys.perform(.run)
        engine.ansys.launchLanguage = nil
        return engine.ansys.error
    }

    /// Runs a Windows program of the user's with the generic profile in `prefix` and waits until it has quit
    /// (sw-setup programs run). nil when it ended well, else what to tell the user.
    public func launchOther(prefix: String, executable: String) async -> String? {
        await engine.manager.runOther(prefix: URL(fileURLWithPath: prefix), program: URL(fileURLWithPath: executable))
    }

    /// Asks the program started with `launchOther` to quit; Wine's server then stops what is left.
    public func stopOther() { engine.manager.cancel() }

    public var isRunningOther: Bool { engine.manager.running }

    /// An installation (SOLIDWORKS or ANSYS) is in progress: the installer window keeps its state then.
    public var isInstalling: Bool { engine.manager.work != nil || engine.ansys.busy }

    public func launch(prefix: String?, executable: String?, document: URL?, arguments: [String]) -> String? {
        guard !engine.blocked else { return engine.t(.problemWorking) }
        let current = engine.loadConfig()
        if let prefix, current?["prefix"] as? String != prefix {
            guard !engine.isBusy,
                  let selected = ProgramConfig.programs(engine.readConfig()).first(where: {
                      $0.prefix == prefix && (executable == nil ||
                          URL(fileURLWithPath: prefix).appendingPathComponent($0.program).path == executable)
                  }) else { return engine.t(.problemMissing) }
            engine.manager.use(selected)
            guard engine.loadConfig()?["prefix"] as? String == prefix else { return engine.t(.problemMissing) }
        }
        guard engine.loadConfig() != nil else { return engine.t(.problemMissing) }
        if let document, engine.windowsPath(document) == nil { return engine.t(.errorOutsideHome) }

        if !engine.isBusy {
            engine.smoothView = arguments.contains("--smooth-view")
            for (option, value) in zip(arguments, arguments.dropFirst()) {
                switch option {
                case "--graphics": if let preset = GraphicsPreset(rawValue: value) { engine.graphics = preset }
                case "--new-units": if let units = NewUnits(rawValue: value) { engine.newUnits = units }
                case "--sw-language": engine.swLanguage = value
                default: break
                }
            }
        }

        if let document { engine.open([document]) }
        else if engine.isBusy { engine.showSolidworks() }
        else { engine.launch() }
        return nil
    }

    public var previousVersion: String? {
        guard Engine.changesFinder else { return nil }
        return PreviousVersion.find(engine.support)?.version
    }

    /// The caller has already verified the feed. Keep the existing HTTPS download, archive verification and swap.
    public func installUpdate(url: URL, version: String, size: UInt64, digest: String, notes: String?,
                              language: String, page: URL?) async -> String? {
        guard Engine.changesFinder, UpdateSource.allowed(url), let bytes = Int(exactly: size),
              let target = ReleaseVersion(version), let current = ReleaseVersion(Engine.version),
              target > current else { return engine.t(.updateInvalid) }
        let release = UpdateRelease(version: version, archive: url, size: bytes, digest: digest,
                                    notes: notes.map { [language: $0] } ?? [:], page: page, feeds: [])
        engine.alert = nil
        await updates.install(release, engine: engine)
        return engine.alert
    }

    public func rollbackUpdate() async -> String? {
        guard previousVersion != nil else { return engine.t(.updateInvalid) }
        engine.alert = nil
        await updates.goBack(engine: engine)
        return engine.alert
    }

    /// A PNG of a window the user picks in the picker of macOS (no permission to record the screen); nil: cancelled.
    public func pictureOfWindow() async throws -> Data? {
        let image: CGImage? = try await withCheckedThrowingContinuation { done in
            windowCapture.capture { done.resume(with: $0) }
        }
        return image.flatMap { NSBitmapImageRep(cgImage: $0).representation(using: .png, properties: [:]) }
    }

    public func printDrawing(savePDF: Bool) async -> String? {
        do {
            try await printing.run(engine: engine, savePDF: savePDF)
            return nil
        } catch let error as DrawingPrint.PrintError {
            return error.message(russian: engine.language == .russian)
        } catch {
            return error.localizedDescription
        }
    }

    // MARK: Moving the port's files

    public enum MoveEnd: Equatable, Sendable {
        /// `path` is the folder in use now, `left` the one that remains at the other place.
        case done(path: String?, left: String?)
        case cancelled
        case failed(String)
    }

    /// Moves one folder of the installation (sw-setup programs move): on the same disk it is renamed, to another disk
    /// it is copied and compared and the old one stays. `progress` gets the stage ("copy", "verify") and its part.
    public func move(_ path: String, to folder: URL, name: String,
                     progress: @escaping (String, Double?) -> Void) async -> MoveEnd {
        end(await engine.manager.moveKeeping(path, to: folder, name: name, progress: progress))
    }

    public enum PrepareEnd: Equatable, Sendable {
        case done(Int), cancelled, failed(String)
    }

    /// Compiles the .NET parts of the SOLIDWORKS in a prefix ahead of its next starts; SOLIDWORKS must be closed.
    public func prepare(prefix: String, progress: @escaping (Double?) -> Void) async -> PrepareEnd {
        switch await engine.manager.prepare(prefix: prefix, progress: progress) {
        case .done(let count): .done(count)
        case .cancelled: .cancelled
        case .failed(let reason): .failed(reason)
        }
    }

    /// Stops after the part being compiled.
    public func cancelPrepare() {
        if case .preparing = engine.manager.work { engine.manager.cancel() }
    }

    public func cancelMove() {
        if case .moving = engine.manager.work { engine.manager.cancel() }
    }

    /// Folders that moves have left at their old places, with where the files are now.
    public var keptFolders: [(old: String, current: String)] {
        engine.manager.keptFolders.map { ($0.old, $0.current) }
    }

    public func restoreFolder(old: String) async -> MoveEnd {
        guard let kept = engine.manager.keptFolders.first(where: { $0.old == old }) else { return .failed(engine.t(.problemMissing)) }
        return end(await engine.manager.restore(kept))
    }

    public func discardFolder(old: String) async -> MoveEnd {
        guard let kept = engine.manager.keptFolders.first(where: { $0.old == old }) else { return .failed(engine.t(.problemMissing)) }
        return end(await engine.manager.discard(kept))
    }

    private func end(_ result: ProgramManager.MoveEnd) -> MoveEnd {
        switch result {
        case .done(let path, let left): .done(path: path, left: left)
        case .cancelled: .cancelled
        case .failed(let reason): .failed(reason)
        }
    }

    public func showSolidworks() { engine.showSolidworks() }

    public func requestQuit() {
        guard let pid = engine.liveSession?.pid else { return }
        NSRunningApplication(processIdentifier: pid)?.terminate()
    }
}

private struct PortInstallation: View {
    @ObservedObject var engine: Engine
    let trial: Bool
    let kit: URL?
    let refresh: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var importing = false

    var body: some View {
        if importing {
            SetupView(engine: engine, isPresented: Binding(get: { true }, set: { showing in
                if !showing {
                    // The window outlives its content: without this the next "Install a program…" opened
                    // this screen again, and the installation wizard could never be reached.
                    importing = false
                    refresh()
                    dismiss()
                }
            }), importOnly: true)
            .onDisappear { importing = false }
        } else {
            InstallWizard(engine: engine, manager: engine.manager, trial: trial, initialKit: kit,
                          chooseExisting: trial ? nil : { importing = true }, didStart: refresh)
        }
    }
}
