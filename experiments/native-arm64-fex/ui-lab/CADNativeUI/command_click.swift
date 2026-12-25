// command_click <pid>: an ordinary click, then a Command+click, in the middle of the app's largest
// window.  For command_click_test.c.  The terminal needs the Accessibility permission, and the
// pointer moves.  swiftc -O command_click.swift
import AppKit

guard CommandLine.arguments.count == 2, let pid = pid_t(CommandLine.arguments[1]), AXIsProcessTrusted(),
      let app = NSRunningApplication(processIdentifier: pid) else { print("no app or no permission"); exit(1) }
let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] ?? []
let frames = windows.filter { $0[kCGWindowOwnerPID as String] as? pid_t == pid && $0[kCGWindowLayer as String] as? Int == 0 }
    .compactMap { CGRect(dictionaryRepresentation: $0[kCGWindowBounds as String] as! CFDictionary) }
guard let frame = frames.max(by: { $0.width * $0.height < $1.width * $1.height }) else { print("no window"); exit(1) }
let point = CGPoint(x: frame.midX, y: frame.midY)
let source = CGEventSource(stateID: .hidSystemState)

func post(_ event: CGEvent?, _ flags: CGEventFlags = []) {
    event?.flags = flags
    event?.post(tap: .cghidEventTap)
    usleep(100_000)
}
func mouse(_ type: CGEventType) -> CGEvent? {
    CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: point, mouseButton: .left)
}

app.activate()
usleep(500_000)
post(mouse(.mouseMoved))
post(mouse(.leftMouseDown))
post(mouse(.leftMouseUp))
usleep(1_000_000)  // not a double click
let command: CGKeyCode = 55
post(CGEvent(keyboardEventSource: source, virtualKey: command, keyDown: true), .maskCommand)
post(mouse(.leftMouseDown), .maskCommand)
post(mouse(.leftMouseUp), .maskCommand)
post(CGEvent(keyboardEventSource: source, virtualKey: command, keyDown: false))
print("clicked at", point)
