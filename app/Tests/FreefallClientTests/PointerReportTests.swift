import AppKit
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

private final class PointerFixtureApp: NSRunningApplication, @unchecked Sendable {
    override var localizedName: String? { "Pointer Fixture 3c8e" }
    override var processIdentifier: pid_t { 4747 }
    override var bundleIdentifier: String? { "ai.freefall.pointer-fixture-3c8e" }
    override var bundleURL: URL? { nil }
}

/// A live run (Finder, move a file): after a click the brain held cmd+c
/// 0.6 to 0.9 s for a report whose focus read named the click. publishState
/// sends the read it started a tick before, one line behind, and skips its
/// ticks while a command runs. The wait aged the batch's next click past the
/// frame-history limit, and the client refused it as stale. Now a Drive
/// click or element press that ran sends a report after a 150 ms quiet
/// window, its focus read after the line and tagged with it. Offline: no
/// AX, no capture.
@Suite struct PointerReportTests {
    final class Sent: @unchecked Sendable {
        private let lock = NSLock()
        private var envs: [Envelope] = []
        func add(_ e: Envelope) { lock.lock(); envs.append(e); lock.unlock() }
        var states: [Envelope] { lock.lock(); defer { lock.unlock() }; return envs.filter { $0.type == EventType.clientState } }
    }

    @Test func whichLinesReportAtOnce() {
        let click = Command.click(x: 1, y: 1, button: .left, count: 1)
        #expect(ClientSession.reportsFocusAfter(click, mode: .drive, ok: true))
        #expect(ClientSession.reportsFocusAfter(.double(x: 1, y: 1), mode: .drive, ok: true))
        #expect(ClientSession.reportsFocusAfter(.pressElement(n: 3), mode: .drive, ok: true))
        let open = Command.open(target: "Downloads")
        #expect(ClientSession.reportsFocusAfter(open, mode: .drive, ok: true, opened: "folder"), "a folder open: the key app is unknown until a report")
        #expect(ClientSession.reportsFocusAfter(open, mode: .drive, ok: true, opened: "app"))
        #expect(!ClientSession.reportsFocusAfter(open, mode: .drive, ok: true, opened: "url"), "a browser can come forward after the quiet window")
        #expect(!ClientSession.reportsFocusAfter(open, mode: .drive, ok: true, opened: "draft"), "Mail can come forward after the quiet window")
        #expect(!ClientSession.reportsFocusAfter(open, mode: .drive, ok: true), "an open that says nothing of its kind keeps the timer report")
        #expect(!ClientSession.reportsFocusAfter(click, mode: .drive, ok: false), "refused: nothing ran")
        #expect(!ClientSession.reportsFocusAfter(click, mode: .background, ok: true))
        #expect(!ClientSession.reportsFocusAfter(click, mode: .dryRun, ok: true))
        #expect(!ClientSession.reportsFocusAfter(.press(keys: ["cmd", "c"]), mode: .drive, ok: true))
        #expect(!ClientSession.reportsFocusAfter(.type(text: "x"), mode: .drive, ok: true))
    }

    @MainActor
    func session() -> (ClientSession, Sent) {
        var cfg = SessionConfig()
        cfg.captureEnabled = false
        cfg.inputTap = false
        cfg.mode = .drive
        let s = ClientSession(config: cfg)
        let app: NSRunningApplication = PointerFixtureApp()
        s.appForAX = { _, _ in app }
        s.readFocusNow = { _ in ("AXOutline", "list view", "", nil) }
        s.readFocusContainer = { _ in nil }
        s.focusReadTrusted = { true }
        // The periodic read stays off (see ActivationReportTests).
        s.readingFocus = true
        let sent = Sent()
        s.connection.sentTap = { sent.add($0) }
        return (s, sent)
    }

    @MainActor
    func report(_ s: ClientSession, _ command: Command, ok: Bool, current: Bool) async throws {
        var done = false
        let out = ok ? ExecOutcome(ok: true, via: "hid-events") : ExecOutcome(ok: false, error: "stale_target", via: "none")
        s.reportAfterPointer(command, mode: .drive, out: out, current: current) { done = true }
        for _ in 0..<200 where !done { try await Task.sleep(nanoseconds: 10_000_000) }
        #expect(done)
    }

    @MainActor @Test func aClickThatRanSendsAReportTaggedWithIt() async throws {
        let (s, sent) = session()
        s.lastRanCmd = "c_000000000012"  // finish() set it for the click
        try await report(s, .click(x: 480, y: 191, button: .left, count: 1), ok: true, current: true)
        let env = try #require(sent.states.last)
        guard case .object(let o) = env.data, case .object(let f)? = o["ax_focus"] else {
            Issue.record("no ax_focus in the report")
            return
        }
        #expect(f["after_cmd"] == .string("c_000000000012"))
        #expect(f["role"] == .string("AXOutline"))
        #expect(o["frontmost_app"] != nil)
    }

    /// A click that brings another app forward does so up to about 100 ms
    /// after it returns: a report read at once could name the old app, and
    /// keys planned for it would go to the new one. The click's report waits
    /// out a quiet window; an activation in it sends its own report (the new
    /// app, the brain then refuses keys planned for the old one) and the
    /// click's report is dropped.
    @MainActor @Test func anActivationInTheQuietWindowDropsTheClicksReport() async throws {
        let (s, sent) = session()
        var reads = 0
        s.readFocusNow = { _ in reads += 1; return ("AXOutline", "read \(reads)", "", nil) }  // never deduplicated
        var pending: (() -> Void)?
        s.pointerQuietAfter = { delay, run in
            #expect(delay >= 0.1)
            pending = run
        }
        s.lastRanCmd = "c_000000000012"
        var clickDone = false
        s.reportAfterPointer(.click(x: 480, y: 191, button: .left, count: 1), mode: .drive,
                             out: ExecOutcome(ok: true, via: "hid-events"), current: true) { clickDone = true }
        #expect(sent.states.isEmpty, "nothing at once")
        var activated = false
        s.appActivated { activated = true }
        for _ in 0..<200 where !activated { try await Task.sleep(nanoseconds: 10_000_000) }
        #expect(sent.states.count == 1, "the activation's report")
        pending?()  // the quiet window ends
        for _ in 0..<200 where !clickDone { try await Task.sleep(nanoseconds: 10_000_000) }
        #expect(clickDone)
        #expect(sent.states.count == 1, "the click's report was dropped")

        // No activation: the click's report goes out once the window ends.
        s.reportAfterPointer(.click(x: 480, y: 191, button: .left, count: 1), mode: .drive,
                             out: ExecOutcome(ok: true, via: "hid-events"), current: true) { clickDone = true }
        clickDone = false
        pending?()
        for _ in 0..<200 where !clickDone { try await Task.sleep(nanoseconds: 10_000_000) }
        #expect(sent.states.count == 2)
    }

    @MainActor @Test func aRefusedOrCancelledClickSendsNothing() async throws {
        let (s, sent) = session()
        s.lastRanCmd = "c_000000000014"
        try await report(s, .click(x: 321, y: 309, button: .left, count: 1), ok: false, current: true)
        try await report(s, .click(x: 321, y: 309, button: .left, count: 1), ok: true, current: false)
        try await report(s, .press(keys: ["cmd", "c"]), ok: true, current: true)
        #expect(sent.states.isEmpty)
    }
}
