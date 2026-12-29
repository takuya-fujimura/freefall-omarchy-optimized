import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// The agent never acts on Freefall's own windows: in a Drive run with
/// Freefall in front, two clicks landed on its command box and switched the
/// app to Dry-run. A press, drag, scroll or release at a point where a
/// Freefall window is on top, or a key while Freefall is the app in front, is
/// refused with stale_target and nothing is posted. The window list and the
/// front app are stubs; events go to a RecordingPoster, never to the OS.
@Suite struct OwnWindowRefusalTests {
    func drive() -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let e = Executor(mode: .drive, poster: poster)
        e.frontmostPID = { 501 }
        e.ownWindowAt = { _ in false }
        e.ownWindowKindAt = { _ in nil }  // never the test Mac's real windows
        e.ownOverlayOnlyAt = { _ in false }
        e.yieldOverlay = {}
        e.pointerLocation = { (5, 5) }
        e.typesIntoSecureField = { false }  // not a password field (no real app is read)
        return (e, poster)
    }

    let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    @Test func aClickOnAFreefallWindowIsRefusedAndPostsNothing() {
        let (e, poster) = drive()
        e.ownWindowAt = { p in p.x > 250 && p.x < 550 && p.y > 200 && p.y < 320 }  // the command box
        for c in [Command.click(x: 300, y: 277, button: .left, count: 1), .click(x: 500, y: 260, button: .left, count: 1),
                  .double(x: 300, y: 277), .scroll(x: 300, y: 277, dx: 0, dy: -3), .drag(x1: 10, y1: 10, x2: 300, y2: 277)] {
            let out = e.execute(c, mapping: m)
            #expect(!out.ok && out.error == "stale_target", "\(c)")
            #expect(out.observed["detail"] == Executor.ownWindowPoint)
        }
        #expect(poster.log.isEmpty && e.postedCount == 0)
    }

    /// real-402: the companion pill sat over a Reminders time suggestion and
    /// each press there was refused. The pill now moves clear once per
    /// command; the press goes out once nothing of Freefall's is at the point.
    @Test func thePillMovesClearOnceAndThePressGoesOut() {
        let (e, poster) = drive()
        var moves: [CGPoint] = []
        var pillThere = true
        e.ownWindowAt = { _ in pillThere }  // the press point maps to global points: no exact match
        e.ownPillAt = { _ in pillThere }
        e.moveOwnPill = { p in moves.append(p); pillThere = false; return true }
        let out = e.execute(.click(x: 674, y: 393, button: .left, count: 1), mapping: m)
        #expect(out.ok && moves.count == 1 && poster.log.contains { $0.0.kind == .mouseDown })
        #expect(out.observed["pill_moved"] == "true")
    }

    /// A pill that may not move (a confirmation is up, the companion is off)
    /// or is still there after the wait: refused, nothing posted, and it is
    /// moved at most once per command.
    @Test func aPillThatStaysIsRefusedAndMovedAtMostOncePerCommand() {
        let (e, poster) = drive()
        e.pillMoveWait = 0.03
        var moves = 0
        e.ownWindowAt = { _ in true }
        e.ownPillAt = { _ in true }
        e.moveOwnPill = { _ in moves += 1; return true }
        let drag = e.execute(.drag(x1: 300, y1: 300, x2: 400, y2: 400), mapping: m)
        #expect(!drag.ok && drag.error == "stale_target" && drag.observed["detail"] == Executor.ownPillPoint)
        #expect(moves == 1 && poster.log.isEmpty)
        // The next command may move it again; one that may not move is refused.
        e.moveOwnPill = { _ in moves += 1; return false }
        let click = e.execute(.click(x: 300, y: 300, button: .left, count: 1), mapping: m)
        #expect(!click.ok && click.observed["detail"] == Executor.ownPillPoint && moves == 2 && poster.log.isEmpty)
    }

    /// real-402 on set g C: the pill had flown next to the real pointer, so
    /// the full-screen overlay took clicks, and `press #31` beside the pill
    /// met "a Freefall window" with no pill move. Outside the pill the
    /// overlay yields, the point is checked again, and the press goes out.
    @Test func theOverlayBesideThePillYieldsAndThePressGoesOut() {
        let (e, poster) = drive()
        var overlayOn = true
        var yields = 0
        var moves = 0
        e.ownWindowAt = { _ in overlayOn }
        e.ownPillAt = { _ in false }
        e.ownOverlayOnlyAt = { _ in overlayOn }
        e.yieldOverlay = { yields += 1; overlayOn = false }
        e.moveOwnPill = { _ in moves += 1; return true }
        let out = e.execute(.click(x: 560, y: 410, button: .left, count: 1), mapping: m)
        #expect(out.ok && yields == 1 && moves == 0, "\(out)")
        #expect(poster.log.contains { $0.0.kind == .mouseDown })
    }

    /// Before the fix, and still when the overlay does not yield (a
    /// confirmation is up): refused, nothing posted.
    @Test func anOverlayThatStaysIsRefused() {
        let (e, poster) = drive()
        e.pillMoveWait = 0.03
        e.ownWindowAt = { _ in true }
        e.ownPillAt = { _ in false }
        e.ownOverlayOnlyAt = { _ in true }
        var yields = 0
        e.yieldOverlay = { yields += 1 }
        let out = e.execute(.click(x: 560, y: 410, button: .left, count: 1), mapping: m)
        #expect(!out.ok && out.error == "stale_target" && out.observed["detail"] == Executor.ownWindowPoint)
        #expect(yields == 1 && poster.log.isEmpty)
    }

    /// After the overlay yields, the point is checked again: another Freefall
    /// window there (the command box under the overlay) is refused as before,
    /// and named.
    @Test func aFreefallWindowUnderTheYieldedOverlayIsStillRefused() {
        let (e, poster) = drive()
        e.pillMoveWait = 0.03
        var overlayOn = true
        let commandBox = true
        e.ownWindowAt = { _ in overlayOn || commandBox }
        e.ownPillAt = { _ in false }
        e.ownOverlayOnlyAt = { _ in overlayOn }
        e.yieldOverlay = { overlayOn = false }
        e.ownWindowKindAt = { _ in overlayOn ? "overlay" : "command box" }
        let out = e.execute(.click(x: 300, y: 277, button: .left, count: 1), mapping: m)
        #expect(!out.ok && out.error == "stale_target")
        #expect(out.observed["detail"] == Executor.ownWindowPointNaming("command box"))
        #expect(poster.log.isEmpty)
    }

    /// The command box and any other Freefall window never move.
    @Test func otherFreefallWindowsNeverMove() {
        let (e, poster) = drive()
        var moves = 0
        e.ownWindowAt = { _ in true }
        e.ownPillAt = { _ in false }
        e.moveOwnPill = { _ in moves += 1; return true }
        let out = e.execute(.click(x: 300, y: 277, button: .left, count: 1), mapping: m)
        #expect(!out.ok && out.observed["detail"] == Executor.ownWindowPoint && moves == 0 && poster.log.isEmpty)
    }

    /// The pill goes to the screen corner farthest from the target window.
    @Test func thePillGoesToTheCornerFarthestFromTheTargetWindow() {
        let display = CGRect(x: 0, y: 0, width: 1440, height: 900)
        let reminders = CGRect(x: 140, y: 150, width: 660, height: 535)  // left half, the real-402 layout
        #expect(Executor.farthestCorner(display: display, from: reminders) == CGPoint(x: 1350, y: 810))
        let right = CGRect(x: 900, y: 100, width: 500, height: 400)
        #expect(Executor.farthestCorner(display: display, from: right) == CGPoint(x: 90, y: 810))
        // A second display at a negative origin keeps its own corners.
        let left = CGRect(x: -1280, y: 0, width: 1280, height: 800)
        #expect(Executor.farthestCorner(display: left, from: CGRect(x: -1200, y: 600, width: 100, height: 100))
            == CGPoint(x: -90, y: 90))
    }

    /// A stop or takeover drops the command's finish (the generation
    /// changes), so halt itself lets a parked pill follow again, once.
    @Test func aStopDuringAParkedCommandEndsThePark() {
        var cfg = SessionConfig()
        cfg.captureEnabled = false
        cfg.inputTap = false
        let s = ClientSession(config: cfg)
        var ended = 0
        s.endPillPark = { ended += 1 }
        s.pillParked = true
        s.halt(nack: nil)
        #expect(ended == 1 && !s.pillParked)
        s.halt(nack: nil)  // nothing parked: nothing to end
        #expect(ended == 1)
        s.pillParked = true
        s.releasePillPark()  // what finish() calls
        #expect(ended == 2 && !s.pillParked)
    }

    /// T8 mail-005: nine refusals said only "a Freefall window". The detail
    /// and the client log now name the window that does not move.
    @Test func aRefusalNamesTheFreefallWindowAtThePoint() {
        let (e, poster) = drive()
        var logged: [String] = []
        e.ownWindowAt = { _ in true }
        e.ownPillAt = { _ in false }
        e.ownWindowKindAt = { _ in "command box" }
        e.onOwnWindowRefusal = { logged.append($0) }
        let out = e.execute(.click(x: 499, y: 91, button: .left, count: 1), mapping: m)
        #expect(!out.ok && out.error == "stale_target" && poster.log.isEmpty)
        #expect(out.observed["detail"] == "a Freefall window (command box) is at that point; nothing was posted")
        #expect(logged == ["command box"])
        // A pill that may not move keeps its own text; no window kind is logged for it.
        e.ownPillAt = { _ in true }
        e.moveOwnPill = { _ in false }
        let pill = e.execute(.click(x: 499, y: 91, button: .left, count: 1), mapping: m)
        #expect(pill.observed["detail"] == Executor.ownPillPoint && logged == ["command box"])
    }

    @Test func anUnknownWindowKeepsThePlainText() {
        #expect(Executor.ownWindowPointNaming(nil) == Executor.ownWindowPoint)
        #expect(Executor.ownWindowPointNaming("") == Executor.ownWindowPoint)
        #expect(Executor.ownWindowPointNaming("answer card").contains("(answer card)"))
    }

    /// The window on top at the point, skipping alpha 0, the pointer and
    /// Freefall's click-through windows; another app's window on top is not ours.
    @Test func theTopOwnWindowIsFoundInTheWindowList() {
        func row(_ n: Int, pid: Int32, _ r: CGRect, alpha: Double = 1, layer: Int32 = 0) -> [String: Any] {
            [kCGWindowNumber as String: NSNumber(value: n), kCGWindowOwnerPID as String: NSNumber(value: pid),
             kCGWindowAlpha as String: NSNumber(value: alpha), kCGWindowLayer as String: NSNumber(value: layer),
             kCGWindowBounds as String: ["X": r.minX, "Y": r.minY, "Width": r.width, "Height": r.height] as [String: CGFloat]]
        }
        let box = CGRect(x: 400, y: 60, width: 300, height: 80)
        let screen = CGRect(x: 0, y: 0, width: 1440, height: 900)
        let p = CGPoint(x: 499, y: 91)
        let info = [row(9, pid: 7, screen, alpha: 0), row(8, pid: 7, screen), row(5, pid: 7, box), row(3, pid: 42, screen)]
        // Window 8 is Freefall's click-through overlay: the command box under it is the one on top.
        #expect(Executor.topOwnWindow(info, at: p, own: 7, ownClickThrough: [8]) == 5)
        #expect(Executor.topOwnWindow(info, at: CGPoint(x: 10, y: 10), own: 7, ownClickThrough: [8]) == nil)  // Mail's
        #expect(Executor.topOwnWindow([row(3, pid: 42, screen), row(5, pid: 7, box)], at: p, own: 7, ownClickThrough: []) == nil)
    }

    @Test func clickTakingPartsCarryTheirKind() {
        let r = CGRect(x: -90_000, y: -90_000, width: 40, height: 20)
        OwnWindows.setTakingClicks([r], source: "kind-test", kind: "confirmation pill")
        defer { OwnWindows.setTakingClicks([], source: "kind-test") }
        #expect(OwnWindows.takingClicksKind(at: CGPoint(x: -89_990, y: -89_990)) == "confirmation pill")
        #expect(OwnWindows.takingClicksKind(at: CGPoint(x: 10, y: 10)) == nil)
        OwnWindows.setKind(123_456, "command box")
        #expect(OwnWindows.kind(of: 123_456) == "command box")
    }

    /// A confirmation's pill (Approve and Cancel) never moves, nor a hidden companion.
    @Test func onlyAShownCompanionWithNoConfirmationMoves() {
        #expect(Executor.pillMayMove(companionVisible: true, confirmPending: false))
        #expect(!Executor.pillMayMove(companionVisible: true, confirmPending: true))
        #expect(!Executor.pillMayMove(companionVisible: false, confirmPending: false))
    }

    @Test func aClickBesideFreefallsWindowsGoesThrough() {
        let (e, poster) = drive()
        e.ownWindowAt = { p in p.x > 900 }
        let out = e.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: m)
        #expect(out.ok && poster.log.contains { $0.0.kind == .mouseDown })
    }

    @Test func keysWhileFreefallIsInFrontAreRefused() {
        let (e, poster) = drive()
        e.frontmostPID = { e.ownPID }
        for c in [Command.press(keys: ["cmd", "t"]), .type(text: "hello"), .hold(key: "shift")] {
            let out = e.execute(c, mapping: m)
            #expect(!out.ok && out.error == "stale_target", "\(c)")
            #expect(out.observed["detail"] == Executor.ownWindowKeys)
        }
        #expect(poster.log.isEmpty)
    }

    /// The command box is a non-activating panel: it can have the keyboard
    /// with another app in front. Keys are refused then too; a click beside
    /// it goes through (it takes the keyboard from the box by itself).
    @Test func keysWhileTheCommandBoxHasTheKeyboardAreRefused() {
        let (e, poster) = drive()
        e.commandBoxHasKeyboard = { true }
        for c in [Command.press(keys: ["cmd", "t"]), .type(text: "hello"), .hold(key: "shift")] {
            let out = e.execute(c, mapping: m)
            #expect(!out.ok && out.error == "stale_target", "\(c)")
            #expect(out.observed["detail"] == Executor.ownBoxKeys)
        }
        #expect(poster.log.isEmpty)
        #expect(e.execute(.click(x: 100, y: 100, button: .left, count: 1), mapping: m).ok)
    }

    @Test func aHoldMouseWithoutAPointUsesTheRealPointer() {
        let (e, poster) = drive()
        e.ownWindowAt = { p in p == CGPoint(x: 5, y: 5) }
        let out = e.execute(.holdMouse(button: .left), mapping: m)
        #expect(out.error == "stale_target" && poster.log.isEmpty)
    }

    /// A button or key held earlier is let go even with Freefall now on top or in front.
    @Test func releasingIsNeverRefused() {
        let (e, poster) = drive()
        #expect(e.execute(.holdMouse(button: .left), mapping: m).ok)
        #expect(e.execute(.hold(key: "shift"), mapping: m).ok)
        e.ownWindowAt = { _ in true }
        e.frontmostPID = { e.ownPID }
        let mouse = e.execute(.releaseMouse, mapping: m)
        #expect(mouse.ok && poster.log.contains { $0.0.kind == .mouseUp })
        let key = e.execute(.release(key: "shift"), mapping: m)
        #expect(key.ok && poster.log.contains { $0.0.kind == .keyUp })
    }

    // MARK: - The window list

    static func row(_ pid: pid_t, _ n: Int, _ r: CGRect, alpha: Double = 1, layer: Int32 = 0) -> [String: Any] {
        [kCGWindowOwnerPID as String: NSNumber(value: pid), kCGWindowNumber as String: NSNumber(value: n),
         kCGWindowAlpha as String: NSNumber(value: alpha), kCGWindowLayer as String: NSNumber(value: layer),
         kCGWindowBounds as String: ["X": r.minX, "Y": r.minY, "Width": r.width, "Height": r.height] as [String: CGFloat]]
    }

    @Test func theFrontmostWindowAtThePointNamesItsOwner() {
        let own: pid_t = 900
        let rows = [
            Self.row(own, 1, CGRect(x: 0, y: 0, width: 1000, height: 1000)),  // the overlay, click-through
            Self.row(own, 2, CGRect(x: 250, y: 200, width: 300, height: 120)),  // the command box
            Self.row(501, 3, CGRect(x: 0, y: 0, width: 1000, height: 800)),  // Safari
        ]
        func owner(_ x: Double, _ y: Double, takingClicks: [CGRect] = []) -> pid_t? {
            Executor.topOwner(rows, at: CGPoint(x: x, y: y), own: own, ownClickThrough: [1], ownTakingClicks: takingClicks,
                              windowServer: nil)
        }
        #expect(owner(300, 277) == own, "the command box")
        #expect(owner(100, 100) == 501, "the overlay lets the click through to Safari")
        #expect(owner(100, 900) == nil)
        #expect(owner(100, 100, takingClicks: [CGRect(x: 90, y: 90, width: 20, height: 20)]) == own, "the pill takes clicks")
        let faded = [Self.row(own, 2, CGRect(x: 0, y: 0, width: 500, height: 500), alpha: 0), Self.row(501, 3, CGRect(x: 0, y: 0, width: 500, height: 500))]
        #expect(Executor.topOwner(faded, at: CGPoint(x: 10, y: 10), own: own, ownClickThrough: [], ownTakingClicks: [],
                                  windowServer: nil) == 501)
    }
}
