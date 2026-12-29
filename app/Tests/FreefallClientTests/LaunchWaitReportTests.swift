import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// Public #3444: while an app a Background `open` launched was not in the
/// running list yet, the state report (twice a second, on the main thread)
/// waited up to `launchWait` for it, so the menu bar froze for about 2 s on
/// every report. The report now never waits; the next key still does.
/// This file uses only what main had before the fix, so it also runs there
/// to show the freeze; LaunchLookupReportTests checks the new lookup.
@MainActor @Suite(.serialized) struct LaunchWaitReportTests {
    final class Lookups: @unchecked Sendable {
        private let lock = NSLock()
        private var count = 0
        private var ready = false
        func note() { lock.lock(); count += 1; lock.unlock() }
        var calls: Int { lock.lock(); defer { lock.unlock() }; return count }
        func becomeReady() { lock.lock(); ready = true; lock.unlock() }
        var isReady: Bool { lock.lock(); defer { lock.unlock() }; return ready }
    }

    static let path = "/Applications/LaunchWaitFixture.app"

    /// A Background session whose `open` launched an app that is not in the
    /// running list yet. Nothing reaches a real app: no AX read, no capture,
    /// no input tap, and its executor here only resolves targets.
    static func session() -> (ClientSession, Executor) {
        var cfg = SessionConfig()
        cfg.mode = .background
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg)
        s.readingFocus = true  // no AX read of the app in front
        s.connection.sentTap = { _ in }
        let e = s.executor
        e.resolveOpen = { _ in .app(path: path) }
        e.performOpen = { _, _ in nil }
        e.runningPID = { _ in nil }
        e.frontmostPID = { 5151 }  // another app in front: keys must never go there
        e.isRunning = { _ in true }
        #expect(e.execute(.open(target: "LaunchWaitFixture"), mapping: nil).ok)
        #expect(e.launchingPath == path && e.lastPID == nil)
        return (s, e)
    }

    /// Runs `body` on the main thread and returns how long it held it, in ms.
    static func mainThreadMS(_ body: () -> Void) -> Double {
        #expect(Thread.isMainThread)
        let t0 = DispatchTime.now().uptimeNanoseconds
        body()
        return Double(DispatchTime.now().uptimeNanoseconds - t0) / 1_000_000
    }

    /// Lets answers handed back to the main queue land.
    static func spin(_ seconds: Double = 3, until done: () -> Bool = { false }) {
        let deadline = Date().addingTimeInterval(seconds)
        while !done(), Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.01)) }
    }

    static func report(_ s: ClientSession) -> Double {
        s.lastState = nil
        return mainThreadMS { s.publishState(force: true) }
    }

    static func ms(_ times: [Double]) -> String { times.map { String(format: "%.1f", $0) }.joined(separator: " | ") }

    /// A slow lookup (a running-list check that takes 1.5 s) does not hold
    /// the main thread: three reports take well under 100 ms in all.
    @Test func aStateReportReturnsPromptlyWhileTheLookupIsSlow() {
        let (s, e) = Self.session()
        e.launchWait = 2.0
        let lookups = Lookups()
        let release = DispatchSemaphore(value: 0)
        e.runningPID = { _ in
            lookups.note()
            _ = release.wait(timeout: .now() + 1.5)
            return nil
        }
        let times = (0..<3).map { _ in Self.report(s) }
        print("#3444 slow lookup, launchWait=2.0s, state reports ms: \(Self.ms(times))")
        #expect(times.reduce(0, +) < 100, "main thread held \(Self.ms(times)) ms")
        // The app is not known yet: no app is reported as where keys go.
        #expect(s.lastState?.keys_bundle == nil && s.lastState?.frontmost_bundle == nil)
        // The report left the launch for the next key.
        #expect(e.launchingPath == Self.path && e.lastPID == nil)
        release.signal()
        Self.spin(until: { lookups.calls >= 1 })
        Self.spin(0.1)
        #expect(lookups.calls == 1, "one lookup at a time, \(lookups.calls) ran")
    }

    /// The report never takes the launch: the next key still waits until the
    /// launched app is in the running list, then goes to it.
    @Test func theNextKeyStillWaitsForTheLaunchedApp() {
        let (s, e) = Self.session()
        e.launchWait = 2.0
        let lookups = Lookups()
        e.runningPID = { path in
            lookups.note()
            return path == Self.path && lookups.isReady ? 4343 : nil
        }
        var times: [Double] = []
        for _ in 0..<3 {
            times.append(Self.report(s))
            Self.spin(0.05)
        }
        print("#3444 app not up yet, launchWait=2.0s, state reports ms: \(Self.ms(times))")
        #expect(times.allSatisfy { $0 < 50 }, "main thread held \(Self.ms(times)) ms")
        // Pending counts as not ready: never the app in front (5151).
        #expect(s.lastState?.keys_bundle == nil && s.lastState?.frontmost_bundle == nil)
        #expect(e.launchingPath == Self.path && e.lastPID == nil)

        // The app shows up 0.3 s later; the key resolves its target on the
        // executor's path and waits for it.
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.3) { lookups.becomeReady() }
        let t0 = Date()
        #expect(e.targetPID(at: nil) == 4343)
        #expect(Date().timeIntervalSince(t0) >= 0.25)
        #expect(e.launchingPath == nil && e.lastPID == 4343)
    }

    /// A lookup that never answers: reports stay prompt and name no app, and
    /// the key waits the existing `launchWait`, then is refused with nothing
    /// sent to the app in front.
    @Test func aLookupThatNeverAnswersKeepsTheKeyWaitingUntilTheTimeout() {
        let (s, e) = Self.session()
        e.launchWait = 0.5
        let hang = DispatchSemaphore(value: 0)
        e.runningPID = { _ in
            // Off the main thread (the report's lookup) it hangs; the key's
            // own checks (here on the main thread) never see the app.
            if !Thread.isMainThread { _ = hang.wait(timeout: .now() + 5) }
            return nil
        }
        let times = (0..<3).map { _ in Self.report(s) }
        print("#3444 lookup never answers, launchWait=0.5s, state reports ms: \(Self.ms(times))")
        #expect(times.allSatisfy { $0 < 50 }, "main thread held \(Self.ms(times)) ms")
        #expect(s.lastState?.keys_bundle == nil && s.lastState?.frontmost_bundle == nil)
        let t0 = Date()
        #expect(e.targetPID(at: nil) == nil)
        #expect(Date().timeIntervalSince(t0) >= 0.45)
        #expect(e.launchingPath == Self.path && e.lastPID == nil)  // still waited for next time
        hang.signal()
        Self.spin(0.1)

        // The same through a key line: refused after the wait, nothing posted.
        let poster = RecordingPoster()
        let k = Executor(mode: .background, poster: poster)
        k.preferAX = false
        k.launchWait = 0.5
        k.typesIntoSecureField = { false }
        k.resolveOpen = { _ in .app(path: Self.path) }
        k.performOpen = { _, _ in nil }
        k.runningPID = { _ in nil }
        k.frontmostPID = { 5151 }
        #expect(k.execute(.open(target: "LaunchWaitFixture"), mapping: nil).ok)
        let t1 = Date()
        let refused = k.execute(.press(keys: ["7"]), mapping: nil)
        #expect(Date().timeIntervalSince(t1) >= 0.45)
        #expect(!refused.ok && refused.error == "no_target_app" && poster.log.isEmpty && k.postedCount == 0)
    }
}
