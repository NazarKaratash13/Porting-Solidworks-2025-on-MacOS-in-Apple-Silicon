import AppKit
import ApplicationServices
import Darwin
import Foundation
import Quartz

final class PreviewHost: NSObject, NSApplicationDelegate, QLPreviewPanelDataSource {
    let file: URL
    var panel: QLPreviewPanel?
    var front: AXUIElement?
    var iso: AXUIElement?
    var before: [UInt8]?
    var frontFrame: [UInt8]?
    var attempts = 0
    var accessibilityFailed = false
    var frameAttempts = 0

    init(file: URL) { self.file = file }
    func numberOfPreviewItems(in panel: QLPreviewPanel!) -> Int { 1 }
    func previewPanel(_ panel: QLPreviewPanel!, previewItemAt index: Int) -> QLPreviewItem! { file as NSURL }
    func applicationDidFinishLaunching(_ notification: Notification) {
        guard AXIsProcessTrusted(), CGPreflightScreenCaptureAccess() else { print("UNAVAILABLE permissions"); exit(2) }
        guard let panel = QLPreviewPanel.shared() else { print("UNAVAILABLE panel"); exit(2) }
        self.panel = panel
        panel.dataSource = self
        panel.setFrame(NSRect(x: 180, y: 180, width: 800, height: 600), display: true)
        panel.level = .floating
        panel.makeKeyAndOrderFront(nil)
        panel.reloadData()
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.poll() }
    }
    func visit(_ node: AXUIElement, _ depth: Int) {
        guard depth < 8 else { return }
        var role: CFTypeRef?
        var description: CFTypeRef?
        let roleResult = AXUIElementCopyAttributeValue(node, kAXRoleAttribute as CFString, &role)
        if roleResult == .cannotComplete || roleResult == .apiDisabled || roleResult == .invalidUIElement {
            accessibilityFailed = true
            return
        }
        AXUIElementCopyAttributeValue(node, kAXDescriptionAttribute as CFString, &description)
        if (role as? String) == "AXButton" {
            if ["Front", "Спереди", "Спереду", "Vorne", "Face", "Alzado", "Frontal", "正面", "前视"].contains(description as? String ?? "") { front = node }
            if ["Isometric", "Изометрия", "Ізометрія", "Isometrisch", "Isométrique", "Isométrica", "等角投影", "等轴测"].contains(description as? String ?? "") { iso = node }
        }
        var children: CFTypeRef?
        let childResult = AXUIElementCopyAttributeValue(node, kAXChildrenAttribute as CFString, &children)
        if childResult == .cannotComplete || childResult == .apiDisabled || childResult == .invalidUIElement {
            accessibilityFailed = true
        }
        if childResult == .success, let list = children as? [AXUIElement] {
            for child in list { visit(child, depth + 1) }
        }
    }
    func capture() -> [UInt8]? {
        guard let panel = panel,
              let rows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String:Any]],
              let row = rows.first(where: { ($0[kCGWindowNumber as String] as? Int) == panel.windowNumber }),
              let value = row[kCGWindowBounds as String] as? [String: CGFloat],
              let x = value["X"], let y = value["Y"], let width = value["Width"], let height = value["Height"] else { return nil }
        let bounds = CGRect(x: x + width * 0.25, y: y + height * 0.2, width: width * 0.5, height: height * 0.6)
        let overlaps = rows.prefix { ($0[kCGWindowNumber as String] as? Int) != panel.windowNumber }
        for row in overlaps {
            guard let frame = row[kCGWindowBounds as String] as? [String: CGFloat],
                  let left = frame["X"], let top = frame["Y"], let w = frame["Width"], let h = frame["Height"] else { continue }
            if (row[kCGWindowAlpha as String] as? CGFloat ?? 1) > 0 &&
                CGRect(x: left, y: top, width: w, height: h).intersects(bounds) { return nil }
        }
        typealias Capture = @convention(c) (CGRect, UInt32, UInt32, UInt32) -> Unmanaged<CGImage>?
        guard let symbol = dlsym(dlopen(nil, RTLD_LAZY), "CGWindowListCreateImage") else { return nil }
        let getImage = unsafeBitCast(symbol, to: Capture.self)
        guard let image = getImage(bounds, 1, 0, 0)?.takeRetainedValue(),
              let color = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }
        var pixels = [UInt8](repeating: 0, count: 128 * 128 * 4)
        return pixels.withUnsafeMutableBytes { raw -> [UInt8]? in
            guard let context = CGContext(data: raw.baseAddress, width: 128, height: 128, bitsPerComponent: 8,
                                          bytesPerRow: 128 * 4, space: color,
                                          bitmapInfo: CGImageAlphaInfo.noneSkipFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue) else { return nil }
            context.interpolationQuality = .none
            context.draw(image, in: CGRect(x: 0, y: 0, width: 128, height: 128))
            return Array(raw)
        }
    }
    func poll() {
        attempts += 1
        front = nil
        iso = nil
        accessibilityFailed = false
        visit(AXUIElementCreateApplication(getpid()), 0)
        if let front = front, iso != nil {
            guard let pixels = capture() else {
                if attempts < 20 { DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.poll() }; return }
                print("UNAVAILABLE frame"); exit(2)
            }
            before = pixels
            let result = AXUIElementPerformAction(front, kAXPressAction as CFString)
            guard result == .success else { print("UNAVAILABLE accessibility action \(result.rawValue)"); exit(2) }
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.captureFront() }
        } else if attempts < 20 { DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.poll() } }
        else if accessibilityFailed { print("UNAVAILABLE accessibility tree"); exit(2) }
        else { print("FAIL missing model controls"); exit(1) }
    }
    func captureFront() {
        guard let frame = capture(), let iso = iso else {
            frameAttempts += 1
            if frameAttempts < 15 { DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.captureFront() }; return }
            print("UNAVAILABLE frame"); exit(2)
        }
        frameAttempts = 0
        frontFrame = frame
        let result = AXUIElementPerformAction(iso, kAXPressAction as CFString)
        guard result == .success else { print("UNAVAILABLE accessibility action \(result.rawValue)"); exit(2) }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.check() }
    }
    func changed(_ a: [UInt8], _ b: [UInt8]) -> Int {
        guard a.count == b.count else { return 0 }
        var result = 0
        for i in stride(from: 0, to: a.count, by: 4) {
            if (1...3).contains(where: { abs(Int(a[i + $0]) - Int(b[i + $0])) > 18 }) { result += 1 }
        }
        return result
    }
    func check() {
        guard let before = before, let frontFrame = frontFrame, let after = capture() else {
            frameAttempts += 1
            if frameAttempts < 15 { DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.check() }; return }
            print("UNAVAILABLE frame"); exit(2)
        }
        let first = changed(before, frontFrame)
        let second = changed(frontFrame, after)
        let roundTrip = changed(before, after)
        print("front=\(first) return=\(second) roundtrip=\(roundTrip)")
        exit(first > 800 && second > 800 && roundTrip < min(first, second) / 2 ? 0 : 1)
    }
}
let application = NSApplication.shared
let host = PreviewHost(file: URL(fileURLWithPath: CommandLine.arguments[1]))
application.delegate = host
application.setActivationPolicy(.accessory)
application.run()
