// Hotkey press to overlay shown, measured from outside the app.
//
// Run only on a test Mac or VM, never on a desktop someone is using: it moves
// the pointer, posts the talk shortcut and Esc, and records the screen.
//
//   swift app/scripts/hotkey_overlay_probe.swift --runs 20 --label <name> --out <file.json>
//
// Needs Freefall running and connected, with "let the model see Freefall" on
// (defaults key seeFreefall), so the overlay is in screen capture. The probe
// needs Accessibility (to post keys) and Screen Recording.
//
// Each run: wait until the pill area under the buddy is empty, post the talk
// shortcut's key down, hold it, post key up. "Shown" is the first captured
// frame where the pill area differs from the frame just before the press (the
// pill is drawn there; the buddy itself is above it). The latency is that
// frame's display time minus the time the key down was posted. After the
// release, Esc twice: "stopped" is the first frame where the pill area
// changes again (the pill leaves or says it stopped).

import AppKit
import CoreMedia
import ScreenCaptureKit

struct Options {
    var runs = 20
    var label = "run"
    var out = ""
    var keyCode: CGKeyCode = 49  // Space
    var flags: CGEventFlags = .maskControl
    var holdMs = 400.0
    var gapMs = 4000.0
    var timeoutMs = 3000.0

    init(_ args: [String]) {
        var i = 1
        func next() -> String { i += 1; return i < args.count ? args[i] : "" }
        while i < args.count {
            switch args[i] {
            case "--runs": runs = Int(next()) ?? runs
            case "--label": label = next()
            case "--out": out = next()
            case "--key-code": keyCode = CGKeyCode(next()) ?? keyCode
            case "--shift": flags.insert(.maskShift)
            case "--option": flags.insert(.maskAlternate)
            case "--hold-ms": holdMs = Double(next()) ?? holdMs
            case "--gap-ms": gapMs = Double(next()) ?? gapMs
            default: FileHandle.standardError.write("unknown argument \(args[i])\n".data(using: .utf8)!); exit(2)
            }
            i += 1
        }
    }
}

/// Latest frame of the pill area, as BGRA bytes, with its display time.
final class AreaWatch: NSObject, SCStreamOutput {
    private let lock = NSLock()
    private var bytes: [UInt8] = []
    private var time: Double = 0

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, let px = CMSampleBufferGetImageBuffer(sb) else { return }
        CVPixelBufferLockBaseAddress(px, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(px, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddress(px) else { return }
        let w = CVPixelBufferGetWidth(px), h = CVPixelBufferGetHeight(px), row = CVPixelBufferGetBytesPerRow(px)
        var copy = [UInt8](repeating: 0, count: w * h * 4)
        for y in 0..<h { memcpy(&copy[y * w * 4], base + y * row, w * 4) }
        let t = CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(sb))  // host clock, seconds
        lock.lock()
        bytes = copy
        time = t
        lock.unlock()
    }

    func latest() -> (bytes: [UInt8], time: Double) {
        lock.lock()
        defer { lock.unlock() }
        return (bytes, time)
    }

    /// Share of pixels that differ clearly from `base`.
    static func changed(_ a: [UInt8], from base: [UInt8]) -> Double {
        guard a.count == base.count, !a.isEmpty else { return 0 }
        var n = 0
        for i in stride(from: 0, to: a.count, by: 4) {
            let d = abs(Int(a[i]) - Int(base[i])) + abs(Int(a[i + 1]) - Int(base[i + 1])) + abs(Int(a[i + 2]) - Int(base[i + 2]))
            if d > 60 { n += 1 }
        }
        return Double(n) / Double(a.count / 4)
    }
}

func now() -> Double { CMTimeGetSeconds(CMClockGetTime(CMClockGetHostTimeClock())) }

func post(_ code: CGKeyCode, down: Bool, flags: CGEventFlags) {
    let e = CGEvent(keyboardEventSource: CGEventSource(stateID: .hidSystemState), virtualKey: code, keyDown: down)
    e?.flags = flags
    e?.post(tap: .cghidEventTap)
}

func sleepMs(_ ms: Double) { Thread.sleep(forTimeInterval: ms / 1000) }

/// Waits until `test` holds on a frame newer than `after`; returns that frame's time.
func waitFrame(_ watch: AreaWatch, after: Double, timeoutMs: Double, _ test: ([UInt8]) -> Bool) -> Double? {
    let end = now() + timeoutMs / 1000
    while now() < end {
        let f = watch.latest()
        if f.time > after, test(f.bytes) { return f.time }
        sleepMs(1)
    }
    return nil
}

func percentile(_ xs: [Double], _ p: Double) -> Double? {
    guard !xs.isEmpty else { return nil }
    let v = xs.sorted()
    return v[min(v.count - 1, Int((Double(v.count - 1) * p).rounded()))]
}

let opt = Options(CommandLine.arguments)
guard !opt.out.isEmpty else { print("--out <file.json> is required"); exit(2) }
guard NSRunningApplication.runningApplications(withBundleIdentifier: "ai.freefall.app").first != nil else {
    print("Freefall is not running"); exit(2)
}
guard AXIsProcessTrusted() else { print("grant Accessibility to this terminal first"); exit(2) }

// The pointer at the main display's centre; the buddy rests below right of it
// and the pill sits centred under the buddy (Theme.Buddy.restOffset,
// tipToCenter, PillPlacement.drop). The area is the pill's middle band.
let display = CGMainDisplayID()
let bounds = CGDisplayBounds(display)
let pointer = CGPoint(x: bounds.midX, y: bounds.midY)
CGWarpMouseCursorPosition(pointer)
let center = CGPoint(x: pointer.x + 24 + 13, y: pointer.y + 20 + 13)
let area = CGRect(x: center.x - 50, y: center.y + 37 - 6, width: 100, height: 12)
sleepMs(1500)  // the buddy settles at the pointer

let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
guard let scDisplay = content.displays.first(where: { $0.displayID == display }) else { print("no display"); exit(2) }
let cfg = SCStreamConfiguration()
cfg.sourceRect = area
let scale = Double(NSScreen.main?.backingScaleFactor ?? 2)
cfg.width = Int(area.width * scale)
cfg.height = Int(area.height * scale)
cfg.pixelFormat = kCVPixelFormatType_32BGRA
cfg.minimumFrameInterval = CMTime(value: 1, timescale: 120)
cfg.showsCursor = false
cfg.queueDepth = 3
let watch = AreaWatch()
let stream = SCStream(filter: SCContentFilter(display: scDisplay, excludingWindows: []), configuration: cfg, delegate: nil)
try stream.addStreamOutput(watch, type: .screen, sampleHandlerQueue: DispatchQueue(label: "probe.frames"))
/// Waits for a start or stop call that reports back through its completion handler.
func finish(_ call: (@escaping (Error?) -> Void) -> Void) async throws {
    try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
        call { err in if let err { c.resume(throwing: err) } else { c.resume() } }
    }
}

try await finish { stream.startCapture(completionHandler: $0) }
sleepMs(500)

// The empty pill area, from before the first press.
let empty = watch.latest().bytes
var shown: [Double] = []
var stopped: [Double] = []
var runs: [[String: Any]] = []
for run in 1...opt.runs {
    // Idle first: the pill area looks as it did before the first press.
    let idle = waitFrame(watch, after: 0, timeoutMs: 20000) { AreaWatch.changed($0, from: empty) < 0.05 }
    sleepMs(300)
    let before = watch.latest()
    let t0 = now()
    post(opt.keyCode, down: true, flags: opt.flags)
    let seen = waitFrame(watch, after: before.time, timeoutMs: opt.timeoutMs) { AreaWatch.changed($0, from: before.bytes) > 0.25 }
    let elapsed = (now() - t0) * 1000
    sleepMs(max(0, opt.holdMs - elapsed))
    post(opt.keyCode, down: false, flags: opt.flags)
    sleepMs(300)
    // Esc twice: the pill area changes again (it leaves or says it stopped).
    let held = watch.latest()
    let e0 = now()
    post(53, down: true, flags: [])
    post(53, down: false, flags: [])
    sleepMs(120)
    post(53, down: true, flags: [])
    post(53, down: false, flags: [])
    let stop = waitFrame(watch, after: held.time, timeoutMs: opt.timeoutMs) { AreaWatch.changed($0, from: held.bytes) > 0.25 }
    var row: [String: Any] = ["run": run, "idle_before": idle != nil]
    if let seen {
        let ms = (seen - t0) * 1000
        shown.append(ms)
        row["shown_ms"] = ms
    }
    if let stop {
        let ms = (stop - e0) * 1000
        stopped.append(ms)
        row["esc_twice_changed_ms"] = ms
    }
    runs.append(row)
    print("run \(run): shown \(row["shown_ms"].map { String(format: "%.1f ms", $0 as! Double) } ?? "not seen"), "
        + "esc twice \(row["esc_twice_changed_ms"].map { String(format: "%.1f ms", $0 as! Double) } ?? "no change")")
    sleepMs(opt.gapMs)
}
try await finish { stream.stopCapture(completionHandler: $0) }

let result: [String: Any] = [
    "kind": "test-mac",
    "metric": "hotkey press to overlay shown (first changed frame of the pill area)",
    "label": opt.label,
    "runs": opt.runs,
    "shown": shown.count,
    "p50_ms": percentile(shown, 0.5) as Any,
    "p95_ms": percentile(shown, 0.95) as Any,
    "esc_twice_changed": stopped.count,
    "esc_twice_p95_ms": percentile(stopped, 0.95) as Any,
    "per_run": runs,
]
let data = try JSONSerialization.data(withJSONObject: result, options: [.prettyPrinted, .sortedKeys])
try data.write(to: URL(fileURLWithPath: opt.out))
print("\(opt.label): shown \(shown.count)/\(opt.runs), p50 \(percentile(shown, 0.5) ?? -1) ms, p95 \(percentile(shown, 0.95) ?? -1) ms; "
    + "esc twice changed \(stopped.count)/\(opt.runs)")
