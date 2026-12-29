import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// A Mail hold the focus move did not lift: frames go out anyway, only with
/// Mail in front, in full-screen mode, for the hidden web page, with Secure
/// Input off, after the move failed or 3 s after it took the focus, and
/// with password-manager windows still black. Turning any one of these off
/// keeps the hold.
@Suite struct MailHoldLiftTests {
    typealias Move = MailBodyFocus.LastMove.Result

    func lift(hold: SecureFieldMask.Hold = .webPageHidden, bundle: String? = "com.apple.mail", fullScreen: Bool = true,
              secureInput: Bool = false, move: Move? = Move(moved: false, at: 10), now: Double = 10.5) -> Bool {
        MailBodyFocus.shouldLift(hold: hold, bundle: bundle, fullScreen: fullScreen, secureInput: secureInput,
                                 move: move, now: now)
    }

    @Test func aFailedMoveInMailLiftsTheHold() {
        #expect(lift())
    }

    @Test func condition1OnlyMail() {
        #expect(!lift(bundle: "com.apple.Safari"))
        #expect(!lift(bundle: nil))
        // In the session: Mail must also be the app focus was read in (a
        // popover of another app can hold focus with Mail in front).
        let s = session()
        let focused = PID()
        s.focusedAppPID = { focused.value }
        s.mailLastMove.set(Move(moved: false, at: s.clock.now()))
        let check = s.mailHoldLift()
        focused.value = 77
        #expect(check(.webPageHidden, .screen(front: 77)) != nil)
        focused.value = 88
        #expect(check(.webPageHidden, .screen(front: 77)) == nil)
        focused.value = nil
        #expect(check(.webPageHidden, .screen(front: 77)) == nil)
    }

    @Test func condition2OnlyFullScreenMode() {
        #expect(!lift(fullScreen: false))
    }

    @Test(arguments: [SecureFieldMask.Hold.focusedUnknown, .noBounds, .noAccess, .webFieldUnknown, .webPageTooLarge])
    func condition3OnlyTheHiddenPage(hold: SecureFieldMask.Hold) {
        #expect(!lift(hold: hold))
    }

    @Test func condition4SecureInputOffReadForEveryFrame() {
        #expect(!lift(secureInput: true))
        // In the session: the check reads Secure Input on every call.
        let s = session()
        let secure = Flag()
        s.secureInputOn = { secure.value }
        s.mailLastMove.set(Move(moved: false, at: s.clock.now()))
        let check = s.mailHoldLift()
        #expect(check(.webPageHidden, .screen(front: 77)) != nil)
        secure.value = true
        #expect(check(.webPageHidden, .screen(front: 77)) == nil)
        secure.value = false
        #expect(check(.webPageHidden, .screen(front: 77)) != nil)
    }

    @Test func condition5OnlyAfterTheMoveFailedOrThreeSecondsAfterItTookTheFocus() {
        #expect(!lift(move: nil))  // no move tried yet
        #expect(!lift(move: Move(moved: true, at: 10), now: 12.9))  // the move may still lift it
        #expect(lift(move: Move(moved: true, at: 10), now: 13))
    }

    @Test func condition6PasswordManagerWindowsStayBlack() throws {
        var frames = [CapturedFrame]()
        let capture = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { frames.append($0) }
        capture.secureFields = { _ in .hold(.webPageHidden) }
        capture.passwordManagerWindows = { [PasswordManagerMaskTests.vault] }
        capture.liftHold = { _, _ in [] }
        capture.emit(try SecureFieldMaskTests.white(), width: 160, height: 120, changed: [], area: SecureFieldMaskTests.area)
        let px = MaskTests.luma(try #require(frames.first).jpeg).px
        #expect(px[20 * 160 + 60] < 10)  // the vault window: black
        #expect(px[96 * 160 + 60] > 240)  // the rest goes out
    }

    @Test func withoutTheLiftTheFrameIsHeld() throws {
        var frames = [CapturedFrame]()
        let capture = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { frames.append($0) }
        capture.secureFields = { _ in .hold(.webPageHidden) }
        capture.passwordManagerWindows = { [] }
        capture.liftHold = { _, _ in nil }
        capture.emit(try SecureFieldMaskTests.white(), width: 160, height: 120, changed: [], area: SecureFieldMaskTests.area)
        #expect(frames.isEmpty)
    }

    @Test func theCaptureReportsTheLiftOnceAndTheHoldWhenItIsBack() throws {
        var frames = [CapturedFrame]()
        let capture = ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { frames.append($0) }
        capture.holdReportAfter = 0
        capture.secureFields = { _ in .hold(.webPageHidden) }
        capture.passwordManagerWindows = { [] }
        var lifts: [Bool] = []
        var holds: [SecureFieldMask.Hold?] = []
        capture.onLift = { lifts.append($0) }
        capture.onHold = { why, _ in holds.append(why) }
        var allow = false
        capture.liftHold = { _, _ in allow ? [] : nil }
        let white = try SecureFieldMaskTests.white()
        capture.emit(white, width: 160, height: 120, changed: [], area: SecureFieldMaskTests.area)
        #expect(frames.isEmpty && holds == [.webPageHidden])
        allow = true  // the move failed
        for _ in 0..<3 { capture.emit(white, width: 160, height: 120, changed: [], area: SecureFieldMaskTests.area) }
        #expect(frames.count == 3 && lifts == [true] && holds == [.webPageHidden, nil])
        allow = false  // Secure Input turned on
        capture.emit(white, width: 160, height: 120, changed: [], area: SecureFieldMaskTests.area)
        #expect(frames.count == 3 && lifts == [true, false] && holds == [.webPageHidden, nil, .webPageHidden])
    }

    @Test func privateModeNeverLifts() {
        var cfg = SessionConfig()
        cfg.captureEnabled = false
        cfg.inputTap = false
        cfg.targetApp = "Mail"
        cfg.captureMode = .app
        let s = ClientSession(config: cfg)
        s.secureInputOn = { false }
        s.bundleOfPID = { _ in "com.apple.mail" }
        s.focusedAppPID = { 77 }
        s.mailLastMove.set(Move(moved: false, at: s.clock.now()))
        let check = s.mailHoldLift()
        #expect(check(.webPageHidden, .app(77)) == nil)
        #expect(check(.webPageHidden, .screen(front: 77)) == nil)
    }

    @Test func theStateSaysThePageIsUnreadableWhileLifted() {
        let s = session()
        var sent: [Envelope] = []
        s.connection.sentTap = { sent.append($0) }
        s.mailLastMove.set(Move(moved: false, at: 1))
        s.mailFramesLifted(true)
        #expect(state(sent.last { $0.type == EventType.clientState })["page_unreadable"] == .bool(true))
        #expect(s.mailLastMove.value != nil)
        s.heldFrames(nil, since: 0)  // the capture's "frames flow" after the lift keeps the move
        #expect(s.mailLastMove.value != nil)
        s.mailFramesLifted(false)
        #expect(state(sent.last { $0.type == EventType.clientState })["page_unreadable"] == nil)
        #expect(s.mailLastMove.value == nil && !s.mailFocusTried)
    }

    @Test func aMoveResultForAHoldThatAlreadyEndedIsNotKept() async throws {
        // The move lifted the hold before its result came back: a later
        // hold must try its own move, not lift at once on this one.
        let s = session()
        let gate = DispatchSemaphore(value: 0)
        s.mailFocusTarget = { _, _ in ("com.apple.mail", 77) }
        s.mailFocusMove = { _ in gate.wait(); return .moved("test") }
        s.noteTask(TaskUpdated(taskID: "1", state: "active", title: "open the newest mail", origin: "user"))
        s.heldFrames(.webPageHidden, since: 1)
        s.heldFrames(nil, since: 0)  // the hold ends first
        gate.signal()
        for _ in 0..<50 { try await Task.sleep(nanoseconds: 10_000_000) }
        #expect(s.mailLastMove.value == nil)
    }

    @Test func theEndOfTheTaskEndsTheLift() {
        let s = session()
        s.noteTask(TaskUpdated(taskID: "1", state: "active", title: "open the newest mail", origin: "user"))
        s.mailLastMove.set(Move(moved: false, at: s.clock.now()))
        s.noteTask(TaskUpdated(taskID: "1", state: "done", title: "open the newest mail", origin: "user"))
        #expect(s.mailLastMove.value == nil)
        #expect(s.mailHoldLift()(.webPageHidden, .screen(front: 77)) == nil)
    }

    @Test func aNewCaptureStartsUnlifted() {
        let s = session()
        var sent: [Envelope] = []
        s.connection.sentTap = { sent.append($0) }
        s.mailFramesLifted(true)
        s.follow(ScreenCapturer(options: CaptureOptions(), clock: SessionClock()) { _ in })
        #expect(!s.pageUnreadable)
        #expect(state(sent.last { $0.type == EventType.clientState })["page_unreadable"] == nil)
    }

    @Test func anEmptyComposeBodyIsNotMovedOffAndItsHoldIsLifted() async throws {
        // An empty compose body is an editable web area with no children:
        // read as a hidden page, it held every frame of a compose run.
        #expect(MailBodyFocus.isComposeBody(role: "AXWebArea", valueSettable: true, editableAncestor: false))
        #expect(MailBodyFocus.isComposeBody(role: "AXWebArea", valueSettable: false, editableAncestor: true))
        #expect(!MailBodyFocus.isComposeBody(role: "AXWebArea", valueSettable: false, editableAncestor: false))
        #expect(!MailBodyFocus.isComposeBody(role: "AXTextArea", valueSettable: true, editableAncestor: true))
        #expect(!MailBodyFocus.Outcome.composeBody.moved)
        // The session: the move leaves focus there and the next held frame
        // goes out, under the same Mail, full-screen and Secure Input checks.
        let s = session()
        s.mailFocusTarget = { _, _ in ("com.apple.mail", 77) }
        s.mailFocusMove = { _ in .composeBody }
        s.noteTask(TaskUpdated(taskID: "1", state: "active", title: "write a new mail to Bob", origin: "user"))
        s.heldFrames(.webPageHidden, since: 1)
        for _ in 0..<50 { try await Task.sleep(nanoseconds: 10_000_000) }
        #expect(s.mailLastMove.value?.moved == false)
        let check = s.mailHoldLift()
        #expect(check(.webPageHidden, .screen(front: 77)) != nil)
        s.secureInputOn = { true }
        #expect(s.mailHoldLift()(.webPageHidden, .screen(front: 77)) == nil)
    }

    final class Flag: @unchecked Sendable { var value = false }
    final class PID: @unchecked Sendable { var value: pid_t? }

    func session() -> ClientSession {
        var cfg = SessionConfig()
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg)
        s.secureInputOn = { false }
        s.bundleOfPID = { _ in "com.apple.mail" }
        s.focusedAppPID = { 77 }
        return s
    }

    func state(_ env: Envelope?) -> [String: JSONValue] {
        if case .object(let o)? = env?.data { return o }
        return [:]
    }
}
