// swift-tools-version: 6.0
// The launcher app. The Rust core is built first (scripts/build.sh) into core/target/release/libport_core.a.
import Foundation
import PackageDescription

let here = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let env = ProcessInfo.processInfo.environment
let rustLibrary = env["PORT_RUST_LIBRARY_DIR"]
    ?? here.appendingPathComponent("../core/target/release").standardizedFileURL.path
let backend = env["PORT_BACKEND_DIR"]
let quicklook = env["PORT_QUICKLOOK_HEADERS"]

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
            linkerSettings: [
                .unsafeFlags(["-L", rustLibrary]),
                // What libgit2 inside the core takes from the system.
                .linkedLibrary("iconv"), .linkedLibrary("z"), .linkedFramework("Security"), .linkedFramework("CoreFoundation"),
            ]
        ),
        // The SwiftUI app.
        .executableTarget(
            name: "PortLauncher",
            dependencies: ["PortKit"],
            swiftSettings: backend.map { directory in
                var flags = ["-I", directory, "-D", "PORT_BACKEND"]
                if let quicklook { flags += ["-Xcc", "-I" + quicklook] }
                return [.unsafeFlags(flags)]
            } ?? [],
            linkerSettings: backend.map { [.unsafeFlags(["-L", $0]), .linkedLibrary("SWPortBackend"), .linkedLibrary("z")] } ?? []
        ),
        .testTarget(name: "PortKitTests", dependencies: ["PortKit"]),
        .testTarget(name: "FinderEntryTests", dependencies: ["PortLauncher", "PortKit"]),
    ],
    swiftLanguageModes: [.v6]
)
