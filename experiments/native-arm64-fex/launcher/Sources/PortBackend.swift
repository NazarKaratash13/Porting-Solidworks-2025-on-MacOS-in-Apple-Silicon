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

    public init() {}

    public var isBusy: Bool { engine.isBusy || engine.blocked }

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
        InstallWizard(engine: engine, manager: engine.manager, trial: trial, initialKit: kit, didStart: refresh)
    }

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

    public func showSolidworks() { engine.showSolidworks() }

    public func requestQuit() {
        guard let pid = engine.liveSession?.pid else { return }
        NSRunningApplication(processIdentifier: pid)?.terminate()
    }
}
