// native_menu_walk <pid>: opens every menu of the app's macOS menu bar through accessibility,
// as VoiceOver does; the Apple menu is left out.  For native_menu_close_test.c.
// The terminal needs the Accessibility permission.  swiftc -O native_menu_walk.swift
import ApplicationServices
import Foundation

func value(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var result: CFTypeRef?
    AXUIElementCopyAttributeValue(element, name as CFString, &result)
    return result
}

func walk(_ element: AXUIElement, skip: Int = 0, depth: Int = 0) -> Int {
    guard depth < 9 else { return 0 }
    let children = value(element, kAXChildrenAttribute) as? [AXUIElement] ?? []
    return children.dropFirst(skip).reduce(0) { $0 + 1 + walk($1, depth: depth + 1) }
}

guard CommandLine.arguments.count == 2, let pid = pid_t(CommandLine.arguments[1]), AXIsProcessTrusted(),
      let bar = value(AXUIElementCreateApplication(pid), kAXMenuBarAttribute) else { print("no menu bar"); exit(1) }
print("elements", walk(bar as! AXUIElement, skip: 1))
