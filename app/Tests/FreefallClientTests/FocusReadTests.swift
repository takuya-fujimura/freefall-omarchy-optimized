import AppKit
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// The app keys go to in these tests. A fixture, not this test process.
private final class FocusFixtureApp: NSRunningApplication, @unchecked Sendable {
    override var localizedName: String? { "Focus Fixture 4b2e" }
    override var processIdentifier: pid_t { 4545 }
    override var bundleIdentifier: String? { "ai.freefall.focus-fixture-4b2e" }
    override var bundleURL: URL? { nil }
}

/// `ax.query` with `focus` (capability `ax.focus`): the brain asks for the
/// keyboard focus right before a Space, Return or spaced typing line whose
/// focus no state report names yet. The client answers with `focus` only
/// after it finished `after_cmd`, while it runs nothing, when two reads agree
/// and the app keys go to stayed the same; otherwise without it, and the
/// brain asks as before. Offline: no AX, no capture.
@Suite struct FocusReadTests {
    typealias Focus = (role: String, title: String, context: String, chrome: Bool?)
    static let bundle = "ai.freefall.focus-fixture-4b2e"
    static let field: Focus = ("AXTextField", "Address and search bar", "", nil)

    final class Sent: @unchecked Sendable {
        private let lock = NSLock()
        private var envs: [Envelope] = []
        func add(_ e: Envelope) { lock.lock(); envs.append(e); lock.unlock() }
        var all: [Envelope] { lock.lock(); defer { lock.unlock() }; return envs }
    }

    final class Reads: @unchecked Sendable {
        private let lock = NSLock()
        private var list: [Focus?]
        private(set) var count = 0
        init(_ list: [Focus?]) { self.list = list }
        func next() -> Focus? {
            lock.lock(); defer { lock.unlock() }
            count += 1
            return list.isEmpty ? nil : list.removeFirst()
        }
    }

    @MainActor
    func ask(after: String? = "c_000000000004", ran: String? = "c_000000000004", reads: [Focus?] = [field, field],
             keys: [String?] = [bundle], trusted: Bool = true, busy: Bool = false) async throws -> (focus: [String: JSONValue]?, reads: Int) {
        var cfg = SessionConfig()
        cfg.captureEnabled = false
        cfg.inputTap = false
        cfg.mode = .drive
        let s = ClientSession(config: cfg)
        let app: NSRunningApplication = FocusFixtureApp()
        s.appForAX = { _, _ in app }
        let r = Reads(reads)
        s.readFocusNow = { _ in r.next() }
        s.readFocusContainer = { _ in nil }
        s.focusReadTrusted = { trusted }
        var keyAnswers = keys
        s.keysBundleNow = { keyAnswers.count > 1 ? keyAnswers.removeFirst() : keyAnswers.first ?? nil }
        s.focusReadSettle = 0
        s.focusReadGap = 0
        s.lastRanCmd = ran
        s.lastFinishedAt = s.clock.now()
        if busy { s.inFlight = WireCommand(cmdID: "c_000000000005", line: "click 1 1") }
        let sent = Sent()
        s.connection.sentTap = { sent.add($0) }
        let guardReads = s.focusGuard.reads.count
        s.answerAX(AXQuery(query_id: "f1", app: nil, focus: true, after_cmd: after))
        for _ in 0..<200 where !sent.all.contains(where: { $0.type == EventType.axResult }) {
            try await Task.sleep(nanoseconds: 10_000_000)
        }
        let env = try #require(sent.all.first { $0.type == EventType.axResult })
        guard case .object(let o) = env.data else { Issue.record("not an object"); return (nil, r.count) }
        #expect(o["query_id"] == .string("f1") && o["elements"] == .array([]))
        guard case .object(let f)? = o["focus"] else {
            #expect(s.focusGuard.reads.count == guardReads)  // a read not sent is no read the gate used
            return (nil, r.count)
        }
        #expect(s.focusGuard.reads.count == guardReads + 1)  // the read the gate will use guards the key
        return (f, r.count)
    }

    @MainActor @Test func aFocusReadAfterTheCommandIsSent() async throws {
        let (f, reads) = try await ask()
        let focus = try #require(f)
        #expect(focus["role"] == .string("AXTextField") && focus["title"] == .string("Address and search bar"))
        #expect(focus["after_cmd"] == .string("c_000000000004"))
        #expect(focus["bundle"] == .string(Self.bundle) && focus["keys_bundle"] == .string(Self.bundle))
        #expect(focus["secure"] == nil && focus["context"] == nil && reads == 2)
    }

    @MainActor @Test func aPasswordFieldIsSentAsSecure() async throws {
        let pw: Focus = ("AXSecureTextField", "Password", "", nil)
        let (f, _) = try await ask(reads: [pw, pw])
        let focus = try #require(f)
        #expect(focus["role"] == .string("AXSecureTextField") && focus["secure"] == .bool(true))
    }

    @MainActor @Test func theDialogAroundTheFocusIsSent() async throws {
        let ok: Focus = ("AXButton", "Delete", "Delete “Report 12”? This cannot be undone.", nil)
        let (f, _) = try await ask(reads: [ok, ok])
        #expect(f?["context"] == .string("Delete “Report 12”? This cannot be undone."))
    }

    @MainActor @Test func aCommandNotFinishedYetGetsNoFocus() async throws {
        let (other, n1) = try await ask(after: "c_000000000005")
        #expect(other == nil && n1 == 0)
        let (none, n2) = try await ask(after: nil)
        #expect(none == nil && n2 == 0)
        let (neverRan, n3) = try await ask(ran: nil)
        #expect(neverRan == nil && n3 == 0)
        let (running, n4) = try await ask(busy: true)
        #expect(running == nil && n4 == 0)
    }

    @MainActor @Test func twoReadsThatDisagreeGetNoFocus() async throws {
        // The app was still handling the click: the first read was the old focus.
        let page: Focus = ("AXWebArea", "YouTube", "", nil)
        let (f, reads) = try await ask(reads: [page, Self.field])
        #expect(f == nil && reads == 2)
        let (gone, _) = try await ask(reads: [Self.field, nil])
        #expect(gone == nil)
    }

    @MainActor @Test func keysMovingToAnotherAppDuringTheReadGetsNoFocus() async throws {
        let (f, _) = try await ask(keys: [Self.bundle, "com.apple.Notes"])
        #expect(f == nil)
        let (unknown, _) = try await ask(keys: [nil])
        #expect(unknown == nil)
    }

    @MainActor @Test func withoutAccessibilityNothingIsRead() async throws {
        let (f, reads) = try await ask(trusted: false)
        #expect(f == nil && reads == 0)
    }

    @Test func theClientClaimsTheCapability() {
        #expect(Freefall.capabilities.contains("ax.focus"))
    }
}
