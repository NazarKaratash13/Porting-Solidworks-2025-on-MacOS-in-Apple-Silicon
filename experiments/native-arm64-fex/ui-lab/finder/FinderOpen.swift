import AppKit
import Darwin

// Finder-only application delegate: no Dock icon, windows, keyboard monitor,
// registration calls, or change to the original Wine application's interface.
final class FinderOpen: NSObject, NSApplicationDelegate {
    private var routing: [ObjectIdentifier: Process] = [:]
    private let expected = ["sldprt", "sldasm", "slddrw"]

    func application(_ application: NSApplication, open urls: [URL]) {
        guard !urls.isEmpty, urls.count <= 16,
              urls.allSatisfy({ $0.isFileURL && ($0.host == nil || $0.host == "localhost") &&
                               expected.contains($0.pathExtension.lowercased()) })
        else {
            detail("Finder did not provide a supported local part, assembly, or drawing.")
            return
        }
        func setting(_ key: String) -> String? {
            Bundle.main.object(forInfoDictionaryKey: key) as? String ?? ProcessInfo.processInfo.environment[key]
        }
        guard let python = setting("SWV3_FINDER_PYTHON"), python.hasPrefix("/"),
              let launch = setting("SWV3_FINDER_LAUNCH"), launch.hasPrefix("/"),
              let config = setting("SWV3_FINDER_CONFIG"), config.hasPrefix("/") else {
            detail("This optional Finder launcher has not been configured.")
            return
        }
        let task = Process()
        task.executableURL = URL(fileURLWithPath: python)
        task.arguments = [launch, "--config", config, "--finder", "--"] + urls.map(\.path)
        let identity = ObjectIdentifier(task)
        routing[identity] = task
        task.terminationHandler = { [weak self] child in
            let status = child.terminationStatus
            DispatchQueue.main.async {
                guard let self else { return }
                self.routing.removeValue(forKey: identity)
                if status != 0 { self.detail("The SOLIDWORKS launcher did not confirm the open. Check its local log or running window.") }
            }
        }
        do { try task.run() }
        catch {
            routing.removeValue(forKey: identity)
            detail("Could not start the configured SOLIDWORKS launcher.")
        }
    }

    private func detail(_ reason: String) {
        NSLog("%@", reason)
    }
}

let app = NSApplication.shared
let delegate = FinderOpen()
app.setActivationPolicy(.accessory)
app.delegate = delegate
app.run()
