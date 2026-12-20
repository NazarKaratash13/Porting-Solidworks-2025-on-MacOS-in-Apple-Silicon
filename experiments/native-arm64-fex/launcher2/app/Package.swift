// swift-tools-version: 6.0
// The launcher app. The Rust core is built first (scripts/build.sh) into core/target/release/libport_core.a.
import Foundation
import PackageDescription

let here = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let rustLibrary = here.appendingPathComponent("../core/target/release").standardizedFileURL.path

let package = Package(
    name: "PortLauncher",
    platforms: [.macOS(.v14)],
    products: [.executable(name: "PortLauncher", targets: ["PortLauncher"])],
    targets: [
        // Header and module map of the Rust static library.
        .systemLibrary(name: "CPortCore", path: "Sources/CPortCore"),
        // Typed Swift API over the core, localization; no UI. Unit-tested.
        .target(
            name: "PortKit",
            dependencies: ["CPortCore"],
            linkerSettings: [.unsafeFlags(["-L", rustLibrary])]
        ),
        // The SwiftUI app.
        .executableTarget(name: "PortLauncher", dependencies: ["PortKit"]),
        .testTarget(name: "PortKitTests", dependencies: ["PortKit"]),
    ],
    swiftLanguageModes: [.v6]
)
