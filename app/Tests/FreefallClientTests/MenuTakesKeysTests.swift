import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// real-046 ("set the volume to 50%"): a click at 0 0 opened the Apple menu
/// over System Settings. The Settings search field kept AX focus, so the
/// focus check passed, but "Sound" went to the menu's type-select (the field
/// stayed empty, "System Settings..." became highlighted) and a Return would
/// have picked that item. A type or key line is now refused while an open
/// menu takes the keys and the focus is outside it. Nothing reaches the OS:
/// the menu read and the poster are stubs.
@Suite struct MenuTakesKeysTests {
    let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    func executor(menuOpen: Bool) -> (Executor, RecordingPoster) {
        let poster = RecordingPoster()
        let e = Executor(mode: .drive, targetApp: nil, poster: poster)
        e.frontmostPID = { 501 }
        e.pointerLocation = { (5, 5) }
        e.menuTakesKeys = { _ in menuOpen }
        // Not a password field: the real read of a stand-in pid fails closed
        // and would refuse Return and typing before the menu check.
        e.typesIntoSecureField = { false }
        return (e, poster)
    }

    func keysPosted(_ p: RecordingPoster) -> Bool {
        p.log.contains { $0.0.kind == .keyDown || $0.0.kind == .unicode }
    }

    /// The real-046 frames: the Apple menu open (from the menu bar), focus on
    /// the search field in the Settings window.
    @Test func theAppleMenuOverAFocusedSearchFieldTakesTheKeys() {
        let open = ["Apple menu"]
        let chain = ["searchfield Search", "window System Settings", "application System Settings"]
        #expect(AXSearch.menuHoldingKeys(open, focusChain: chain, same: ==) == "Apple menu")
    }

    @Test func focusInsideTheMenuOrNoMenuLeavesTheKeysAlone() {
        // A menu's own search field (Help): its ancestors include the menu.
        let chain = ["searchfield", "menuitem Search", "Help menu", "menubaritem Help", "menubar", "application"]
        #expect(AXSearch.menuHoldingKeys(["Help menu"], focusChain: chain, same: ==) == nil)
        #expect(AXSearch.menuHoldingKeys([String](), focusChain: ["textfield", "window"], same: ==) == nil)
        // No focused element at all: an open menu still takes the keys.
        #expect(AXSearch.menuHoldingKeys(["Apple menu"], focusChain: [String](), same: ==) == "Apple menu")
    }

    @Test func textAndKeysReachAMenuButEscapeAndModifiersDoNot() throws {
        var held = HeldState()
        func plan(_ c: Command) throws -> [OSEvent] { try EventPlanner.plan(c, mapping: m, held: &held) }
        #expect(Executor.keysReachMenu(try plan(.type(text: "Sound"))))
        #expect(Executor.keysReachMenu(try plan(.press(keys: ["return"]))))
        #expect(Executor.keysReachMenu(try plan(.press(keys: ["down"]))))
        #expect(Executor.keysReachMenu(try plan(.press(keys: ["cmd", "a"]))))
        #expect(!Executor.keysReachMenu(try plan(.press(keys: ["escape"]))), "Escape closes the menu")
        #expect(!Executor.keysReachMenu(try plan(.click(x: 300, y: 300, button: .left, count: 1))))
    }

    @Test func typingIsRefusedWhileTheMenuIsOpenAndNothingIsSent() {
        let (e, poster) = executor(menuOpen: true)
        let out = e.execute(.type(text: "Sound"), mapping: m)
        #expect(!out.ok && out.error == "stale_target" && out.via == "none")
        #expect(out.observed["detail"] == Executor.menuTakesKeysRefusal)
        #expect(out.observed["detail"] == "a menu is open and takes the keys; close it first")
        #expect(!keysPosted(poster))
    }

    /// After type-select highlighted "System Settings...", Return would have
    /// opened it: refused the same way.
    @Test func returnOverAHighlightedItemIsRefused() {
        let (e, poster) = executor(menuOpen: true)
        let out = e.execute(.press(keys: ["return"]), mapping: m)
        #expect(!out.ok && out.error == "stale_target")
        #expect(out.observed["detail"] == Executor.menuTakesKeysRefusal)
        #expect(!keysPosted(poster))
    }

    @Test func escapeStillGoesOutAndKeysGoWhenNoMenuIsOpen() {
        let (e, poster) = executor(menuOpen: true)
        #expect(e.execute(.press(keys: ["escape"]), mapping: m).ok)
        #expect(poster.log.contains { $0.0.kind == .keyDown && $0.0.key == "escape" })
        let (closed, closedPoster) = executor(menuOpen: false)
        #expect(closed.execute(.press(keys: ["return"]), mapping: m).ok)
        #expect(closedPoster.log.contains { $0.0.kind == .keyDown && $0.0.key == "return" })
    }

    /// The menu read is asked about the app the keys go to.
    @Test func theCheckReadsTheAppTheKeysGoTo() {
        let (e, _) = executor(menuOpen: false)
        var asked: [pid_t] = []
        e.menuTakesKeys = { pid in asked.append(pid); return false }
        _ = e.execute(.press(keys: ["return"]), mapping: m)
        #expect(asked == [501])
    }
}
