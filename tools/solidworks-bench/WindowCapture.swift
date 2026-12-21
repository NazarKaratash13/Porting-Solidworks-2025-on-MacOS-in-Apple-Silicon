import Foundation
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

@main
struct WindowCapture {
    static func main() async {
        do {
            try await capture()
        } catch {
            FileHandle.standardError.write(Data("\(error.localizedDescription)\n".utf8))
            exit(EXIT_FAILURE)
        }
    }

    private static func capture() async throws {
        let arguments = Array(CommandLine.arguments.dropFirst())
        guard arguments.count == 3, let pid = pid_t(arguments[0]), pid > 0 else {
            throw CaptureFailure("Usage: window-capture PID EXACT_WINDOW_TITLE OUTPUT.png")
        }
        let output = URL(fileURLWithPath: arguments[2])
        guard !FileManager.default.fileExists(atPath: output.path) else {
            throw CaptureFailure("Choose a new output file.")
        }
        let shareable = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        let matches = shareable.windows.filter {
            $0.owningApplication?.processID == pid && $0.title == arguments[1]
        }
        guard matches.count == 1 else {
            let titles = shareable.windows.filter { $0.owningApplication?.processID == pid }.compactMap(\.title)
            throw CaptureFailure("Expected one on-screen window for that PID and exact title. Matching PID titles: \(titles)")
        }
        let window = matches[0]
        let filter = SCContentFilter(desktopIndependentWindow: window)
        let scale = CGFloat(filter.pointPixelScale)
        let config = SCStreamConfiguration()
        config.width = Int((filter.contentRect.width * scale).rounded())
        config.height = Int((filter.contentRect.height * scale).rounded())
        config.ignoreShadowsSingleWindow = true
        config.showsCursor = false
        guard config.width > 0, config.height > 0, config.width <= 16_384, config.height <= 16_384 else {
            throw CaptureFailure("Unsupported capture dimensions.")
        }
        let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
        guard let file = CGImageDestinationCreateWithURL(output as CFURL, UTType.png.identifier as CFString, 1, nil) else {
            throw CaptureFailure("Could not open PNG output.")
        }
        CGImageDestinationAddImage(file, image, nil)
        guard CGImageDestinationFinalize(file) else { throw CaptureFailure("Could not write PNG.") }
        let report: [String: Any] = ["pid": pid, "window_id": window.windowID, "backing_scale": scale,
                                    "pixel_width": image.width, "pixel_height": image.height]
        FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: report, options: .sortedKeys))
        print()
    }
}

private struct CaptureFailure: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}
