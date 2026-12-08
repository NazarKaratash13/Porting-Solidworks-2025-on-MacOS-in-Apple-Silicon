import AppKit
import GameController

private enum InputSource: String, Encodable {
    case appKit, gcMouse
}

private struct Movement {
    let source: InputSource
    let time: UInt64
    let x: Double
}

private func now() -> UInt64 {
    clock_gettime_nsec_np(CLOCK_UPTIME_RAW)
}

private struct Summary: Encodable {
    let appKitEvents: Int
    let gcMouseEvents: Int
    let pairedPulses: Int
    let rejectedPulses: Int
    let medianAppKitMinusGCMouseMs: Double?
    let p95AppKitMinusGCMouseMs: Double?

    init(_ events: [Movement]) {
        appKitEvents = events.filter { $0.source == .appKit }.count
        gcMouseEvents = events.count - appKitEvents
        var matches: [Double] = []
        var rejected = 0
        var pulse: [Movement] = []

        func score() {
            guard !pulse.isEmpty else { return }
            guard let app = pulse.first(where: { $0.source == .appKit }),
                  let gc = pulse.first(where: { $0.source == .gcMouse }),
                  (app.x > 0) == (gc.x > 0) else {
                rejected += 1
                return
            }
            let delta = (Double(app.time) - Double(gc.time)) / 1e6
            guard abs(delta) <= 80 else {
                rejected += 1
                return
            }
            matches.append(delta)
        }

        for event in events.sorted(by: { $0.time < $1.time }) {
            if let last = pulse.last, event.time - last.time >= 180_000_000 {
                score()
                pulse.removeAll(keepingCapacity: true)
            }
            pulse.append(event)
        }
        score()
        matches.sort()
        pairedPulses = matches.count
        rejectedPulses = rejected
        if matches.count >= 20 {
            medianAppKitMinusGCMouseMs = matches[(matches.count - 1) / 2]
            p95AppKitMinusGCMouseMs = matches[Int(ceil(Double(matches.count) * 0.95)) - 1]
        } else {
            medianAppKitMinusGCMouseMs = nil
            p95AppKitMinusGCMouseMs = nil
        }
    }
}

private final class Capture {
    private let lock = NSLock()
    private let capacity = 18_000
    private var start: UInt64?
    private var events: [Movement] = []
    private var overflow = false

    func begin(_ time: UInt64) {
        lock.lock()
        defer { lock.unlock() }
        events.removeAll(keepingCapacity: true)
        events.reserveCapacity(capacity)
        overflow = false
        start = time
    }

    func record(_ movement: Movement, y: Double) {
        guard movement.x.isFinite, y.isFinite, abs(movement.x) > abs(y) else { return }
        lock.lock()
        defer { lock.unlock() }
        // Both streams use callback arrival on the same host clock. Allow the
        // physical button gesture to settle before admitting the first pulse.
        guard let start, movement.time >= start + 200_000_000 else { return }
        guard events.count < capacity else {
            overflow = true
            return
        }
        events.append(movement)
    }

    func finish(at end: UInt64, discard: Bool = false) -> Summary? {
        lock.lock()
        guard let started = start else {
            lock.unlock()
            return nil
        }
        start = nil
        let admitted = events.filter { $0.time < end }
        let valid = !discard && !overflow && end >= started && end - started <= 20_000_000_000
        lock.unlock()
        return valid ? Summary(admitted) : nil
    }
}

private func inventory() -> [[String: Any]] {
    GCMouse.mice().map { mouse in
        ["vendor": mouse.vendorName ?? "unknown",
         "profile": mouse.mouseInput != nil,
         "middle_button": mouse.mouseInput?.middleButton != nil]
    }
}

private func emitJSON(_ data: Data) {
    if let line = String(data: data, encoding: .utf8) { print(line) }
}

private final class Probe: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private let capture = Capture()
    private let smoke: Bool
    private let inputQueue = DispatchQueue(label: "org.swv3.CADNativeInput", qos: .userInteractive)
    private var mouse: GCMouse?
    private var monitor: Any?
    private var observers: [NSObjectProtocol] = []
    private var window: NSWindow?
    private var label: NSTextField?
    private var held = false
    private let instructions = """
        Hold the middle button inside this window. After a short pause, make brief horizontal         movements with a pause of at least 250 ms between them. Release within 20 seconds.         Use the same physical mouse throughout, with at least 20 clean movements.
        """

    init(smoke: Bool) {
        self.smoke = smoke
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 580, height: 190),
                              styleMask: [.titled, .closable], backing: .buffered, defer: false)
        window.title = "CADNativeInput"
        window.delegate = self
        window.acceptsMouseMovedEvents = true
        let text = NSTextField(wrappingLabelWithString: instructions)
        text.frame = CGRect(x: 24, y: 54, width: 532, height: 110)
        text.font = NSFont.systemFont(ofSize: 15)
        window.contentView?.addSubview(text)
        label = text
        self.window = window
        let center = NotificationCenter.default
        for name in [NSNotification.Name.GCMouseDidConnect, .GCMouseDidDisconnect] {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                self?.configure()
            })
        }
        configure()
        monitor = NSEvent.addLocalMonitorForEvents(matching: [.otherMouseDown, .otherMouseUp,
                                                              .otherMouseDragged]) { [weak self] event in
            self?.mouseEvent(event)
            return event
        }
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
        if smoke {
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
                guard let self, self.window?.isVisible == true, self.monitor != nil else { exit(1) }
                if let data = try? JSONSerialization.data(withJSONObject: [
                    "window_visible": true, "local_monitor": true, "middle_button_device": self.mouse != nil
                ], options: [.sortedKeys]) { emitJSON(data) }
                NSApp.terminate(nil)
            }
        }
    }

    private func configure() {
        cancel()
        mouse?.mouseInput?.mouseMovedHandler = nil
        let candidates = GCMouse.mice().filter { $0.mouseInput?.middleButton != nil }
        mouse = candidates.count == 1 ? candidates.first : nil
        guard let mouse else {
            label?.stringValue = "Connect exactly one GCMouse device with a middle button. \(instructions)"
            return
        }
        mouse.handlerQueue = inputQueue
        mouse.mouseInput?.mouseMovedHandler = { [capture] _, dx, dy in
            let time = now()
            capture.record(Movement(source: .gcMouse, time: time, x: Double(dx)), y: Double(dy))
        }
        label?.stringValue = instructions
    }

    private func mouseEvent(_ event: NSEvent) {
        guard event.window === window, window?.isKeyWindow == true, event.buttonNumber == 2 else { return }
        let time = now()
        switch event.type {
        case .otherMouseDown:
            guard mouse?.mouseInput?.middleButton != nil else {
                label?.stringValue = "The selected GCMouse profile has no middle button."
                return
            }
            capture.begin(time)
            held = true
        case .otherMouseDragged:
            capture.record(Movement(source: .appKit, time: time, x: event.deltaX), y: event.deltaY)
        case .otherMouseUp:
            guard held else { return }
            held = false
            guard let summary = capture.finish(at: time) else {
                label?.stringValue = "Capture exceeded 20 seconds or its event limit. Try a shorter run."
                return
            }
            if let data = try? JSONEncoder().encode(summary) { emitJSON(data) }
            let total = "Paired pulses: \(summary.pairedPulses). Rejected: \(summary.rejectedPulses)."
            if let median = summary.medianAppKitMinusGCMouseMs, let p95 = summary.p95AppKitMinusGCMouseMs {
                label?.stringValue = total + String(format: "\nAppKit minus GCMouse arrival: median %.2f ms, p95 %.2f ms.", median, p95)
            } else {
                label?.stringValue = total + " At least 20 pairs are required for timing."
            }
        default:
            break
        }
    }

    private func cancel() {
        guard held else { return }
        held = false
        _ = capture.finish(at: now(), discard: true)
        label?.stringValue = "Capture cancelled. Release the middle button before starting again."
    }

    func windowDidResignKey(_ notification: Notification) { cancel() }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        cancel()
        if let monitor { NSEvent.removeMonitor(monitor) }
        mouse?.mouseInput?.mouseMovedHandler = nil
        observers.forEach(NotificationCenter.default.removeObserver)
    }
}

private func selfTest() {
    let capture = Capture()
    capture.begin(1_000_000_000)
    capture.record(Movement(source: .gcMouse, time: 1_100_000_000, x: 4), y: 0)
    for index in 0..<20 {
        let stamp = 1_300_000_000 + UInt64(index) * 250_000_000
        capture.record(Movement(source: .gcMouse, time: stamp, x: 4), y: 0)
        capture.record(Movement(source: .appKit, time: stamp + 5_000_000, x: 2), y: 0)
    }
    capture.record(Movement(source: .appKit, time: 7_000_000_000, x: 2), y: 0)
    let stats = capture.finish(at: 8_000_000_000)
    precondition(stats?.pairedPulses == 20 && stats?.rejectedPulses == 1)
    precondition(stats?.gcMouseEvents == 20 && stats?.medianAppKitMinusGCMouseMs == 5)
    let invalidPairs = Summary([
        Movement(source: .gcMouse, time: 300_000_000, x: -3),
        Movement(source: .appKit, time: 305_000_000, x: 2),
        Movement(source: .gcMouse, time: 600_000_000, x: 3),
        Movement(source: .appKit, time: 690_000_000, x: 2),
    ])
    precondition(invalidPairs.pairedPulses == 0 && invalidPairs.rejectedPulses == 2)
    precondition(invalidPairs.p95AppKitMinusGCMouseMs == nil)
    capture.begin(10)
    precondition(capture.finish(at: 21_000_000_010) == nil)
    capture.begin(9_000_000_000)
    precondition(capture.finish(at: 9_000_000_500, discard: true) == nil)
    precondition(capture.finish(at: 9_000_001_000) == nil)
    print("CADNativeInput self-test passed")
}

@main
struct CADNativeInput {
    static func main() throws {
        switch Array(CommandLine.arguments.dropFirst()) {
        case ["--self-test"]:
            selfTest()
        case ["--inventory"]:
            NSApplication.shared.setActivationPolicy(.prohibited)
            _ = GCMouse.mice()
            RunLoop.main.run(until: Date().addingTimeInterval(2))
            try emitJSON(JSONSerialization.data(withJSONObject: inventory(), options: [.sortedKeys]))
        case ["--window"], ["--window-smoke"]:
            let app = NSApplication.shared
            let probe = Probe(smoke: CommandLine.arguments.last == "--window-smoke")
            app.setActivationPolicy(.regular)
            app.delegate = probe
            withExtendedLifetime(probe) { app.run() }
        default:
            FileHandle.standardError.write(Data("Usage: CADNativeInput --inventory | --self-test | --window | --window-smoke\n".utf8))
            exit(2)
        }
    }
}
