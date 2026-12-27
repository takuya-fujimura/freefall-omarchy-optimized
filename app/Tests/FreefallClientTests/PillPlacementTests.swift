import CoreGraphics
import Testing

@testable import FreefallClient

/// The pill stays fully on screen, inside the visible frame (no menu bar, no
/// Dock), when the target sits near or past a screen edge or in a tiny window
/// (public #2595: Now was off-screen until the user moved the window). Quartz
/// points, y down. The buddy's tip lands on the target point; the body centre
/// is 13 pt right and below it.
@Suite struct PillPlacementTests {
    /// 1440 x 900 main screen: 25 pt menu bar, 70 pt Dock at the bottom.
    static let main = PillPlacement.Screen(bounds: CGRect(x: 0, y: 0, width: 1440, height: 900),
                                           visible: CGRect(x: 0, y: 25, width: 1440, height: 805))
    /// The confirmation pill with a typical summary.
    static let pill = CGSize(width: 330, height: 34)

    func body(at target: CGPoint) -> CGPoint {
        CGPoint(x: target.x + Theme.Buddy.tipToCenter.width, y: target.y + Theme.Buddy.tipToCenter.height)
    }

    func frame(for target: CGPoint, size: CGSize = pill, on screen: PillPlacement.Screen = main) -> CGRect {
        let c = PillPlacement.center(body: body(at: target), size: size, visible: screen.visible)
        return CGRect(x: c.x - size.width / 2, y: c.y - size.height / 2, width: size.width, height: size.height)
    }

    /// Fully inside the visible frame, with the margin.
    func onScreen(_ r: CGRect, _ screen: PillPlacement.Screen = main) -> Bool {
        screen.visible.insetBy(dx: PillPlacement.margin - 0.001, dy: PillPlacement.margin - 0.001).contains(r)
    }

    @Test func aFieldInTheMiddleKeepsThePillUnderTheBuddy() {
        let target = CGPoint(x: 700, y: 400)
        let c = PillPlacement.center(body: body(at: target), size: Self.pill, visible: Self.main.visible)
        #expect(c == CGPoint(x: 713, y: 413 + Theme.Buddy.pillGap + 15))
    }

    @Test func windowAtTheRightEdge() {
        // Window 1040...1440 wide; Title field near its right edge.
        let r = frame(for: CGPoint(x: 1410, y: 400))
        #expect(onScreen(r))
        #expect(r.maxX == 1440 - PillPlacement.margin)  // Now, at the right end, in reach
    }

    @Test func windowAtTheBottomEdgeGoesAboveTheBuddy() {
        // Field just above the Dock: no room below, so the pill sits above the body.
        let target = CGPoint(x: 700, y: 815)
        let r = frame(for: target)
        #expect(onScreen(r))
        #expect(r.maxY < body(at: target).y)
    }

    @Test func windowAtTheBottomRightCorner() {
        let r = frame(for: CGPoint(x: 1425, y: 820))
        #expect(onScreen(r))
    }

    @Test func windowPartlyOffScreen() {
        // Window 1200...1900 runs past the right edge; field at its visible edge.
        #expect(onScreen(frame(for: CGPoint(x: 1436, y: 300))))
        // Window hanging below the screen; field behind the Dock.
        #expect(onScreen(frame(for: CGPoint(x: 500, y: 880))))
        // Window past the left edge and under the menu bar.
        #expect(onScreen(frame(for: CGPoint(x: -30, y: 10))))
    }

    @Test func tinyWindow() {
        // 120 x 80 window in the bottom-right corner: the pill is wider than
        // the window and still lies on screen.
        let window = CGRect(x: 1320, y: 750, width: 120, height: 80)
        let r = frame(for: CGPoint(x: window.midX, y: window.midY))
        #expect(r.width > window.width)
        #expect(onScreen(r))
        // And in the top-left corner, under the menu bar.
        #expect(onScreen(frame(for: CGPoint(x: 60, y: 30))))
    }

    @Test func aPillWiderThanTheScreenKeepsCancelAndNow() {
        let narrow = PillPlacement.Screen(bounds: CGRect(x: 0, y: 0, width: 300, height: 400),
                                          visible: CGRect(x: 0, y: 25, width: 300, height: 375))
        let r = frame(for: CGPoint(x: 20, y: 100), size: CGSize(width: 500, height: 34), on: narrow)
        #expect(r.maxX == 300 - PillPlacement.margin)
    }

    @Test func secondScreenToTheRight() {
        let right = PillPlacement.Screen(bounds: CGRect(x: 1440, y: 0, width: 1920, height: 1080),
                                         visible: CGRect(x: 1440, y: 25, width: 1920, height: 1055))
        let screens = [Self.main, right]
        // Target at the right edge of the main screen: the pill stays on the
        // main screen and does not spill onto the other one.
        let near = CGPoint(x: 1430, y: 500)
        #expect(PillPlacement.owner(tip: near, screens: screens) == 0)
        let r = frame(for: near)
        #expect(onScreen(r) && r.maxX <= 1440)
        // Target at the left edge of the right screen: drawn there, fully.
        let other = CGPoint(x: 1445, y: 1070)
        #expect(PillPlacement.owner(tip: other, screens: screens) == 1)
        #expect(onScreen(frame(for: other, on: right), right))
        // Off every screen: the nearest one shows it.
        #expect(PillPlacement.owner(tip: CGPoint(x: 3400, y: 500), screens: screens) == 1)
        #expect(PillPlacement.owner(tip: CGPoint(x: -40, y: 500), screens: screens) == 0)
    }

    @Test func visibleFrameInQuartzPoints() {
        // A 1920 x 1080 screen above the 900 pt primary, Dock on the primary.
        let above = CGRect(x: -200, y: 900, width: 1920, height: 1055)  // AppKit: menu bar on top
        #expect(PillPlacement.quartz(appKit: above, primaryHeight: 900) == CGRect(x: -200, y: -1055, width: 1920, height: 1055))
        let primary = CGRect(x: 0, y: 70, width: 1440, height: 805)  // AppKit: Dock 70, menu bar 25
        #expect(PillPlacement.quartz(appKit: primary, primaryHeight: 900) == Self.main.visible)
    }
}
