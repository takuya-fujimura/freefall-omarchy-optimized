import ApplicationServices
import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// A video player's Settings menu in Chrome opened, and its "Playback speed"
/// item was pressed seven times through Accessibility. Chrome said yes each
/// time and the speed list never opened: the page's script picks its items on
/// mouse events. In Drive a menu a page draws itself now gets a real click,
/// only where the item holds still and is what the app hits at its centre;
/// a press on its button says whether the menu is open after it. Nothing
/// reaches the OS: the hit test, the frame reads, the menu probe, the press
/// and the poster are stubs.
@Suite struct WebMenuPressTests {
    let m = Mapping(shotW: 1000, shotH: 1000, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 1000, heightPt: 1000, scale: 1))

    func executor(_ mode: InputMode, web: Bool) -> (Executor, RecordingPoster, () -> Int) {
        let poster = RecordingPoster()
        let e = Executor(mode: mode, poster: poster)
        e.frontmostPID = { 501 }
        e.pointerLocation = { (5, 5) }
        var presses = 0
        e.openMenuItemAt = { _ in AXNode.application(pid: 501) }
        e.pressMenuItem = { _ in presses += 1; return true }
        e.inWebPage = { _ in web }
        return (e, poster, { presses })
    }

    @Test func aPageMenuItemGetsARealClickInDrive() {
        let (e, poster, presses) = executor(.drive, web: true)
        let out = e.execute(.click(x: 300, y: 300, button: .left, count: 1), mapping: m)
        #expect(out.ok && out.via == "hid-events", "\(out)")
        #expect(presses() == 0, "never AXPress on a page's own menu")
        #expect(poster.log.contains { $0.0.kind == .mouseDown } && poster.log.contains { $0.0.kind == .mouseUp })
    }

    @Test func nativeMenusAndBackgroundKeepThePress() {
        let (native, nativePoster, nativePresses) = executor(.drive, web: false)
        let out = native.execute(.click(x: 300, y: 300, button: .left, count: 1), mapping: m)
        #expect(out.ok && out.via == "ax" && nativePresses() == 1, "a native menu (real-119) is still pressed")
        #expect(nativePoster.log.isEmpty)
        // Background posts to the app's process, which a page's menu may not
        // take either: the press stays as it was there.
        let (bg, _, bgPresses) = executor(.background, web: true)
        _ = bg.execute(.click(x: 300, y: 300, button: .left, count: 1), mapping: m)
        #expect(bgPresses() == 1)
    }

    @Test func menuPartsByRole() {
        #expect(Executor.webMenuPart(role: "AXMenuItem") == .item)
        #expect(Executor.webMenuPart(role: "AXPopUpButton") == .opener)
        #expect(Executor.webMenuPart(role: "AXMenuButton") == .opener)
        #expect(Executor.webMenuPart(role: "AXButton") == nil, "a plain button (YouTube's Search filters opens a dialog)")
        #expect(Executor.webMenuPart(role: "AXLink") == nil)
    }

    /// The opener's press waits for the page to draw its menu, so the next
    /// table has it (a live run: the table came before the menu and the gear
    /// was pressed again, closing it).
    @Test func theOpenerReportsWhetherItsMenuIsOpen() {
        let e = Executor(mode: .drive)
        let opener = AXNode.application(pid: 1)  // a stand-in, never read: the probe is a stub
        var calls = 0
        e.webMenuOpen = { _ in calls += 1; return calls >= 3 }
        #expect(e.waitWebMenu(opener, wasOpen: false) == "opened")
        #expect(calls >= 3, "checked again until the menu showed")

        e.webMenuWait = 0.1
        e.webMenuOpen = { _ in false }
        #expect(e.waitWebMenu(opener, wasOpen: false) == "not_opened")

        e.webMenuOpen = { _ in false }
        #expect(e.waitWebMenu(opener, wasOpen: true) == "closed", "a second press closes it")
        e.webMenuOpen = { _ in true }
        #expect(e.waitWebMenu(opener, wasOpen: true) == "opened")
    }

    // Stand-in elements: application elements of pids that are never read,
    // only compared. The item, the item next to it, and the item's title.
    let item = AXNode.application(pid: 90_021)
    let sibling = AXNode.application(pid: 90_022)
    let title = AXNode.application(pid: 90_023)
    let checked: [Double] = [600, 460, 160, 28]
    var itemRect: CGRect { CGRect(x: 600, y: 460, width: 160, height: 28) }

    func steady(frames: [CGRect?], hit: AXNode?) -> (Executor, String?) {
        let e = Executor(mode: .drive)
        e.webSettle = 0
        var reads = frames
        e.itemFrame = { _ in reads.isEmpty ? nil : reads.removeFirst() }
        e.hitAt = { _, _ in hit }
        e.parentOf = { [item, title] n in n.pid == title.pid ? item : nil }
        return (e, e.webItemSteady(item, checked: checked))
    }

    /// A menu that animates between the two reads: the click could land on
    /// the item next to it, so nothing is clicked.
    @Test func aMenuItemThatMovesBetweenTheReadsIsRefused() {
        let moved = itemRect.offsetBy(dx: 0, dy: 43)  // one row down: the next item's place
        #expect(steady(frames: [itemRect, moved], hit: item).1 == "the menu is still moving; nothing was clicked")
        #expect(steady(frames: [moved, moved], hit: item).1 == "the menu item moved; nothing was clicked",
                "not where the press was checked")
        #expect(steady(frames: [itemRect, nil], hit: item).1 != nil, "gone on the second read")
        #expect(steady(frames: [itemRect, itemRect.offsetBy(dx: 0.5, dy: 0.5)], hit: item).1 == nil, "within 1 pt")
    }

    /// The app hits another item at the centre (a row drawn over it, a
    /// re-rendered list): refused, nothing posted.
    @Test func aSiblingItemAtTheCentreIsRefused() {
        #expect(steady(frames: [itemRect, itemRect], hit: sibling).1
                == "another element is at the menu item's centre; nothing was clicked")
        #expect(steady(frames: [itemRect, itemRect], hit: nil).1 != nil, "nothing hit")
        #expect(steady(frames: [itemRect, itemRect], hit: item).1 == nil, "the item itself")
        #expect(steady(frames: [itemRect, itemRect], hit: title).1 == nil, "its title, inside it")
        #expect(steady(frames: [itemRect, itemRect], hit: item).0.postedCount == 0)
    }
}
