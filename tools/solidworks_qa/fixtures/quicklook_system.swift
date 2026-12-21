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
    var referenceBounds: CGRect?
    var frameFailure = "frame"
    var controlWindow: NSWindow?

    struct Overlap: Equatable {
        let id: UInt32
        let sharing: Int
        let bounds: CGRect
        let alpha: CGFloat
    }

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
        if CommandLine.arguments.count > 2 {
            let mode = CommandLine.arguments[2]
            guard ["opaque", "transparent", "protected", "small", "translucent"].contains(mode) else {
                print("UNAVAILABLE unknown control"); exit(2)
            }
            let size: CGFloat = mode == "small" ? 1 : 80
            let rect = NSRect(x: panel.frame.midX - size / 2, y: panel.frame.midY - size / 2, width: size, height: size)
            let window = NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
            window.hasShadow = false
            window.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.statusWindow)) + 1)
            window.isOpaque = false
            window.backgroundColor = mode == "transparent" ? .clear :
                (mode == "translucent" ? NSColor.red.withAlphaComponent(0.1) : .red)
            if mode == "protected" { window.sharingType = .none }
            window.orderFrontRegardless()
            controlWindow = window
        }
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
    func overlapping(_ rows: [[String: Any]], _ number: Int, _ bounds: CGRect) -> [Overlap]? {
        guard let index = rows.firstIndex(where: { ($0[kCGWindowNumber as String] as? Int) == number }) else {
            frameFailure = "window not on screen"; return nil
        }
        var overlaps = [Overlap]()
        for row in rows.prefix(index) {
            guard let alpha = row[kCGWindowAlpha as String] as? CGFloat,
                  let frame = row[kCGWindowBounds as String] as? [String: CGFloat],
                  let left = frame["X"], let top = frame["Y"], let w = frame["Width"], let h = frame["Height"] else {
                frameFailure = "unknown window bounds"; return nil
            }
            let rect = CGRect(x: left, y: top, width: w, height: h)
            if alpha <= 0 || !rect.intersects(bounds) { continue }
            guard let id = row[kCGWindowNumber as String] as? UInt32,
                  let sharing = row[kCGWindowSharingState as String] as? Int else {
                frameFailure = "uninspectable overlap"; return nil
            }
            overlaps.append(Overlap(id: id, sharing: sharing, bounds: rect, alpha: alpha))
        }
        return overlaps
    }
    func capture() -> [UInt8]? {
        frameFailure = "frame"
        guard let panel = panel,
              let rows = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String:Any]],
              let row = rows.first(where: { ($0[kCGWindowNumber as String] as? Int) == panel.windowNumber }),
              let value = row[kCGWindowBounds as String] as? [String: CGFloat],
              let x = value["X"], let y = value["Y"], let width = value["Width"], let height = value["Height"] else { return nil }
        let bounds = CGRect(x: x + width * 0.25, y: y + height * 0.2, width: width * 0.5, height: height * 0.6).integral
        guard let overlaps = overlapping(rows, panel.windowNumber, bounds) else { return nil }
        if let control = controlWindow {
            guard overlaps.first?.id == UInt32(control.windowNumber) else {
                frameFailure = "control not foremost"; return nil
            }
            if CommandLine.arguments[2] == "protected" {
                guard overlaps.first?.sharing == 0 else { frameFailure = "control not protected"; return nil }
                print("CONTROL verified")
            }
        }
        if overlaps.contains(where: { $0.sharing != 1 && $0.sharing != 2 }) {
            frameFailure = "uninspectable overlap"; return nil
        }
        typealias Capture = @convention(c) (CGRect, UInt32, UInt32, UInt32) -> Unmanaged<CGImage>?
        guard let symbol = dlsym(dlopen(nil, RTLD_LAZY), "CGWindowListCreateImage") else { return nil }
        let getImage = unsafeBitCast(symbol, to: Capture.self)
        guard let image = getImage(bounds, 1, 0, 0)?.takeRetainedValue(),
              let color = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }
        guard panel.backingScaleFactor == 2,
              CGFloat(image.width) == 2 * bounds.width, CGFloat(image.height) == 2 * bounds.height,
              image.width * image.height <= 5_000_000 else {
            frameFailure = "Retina 2x required"
            return nil
        }
        if let referenceBounds, referenceBounds != bounds {
            frameFailure = "preview moved or resized"
            return nil
        }
        // Two separate snapshots of a live SceneKit model can differ even with a
        // clear window in front. Check that window's own alpha, pixel by pixel.
        // Only our dedicated control qualifies. All other overlaps still fail closed.
        var remaining = overlaps
        if let control = controlWindow, CommandLine.arguments[2] == "transparent",
           let first = overlaps.first, first.id == UInt32(control.windowNumber) {
            guard let overlay = getImage(first.bounds, 8, first.id, 1)?.takeRetainedValue(),
                  CGFloat(overlay.width) == first.bounds.width * 2,
                  CGFloat(overlay.height) == first.bounds.height * 2,
                  [.premultipliedFirst, .premultipliedLast, .first, .last].contains(overlay.alphaInfo),
                  let alpha = CGContext(data: nil, width: overlay.width, height: overlay.height,
                                        bitsPerComponent: 8, bytesPerRow: overlay.width * 4, space: color,
                                        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue)
            else { frameFailure = "uninspectable transparent control"; return nil }
            let rect = CGRect(x: 0, y: 0, width: overlay.width, height: overlay.height)
            alpha.setBlendMode(.copy)
            alpha.draw(overlay, in: rect)
            guard let data = alpha.data,
                  stride(from: 3, to: overlay.width * overlay.height * 4, by: 4).allSatisfy({
                      data.load(fromByteOffset: $0, as: UInt8.self) == 0
                  })
            else { frameFailure = "control has visible pixels"; return nil }
            remaining.removeFirst()
            print("CONTROL verified")
        }
        if let last = remaining.last {
            // Compare native-resolution composited pixels with all overlapping windows excluded.
            // Protected or uninspectable windows were rejected above, before using screen capture.
            guard let below = getImage(bounds, 4, last.id, 0)?.takeRetainedValue(),
                  image.width == below.width, image.height == below.height,
                  image.width > 0, image.height > 0, image.width <= 10000, image.height <= 10000,
                  image.width * image.height <= 5_000_000 else { return nil }
            func pixels(_ source: CGImage) -> [UInt8]? {
                var data = [UInt8](repeating: 0, count: source.width * source.height * 4)
                return data.withUnsafeMutableBytes { raw -> [UInt8]? in
                    guard let context = CGContext(data: raw.baseAddress, width: source.width, height: source.height,
                                                  bitsPerComponent: 8, bytesPerRow: source.width * 4, space: color,
                                                  bitmapInfo: CGImageAlphaInfo.noneSkipFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue) else { return nil }
                    context.draw(source, in: CGRect(x: 0, y: 0, width: source.width, height: source.height))
                    return Array(raw)
                }
            }
            guard let full = pixels(image) else { return nil }
            func differs(_ other: CGImage) -> Bool? {
                guard other.width == image.width, other.height == image.height, let comparison = pixels(other) else { return nil }
                for i in stride(from: 0, to: full.count, by: 4) {
                    if full[i] != comparison[i] || full[i + 1] != comparison[i + 1] || full[i + 2] != comparison[i + 2] {
                        return true
                    }
                }
                return false
            }
            if let control = controlWindow, CommandLine.arguments[2] != "transparent" {
                guard let controlBelow = getImage(bounds, 4, UInt32(control.windowNumber), 0)?.takeRetainedValue(),
                      let controlChangesFrame = differs(controlBelow) else { return nil }
                guard controlChangesFrame else { frameFailure = "control effect not established"; return nil }
                print("CONTROL verified")
            }
            guard let isOccluded = differs(below) else { return nil }
            if isOccluded { frameFailure = "occluded"; return nil }
        }
        guard let current = CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID) as? [[String: Any]],
              let currentPanel = current.first(where: { ($0[kCGWindowNumber as String] as? Int) == panel.windowNumber }),
              let currentBounds = currentPanel[kCGWindowBounds as String] as? [String: CGFloat], currentBounds == value,
              let after = overlapping(current, panel.windowNumber, bounds), after == overlaps else {
            frameFailure = "window state changed"; return nil
        }
        referenceBounds = bounds
        print("Retina 2x points=\(bounds.width)x\(bounds.height) pixels=\(image.width)x\(image.height)")
        let widthPx = image.width, heightPx = image.height
        var pixels = [UInt8](repeating: 0, count: widthPx * heightPx * 4)
        return pixels.withUnsafeMutableBytes { raw -> [UInt8]? in
            guard let context = CGContext(data: raw.baseAddress, width: widthPx, height: heightPx, bitsPerComponent: 8,
                                          bytesPerRow: widthPx * 4, space: color,
                                          bitmapInfo: CGImageAlphaInfo.noneSkipFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue) else { return nil }
            context.interpolationQuality = .none
            context.draw(image, in: CGRect(x: 0, y: 0, width: widthPx, height: heightPx))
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
                let expectedControlBlock = controlWindow != nil && ["occluded", "uninspectable overlap"].contains(frameFailure)
                if !expectedControlBlock && attempts < 20 { DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.poll() }; return }
                print("UNAVAILABLE \(frameFailure)"); exit(2)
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
            print("UNAVAILABLE \(frameFailure)"); exit(2)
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
            if (0...2).contains(where: { abs(Int(a[i + $0]) - Int(b[i + $0])) > 18 }) { result += 1 }
        }
        return result
    }
    func check() {
        guard let before = before, let frontFrame = frontFrame, let after = capture() else {
            frameAttempts += 1
            if frameAttempts < 15 { DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.check() }; return }
            print("UNAVAILABLE \(frameFailure)"); exit(2)
        }
        guard before.count == frontFrame.count, before.count == after.count else {
            print("UNAVAILABLE inconsistent Retina frames"); exit(2)
        }
        let first = changed(before, frontFrame)
        let second = changed(frontFrame, after)
        let roundTrip = changed(before, after)
        print("front=\(first) return=\(second) roundtrip=\(roundTrip)")
        // Keep the original changed-area threshold of 800 / 16384, at native resolution.
        let threshold = (before.count / 4) * 800 / 16384
        exit(first > threshold && second > threshold && roundTrip < min(first, second) / 2 ? 0 : 1)
    }
}
let application = NSApplication.shared
let host = PreviewHost(file: URL(fileURLWithPath: CommandLine.arguments[1]))
application.delegate = host
application.setActivationPolicy(.accessory)
application.run()
