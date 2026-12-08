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

func ownWindow(_ pid: pid_t, onScreenOnly: Bool) -> (CGWindowID, CGRect)? {
    let options: CGWindowListOption = onScreenOnly ? [.optionOnScreenOnly, .excludeDesktopElements]
                                                  : [.optionAll, .excludeDesktopElements]
    let entries = CGWindowListCopyWindowInfo(options,
                                             kCGNullWindowID) as? [[String: Any]] ?? []
    return entries.compactMap { row -> (CGWindowID, CGRect)? in
        guard row[kCGWindowOwnerPID as String] as? Int32 == pid,
              row[kCGWindowLayer as String] as? Int == 0,
              let id = row[kCGWindowNumber as String] as? UInt32,
              let bounds = row[kCGWindowBounds as String] as? [String: CGFloat],
              let x = bounds["X"], let y = bounds["Y"],
              let w = bounds["Width"], let h = bounds["Height"], w > 200, h > 200 else { return nil }
        return (id, CGRect(x: x, y: y, width: w, height: h))
    }.max { $0.1.width * $0.1.height < $1.1.width * $1.1.height }
}

let args = CommandLine.arguments
guard args.count >= 3, let pid = Int32(args[2]) else { exit(3) }
let visible = ownWindow(pid, onScreenOnly: true)
switch args[1] {
case "window":
    guard let (id, bounds) = visible ?? ownWindow(pid, onScreenOnly: false) else { exit(3) }
    emit(["id": id, "x": bounds.minX, "y": bounds.minY, "width": bounds.width, "height": bounds.height,
          "on_screen": visible != nil])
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
