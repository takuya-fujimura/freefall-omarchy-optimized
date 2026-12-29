import ApplicationServices
import CoreGraphics
import Foundation
import Testing
@testable import FreefallClient
@testable import FreefallCore

/// A page that lists its menu's options as text (a label menu filtered as you
/// type): `press #N` on such a row is a click at its centre, since WebKit's
/// AXPress on text does nothing. The click goes out only where the row holds
/// still over two reads and is what the app hits at its centre; else the line
/// fails with `stale_target` and nothing is posted. Nothing reaches the OS:
/// the frame reads and the hit test are stubs.
@Suite struct TextPressTests {
    // Stand-in elements: application elements of pids that are never read,
    // only compared. The row, the row below it, and the row's inner text.
    let row = AXNode.application(pid: 90_031)
    let next = AXNode.application(pid: 90_032)
    let inner = AXNode.application(pid: 90_033)
    let checked: [Double] = [520, 256, 228, 30]
    var rowRect: CGRect { CGRect(x: 520, y: 256, width: 228, height: 30) }

    func steady(frames: [CGRect?], hit: AXNode?, checked: [Double]? = nil) -> (Executor, String?) {
        let e = Executor(mode: .drive)
        e.webSettle = 0
        var reads = frames
        e.itemFrame = { _ in reads.isEmpty ? nil : reads.removeFirst() }
        e.hitAt = { _, _ in hit }
        e.parentOf = { [row, inner] n in n.pid == inner.pid ? row : nil }
        return (e, e.textClickSteady(row, checked: checked ?? self.checked))
    }

    /// The list re-renders between the two reads (filtered as you type): the
    /// click could land on the row that took its place, so nothing is clicked.
    @Test func aTextRowThatMovesBetweenTheReadsIsRefused() {
        let moved = rowRect.offsetBy(dx: 0, dy: 60)  // the next row's place
        let (e, why) = steady(frames: [rowRect, moved], hit: row)
        #expect(why == "the menu is still moving; nothing was clicked")
        #expect(e.postedCount == 0)
        #expect(steady(frames: [moved, moved], hit: row).1 == "the menu item moved; nothing was clicked",
                "not where the press was checked")
        #expect(steady(frames: [rowRect, nil], hit: row).1 != nil, "gone on the second read")
        #expect(steady(frames: [rowRect, rowRect.offsetBy(dx: 0.5, dy: 0.5)], hit: row).1 == nil, "within 1 pt")
    }

    /// The app hits another element at the row's centre (a row drawn over it):
    /// refused, nothing posted. The row itself or its inner text may go.
    @Test func aHitOnAnotherElementIsRefused() {
        let (e, why) = steady(frames: [rowRect, rowRect], hit: next)
        #expect(why == "another element is at the menu item's centre; nothing was clicked")
        #expect(e.postedCount == 0)
        #expect(steady(frames: [rowRect, rowRect], hit: nil).1 != nil, "nothing hit")
        #expect(steady(frames: [rowRect, rowRect], hit: row).1 == nil, "the row itself")
        #expect(steady(frames: [rowRect, rowRect], hit: inner).1 == nil, "its text, inside it")
    }

    /// One element of a stub tree for the control check.
    struct Up {
        var role: String
        var name = ""
        var press = false
        var subrole = ""
        var parent: Int32?
        /// How the actions read went (`.cannotComplete`: it timed out).
        var actionsRead: AXError = .success
        /// Its frame (nil: unreadable).
        var frame: CGRect?
        /// Its children (nil: unreadable).
        var kids: [Int32]? = []
    }

    func around(_ tree: [Int32: Up], text: Int32, rowName: String) -> String? {
        walked(tree, text: text, rowName: rowName).refusal
    }

    /// The walk's refusal and where it ended (`walkEnd`).
    func walked(_ tree: [Int32: Up], text: Int32, rowName: String) -> (refusal: String?, end: String) {
        let e = Executor(mode: .drive)
        e.parentOf = { n in tree[n.pid]?.parent.map { AXNode.application(pid: $0) } }
        e.itemFrame = { n in tree[n.pid]?.frame }
        e.childrenOf = { n in tree[n.pid]?.kids.map { $0.map { AXNode.application(pid: $0) } } }
        // Pressable as the live read decides it, from the read's result and the actions.
        e.roleAndName = { n in
            tree[n.pid].map {
                ($0.role, $0.subrole, $0.name,
                 Executor.mayPress(read: $0.actionsRead, actions: $0.press ? [kAXPressAction] : []))
            } ?? ("", "", "", false)
        }
        let refusal = e.controlAround(AXNode.application(pid: text), rowName: rowName)
        return (refusal, e.walkEnd)
    }

    /// A chain from the text (`first`) up: each element's parent is the next
    /// one; the last has none.
    func chain(_ first: Int32, _ ups: [Up]) -> [Int32: Up] {
        var tree: [Int32: Up] = [:]
        for (i, u) in ups.enumerated() {
            var x = u
            x.parent = i + 1 < ups.count ? first + Int32(i + 1) : nil
            tree[first + Int32(i)] = x
        }
        return tree
    }

    /// "$9.99" inside a "Buy now" link: clicking the text would follow the
    /// link, which the gate never judged by its name. Refused, naming it.
    @Test func textInsideALinkIsRefused() {
        let tree = chain(90_041, [Up(role: "AXStaticText", name: "$9.99"), Up(role: "AXLink", name: "Buy now"),
                                  Up(role: "AXWebArea", name: "Shop")])
        #expect(around(tree, text: 90_041, rowName: "$9.99") == "inside_control: link \"Buy now\"")
    }

    /// Text two levels inside a button (a group around it): refused too.
    @Test func textInsideAButtonIsRefused() {
        var tree = chain(90_051, [Up(role: "AXStaticText", name: "$9.99"), Up(role: "AXGroup"),
                                  Up(role: "AXButton", name: "Buy \"now\"\nfor $9.99"), Up(role: "AXWebArea", name: "Shop")])
        #expect(around(tree, text: 90_051, rowName: "$9.99") == "inside_control: button \"Buy now for $9.99\"")
        // A button with no name is still named by its role.
        tree[90_053]?.name = ""
        #expect(around(tree, text: 90_051, rowName: "$9.99") == "inside_control: button with no name")
    }

    /// Chromium gives AXPress to a clickable card or div, exposed as AXGroup:
    /// text inside one with another name is refused like text in a button.
    @Test func textInsideAPressableGroupIsRefused() {
        let tree = chain(90_081, [Up(role: "AXStaticText", name: "$9.99"),
                                  Up(role: "AXGroup", name: "Pro plan, buy now", press: true),
                                  Up(role: "AXWebArea", name: "Shop")])
        #expect(around(tree, text: 90_081, rowName: "$9.99") == "inside_control: group \"Pro plan, buy now\"")
        // The same group without a press action is only a container.
        var plain = tree
        plain[90_082]?.press = false
        #expect(around(plain, text: 90_081, rowName: "$9.99") == nil)
    }

    /// A link ten levels up, past the old 8-level reach: still found.
    @Test func aLinkTenLevelsUpIsRefused() {
        let groups = Array(repeating: Up(role: "AXGroup"), count: 9)
        let tree = chain(90_100, [Up(role: "AXStaticText", name: "$9.99")] + groups
                         + [Up(role: "AXLink", name: "Buy now"), Up(role: "AXWebArea", name: "Shop")])
        #expect(around(tree, text: 90_100, rowName: "$9.99") == "inside_control: link \"Buy now\"")
    }

    /// Fail closed: a parent that cannot be read before the page, an empty
    /// role, or a walk past the limit never lets the click go.
    @Test func aWalkThatCannotReachThePageIsRefused() {
        let unread = Executor.unreadAround
        #expect(unread == "inside_control: could not read what the text sits in")
        // No parent before the web area.
        let cut = chain(90_200, [Up(role: "AXStaticText", name: "$9.99"), Up(role: "AXGroup")])
        #expect(around(cut, text: 90_200, rowName: "$9.99") == unread)
        // An ancestor whose role reads empty (a timed-out read).
        let blank = chain(90_210, [Up(role: "AXStaticText", name: "$9.99"), Up(role: ""), Up(role: "AXWebArea")])
        #expect(around(blank, text: 90_210, rowName: "$9.99") == unread)
        // Deeper than the walk's limit, with the page only past it.
        let deep = chain(90_300, [Up(role: "AXStaticText", name: "$9.99")]
                         + Array(repeating: Up(role: "AXGroup"), count: Executor.controlWalkLimit + 2)
                         + [Up(role: "AXWebArea")])
        #expect(around(deep, text: 90_300, rowName: "$9.99") == unread)
        // Native text outside any page ends at its window or app.
        let native = chain(90_400, [Up(role: "AXStaticText", name: "Ready"), Up(role: "AXGroup"), Up(role: "AXWindow")])
        #expect(around(native, text: 90_400, rowName: "Ready") == nil)
    }

    /// A menu row inside the AXMenuItem the table lists as that same row
    /// clicks: the gate judged that name. Another menu item's name refuses.
    @Test func aMenuRowInsideItsListedMenuItemClicks() {
        var tree = chain(90_061, [Up(role: "AXStaticText", name: "bug Popular"),
                                  Up(role: "AXMenuItem", name: "bug  popular", press: true),
                                  Up(role: "AXMenu", name: "Labels"), Up(role: "AXApplication", name: "Safari")])
        #expect(around(tree, text: 90_061, rowName: "bug Popular") == nil)
        tree[90_062]?.name = "Delete label"
        #expect(around(tree, text: 90_061, rowName: "bug Popular") == "inside_control: menuitem \"Delete label\"")
    }

    /// GitHub's label menu: the row's text in a plain list inside the open
    /// dialog clicks, and so does a pressable wrapper named as that row.
    /// Live (Safari, GitHub): the label list "Label results" has AXPress, from
    /// the page's click listener. A list holds many rows, so the walk goes on
    /// past it and the row clicks.
    @Test func theGitHubLabelRowUnderAPressableListClicks() {
        let tree = chain(90_501, [Up(role: "AXStaticText", name: "bug Popular", press: true),
                                  Up(role: "AXList", name: "Label results", press: true),
                                  Up(role: "AXGroup", name: "Filter by label"), Up(role: "AXWebArea", name: "Issues")])
        #expect(around(tree, text: 90_501, rowName: "bug Popular") == nil)
    }

    /// Past the list, the levels above are still read: a pressable card
    /// named otherwise between the text and the list is refused.
    @Test func textInAPressableGroupUnderAListIsRefused() {
        let tree = chain(90_511, [Up(role: "AXStaticText", name: "$9.99"),
                                  Up(role: "AXGroup", name: "Pro plan, buy now", press: true),
                                  Up(role: "AXList", name: "Plans", press: true), Up(role: "AXWebArea", name: "Shop")])
        #expect(around(tree, text: 90_511, rowName: "$9.99") == "inside_control: group \"Pro plan, buy now\"")
        // A pressable control above the list is refused too: the list skips one level only.
        let above = chain(90_521, [Up(role: "AXStaticText", name: "$9.99"), Up(role: "AXList", name: "Plans", press: true),
                                   Up(role: "AXGroup", name: "Open deal", press: true), Up(role: "AXWebArea", name: "Shop")])
        #expect(around(above, text: 90_521, rowName: "$9.99") == "inside_control: group \"Open deal\"")
    }

    /// A pressable row or cell is a control of its own: named otherwise, refused.
    @Test func aPressableRowWithAnotherNameIsRefused() {
        let tree = chain(90_531, [Up(role: "AXStaticText", name: "Invoice 12"),
                                  Up(role: "AXRow", name: "Delete invoice 12", press: true),
                                  Up(role: "AXTable", name: "Invoices", press: true), Up(role: "AXWebArea", name: "Billing")])
        #expect(around(tree, text: 90_531, rowName: "Invoice 12") == "inside_control: row \"Delete invoice 12\"")
        var cell = tree
        cell[90_532] = Up(role: "AXCell", name: "Open", press: true, parent: 90_533)
        #expect(around(cell, text: 90_531, rowName: "Invoice 12") == "inside_control: cell \"Open\"")
        // A group with another subrole (or none) keeps the refusal.
        var tab = tree
        tab[90_532] = Up(role: "AXGroup", name: "Archive", press: true, subrole: "AXTabPanel", parent: 90_533)
        #expect(around(tab, text: 90_531, rowName: "Invoice 12") == "inside_control: group \"Archive\"")
    }

    /// A web dialog (AXGroup with subrole AXApplicationDialog or AXDialog)
    /// with AXPress is a layer, not a control: its text clicks.
    @Test func textInAPressableWebDialogClicks() {
        for sub in ["AXApplicationDialog", "AXDialog"] {
            let tree = chain(90_541, [Up(role: "AXStaticText", name: "bug Popular"),
                                      Up(role: "AXGroup", name: "Filter by label", press: true, subrole: sub),
                                      Up(role: "AXWebArea", name: "Issues")])
            #expect(around(tree, text: 90_541, rowName: "bug Popular") == nil, "\(sub)")
        }
        // Sheets, popovers, drawers, scroll areas, outlines, grids and browsers too.
        for role in ["AXSheet", "AXPopover", "AXDrawer", "AXScrollArea", "AXOutline", "AXGrid", "AXBrowser", "AXTable"] {
            let tree = chain(90_551, [Up(role: "AXStaticText", name: "Ready"), Up(role: role, name: "Layer", press: true),
                                      Up(role: "AXWindow", name: "App")])
            #expect(around(tree, text: 90_551, rowName: "Ready") == nil, "\(role)")
        }
    }

    /// Fail closed on the actions read: a plain AXGroup whose actions read
    /// timed out or failed may be a clickable card, so it is refused. A
    /// container on the passable list, or one named as the row, still goes.
    @Test func aGroupWhoseActionsReadFailsIsRefused() {
        #expect(!Executor.mayPress(read: .success, actions: []))
        #expect(Executor.mayPress(read: .success, actions: [kAXPressAction]))
        for failed in [AXError.cannotComplete, .failure, .invalidUIElement, .noValue, .notImplemented] {
            #expect(Executor.mayPress(read: failed, actions: []), "\(failed.rawValue)")
        }
        var tree = chain(90_601, [Up(role: "AXStaticText", name: "$9.99"), Up(role: "AXGroup", name: "Pro plan"),
                                  Up(role: "AXWebArea", name: "Shop")])
        #expect(around(tree, text: 90_601, rowName: "$9.99") == nil, "read fine, no AXPress: a container")
        tree[90_602]?.actionsRead = .cannotComplete
        #expect(around(tree, text: 90_601, rowName: "$9.99") == "inside_control: group \"Pro plan\"")
        tree[90_602]?.name = "$9.99"
        #expect(around(tree, text: 90_601, rowName: "$9.99") == nil, "named as the row")
        let list = chain(90_611, [Up(role: "AXStaticText", name: "bug Popular"),
                                  Up(role: "AXList", name: "Label results", actionsRead: .cannotComplete),
                                  Up(role: "AXWebArea", name: "Issues")])
        #expect(around(list, text: 90_611, rowName: "bug Popular") == nil, "a passable container")
    }

    // Frames from the AX probe of GitHub's label menu in Safari.
    let page = CGRect(x: 88, y: 120, width: 1247, height: 2441)
    let dialog = CGRect(x: 562, y: 216, width: 321, height: 601)
    let anchor = CGRect(x: 88, y: 120, width: 1247, height: 10)

    /// The row, a layer root (`root`, `sub`) with the dialog's frame, a
    /// pressable unnamed group with frame `group`, then `end` (the page by
    /// default) with the page's frame. The group's children are the root and
    /// `others` (ids `first + 10` on; nil: unreadable).
    func layered(_ first: Int32, group: CGRect?, root: String = "AXGroup", sub: String = "AXApplicationDialog",
                 end: String = "AXWebArea", others: [Up]? = []) -> [Int32: Up] {
        var tree = chain(first, [Up(role: "AXStaticText", name: "bug Popular", press: true),
                                 Up(role: "AXGroup", name: "Suggestions", subrole: "AXApplicationGroup"),
                                 Up(role: "AXList", name: "Label results", press: true),
                                 Up(role: root, name: "Filter by label", subrole: sub, frame: dialog),
                                 Up(role: "AXGroup", press: true, frame: group),
                                 Up(role: end, name: "Issues · microsoft/vscode · GitHub", frame: page)])
        guard let others else {
            tree[first + 4]?.kids = nil
            return tree
        }
        let ids = others.indices.map { first + 10 + Int32($0) }
        for (id, up) in zip(ids, others) { tree[id] = up }
        tree[first + 4]?.kids = [first + 3] + ids
        return tree
    }

    /// The walk records where it ended: a click on page text (AXWebArea) is
    /// acked with `text_click: web`, so the brain waits for the page to
    /// redraw the row; text in an app's own window is not.
    @Test func theWalkSaysWhereItEnded() {
        let web = walked(layered(90_981, group: anchor), text: 90_981, rowName: "bug Popular")
        #expect(web.refusal == nil)
        #expect(web.end == "AXWebArea")
        let native = chain(90_985, [Up(role: "AXStaticText", name: "Ready"), Up(role: "AXGroup"),
                                    Up(role: "AXWindow", name: "App")])
        let app = walked(native, text: 90_985, rowName: "Ready")
        #expect(app.refusal == nil)
        #expect(app.end == "AXWindow")
        let cut = chain(90_989, [Up(role: "AXStaticText", name: "Ready"), Up(role: "AXGroup")])
        #expect(walked(cut, text: 90_989, rowName: "Ready").end == "")
    }

    /// A thin anchor goes past only when it has nothing of its own: every
    /// child but the layer has zero size, or is an empty box. A cookie or
    /// sign-in bar at the top has text or controls.
    @Test func aThinTopStripWithContentOfItsOwnIsRefused() {
        let refused = "inside_control: group with no name"
        let beside = CGRect(x: 1100, y: 120, width: 80, height: 10)
        // The "Accept" text of a cookie bar beside the dialog.
        let accept = [Up(role: "AXStaticText", name: "Accept", frame: beside)]
        #expect(around(layered(90_901, group: anchor, others: accept), text: 90_901, rowName: "bug Popular") == refused)
        // Its button, a link, or a pressable box.
        for up in [Up(role: "AXButton", name: "Accept", frame: beside), Up(role: "AXLink", name: "Sign in", frame: beside),
                   Up(role: "AXGroup", press: true, frame: beside)] {
            #expect(around(layered(90_911, group: anchor, others: [up]), text: 90_911, rowName: "bug Popular") == refused,
                    "\(up.role)")
        }
        // A sized wrapper with children of its own (the bar's text inside it).
        let wrapper = [Up(role: "AXGroup", frame: beside, kids: [90_999])]
        #expect(around(layered(90_921, group: anchor, others: wrapper), text: 90_921, rowName: "bug Popular") == refused)
        // Unreadable: the strip's children, a child's frame, a child's role.
        #expect(around(layered(90_931, group: anchor, others: nil), text: 90_931, rowName: "bug Popular") == refused)
        #expect(around(layered(90_941, group: anchor, others: [Up(role: "AXGroup")]), text: 90_941,
                       rowName: "bug Popular") == refused)
        #expect(around(layered(90_951, group: anchor, others: [Up(role: "", frame: beside)]), text: 90_951,
                       rowName: "bug Popular") == refused)
        // Bare: zero-size text, or an empty sized box, beside the dialog.
        let empty = [Up(role: "AXStaticText", name: "Accept", frame: CGRect(x: 1100, y: 120, width: 0, height: 0)),
                     Up(role: "AXGroup", frame: beside)]
        #expect(around(layered(90_961, group: anchor, others: empty), text: 90_961, rowName: "bug Popular") == nil)
        // A full-page backdrop is not an anchor: its children are not read.
        #expect(around(layered(90_971, group: page, others: nil), text: 90_971, rowName: "bug Popular") == nil)
    }

    /// Above an open layer's root (web dialog, sheet, popover), a pressable
    /// unnamed group is gone past only when it holds the layer: it spans the
    /// page at its left edge and full width, and is a full-page backdrop
    /// around the layer or a strip under 20 points at the page's top. It is
    /// decided at the web area; with none, it refuses.
    @Test func aPressableGroupAboveTheLayerGoesPastOnlyAsItsHolder() {
        let refused = "inside_control: group with no name"
        // 1. The probe: GitHub's 10-point overlay anchor at the page's top.
        #expect(around(layered(90_801, group: anchor), text: 90_801, rowName: "bug Popular") == nil)
        for (root, sub) in [("AXGroup", "AXDialog"), ("AXSheet", ""), ("AXPopover", "")] {
            #expect(around(layered(90_811, group: anchor, root: root, sub: sub), text: 90_811, rowName: "bug Popular") == nil,
                    "\(root) \(sub)")
        }
        // 2. A full-page backdrop around the dialog.
        #expect(around(layered(90_821, group: page), text: 90_821, rowName: "bug Popular") == nil)
        // 3. A card wrapping the dialog tightly.
        let tight = dialog.insetBy(dx: -1, dy: -1)
        #expect(around(layered(90_831, group: tight), text: 90_831, rowName: "bug Popular") == refused)
        // 4. A card holding the dialog but narrower than the page.
        let narrow = CGRect(x: 200, y: 150, width: 900, height: 800)
        #expect(around(layered(90_841, group: narrow), text: 90_841, rowName: "bug Popular") == refused)
        // 5. A full-width strip 10 points high in the middle of the page.
        let mid = CGRect(x: 88, y: 900, width: 1247, height: 10)
        #expect(around(layered(90_851, group: mid), text: 90_851, rowName: "bug Popular") == refused)
        // 6. No web area: the walk ends at the window with a candidate.
        #expect(around(layered(90_861, group: anchor, end: "AXWindow"), text: 90_861, rowName: "bug Popular") == refused)
        // An unreadable frame, on the group or on the root, refuses.
        #expect(around(layered(90_871, group: nil), text: 90_871, rowName: "bug Popular") == refused)
        var noRoot = layered(90_881, group: anchor)
        noRoot[90_884]?.frame = nil
        #expect(around(noRoot, text: 90_881, rowName: "bug Popular") == refused)
        // No candidate: the window ends the walk as before.
        let sheet = chain(90_891, [Up(role: "AXStaticText", name: "Ready"), Up(role: "AXSheet", name: "Save"),
                                   Up(role: "AXWindow", name: "App")])
        #expect(around(sheet, text: 90_891, rowName: "Ready") == nil)
    }

    /// The walk goes on past an open layer's root to the page: a link or a
    /// named pressable group above the root refuses, as a click bubbles to
    /// it. Below the root, an unnamed pressable group still refuses, and so
    /// does a link.
    @Test func pastTheOpenLayerControlsStillRefuse() {
        let inside = chain(90_711, [Up(role: "AXStaticText", name: "bug Popular"), Up(role: "AXGroup", press: true),
                                    Up(role: "AXGroup", name: "Filter by label", subrole: "AXDialog"),
                                    Up(role: "AXWebArea", name: "Issues")])
        #expect(around(inside, text: 90_711, rowName: "bug Popular") == "inside_control: group with no name")
        let link = chain(90_721, [Up(role: "AXStaticText", name: "Pro"), Up(role: "AXLink", name: "Buy now"),
                                  Up(role: "AXSheet", name: "Plans"), Up(role: "AXWindow", name: "Shop")])
        #expect(around(link, text: 90_721, rowName: "Pro") == "inside_control: link \"Buy now\"")
        // A plain group with no dialog subrole is no layer root: the walk goes on.
        let plain = chain(90_731, [Up(role: "AXStaticText", name: "bug Popular"), Up(role: "AXGroup", name: "Panel"),
                                   Up(role: "AXGroup", press: true), Up(role: "AXWebArea", name: "Issues")])
        #expect(around(plain, text: 90_731, rowName: "bug Popular") == "inside_control: group with no name")
        // A web dialog inside a "Buy now" link: the click bubbles to the link.
        let inLink = chain(90_751, [Up(role: "AXStaticText", name: "Pro"),
                                    Up(role: "AXGroup", name: "Plans", subrole: "AXApplicationDialog"),
                                    Up(role: "AXLink", name: "Buy now", press: true), Up(role: "AXWebArea", name: "Shop")])
        #expect(around(inLink, text: 90_751, rowName: "Pro") == "inside_control: link \"Buy now\"")
        // The same inside a pressable group named "Delete": named, so refused.
        let inDelete = chain(90_761, [Up(role: "AXStaticText", name: "Pro"),
                                      Up(role: "AXGroup", name: "Plans", subrole: "AXApplicationDialog"),
                                      Up(role: "AXGroup", name: "Delete", press: true), Up(role: "AXWebArea", name: "Shop")])
        #expect(around(inDelete, text: 90_761, rowName: "Pro") == "inside_control: group \"Delete\"")
        // Above the root only an AXGroup is gone past: an unnamed pressable
        // element of another role still refuses.
        let inRow = chain(90_771, [Up(role: "AXStaticText", name: "Pro"),
                                   Up(role: "AXGroup", name: "Plans", subrole: "AXDialog"),
                                   Up(role: "AXRow", press: true), Up(role: "AXWebArea", name: "Shop")])
        #expect(around(inRow, text: 90_771, rowName: "Pro") != nil)
        // The walk still has to reach the page after the root.
        let cut = chain(90_781, [Up(role: "AXStaticText", name: "bug Popular"),
                                 Up(role: "AXGroup", name: "Filter by label", subrole: "AXApplicationDialog", frame: dialog),
                                 Up(role: "AXGroup", press: true, frame: anchor)])
        #expect(around(cut, text: 90_781, rowName: "bug Popular") == Executor.unreadAround)
    }

    @Test func theGitHubLabelRowClicks() {
        let list = chain(90_071, [Up(role: "AXStaticText", name: "bug Popular", press: true), Up(role: "AXList"),
                                  Up(role: "AXGroup", name: "Filter by label"), Up(role: "AXGroup"),
                                  Up(role: "AXWebArea", name: "Issues")])
        #expect(around(list, text: 90_071, rowName: "bug Popular") == nil)
        var wrapped = chain(90_091, [Up(role: "AXStaticText", name: "bug Popular"),
                                     Up(role: "AXGroup", name: "bug Popular", press: true), Up(role: "AXList"),
                                     Up(role: "AXWebArea", name: "Issues")])
        #expect(around(wrapped, text: 90_091, rowName: "bug Popular") == nil)
        // A pressable wrapper named otherwise is another control: refused.
        wrapped[90_092]?.name = "Edit labels"
        #expect(around(wrapped, text: 90_091, rowName: "bug Popular") == "inside_control: group \"Edit labels\"")
    }

    /// An empty frame is never clicked: there is no centre to aim at.
    @Test func aTextWithAnEmptyFrameIsRefused() {
        let flat = CGRect(x: 520, y: 256, width: 228, height: 0)
        let (e, why) = steady(frames: [flat, flat], hit: row, checked: [520, 256, 228, 0])
        #expect(why == "the text has no frame to click; nothing was clicked")
        #expect(e.postedCount == 0)
        #expect(steady(frames: [], hit: row, checked: []).1 != nil, "no frame at all")
    }
}
