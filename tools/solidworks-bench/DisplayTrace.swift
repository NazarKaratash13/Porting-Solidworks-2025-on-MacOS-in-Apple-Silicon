import AppKit
import CoreGraphics
import CoreImage
import CoreMedia
import CoreVideo
import Foundation
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

final class Capture: NSObject, SCStreamOutput {
    private let file: FileHandle
    private let evidenceDirectory: URL?
    private let imageContext: CIContext?
    private let expected: CGSize
    private var evidenceCount = 0
    private var evidenceBudget = 128 * 1024 * 1024
    private var previous: UInt64?
    private var lastEvidenceStamp: UInt64 = 0
    private var timebase = mach_timebase_info_data_t()

    init(file: FileHandle, evidenceDirectory: URL?, expected: CGSize) {
        self.file = file
        self.expected = expected
        self.evidenceDirectory = evidenceDirectory
        imageContext = evidenceDirectory.map { _ in CIContext(options: [.useSoftwareRenderer: true]) }
        mach_timebase_info(&timebase)
    }

    private func saveEvidence(_ pixels: CVPixelBuffer, at stamp: UInt64) {
        guard evidenceCount < 24, evidenceBudget > 0, stamp > lastEvidenceStamp + 400_000_000,
              let evidenceDirectory, let imageContext else { return }
        lastEvidenceStamp = stamp
        let data = NSMutableData()
        let source = CIImage(cvPixelBuffer: pixels)
        let file = evidenceDirectory.appendingPathComponent("\(stamp).png")
        guard let image = imageContext.createCGImage(source, from: source.extent),
              let output = CGImageDestinationCreateWithData(data, UTType.png.identifier as CFString,
                                                           1, nil) else { return }
        CGImageDestinationAddImage(output, image, nil)
        guard CGImageDestinationFinalize(output), data.length <= evidenceBudget,
              data.write(to: file, atomically: true) else { evidenceBudget = 0; return }
        evidenceCount += 1
        evidenceBudget -= data.length
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer,
                of type: SCStreamOutputType) {
        guard type == .screen,
              let frames = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]], let frame = frames.first,
              let status = frame[.status] as? Int,
              status == SCFrameStatus.complete.rawValue,
              let display = frame[.displayTime] as? NSNumber,
              let pixels = sample.imageBuffer,
              CVPixelBufferLockBaseAddress(pixels, .readOnly) == kCVReturnSuccess
        else { return }
        defer { CVPixelBufferUnlockBaseAddress(pixels, .readOnly) }
        guard let raw = CVPixelBufferGetBaseAddress(pixels) else { return }
        let width = CVPixelBufferGetWidth(pixels)
        let height = CVPixelBufferGetHeight(pixels)
        guard width == Int(expected.width), height == Int(expected.height),
              (frame[.scaleFactor] as? NSNumber)?.doubleValue == 2,
              let scale = frame[.contentScale] as? NSNumber, abs(scale.doubleValue - 1) < 0.001 else {
            FileHandle.standardError.write(Data("Expected native, unscaled Retina 2x window frames.\n".utf8))
            exit(6)
        }
        let stride = CVPixelBufferGetBytesPerRow(pixels)
        var hash: UInt64 = 0xcbf29ce484222325
        // Bound the cost of the change detector independently of capture resolution.
        let step = max(5, width / 160)
        for y in Swift.stride(from: height / 5, to: height * 4 / 5, by: step) {
            for x in Swift.stride(from: width / 5, to: width * 4 / 5, by: step) {
                let pixel = raw.load(fromByteOffset: y * stride + 4 * x, as: UInt32.self)
                hash = (hash ^ UInt64(pixel & 0x00fcfcfc)) &* 0x100000001b3
            }
        }
        guard hash != previous else { return }
        previous = hash
        guard timebase.denom > 0 else { return }
        let displayNs = display.uint64Value.multipliedFullWidth(by: UInt64(timebase.numer))
        let absoluteNs = UInt64(timebase.denom).dividingFullWidth(displayNs).quotient
        let continuous = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)
        let uptime = clock_gettime_nsec_np(CLOCK_UPTIME_RAW)
        if continuous >= uptime {
            let stamp = absoluteNs + continuous - uptime
            file.write(Data("\(stamp)\n".utf8))
            saveEvidence(pixels, at: stamp)
        }
    }
}

@main struct DisplayTrace {
    @MainActor static func main() async throws {
        let args = CommandLine.arguments
        guard args.count == 4 || (args.count == 6 && args[4] == "--evidence"),
              let pid = pid_t(args[1]), let seconds = Int(args[2]),
              (1...600).contains(seconds) else {
            FileHandle.standardError.write(Data("Usage: display-trace PID SECONDS NEW-TRACE [--evidence DIRECTORY]\n".utf8))
            exit(2)
        }
        let evidenceDirectory = args.count == 6 ? URL(fileURLWithPath: args[5], isDirectory: true) : nil
        if let evidenceDirectory {
            try FileManager.default.createDirectory(at: evidenceDirectory, withIntermediateDirectories: false)
        }
        NSApplication.shared.setActivationPolicy(.prohibited)
        _ = CGMainDisplayID()
        guard CGPreflightScreenCaptureAccess() else { exit(5) }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
        let area = { (window: SCWindow) in window.frame.width * window.frame.height }
        guard let window = content.windows.filter({ $0.owningApplication?.processID == pid && $0.windowLayer == 0 })
            .max(by: { area($0) < area($1) }) else { exit(3) }
        let filter = SCContentFilter(desktopIndependentWindow: window)
        guard #available(macOS 14.0, *), filter.pointPixelScale == 2, area(window) > 0 else {
            FileHandle.standardError.write(Data("Use a Retina 2x screen on macOS 14 or newer.\n".utf8))
            exit(6)
        }
        let fd = open(args[3], O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0o600)
        guard fd >= 0 else { exit(4) }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        let config = SCStreamConfiguration()
        config.width = Int((2 * window.frame.width).rounded())
        config.height = Int((2 * window.frame.height).rounded())
        config.ignoreShadowsSingleWindow = true
        let recorder = Capture(file: file, evidenceDirectory: evidenceDirectory,
                               expected: CGSize(width: config.width, height: config.height))
        let metadata = ["capture_scale": 2, "capture_width": config.width, "capture_height": config.height]
        try JSONEncoder().encode(metadata).write(to: URL(fileURLWithPath: args[3] + ".json"),
                                                 options: .withoutOverwriting)
        config.minimumFrameInterval = CMTime(value: 1, timescale: 60)
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.showsCursor = false
        config.queueDepth = 3
        let stream = SCStream(filter: filter, configuration: config, delegate: nil)
        try stream.addStreamOutput(recorder, type: .screen,
                                   sampleHandlerQueue: DispatchQueue(label: "org.swv3.display-trace"))
        try await stream.startCapture()
        print("Recording changed window frames for PID \(pid).")
        try await Task.sleep(nanoseconds: UInt64(seconds) * 1_000_000_000)
        try await stream.stopCapture()
    }
}
