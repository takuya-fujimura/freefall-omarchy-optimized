import Foundation
import Testing

@testable import FreefallClient
@testable import FreefallCore

/// Mail's message body hides its content from Accessibility, so frames are
/// held while it has focus. During a task the client moves Mail's focus to
/// its message list; what is masked does not change.
struct MailBodyFocusTests {
    private func should(hold: SecureFieldMask.Hold? = .webPageHidden, bundle: String? = "com.apple.mail",
                        task: Bool = true, running: Bool = false, finished: Double? = 5, now: Double = 10,
                        tried: Bool = false) -> Bool {
        MailBodyFocus.shouldMove(hold: hold, bundle: bundle, taskActive: task, commandRunning: running,
                                 lastFinishedAt: finished, now: now, triedThisHold: tried)
    }

    @Test func onlyAHiddenMailBodyDuringAQuietTaskMovesFocus() {
        #expect(should())
        #expect(should(finished: nil))
        #expect(!should(hold: .noBounds))
        #expect(!should(hold: .webFieldUnknown))
        #expect(!should(hold: nil))
        #expect(!should(bundle: "com.apple.Safari"))
        #expect(!should(bundle: nil))
        #expect(!should(task: false))
        #expect(!should(running: true))
        #expect(!should(finished: 9.5))  // a command finished under a second ago
        #expect(!should(tried: true))
    }

    private struct Node {
        let role: String
        var kids: [Node] = []
    }

    @Test func theMessageListIsTheFirstTableNeverTheMailboxesOutline() {
        let body = Node(role: "AXWebArea")
        let list = Node(role: "AXTable", kids: [Node(role: "AXRow")])
        let sidebar = Node(role: "AXOutline", kids: [Node(role: "AXRow")])
        // The sidebar comes first, at the same depth as the list.
        let window = Node(role: "AXWindow", kids: [
            Node(role: "AXSplitGroup", kids: [
                Node(role: "AXScrollArea", kids: [sidebar]),
                Node(role: "AXScrollArea", kids: [list]),
                Node(role: "AXScrollArea", kids: [body]),
            ]),
        ])
        let found = MailBodyFocus.messageList(in: window, role: { $0.role }, children: { $0.kids })
        #expect(found?.role == "AXTable")
        // No table: no move, the hold stays as it was.
        let noList = Node(role: "AXWindow", kids: [Node(role: "AXScrollArea", kids: [sidebar]), body])
        #expect(MailBodyFocus.messageList(in: noList, role: { $0.role }, children: { $0.kids }) == nil)
    }

    @Test func theSearchStopsAtItsLimit() {
        var deep = Node(role: "AXTable")
        for _ in 0..<50 { deep = Node(role: "AXGroup", kids: [deep]) }
        #expect(MailBodyFocus.messageList(in: deep, role: { $0.role }, children: { $0.kids }, limit: 10) == nil)
        #expect(MailBodyFocus.messageList(in: deep, role: { $0.role }, children: { $0.kids }, limit: 100) != nil)
    }

    private final class Moves: @unchecked Sendable {
        private let lock = NSLock()
        private var pids: [pid_t] = []
        func add(_ p: pid_t) { lock.lock(); pids.append(p); lock.unlock() }
        var all: [pid_t] { lock.lock(); defer { lock.unlock() }; return pids }
    }

    private func session(bundle: String, moves: Moves) -> ClientSession {
        var cfg = SessionConfig()
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg)
        s.mailFocusTarget = { _, _ in (bundle, 77) }
        s.mailFocusMove = { moves.add($0); return .moved("test") }
        // No real retry timer: on a loaded runner it fired inside settle()
        // and moved focus before the step a test checks. Tests of the timer
        // set their own.
        s.mailRetryAfter = { _, _ in }
        return s
    }

    private func settle() async throws {
        for _ in 0..<50 { try await Task.sleep(nanoseconds: 10_000_000) }
    }

    @Test func aHeldMailBodyDuringATaskGetsOneFocusMovePerHold() async throws {
        let moves = Moves()
        let s = session(bundle: "com.apple.mail", moves: moves)
        s.noteTask(TaskUpdated(taskID: "1", state: "active", title: "open the newest mail", origin: "user"))
        s.heldFrames(.webPageHidden, since: 1)
        s.heldFrames(.webPageHidden, since: 1)
        try await settle()
        #expect(moves.all == [77])
        s.heldFrames(nil, since: 0)  // frames flow: the next hold may move again
        s.heldFrames(.webPageHidden, since: 3)
        try await settle()
        #expect(moves.all == [77, 77])
    }

    private final class Sent: @unchecked Sendable {
        private let lock = NSLock()
        private var types: [String] = []
        func add(_ t: String) { lock.lock(); types.append(t); lock.unlock() }
        var states: Int { lock.lock(); defer { lock.unlock() }; return types.filter { $0 == EventType.clientState }.count }
    }

    // On the main actor: with Accessibility granted (test Macs) the session
    // reads focus off the main thread and publishes on the main thread, and
    // that publish raced this test's own heldFrames call for lastState.
    @MainActor @Test(arguments: [true, false])
    func aMoveThatTookTheFocusReportsTheStateAtOnce(moved: Bool) async throws {
        // A key planned while focus was in the body must not act on the list
        // unseen: the state goes out again once the list has the focus.
        let moves = Moves()
        let s = session(bundle: "com.apple.mail", moves: moves)
        s.mailFocusMove = { moves.add($0); return moved ? .moved("test") : .refused(["test"]) }
        let sent = Sent()
        s.connection.sentTap = { sent.add($0.type) }
        s.noteTask(TaskUpdated(taskID: "1", state: "active", title: "open the newest mail", origin: "user"))
        s.heldFrames(.webPageHidden, since: 1)
        let before = sent.states
        #expect(before >= 1)  // the hold itself is reported
        try await settle()
        #expect(moves.all == [77])
        if moved { #expect(sent.states >= before + 1) } else { #expect(sent.states == before) }
    }

    @Test func aHoldReportedRightAfterACommandIsTriedAgainOnceQuiet() async throws {
        let moves = Moves()
        let s = session(bundle: "com.apple.mail", moves: moves)
        s.noteTask(TaskUpdated(taskID: "1", state: "active", title: "open the newest mail", origin: "user"))
        s.lastFinishedAt = s.clock.now()  // a command just finished: not now
        s.heldFrames(.webPageHidden, since: 1)
        try await settle()
        #expect(moves.all.isEmpty)
        s.retryMailFocusWhenQuiet()  // what finish() calls
        for _ in 0..<300 where moves.all.isEmpty { try await Task.sleep(nanoseconds: 10_000_000) }
        #expect(moves.all == [77])
    }

    /// Case mail-004: the hold began while the move could not
    /// run, and the retry waited for a next command that a held screen never
    /// brings, so frames stayed held until the brain gave up. A timer now
    /// tries again, once per hold, only during a task and with no command
    /// running.
    @Test func aRefusedMoveIsRetriedOnATimerWhileTheHoldLasts() async throws {
        let moves = Moves()
        let s = session(bundle: "com.apple.mail", moves: moves)
        var pending: [() -> Void] = []
        s.mailRetryAfter = { _, run in pending.append(run) }
        func tick() { let run = pending; pending = []; run.forEach { $0() } }
        s.noteTask(TaskUpdated(taskID: "1", state: "active", title: "reply to Bob", origin: "user"))
        s.lastFinishedAt = s.clock.now()  // a command just finished: the move waits
        s.heldFrames(.webPageHidden, since: 1)
        try await settle()
        #expect(moves.all.isEmpty && pending.count == 1)
        // The same hold reported again: still one timer. A command finished
        // just now (set again: settle() can take over a second on a loaded
        // runner, and the report would then run the move itself).
        s.lastFinishedAt = s.clock.now()
        s.heldFrames(.webPageHidden, since: 1)
        #expect(pending.count == 1 && moves.all.isEmpty)
        // Still under a second after the command: waits again. Set right
        // before the tick: the session clock is real time, and a loaded
        // runner can spend over a second in settle() above.
        s.lastFinishedAt = s.clock.now()
        tick()
        #expect(pending.count == 1 && moves.all.isEmpty)
        s.lastFinishedAt = s.clock.now() - 5  // quiet now
        tick()
        try await settle()
        #expect(moves.all == [77])
        tick()  // tried: the timer stops
        #expect(pending.isEmpty)
    }

    @Test func theRetryStopsWhenTheTaskOrTheHoldEnds() async throws {
        let moves = Moves()
        let s = session(bundle: "com.apple.mail", moves: moves)
        var pending: [() -> Void] = []
        s.mailRetryAfter = { _, run in pending.append(run) }
        func tick() { let run = pending; pending = []; run.forEach { $0() } }
        s.noteTask(TaskUpdated(taskID: "1", state: "active", title: "reply to Bob", origin: "user"))
        s.lastFinishedAt = s.clock.now()
        s.heldFrames(.webPageHidden, since: 1)
        #expect(pending.count == 1)
        s.noteTask(TaskUpdated(taskID: "1", state: "done", title: "reply to Bob", origin: "user"))
        s.lastFinishedAt = s.clock.now() - 5
        tick()
        try await settle()
        #expect(moves.all.isEmpty && pending.isEmpty)  // the task ended: no move, no next tick
        // A new task and hold, then the hold ends before the tick.
        s.noteTask(TaskUpdated(taskID: "2", state: "active", title: "reply to Ann", origin: "user"))
        s.lastFinishedAt = s.clock.now()
        s.heldFrames(.webPageHidden, since: 4)
        #expect(pending.count == 1)
        s.heldFrames(nil, since: 0)
        s.lastFinishedAt = s.clock.now() - 5
        tick()
        try await settle()
        #expect(moves.all.isEmpty && pending.isEmpty)
        // Other apps never start a timer.
        let safari = session(bundle: "com.apple.Safari", moves: moves)
        var other: [() -> Void] = []
        safari.mailRetryAfter = { _, run in other.append(run) }
        safari.noteTask(TaskUpdated(taskID: "1", state: "active", title: "read the page", origin: "user"))
        safari.heldFrames(.webPageHidden, since: 1)
        #expect(other.isEmpty)
    }

    @Test func eachRefusalNamesItsGuard() {
        func why(hold: SecureFieldMask.Hold? = .webPageHidden, bundle: String? = "com.apple.mail", task: Bool = true,
                 running: Bool = false, finished: Double? = 5, tried: Bool = false) -> String? {
            MailBodyFocus.moveRefusal(hold: hold, bundle: bundle, taskActive: task, commandRunning: running,
                                      lastFinishedAt: finished, now: 10, triedThisHold: tried)
        }
        #expect(why() == nil)
        #expect(why(task: false) == "no task is running")
        #expect(why(running: true) == "a command is running")
        #expect(why(finished: 9.5) == "a command finished under 1 s ago")
        #expect(why(tried: true) == "already tried for this hold")
        #expect(why(bundle: "com.apple.Safari") == "not Mail")
        #expect(why(hold: .noBounds) == "not the hidden-page hold")
    }

    @Test func noTaskOtherAppsAndOtherHoldsMoveNothing() async throws {
        let moves = Moves()
        let idle = session(bundle: "com.apple.mail", moves: moves)
        idle.heldFrames(.webPageHidden, since: 1)  // no task running
        let safari = session(bundle: "com.apple.Safari", moves: moves)
        safari.noteTask(TaskUpdated(taskID: "1", state: "active", title: "read the page", origin: "user"))
        safari.heldFrames(.webPageHidden, since: 1)
        let field = session(bundle: "com.apple.mail", moves: moves)
        field.noteTask(TaskUpdated(taskID: "1", state: "active", title: "sign in", origin: "user"))
        field.heldFrames(.noBounds, since: 1)  // a password field: never moved away from
        try await settle()
        #expect(moves.all.isEmpty)
    }

    @Test func theListIsSearchedInEveryWindowInOrder() {
        // On a test Mac the focused element (the message body) named no window the
        // list was in; the viewer holds it (an AXTable at element 49).
        let compose = Node(role: "AXWindow", kids: [Node(role: "AXWebArea")])
        let viewer = Node(role: "AXWindow", kids: [Node(role: "AXSplitGroup", kids: [
            Node(role: "AXScrollArea", kids: [Node(role: "AXOutline")]),
            Node(role: "AXScrollArea", kids: [Node(role: "AXTable")]),
        ])])
        let found = MailBodyFocus.firstList(in: [compose, viewer], role: { $0.role }, children: { $0.kids })
        #expect(found?.list.role == "AXTable" && found?.window.kids.first?.role == "AXSplitGroup")
        #expect(MailBodyFocus.firstList(in: [compose], role: { $0.role }, children: { $0.kids }) == nil)
    }

    @Test func eachOutcomeSaysWhatHappened() {
        #expect(MailBodyFocus.Outcome.moved("AXFocused on the table").line.text.contains("moved"))
        #expect(MailBodyFocus.Outcome.noList(2).line.text.contains("no message list was found in 2 window(s)"))
        #expect(MailBodyFocus.Outcome.refused(["a", "b"]).line.text.contains("tried a, b"))
        #expect(!MailBodyFocus.Outcome.noWindow.moved)
    }
}
