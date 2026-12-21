import AppKit
import CoreGraphics
import Darwin
import Foundation

func emit(_ values: [String: Any]) {
    var data = try! JSONSerialization.data(withJSONObject: values, options: [.sortedKeys])
    data.append(10)
    FileHandle.standardOutput.write(data)
}

func frontWindowAt(_ point: CGPoint, belongsTo pid: pid_t) -> Bool {
    let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly,.excludeDesktopElements],
                                         kCGNullWindowID) as? [[String:Any]] ?? []
    for row in rows {
        guard row[kCGWindowLayer as String] as? Int == 0,
              let info = row[kCGWindowBounds as String] as? [String:CGFloat],
              let x = info["X"], let y = info["Y"], let w = info["Width"], let h = info["Height"],
              CGRect(x:x,y:y,width:w,height:h).contains(point) else { continue }
        return row[kCGWindowOwnerPID as String] as? Int32 == pid
    }
    return false
}

func ownWindow(_ pid: pid_t, onScreenOnly: Bool, id wanted: CGWindowID? = nil) -> (CGWindowID, CGRect)? {
    let options: CGWindowListOption = onScreenOnly ? [.optionOnScreenOnly, .excludeDesktopElements]
                                                  : [.optionAll, .excludeDesktopElements]
    let entries = CGWindowListCopyWindowInfo(options,
                                             kCGNullWindowID) as? [[String: Any]] ?? []
    return entries.compactMap { row -> (CGWindowID, CGRect)? in
        guard row[kCGWindowOwnerPID as String] as? Int32 == pid,
              row[kCGWindowLayer as String] as? Int == 0,
              let id = row[kCGWindowNumber as String] as? UInt32, wanted == nil || id == wanted,
              let bounds = row[kCGWindowBounds as String] as? [String: CGFloat],
              let x = bounds["X"], let y = bounds["Y"],
              let w = bounds["Width"], let h = bounds["Height"],
              w > 0, h > 0, wanted != nil || (w > 200 && h > 200) else { return nil }
        return (id, CGRect(x: x, y: y, width: w, height: h))
    }.max { $0.1.width * $0.1.height < $1.1.width * $1.1.height }
}

func readAX(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, key as CFString, &value) == .success ? value : nil
}

func menuRows(_ pid: pid_t) -> [String: Any] {
    guard AXIsProcessTrusted() else { return ["status": "UNAVAILABLE", "reason": "Accessibility permission"] }
    let app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 0.6)
    guard let bar = readAX(app, kAXMenuBarAttribute), CFGetTypeID(bar) == AXUIElementGetTypeID() else {
        return ["status": "UNAVAILABLE", "reason": "The process exposes no accessible native menu"]
    }
    var quota = 350
    let applicationMenus: Set<String> = ["file", "edit", "view", "insert", "tools", "window", "help"]
    let menuBar = bar as! AXUIElement
    let roots = (readAX(menuBar, kAXChildrenAttribute) as? [AXUIElement] ?? []).filter {
        applicationMenus.contains((readAX($0, kAXTitleAttribute) as? String ?? "").lowercased())
    }
    func walk(_ item: AXUIElement, _ depth: Int) -> [String: Any] {
        quota -= 1
        let title = readAX(item, kAXTitleAttribute) as? String ?? ""
        var record: [String: Any] = ["role": readAX(item, kAXRoleAttribute) as? String ?? "", "title": title]
        if title.lowercased().contains("recent") { return record }
        if let enabled = readAX(item, kAXEnabledAttribute) as? Bool { record["enabled"] = enabled }
        if depth < 6, let children = readAX(item, kAXChildrenAttribute) as? [AXUIElement] {
            var descendants: [[String: Any]] = []
            for child in children where quota > 0 { descendants.append(walk(child, depth + 1)) }
            record["children"] = descendants
        }
        return record
    }
    var menus: [[String: Any]] = []
    for item in roots where quota > 0 { menus.append(walk(item, 0)) }
    return ["status": menus.isEmpty ? "UNAVAILABLE" : "OBSERVED", "menus": menus, "truncated": quota == 0]
}

func cocoaWindows(_ pid: pid_t) -> [[String: Any]] {
    let rows = CGWindowListCopyWindowInfo([.optionAll,.excludeDesktopElements],
                                         kCGNullWindowID) as? [[String: Any]] ?? []
    return rows.compactMap { row in
        guard row[kCGWindowOwnerPID as String] as? Int32 == pid,
              let id = row[kCGWindowNumber as String] as? UInt32,
              let layer = row[kCGWindowLayer as String] as? Int,
              let bounds = row[kCGWindowBounds as String] as? [String: CGFloat],
              let x = bounds["X"], let y = bounds["Y"], let w = bounds["Width"], let h = bounds["Height"]
        else { return nil }
        return ["id": id, "layer": layer, "bounds": [x,y,x+w,y+h],
                "on_screen": row[kCGWindowIsOnscreen as String] as? Bool ?? false]
    }
}

let args = CommandLine.arguments
guard args.count >= 3, let pid = Int32(args[2]) else { exit(3) }
let visible = ownWindow(pid, onScreenOnly: true)
switch args[1] {
case "window":
    guard let (id, bounds) = visible ?? ownWindow(pid, onScreenOnly: false) else { exit(3) }
    emit(["id": id, "x": bounds.minX, "y": bounds.minY, "width": bounds.width, "height": bounds.height,
          "on_screen": visible != nil])
case "inspect":
    emit(["pid": pid, "windows": cocoaWindows(pid), "menu": menuRows(pid)])
case "capture":
    guard args.count == 4 || args.count == 5 else { exit(2) }
    let target = args.count == 5 ? UInt32(args[4]) : nil
    guard args.count == 4 || (target ?? 0) > 0 else { exit(2) }
    guard CGPreflightScreenCaptureAccess() else {
        FileHandle.standardError.write(Data("Screen Recording access is unavailable\n".utf8))
        exit(4)
    }
    guard !FileManager.default.fileExists(atPath: args[3]) else { exit(6) }
    var selected = ownWindow(pid, onScreenOnly: true, id: target)
    if selected == nil, let app = NSRunningApplication(processIdentifier: pid) {
        _ = app.activate()
        for _ in 0..<20 {
            usleep(250_000)
            selected = ownWindow(pid, onScreenOnly: true, id: target)
            if selected != nil { break }
        }
    }
    guard let (id, _) = selected else {
        FileHandle.standardError.write(Data("The owned CAD window is absent from the onscreen window list\n".utf8))
        exit(5)
    }
    // On a Space change the first onscreen bounds can still be animated.
    // Never switch to a different window, even if it is now larger.
    usleep(150_000)
    guard let (_, bounds) = ownWindow(pid, onScreenOnly: true, id: id) else { exit(5) }
    let capture = Process()
    capture.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
    // A sheet and its parent may otherwise appear in a single PNG.
    capture.arguments = ["-x", "-o"] + (target == nil ? [] : ["-a"]) + ["-l", String(id), args[3]]
    try capture.run()
    capture.waitUntilExit()
    guard capture.terminationStatus == 0 else {
        FileHandle.standardError.write(Data("The macOS window capture failed\n".utf8))
        exit(7)
    }
    guard let (_, afterBounds) = ownWindow(pid, onScreenOnly: true, id: id),
          abs(afterBounds.minX - bounds.minX) <= 1, abs(afterBounds.minY - bounds.minY) <= 1,
          abs(afterBounds.width - bounds.width) <= 1, abs(afterBounds.height - bounds.height) <= 1 else {
        FileHandle.standardError.write(Data("The selected Cocoa window changed during capture\n".utf8))
        exit(7)
    }
    emit(["id": id, "pid": pid, "bounds": [bounds.minX, bounds.minY, bounds.maxX, bounds.maxY]])
case "click":
    guard args.count == 6, let x = Double(args[3]), let y = Double(args[4]),
          let mark = Int64(args[5]), CGPreflightPostEventAccess(),
          NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
          let (_, bounds) = visible else { exit(4) }
    let position = CGPoint(x: x, y: y)
    guard bounds.contains(position), frontWindowAt(position,belongsTo:pid),
          let source = CGEventSource(stateID: .hidSystemState),
          let move = CGEvent(mouseEventSource: source, mouseType: .mouseMoved,
                             mouseCursorPosition: position, mouseButton: .left) else { exit(5) }
    let moveTick = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)
    move.post(tap: .cghidEventTap)
    emit(["phase": "move", "posted_ns": moveTick, "mark": mark, "x": x, "y": y, "pid": pid])
    usleep(100_000)
    guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
          frontWindowAt(position,belongsTo:pid) else { exit(5) }
    for (phase, type) in [("down", CGEventType.leftMouseDown), ("up", CGEventType.leftMouseUp)] {
        guard let event = CGEvent(mouseEventSource: source, mouseType: type,
                                  mouseCursorPosition: position, mouseButton: .left) else { exit(6) }
        event.setIntegerValueField(.mouseEventClickState, value: 1)
        event.setIntegerValueField(.eventSourceUserData, value: mark)
        let tick = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)
        event.post(tap: .cghidEventTap)
        emit(["phase": phase, "posted_ns": tick, "mark": mark, "x": x, "y": y, "pid": pid])
        if phase == "down" { usleep(75_000) }
    }
default:
    exit(2)
}
