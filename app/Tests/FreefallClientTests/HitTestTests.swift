import AppKit
import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// The app a whole-screen table is read from, as the session sees it. A
/// fixture, not this test process (see ScreenTablesTests' FixtureApp).
private final class HitFixtureApp: NSRunningApplication {
    override var localizedName: String? { "Hit Fixture 9a1c" }
    override var processIdentifier: pid_t { 4343 }
    override var bundleIdentifier: String? { "ai.freefall.hit-fixture-9a1c" }
    override var bundleURL: URL? { nil }
}

/// `ax.query` with a point (capability `ax.hit`): the hit test the brain asks
/// for before a click no table row names asks the user. It names the point
/// only in the app a whole-screen table is read from, and only where that
/// app's own window is first in front there. Offline: no AX, no capture.
@Suite struct HitTestTests {
    static let italic = AXElementInfo(role: "AXButton", title: "Italic", x: 16, y: 16, w: 10, h: 8)
    static let pid: Int32 = 4343
    // Frames are 128x96 px of a 64x48 pt display: pixel (40, 40) is near (20, 20) pt.
    static let mapping = Mapping(shotW: 128, shotH: 96, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 64, heightPt: 48, scale: 2))

    final class Reads: @unchecked Sendable {
        private let lock = NSLock()
        private var points: [CGPoint] = []
        func add(_ p: CGPoint) { lock.lock(); points.append(p); lock.unlock() }
        var count: Int { lock.lock(); defer { lock.unlock() }; return points.count }
    }

    final class Sent: @unchecked Sendable {
        private let lock = NSLock()
        private var envs: [Envelope] = []
        func add(_ e: Envelope) { lock.lock(); envs.append(e); lock.unlock() }
        var all: [Envelope] { lock.lock(); defer { lock.unlock() }; return envs }
    }

    /// The answer to a point query at pixel `point`, and how many hit tests ran.
    @MainActor
    func ask(_ point: [Int], windows: [ScreenTableFilter.Window], capture: CaptureMode = .screen, target: String? = nil)
        async throws
        -> (answer: [String: JSONValue], reads: Int)
    {
        var cfg = SessionConfig()
        cfg.captureEnabled = false
        cfg.inputTap = false
        cfg.mode = .background
        cfg.captureMode = capture
        cfg.targetApp = target
        let s = ClientSession(config: cfg)
        let app: NSRunningApplication = HitFixtureApp()
        s.screenTableApp = { app }
        s.hitWindows = { windows }
        let reads = Reads()
        s.readHit = { _, p, _ in reads.add(p); return Self.italic }
        s.latest = Self.mapping
        let sent = Sent()
        s.connection.sentTap = { sent.add($0) }
        s.answerAX(AXQuery(query_id: "h1", app: nil, windows_only: nil, point: point, frame_seq: nil))
        for _ in 0..<200 where !sent.all.contains(where: { $0.type == EventType.axResult }) {
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        let env = try #require(sent.all.first { $0.type == EventType.axResult })
        guard case .object(let o) = env.data else { Issue.record("not an object"); return ([:], reads.count) }
        #expect(o["query_id"] == .string("h1") && o["elements"] == .array([]))
        #expect(o["frame"] == .array([.number(128), .number(96)]))
        return (o, reads.count)
    }

    static func hitTitle(_ o: [String: JSONValue]) -> String? {
        guard case .object(let h)? = o["hit"], case .string(let t)? = h["title"] else { return nil }
        return t
    }

    static let own = ScreenTableFilter.Window(pid: pid, rect: CGRect(x: 0, y: 0, width: 64, height: 48))

    @MainActor @Test func theAppsOwnWindowInFrontIsHitTested() async throws {
        let (o, reads) = try await ask([40, 40], windows: [Self.own])
        #expect(Self.hitTitle(o) == "Italic" && reads == 1)
    }

    @MainActor @Test func anotherAppsWindowAtThePointGivesNoHit() async throws {
        // A prompt or another app's window over the point: a click there
        // reaches that window, so the app's own element never names it.
        let prompt = ScreenTableFilter.Window(pid: 999, rect: CGRect(x: 10, y: 10, width: 20, height: 20), layer: 8)
        let (o, reads) = try await ask([40, 40], windows: [prompt, Self.own])
        #expect(o["hit"] == nil && reads == 0)
        // Beside it, the app's own window is in front again.
        let (beside, n) = try await ask([100, 80], windows: [prompt, Self.own])
        #expect(Self.hitTitle(beside) == "Italic" && n == 1)
    }

    @MainActor @Test func noWindowAtThePointGivesNoHit() async throws {
        let small = ScreenTableFilter.Window(pid: Self.pid, rect: CGRect(x: 0, y: 0, width: 10, height: 10))
        let (o, reads) = try await ask([100, 80], windows: [small])
        #expect(o["hit"] == nil && reads == 0)
    }

    @MainActor @Test func aNotificationCoversOnlyWhereItDraws() async throws {
        // The cover filter's windows: Notification Center's full-display
        // window counts only where its alert is (ScreenTableFilter.coverParts).
        let full = ScreenTableFilter.Window(pid: 442, rect: CGRect(x: 0, y: 0, width: 64, height: 48), layer: 21)
        let parts = ScreenTableFilter.coverParts(full, displays: [full.rect], bundle: { "com.apple.notificationcenterui" },
                                                 drawn: { [CGRect(x: 40, y: 0, width: 24, height: 10)] })
        let (under, n1) = try await ask([110, 8], windows: parts + [Self.own])
        #expect(under["hit"] == nil && n1 == 0)  // under the alert
        let (clear, n2) = try await ask([40, 40], windows: parts + [Self.own])
        #expect(Self.hitTitle(clear) == "Italic" && n2 == 1)
    }

    @MainActor @Test func onlyAWholeScreenSessionWithNoTargetHitTests() async throws {
        // Private mode, or a session bound to a target app: no whole-screen
        // floor to name a point for, so no hit test runs.
        let (priv, n1) = try await ask([40, 40], windows: [Self.own], capture: .app, target: "Hit Fixture 9a1c")
        #expect(priv["hit"] == nil && n1 == 0)
        let (bound, n2) = try await ask([40, 40], windows: [Self.own], capture: .screen, target: "Hit Fixture 9a1c")
        #expect(bound["hit"] == nil && n2 == 0)
    }

    @MainActor @Test func theMenuBarOrTheDockInFrontGivesNoHit() async throws {
        // A drop on a Dock tile or the Trash, or a click on the menu bar over
        // the app's window, reaches them, not the app element beneath
        // (Apps.hitWindows lists them first).
        let menuBar = ScreenTableFilter.Window(pid: 201, rect: CGRect(x: 0, y: 0, width: 64, height: 4), layer: 24)
        let dock = ScreenTableFilter.Window(pid: 300, rect: CGRect(x: 10, y: 40, width: 44, height: 8), layer: 20)
        let (bar, n1) = try await ask([40, 2], windows: [menuBar, dock, Self.own])
        #expect(bar["hit"] == nil && n1 == 0)
        let (tile, n2) = try await ask([40, 90], windows: [menuBar, dock, Self.own])
        #expect(tile["hit"] == nil && n2 == 0)
        let (clear, n3) = try await ask([40, 40], windows: [menuBar, dock, Self.own])
        #expect(Self.hitTitle(clear) == "Italic" && n3 == 1)
    }

    @Test func theFirstWindowInFrontNamesTheProcess() {
        let a = ScreenTableFilter.Window(pid: 1, rect: CGRect(x: 0, y: 0, width: 10, height: 10))
        let b = ScreenTableFilter.Window(pid: 2, rect: CGRect(x: 0, y: 0, width: 50, height: 50))
        #expect(ScreenTableFilter.frontPID(at: CGPoint(x: 5, y: 5), windows: [a, b]) == 1)
        #expect(ScreenTableFilter.frontPID(at: CGPoint(x: 20, y: 20), windows: [a, b]) == 2)
        #expect(ScreenTableFilter.frontPID(at: CGPoint(x: 60, y: 60), windows: [a, b]) == nil)
    }
}
