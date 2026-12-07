import AppKit
import ApplicationServices
import CoreGraphics
import Foundation

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(2)
}
func rect(_ entry: [String:Any]) -> CGRect? {
    guard let b = entry[kCGWindowBounds as String] as? NSDictionary else { return nil }
    return CGRect(dictionaryRepresentation: b)
}
func value(_ target: AXUIElement, _ key: String) -> AXValue? {
    var out: CFTypeRef?
    guard AXUIElementCopyAttributeValue(target, key as CFString, &out) == .success,
          let out, CFGetTypeID(out) == AXValueGetTypeID() else { return nil }
    return (out as! AXValue)
}
func geometry(_ target: AXUIElement) -> CGRect? {
    guard let position = value(target, kAXPositionAttribute), let size = value(target, kAXSizeAttribute) else { return nil }
    var point = CGPoint.zero
    var dimensions = CGSize.zero
    guard AXValueGetValue(position, .cgPoint, &point), AXValueGetValue(size, .cgSize, &dimensions) else { return nil }
    return CGRect(origin: point, size: dimensions)
}
func approximately(_ a: CGRect, _ b: CGRect) -> Bool {
    abs(a.minX-b.minX) <= 2 && abs(a.minY-b.minY) <= 2 &&
    abs(a.width-b.width) <= 2 && abs(a.height-b.height) <= 2
}
guard CommandLine.arguments.count == 3, let pid = Int32(CommandLine.arguments[1]),
      let windowId = UInt32(CommandLine.arguments[2]), pid > 0 else { fail("Usage: HostResize PID WINDOW_ID") }
guard AXIsProcessTrusted() else { fail("Accessibility permission is not available; no resize performed") }
guard let info = CGWindowListCopyWindowInfo([.optionIncludingWindow], windowId) as? [[String:Any]],
      let item = info.first(where: { $0[kCGWindowNumber as String] as? UInt32 == windowId &&
                                     $0[kCGWindowOwnerPID as String] as? Int32 == pid }),
      let window = rect(item), window.width >= 850, window.height >= 550 else { fail("Exact large native window not found") }
let app = AXUIElementCreateApplication(pid)
var axWindows: CFTypeRef?
guard AXUIElementCopyAttributeValue(app, kAXWindowsAttribute as CFString, &axWindows) == .success,
      let list = axWindows as? [AXUIElement] else { fail("AX window list unavailable") }
let matches = list.filter { element in geometry(element).map { approximately($0, window) } ?? false }
guard matches.count == 1, let selected = matches.first, let original = geometry(selected) else {
    fail("AX matching geometry ambiguous; no resize performed")
}
var settable = DarwinBoolean(false)
guard AXUIElementIsAttributeSettable(selected, kAXSizeAttribute as CFString, &settable) == .success, settable.boolValue else {
    fail("Matched window does not support native AX resizing")
}
func resize(_ width: CGFloat) -> Bool {
    var size = CGSize(width: width, height: original.height)
    guard let ax = AXValueCreate(.cgSize, &size) else { return false }
    let ret = AXUIElementSetAttributeValue(selected, kAXSizeAttribute as CFString, ax)
    let stamp = DispatchTime.now().uptimeNanoseconds
    print("{\"monotonic_ns\":\(stamp),\"target_width_points\":\(width),\"target_height_points\":\(size.height),\"ax_result\":\(ret.rawValue)}")
    fflush(stdout)
    return ret == .success
}
Thread.sleep(forTimeInterval: 2.0)
var ok = true
for step in 1...8 {
    if !resize(original.width-CGFloat(step)*26) { ok=false; break }
    Thread.sleep(forTimeInterval: 0.13)
}
Thread.sleep(forTimeInterval: 2.0)
if ok {
    for step in (0...7).reversed() {
        if !resize(original.width-CGFloat(step)*26) { ok=false; break }
        Thread.sleep(forTimeInterval: 0.13)
    }
}
if !ok { _ = resize(original.width) }
Thread.sleep(forTimeInterval: 2.0)
guard let restored = geometry(selected), approximately(restored, original), ok else { fail("AX path refused a step or did not return to exact initial geometry") }
