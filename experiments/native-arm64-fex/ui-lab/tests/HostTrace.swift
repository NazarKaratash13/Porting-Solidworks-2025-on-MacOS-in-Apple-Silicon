// Adapted from tools/solidworks-bench/DisplayTrace.swift: selected-window SCK,
// shared MAC monotonic clock, fixed-sized calibrated samples, no input/injection.
import AppKit
import CoreGraphics
import CoreImage
import CoreMedia
import CoreVideo
import Darwin
import Foundation
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

func mono() -> UInt64 { clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) }
func box(_ r: CGRect) -> [Double] { [r.minX,r.minY,r.width,r.height].map { Double($0) } }

final class Sink: @unchecked Sendable {
    private let file: FileHandle
    private let lock = NSLock()
    init(_ path: String) throws {
        let fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw POSIXError(.EEXIST) }
        file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    }
    func emit(_ row: [String:Any]) {
        guard var data = try? JSONSerialization.data(withJSONObject: row, options: [.sortedKeys]) else {return}
        data.append(10)
        lock.lock(); defer {lock.unlock()}
        do {try file.write(contentsOf: data)} catch {fputs("HostTrace: output write failed\n", stderr); exit(7)}
    }
}

final class FrameSampler: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private let sink: Sink
    private let evidence: URL?
    private let ci: CIContext?
    private var prev: [String:UInt64] = [:]
    private var timebase = mach_timebase_info_data_t()
    private var shotCount=0
    private var lastShot:UInt64=0
    init(_ sink: Sink, _ evidence: URL?) {
        self.sink=sink
        self.evidence=evidence
        ci=evidence.map {_ in CIContext(options: [.useSoftwareRenderer:true])}
        mach_timebase_info(&timebase)
    }

    private func image(_ pixels: CVPixelBuffer,_ t: UInt64,_ urgent: Bool) {
        guard let evidence, let ci, shotCount<48,
              shotCount==0 || (t>lastShot && t-lastShot>(urgent ? 65_000_000:500_000_000)) else {return}
        let source=CIImage(cvPixelBuffer:pixels)
        let path=evidence.appendingPathComponent("\(t).png")
        guard let img=ci.createCGImage(source,from:source.extent),
              let dest=CGImageDestinationCreateWithURL(path as CFURL,UTType.png.identifier as CFString,1,nil) else {return}
        CGImageDestinationAddImage(dest,img,nil)
        if CGImageDestinationFinalize(dest) {
            shotCount+=1; lastShot=t
            sink.emit(["kind":"png","ns":t,"name":path.lastPathComponent])
        }
    }

    func stream(_ stream: SCStream,didStopWithError error: any Error) {
        sink.emit(["kind":"host_stream_error","ns":mono(),"error":String(describing:error)])
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen,
              let info = CMSampleBufferGetSampleAttachmentsArray(sample,createIfNecessary:false)
                as? [[SCStreamFrameInfo:Any]],let a=info.first,
              let status=a[.status] as? Int else {return}
        let cb=mono()
        if status != SCFrameStatus.complete.rawValue {
            sink.emit(["kind":"sck_status","ns":cb,"status":status]);return
        }
        guard let display=a[.displayTime] as? NSNumber,let pixels=sample.imageBuffer,timebase.denom>0,
              CVPixelBufferLockBaseAddress(pixels,.readOnly)==kCVReturnSuccess else {return}
        defer {CVPixelBufferUnlockBaseAddress(pixels,.readOnly)}
        guard let raw=CVPixelBufferGetBaseAddress(pixels) else {return}
        let w=CVPixelBufferGetWidth(pixels), h=CVPixelBufferGetHeight(pixels), stride=CVPixelBufferGetBytesPerRow(pixels)
        let uptime=clock_gettime_nsec_np(CLOCK_UPTIME_RAW), continuous=mono()
        guard continuous>=uptime else{return}
        let ticks=display.uint64Value.multipliedFullWidth(by:UInt64(timebase.numer))
        let timestamp=UInt64(timebase.denom).dividingFullWidth(ticks).quotient+continuous-uptime
        // Fixed window-capture buffer fractions, deliberately not claimed as precise HWND bounds.
        let regions:[String:(Double,Double,Double,Double)] = [
            "model":(0.24,0.28,0.66,0.88), "seam":(0.65,0.25,0.82,0.89),
            "header":(0.73,0.12,0.96,0.31), "pane":(0.77,0.32,0.96,0.87),
            "left":(0.035,0.25,0.19,0.89)]
        var data:[String:Any] = [:]
        var overlayChanged=false
        for (role,r) in regions {
            let xl=Int(Double(w)*r.0), yt=Int(Double(h)*r.1)
            let xr=Int(Double(w)*r.2), yb=Int(Double(h)*r.3)
            var key:UInt64=0xcbf29ce484222325
            var total=0,white=0,black=0,clear=0,luma=0,lumaSquared=0
            for y in Swift.stride(from:yt,to:yb,by:4) {
                for x in Swift.stride(from:xl,to:xr,by:4) {
                    let p=raw.load(fromByteOffset:y*stride+x*4,as:UInt32.self)
                    key=(key^UInt64(p & 0x00fcfcfc)) &* 0x100000001b3
                    let b=Int(p&255),g=Int((p>>8)&255),r=Int((p>>16)&255),a=Int(p>>24)
                    let l=(54*r+183*g+19*b)>>8
                    total+=1; luma+=l; lumaSquared+=l*l
                    if min(r,g,b)>240 {white+=1}
                    if max(r,g,b)<15 {black+=1}
                    if a<16 {clear+=1}
                }
            }
            guard total>0 else {continue}
            let changed=prev[role] != nil && prev[role] != key
            if (role=="pane"||role=="header"||role=="seam") && changed {overlayChanged=true}
            prev[role]=key
            let mu=Double(luma)/Double(total)
            data[role] = ["hash":String(key,radix:16),"changed":changed,
                          "white":Double(white)/Double(total),"black":Double(black)/Double(total),
                          "transparent":Double(clear)/Double(total),"mean_luma":mu,
                          "sd_luma":sqrt(max(0,Double(lumaSquared)/Double(total)-mu*mu))]
        }
        var row:[String:Any]=["kind":"sck","ns":timestamp,"callback_ns":cb,"buffer_px":[w,h],"regions":data]
        if let r=a[.contentRect] as? CGRect {row["content_rect_metadata"]=box(r)}
        if let s=a[.scaleFactor] as? NSNumber {row["scale_factor"]=s}
        if let s=a[.contentScale] as? NSNumber {row["content_scale"]=s}
        if let r=a[.dirtyRects] as? [CGRect] {row["dirty_rect_count"]=r.count}
        sink.emit(row)
        image(pixels,timestamp,overlayChanged)
    }
}

func windowGeometry(_ id:CGWindowID,_ owner:pid_t) -> [String:Any] {
    guard let r=(CGWindowListCopyWindowInfo(.optionIncludingWindow,id) as? [[String:Any]])?
                .first(where:{($0[kCGWindowNumber as String] as? NSNumber)?.uint32Value==id &&
                             ($0[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value==owner}) else {
        return ["found":false]
    }
    let b=(r[kCGWindowBounds as String] as? NSDictionary).flatMap {CGRect(dictionaryRepresentation:$0 as CFDictionary)}
    return ["found":true,"bounds_points":b.map(box) ?? [],
            "on_screen":r[kCGWindowIsOnscreen as String] as? Bool ?? false]
}

@main struct HostTrace {
    @MainActor static func main() async throws {
        let a=CommandLine.arguments
        let listing=a.count==3 && a[1]=="--list"
        guard (listing || a.count==5 || a.count==6),
              let pid=pid_t(a[listing ? 2 : 1]),pid>0 else {
            fputs("Usage: HostTrace --list HOST_PID | HOST_PID WINDOW_ID SECONDS NEW_NDJSON [NEW_EVIDENCE_DIRECTORY]\n",stderr)
            exit(2)
        }
        NSApplication.shared.setActivationPolicy(.prohibited)
        guard CGPreflightScreenCaptureAccess() else {
            fputs("Screen Recording access must already be granted; no permission request was made.\n",stderr)
            exit(5)
        }
        let content=try await SCShareableContent.excludingDesktopWindows(true,onScreenWindowsOnly:false)
        let candidates=content.windows.filter{$0.owningApplication?.processID==pid && $0.windowLayer==0}
        if listing {
            for w in candidates {print("window_id=\(w.windowID) frame_points=\(box(w.frame))")}
            return
        }
        guard let id=CGWindowID(a[2]),let seconds=Int(a[3]),(3...120).contains(seconds),
              let window=candidates.first(where:{$0.windowID==id}),
              window.frame.width>=250,window.frame.height>=240 else {exit(3)}
        let evidence=a.count==6 ? URL(fileURLWithPath:a[5],isDirectory:true):nil
        if let evidence {try FileManager.default.createDirectory(at:evidence,withIntermediateDirectories:false)}
        let sink=try Sink(a[4])
        let sampler=FrameSampler(sink,evidence)
        let config=SCStreamConfiguration()
        config.width=960
        config.height=max(2,Int(960*window.frame.height/window.frame.width)/2*2)
        config.minimumFrameInterval=CMTime(value:1,timescale:60)
        config.pixelFormat=kCVPixelFormatType_32BGRA
        config.showsCursor=false
        config.queueDepth=3
        if #available(macOS 14.2,*) {config.ignoreShadowsSingleWindow=true}
        let stream=SCStream(filter:SCContentFilter(desktopIndependentWindow:window),configuration:config,delegate:sampler)
        try stream.addStreamOutput(sampler,type:.screen,sampleHandlerQueue:DispatchQueue(label:"local.fex-ui-probe.stream"))
        try await stream.startCapture()
        sink.emit(["kind":"host_ready","ns":mono(),"pid":pid,"window":id,"poll_ms_target":12,
                   "sck_target_max_hz":60,"native_rect_units":"WindowServer points",
                   "buffer_config_px":[config.width,config.height]])
        let end=mono()+UInt64(seconds)*1_000_000_000
        repeat {
            let begin=mono()
            var geometry=windowGeometry(id,pid)
            let finished=mono()
            geometry["kind"]="native"
            geometry["ns"]=begin+(finished-begin)/2
            geometry["observe_span_ns"]=finished-begin
            sink.emit(geometry)
            try await Task.sleep(nanoseconds:12_000_000)
        } while mono()<end
        try await stream.stopCapture()
        sink.emit(["kind":"host_end","ns":mono()])
    }
}
