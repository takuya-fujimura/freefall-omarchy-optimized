import CoreGraphics
import Testing
@testable import FreefallCore

/// Which open menu bar panel a whole-screen table reads instead of the app in
/// front (ScreenTableFilter.menuBarPanel). Pure: window values only.
@Suite struct MenuBarPanelTests {
    static let display = CGRect(x: 0, y: 0, width: 1280, height: 800)
    static let front: Int32 = 42
    static let own: Int32 = 7

    static func panel(_ windows: [ScreenTableFilter.PanelWindow]) -> Int32? {
        ScreenTableFilter.menuBarPanel(windows, displays: [display], menuBarHeight: 38, front: front, own: own)
    }

    static func win(pid: Int32 = 55, x: CGFloat = 930, y: CGFloat = 30, w: CGFloat = 340, h: CGFloat = 420,
                    layer: Int = 101, alpha: Double = 1, bundle: String? = "com.apple.controlcenter",
                    accessory: Bool = false) -> ScreenTableFilter.PanelWindow {
        ScreenTableFilter.PanelWindow(pid: pid, rect: CGRect(x: x, y: y, width: w, height: h), layer: layer,
                                      alpha: alpha, bundle: bundle, accessory: accessory)
    }

    @Test func controlCentersMeasuredWindowIsRead() {
        // a test Mac, macOS 26.6, Focus panel open: Control Center's window is
        // layer 22, 656 x 964 pt from the display's top; its status items are
        // layer 25, 30 pt tall (the menu bar).
        let display = CGRect(x: 0, y: 0, width: 1440, height: 900)
        let items = [Self.win(x: 1202, y: 0, w: 31, h: 30, layer: 25), Self.win(x: 1275, y: 0, w: 165, h: 30, layer: 25)]
        let panel = Self.win(x: 960, y: 0, w: 656, h: 964, layer: 22)
        #expect(ScreenTableFilter.menuBarPanel(items + [panel], displays: [display], menuBarHeight: 38,
                                               front: Self.front, own: Self.own) == 55)
        #expect(ScreenTableFilter.menuBarPanel(items, displays: [display], menuBarHeight: 38,
                                               front: Self.front, own: Self.own) == nil)  // panel closed
    }

    @Test func controlCentersPanelUnderTheMenuBarIsRead() {
        #expect(Self.panel([Self.win()]) == 55)
        #expect(Self.panel([Self.win(bundle: "com.apple.systemuiserver")]) == 55)
    }

    @Test func anAccessoryAppsPanelIsRead() {
        #expect(Self.panel([Self.win(pid: 60, bundle: "com.example.menuextra", accessory: true)]) == 60)
    }

    @Test func theMenuBarAndItsStatusItemsAreNotPanels() {
        #expect(Self.panel([Self.win(y: 0, h: 24, layer: 25)]) == nil)
        #expect(Self.panel([Self.win(y: 0, h: 37, layer: 25)]) == nil)  // beside a camera notch
        #expect(Self.panel([Self.win(y: 0, w: 1280, h: 24, layer: 24)]) == nil)
        #expect(Self.panel([Self.win(layer: 20)]) == nil)  // the Dock's level
    }

    @Test func aPanelOnTheStatusItemsLevelIsRead() {
        // A panel a status item opens may share the status items' level (25):
        // taller than the menu bar, it is the panel, not the item.
        #expect(Self.panel([Self.win(y: 30, h: 420, layer: 25)]) == 55)
        #expect(Self.panel([Self.win(y: 30, h: 420, layer: 25, alpha: 0)]) == nil)
    }

    @Test func anOrdinaryAppWindowNearTheTopIsNot() {
        #expect(Self.panel([Self.win(pid: 61, layer: 0, bundle: "com.example.editor")]) == nil)
    }

    @Test func theFrontAppFreefallAndHiddenWindowsAreNot() {
        #expect(Self.panel([Self.win(pid: Self.front)]) == nil)
        #expect(Self.panel([Self.win(pid: Self.own)]) == nil)
        #expect(Self.panel([Self.win(alpha: 0)]) == nil)
    }

    @Test func aWideWindowOrOneFarBelowTheMenuBarIsNot() {
        #expect(Self.panel([Self.win(w: 900)]) == nil)  // wider than any panel
        #expect(Self.panel([Self.win(y: 200)]) == nil)
    }

    @Test func notificationCenterKeepsItsOwnHandling() {
        #expect(Self.panel([Self.win(bundle: "com.apple.notificationcenterui", accessory: true)]) == nil)
    }

    @Test func theFrontmostPanelWins() {
        let windows = [Self.win(pid: 60, bundle: "com.example.menuextra", accessory: true), Self.win(pid: 55)]
        #expect(Self.panel(windows) == 60)
    }

    @Test func aPanelOnASecondDisplayCountsFromThatDisplaysTop() {
        let second = CGRect(x: 1280, y: -200, width: 1440, height: 900)
        let w = Self.win(x: 2300, y: -170)
        #expect(ScreenTableFilter.menuBarPanel([w], displays: [Self.display, second], menuBarHeight: 38,
                                               front: Self.front, own: Self.own) == 55)
    }
}
