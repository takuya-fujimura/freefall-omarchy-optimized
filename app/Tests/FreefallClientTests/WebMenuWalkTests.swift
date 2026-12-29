import Foundation
import Testing
@testable import FreefallClient

/// A video player's Settings menu in Chrome is an AXMenu deep in the page
/// (under the player, four groups below it), not off the app or a window,
/// and focus moves into it late. In a live run no element table listed its
/// items while it was open, only the gear that opened it, and the planner
/// pressed the gear again each turn, closing the menu. The menu found near
/// the gear whose press opened it is now walked first. The tree shapes are
/// those of a probe of the player in Chrome; no AX is read.
@Suite struct WebMenuWalkTests {
    final class Node {
        let role: String
        let framed: Bool
        weak var parent: Node?
        var children: [Node] = []
        init(_ role: String, framed: Bool = true, _ children: [Node] = []) {
            self.role = role
            self.framed = framed
            self.children = children
            for c in children { c.parent = self }
        }
    }

    func near(_ opener: Node, up: Int = AXSearch.menuNearUp, maxNodes: Int = AXSearch.menuNearNodes) -> Node? {
        AXSearch.menuNear(opener, parent: { $0.parent }, children: { $0.children }, role: { $0.role },
                          framed: { $0.framed }, up: up, maxNodes: maxNodes)
    }

    /// The probe's shape: the gear in the player's control bar; the menu
    /// under the player's popup, content and panel groups, with six items.
    func player(menuOpen: Bool = true, filler: Int = 0) -> (gear: Node, menu: Node, web: Node) {
        let gear = Node("AXPopUpButton")
        let bar = Node("AXGroup", [Node("AXButton"), Node("AXButton"), gear, Node("AXButton")])
        let items = (0..<6).map { _ in Node("AXMenuItem", [Node("AXStaticText")]) }
        let menu = Node("AXMenu", framed: menuOpen, items)
        let popup = Node("AXGroup", [Node("AXGroup", [Node("AXGroup", [menu])])])
        let video = Node("AXGroup", (0..<filler).map { _ in Node("AXGroup", [Node("AXStaticText")]) })
        let playerGroup = Node("AXGroup", [video, Node("AXGroup"), bar, popup])
        var top = playerGroup
        for _ in 0..<12 { top = Node("AXGroup", [top]) }  // the page's own groups up to the web area
        let web = Node("AXWebArea", [top])
        _ = Node("AXWindow", [web])
        return (gear, menu, web)
    }

    @Test func theOpenMenuOfAPlayerIsFoundFromItsGear() {
        let p = player()
        #expect(near(p.gear) === p.menu)
    }

    @Test func aClosedMenuIsNotFound() {
        let p = player(menuOpen: false)
        #expect(near(p.gear) == nil, "a menu with no frame is closed: nothing is added")
    }

    @Test func theSearchStaysNearTheButtonAndInsideThePage() {
        let p = player()
        #expect(near(p.gear, up: 1) == nil, "the control bar alone holds no menu")
        // A menu elsewhere in the page, past the player, is not this button's.
        let gear = Node("AXPopUpButton")
        let far = Node("AXMenu", [Node("AXMenuItem")])
        var top = Node("AXGroup", [Node("AXGroup", [gear])])
        for _ in 0..<4 { top = Node("AXGroup", [top]) }
        let web = Node("AXWebArea", [top, Node("AXGroup", [far])])
        _ = web
        #expect(near(gear) == nil)
        // Never past the web area, even within the level limit.
        let g2 = Node("AXPopUpButton")
        let w2 = Node("AXWebArea", [Node("AXGroup", [g2])])
        _ = Node("AXWindow", [w2, Node("AXMenu", [Node("AXMenuItem")])])
        #expect(near(g2, up: 5) == nil)
    }

    @Test func theSearchReadsABoundedNumberOfNodes() {
        let p = player(filler: 600)
        #expect(near(p.gear) == nil, "a player with more nodes than the limit before the menu: not read further")
        #expect(near(p.gear, maxNodes: 2000) === p.menu)
    }

    @Test func theExecutorRemembersTheButtonWhoseMenuOpened() {
        let e = Executor(mode: .drive)
        let gear = AXNode.application(pid: 4242)
        #expect(e.openMenuOpener == nil)
        e.noteWebMenu(gear, state: "opened")
        #expect(e.openMenuOpener?.pid == 4242)
        e.noteWebMenu(gear, state: "closed")
        #expect(e.openMenuOpener == nil)
        e.noteWebMenu(gear, state: "opened")
        e.noteWebMenu(gear, state: "not_opened")
        #expect(e.openMenuOpener == nil)
        e.noteWebMenu(gear, state: "opened")
        e.resetOpenedApps()
        #expect(e.openMenuOpener == nil, "a new task: no menu of the last one")
    }
}
